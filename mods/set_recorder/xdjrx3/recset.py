#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Makes a set folder of what an XDJ-RX3 with the set_recorder library left on
its USB 2 stick: RECnnn.SET and the WAVs it names.

  usage: recset.py <stick>/PIONEER REC/RECnnn.SET [<set folder>] [--usb1 <stick>]

The set folder gets set.jsonl, master.wav and, off the sticks, the tracks; the
programs in ../daw make a project of it. <stick> is a stick's folder or an image
of one. The set folder is RECnnn in the current folder when none is named.
"""
import argparse
import json
import os
import struct
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", ".."))
from launcher import record  # noqa: E402

HEAD = struct.Struct("<BBHI")       # preload.c's Head
BLOCK = 64
WHOLE_FILE = 3 * 3600               # s; the player starts another file at this length by itself
MOUNTS = {"usb1": "/media/usb1/sda1", "usb2": "/media/usb2/sdb1"}
CHUNK = 1 << 16


class Asked:
    """What the numbers in the log are, from its own first record."""

    def __init__(self, text):
        self.reads, self.tables, self.player = {}, {}, ""
        for line in text.splitlines():
            word = line.split()
            if word[0] == "value":
                self.reads[int(word[1])] = int(word[2]), word[3], word[4]
            elif word[0] == "table":
                self.tables[int(word[1])] = word[2], word[3]
            elif word[0] == "player":
                self.player = word[1]

    def value(self, number, data):
        deck, name, kind = self.reads[number]
        if kind == "str":
            return deck, name, data.decode("utf-8", "replace")
        value = struct.unpack("<f" if kind == "f32" else "<i", data)[0]
        if name == "beatfx_level":
            # As the unit's panel sends the knob, which record.json's laws are for.
            return deck, "beatfx_depth", round(value * 1023)
        return deck, name, bool(value) if kind == "u8" else value

    def table(self, number, data):
        name, kind = self.tables[number]
        return name, [v for (v,) in struct.iter_unpack("<H" if kind == "u16" else "<f", data)]


def records(data):
    """[(kind, id, frame, bytes)]; a log that was cut off ends at its last whole one."""
    out, at = [], 0
    while at + HEAD.size <= len(data):
        kind, number, size, frame = HEAD.unpack_from(data, at)
        at += HEAD.size
        if at + size > len(data):
            break
        out.append((chr(kind), number, frame, data[at:at + size]))
        at += size
    return out


def blocks(points):
    """(frame, sample) of every block at which a deck's position changed, from the
    points where its line bends."""
    frame, sample = points[0]
    yield frame, sample
    last = sample
    for to, end in points[1:]:
        for f in list(range(frame + BLOCK, to, BLOCK)) + [to]:
            now = round(sample + (end - sample) * (f - frame) / (to - frame))
            if now != last:
                yield f, now
                last = now
        frame, sample = to, end


def join(paths, out):
    """The WAVs one after the other in `out`: [the frame each begins at], and the frames in all."""
    starts, total = [], 0
    with wave.open(out, "wb") as to:
        for path in paths:
            starts.append(total)
            with wave.open(path, "rb") as part:
                if not total:
                    to.setparams(part.getparams())
                for data in iter(lambda part=part: part.readframes(CHUNK), b""):
                    to.writeframesraw(data)
                    total += len(data) // (part.getsampwidth() * part.getnchannels())
    return starts, total


def convert(path, folder, usb1=None):
    with open(path, "rb") as f:
        found = records(f.read())
    if not found or found[0][0] != "A":
        raise ValueError("%s is not a set log" % path)
    with open(os.path.join(HERE, "record.json"), encoding="utf-8") as f:
        spec = json.load(f)
    where = os.path.dirname(os.path.abspath(path))
    names = [data.decode("utf-8", "replace") for kind, _n, _f, data in found if kind == "N"]
    if found[-1][0] != "E":
        # The recording never ended: its last WAV still has the player's temporary name.
        names.append("RECTMP.WAV")
    os.makedirs(folder, exist_ok=True)
    starts, _total = join([os.path.join(where, os.path.basename(name)) for name in names],
                          os.path.join(folder, "master.wav"))
    sticks = [(MOUNTS["usb2"], os.path.dirname(where))] + ([(MOUNTS["usb1"], usb1)] if usb1 else [])
    with open(os.path.join(folder, "set.jsonl"), "w", encoding="utf-8", newline="\n") as out:
        asked = Asked(found[0][3].decode())
        log = record.SetLog(spec, asked.player, lambda line: out.write(line + "\n"), record.Tracks(folder, sticks))
        log.asked = asked
        log.begin(spec["position_rate"])
        for kind, number, _frame, data in found:
            if kind == "T":
                log.table(number, data)
        events = [(frame, 1, number, data) for kind, number, frame, data in found if kind == "V"]
        for start, after in zip(starts, starts[1:]):
            if after - start < WHOLE_FILE * spec["position_rate"]:
                events.append((after, 0, None, None))
        position = next(n for n in range(256) if n not in asked.reads)
        for deck in range(len(spec["decks"])):
            asked.reads[position + deck] = deck + 1, "position", "i32"
            points = [(f, struct.unpack("<i", data)[0]) for kind, n, f, data in found if kind == "P" and n == deck]
            if points:
                events += [(f, 2, position + deck, struct.pack("<i", at)) for f, at in blocks(points)]
        events.sort(key=lambda event: event[:2])
        for frame, order, number, data in events:
            if order:
                log.value(number, frame, data)
            else:
                log.advance(frame)
                log.mark()
        log.advance(max(frame for _k, _n, frame, _d in found))
        log.close()


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split("usage: ")[1].splitlines()[0])
    ap.add_argument("set")
    ap.add_argument("folder", nargs="?")
    ap.add_argument("--usb1")
    a = ap.parse_args()
    folder = a.folder or os.path.splitext(os.path.basename(a.set))[0]
    problem = record.folder_problem(folder)
    if problem:
        sys.exit("recset: " + problem)
    try:
        convert(a.set, folder, a.usb1)
    except (OSError, ValueError, wave.Error) as e:
        sys.exit("recset: %s" % e)
    print("the set is in %s" % folder)


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: GPL-2.0-or-later
"""Reads the set logs of the library a player's own program is started with, and the
WAVs the player recorded beside them. The records are described in its preload.c;
changes.py says what the values in them mean.

In the player's record.json, with what changes.py takes from it:

  log  {"reader": "library_log"; "folder": where the player records to; "port":
       which of its USB ports that is, from 1; "unnamed_wav": the WAV's name until
       the recording ends; "whole_file_s": the length at which the player starts
       another WAV by itself; "master": what the set log says of the WAV; "knobs":
       {a value of 0 to 1: the one of the panel it is, there up to full_knob}}
"""
import os
import struct
import wave

from . import changes, players, setfolder

MAGIC = b"A\0"
HEAD = struct.Struct("<BBHI")       # preload.c's Head
BLOCK = 64
CHUNK = 1 << 16


class Asked:
    """What the numbers in the log are, from its own first record."""

    def __init__(self, text, spec):
        self.knobs, self.full_knob = spec["log"]["knobs"], spec["full_knob"]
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
        if name in self.knobs:
            # As the unit's panel sends the knob, which record.json's laws are for.
            return deck, self.knobs[name], round(value * self.full_knob)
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


def player_of(data):
    """The name of the player that wrote a log."""
    found = records(data)
    if not found:
        raise ValueError("the log ends before its first record")
    lines = [line.split() for line in found[0][3].decode().splitlines()]
    return next((word[1] for word in lines if word[0] == "player"), "")


def sticks(player, spec, path):
    """The player's sticks by its ports. The log is on the one it records to."""
    root = setfolder.stick_of(path, spec["log"]["folder"])
    return {stick: (mount, root if n == spec["log"]["port"] else None)
            for n, (stick, mount) in enumerate(player.usb, 1)}


def _wavs(spec, found):
    names = [os.path.basename(data.decode("utf-8", "replace")) for kind, _n, _f, data in found if kind == "N"]
    # Without an end its last WAV still has the player's temporary name.
    return names if found[-1][0] == "E" else names + [spec["log"]["unnamed_wav"]]


def beside(spec, data):
    """The files that belong to a log, in its folder."""
    return _wavs(spec, records(data))


def read(player, spec, paths, folder, tracks):
    if len(paths) > 1:
        raise ValueError("the %s has all its decks in one log; name one" % player.title)
    with open(paths[0], "rb") as f:
        found = records(f.read())
    where = os.path.dirname(os.path.abspath(paths[0]))
    starts, _total = join([os.path.join(where, name) for name in _wavs(spec, found)],
                          os.path.join(folder, setfolder.MASTER))
    lines, asked = [], Asked(found[0][3].decode(), spec)
    log = changes.SetLog(spec, asked, lines.append, tracks[0], folder, players.mixer(player.id), spec["log"]["master"])
    log.begin(spec["position_rate"])
    for kind, number, _frame, data in found:
        if kind == "T":
            log.table(number, data)
    events = [(frame, 1, number, data) for kind, number, frame, data in found if kind == "V"]
    for start, after in zip(starts, starts[1:]):
        if after - start < spec["log"]["whole_file_s"] * spec["position_rate"]:
            events.append((after, 0, None, None))
    position = next(n for n in range(256) if n not in asked.reads)
    for deck in range(len(spec["decks"])):
        asked.reads[position + deck] = deck + 1, "position", "i32"
        points = [(f, struct.unpack("<i", data)[0]) for kind, n, f, data in found if kind == "P" and n == deck]
        if points:
            events += [(f, 2, position + deck, struct.pack("<i", at)) for f, at in blocks(points)]
    events += [(frame, 3, number, data) for kind, number, frame, data in found if kind == "D"]
    events.sort(key=lambda event: event[:2])
    for frame, order, number, data in events:
        if order == 3:
            log.advance(frame)
            log.sound(number, frame, data)
        elif order:
            log.value(number, frame, data)
        else:
            log.advance(frame)
            log.mark()
    log.advance(max(frame for _k, _n, frame, _d in found))
    log.close()
    return lines

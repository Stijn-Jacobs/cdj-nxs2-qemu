# SPDX-License-Identifier: GPL-2.0-or-later
"""Reads what the set_recorder library leaves on an XDJ-RX3's USB 2 stick, for
recset.py: PIONEER REC/RECnnn.SET (preload.c writes it) and the WAVs it names."""
import os
import struct
import wave

from launcher import model
from recorder import players, program, setfolder

PLAYER = "xdjrx3"
MAGIC = b"A\0"
HEAD = struct.Struct("<BBHI")       # preload.c's Head
BLOCK = 64
WHOLE_FILE = 3 * 3600               # s; the player starts another file at this length by itself
CHUNK = 1 << 16
KNOBS = {"beatfx_level": "beatfx_depth", "color_parameter": "color_parameter"}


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
        if name in KNOBS:
            # As the unit's panel sends the knob, which record.json's laws are for.
            return deck, KNOBS[name], round(value * 1023)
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


def sticks(path):
    """The player records to the stick in its second port."""
    first, second = model.load(PLAYER).usb
    return {first[0]: (first[1], None), second[0]: (second[1], os.path.dirname(os.path.dirname(os.path.abspath(path))))}


def read(paths, folder, tracks):
    if len(paths) > 1:
        raise ValueError("the XDJ-RX3 has both its decks in one log; name one")
    with open(paths[0], "rb") as f:
        found = records(f.read())
    spec = players.load(PLAYER)
    where = os.path.dirname(os.path.abspath(paths[0]))
    names = [data.decode("utf-8", "replace") for kind, _n, _f, data in found if kind == "N"]
    if found[-1][0] != "E":
        # The recording never ended: its last WAV still has the player's temporary name.
        names.append("RECTMP.WAV")
    starts, _total = join([os.path.join(where, os.path.basename(name)) for name in names],
                          os.path.join(folder, setfolder.MASTER))
    lines, asked = [], Asked(found[0][3].decode())
    log = program.SetLog(spec, asked.player, lines.append, tracks[0], players.mixer(PLAYER), folder,
                         master={"before_master": True})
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

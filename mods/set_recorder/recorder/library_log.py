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

from . import changes, late, players, setfolder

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


class Wav:
    """A WAV by its bytes on the disk, whatever its header says of the sizes: the player
    writes them when a recording ends, and on a full stick it may not get to that.
    `form` is None and `frames` 0 where there is no sound to be had."""

    def __init__(self, path):
        self.path, self.form, self.at, self.frames, self.mended = path, None, 0, 0, False
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            riff, says, kind = struct.unpack("<4sI4s", f.read(12).ljust(12, b"\0"))
            if riff != b"RIFF" or kind != b"WAVE":
                if size and (riff, kind) != (b"\0" * 4, b"\0" * 4):
                    raise ValueError("%s is no WAV" % path)
                return
            while len(head := f.read(8)) == 8:
                name, length = struct.unpack("<4sI", head)
                if name == b"data":
                    room = size - f.tell()
                    self.mended = room > 0 and (not says or not 0 < length <= room)
                    if self.form and self.form[2]:
                        self.at, self.frames = f.tell(), (length if 0 < length <= room else room) // self.width
                    break
                if name == b"fmt ":
                    _tag, channels, rate, _bytes, _block, bits = struct.unpack("<HHIIHH", f.read(16).ljust(16, b"\0"))
                    self.form = channels, (bits + 7) // 8, rate
                    f.seek(length - 16, os.SEEK_CUR)
                else:
                    f.seek(length, os.SEEK_CUR)
                f.seek(length % 2, os.SEEK_CUR)

    @property
    def width(self):
        """Bytes in a frame."""
        return self.form[0] * self.form[1]

    def sound(self):
        with open(self.path, "rb") as f:
            f.seek(self.at)
            left = self.frames
            while left:
                data = f.read(min(left, CHUNK) * self.width)
                yield data
                left -= len(data) // self.width


def join(paths, out, ends, rate):
    """The WAVs one after the other in `out`: [the frame each begins at], and the frames in all.
    One without sound is silence there, up to its frame in `ends`, where the log says each
    ended, so that what comes after it stays in its place; `rate` is for when all are."""
    wavs = [Wav(path) for path in paths]
    # The last end is the recorder's own; the others are seen a moment late.
    ends = list(ends)
    for n in range(len(wavs) - 1, 0, -1):
        if not wavs[n].frames:
            break
        ends[n - 1] = ends[n] - wavs[n].frames
    channels, width, rate = next((wav.form for wav in wavs if wav.frames), (2, 2, rate))
    starts, total = [], 0
    with wave.open(out, "wb") as to:
        to.setparams((channels, width, rate, 0, "NONE", ""))
        for wav, end in zip(wavs, ends):
            starts.append(total)
            name = os.path.basename(wav.path)
            for data in wav.sound():
                to.writeframesraw(data)
            total += wav.frames
            if wav.frames:
                if wav.mended:
                    print("%s has no right length in its header; all %.1f s of sound in the file are taken"
                          % (name, wav.frames / rate))
                continue
            silent = max(0, end - total)
            for at in range(0, silent, CHUNK):
                to.writeframesraw(bytes(min(CHUNK, silent - at) * channels * width))
            print("%s has no sound in it: the set is silent from %.1f to %.1f s" % (name, total / rate, (total + silent) / rate))
            total += silent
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


def _ends(found):
    """The frame at which each of those WAVs ended, as the log has it."""
    named = [frame for kind, _n, frame, _data in found if kind == "N"]
    last = max(frame for _k, _n, frame, _d in found)
    return named[:-1] + [last] if found[-1][0] == "E" else named + [last]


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
                          os.path.join(folder, setfolder.MASTER), _ends(found), spec["position_rate"])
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
    late.shift(lines, folder)
    return lines

# SPDX-License-Identifier: GPL-2.0-or-later
"""--record <folder>: what a Linux player plays and how it is played, for a DAW.

The player's stand-in (linux/standin/kinds/record.c) sends its master and the
values of the player's own getters over a virtio-serial port, both counted in
master frames. This writes them down in the folder:

  master.wav   the master, 24 bits
  set.jsonl    what the decks and the mixer did, a JSON object per line:
               {"t": seconds into master.wav, "deck": 1.. or 0 for the mixer,
               "event": ..., "value": ...}
  tracks/      the audio files of the tracks that were loaded, off the stick

What to ask a player and what its numbers mean is in mods/set_recorder/<id>/record.json:

  position_rate  the positions' samples a second
  objects        the engine objects the getters belong to: {name: the symbol
                 of the function that returns it}
  tables         the player's knob tables: {name: [symbol, u16 or f32, length]}
  decks          {deck: the number the getters know it by}
  deck_reads, mixer_reads
                 {name: "<when> <type> <symbol> [<arg>...]"}, as record.c reads
                 them, with $deck for the deck's number; "tempo" is the share
                 a deck plays faster, by its slider or by SYNC
  gains          {event: the table a knob's travel (0..1) goes through}: "knob",
                 the read it is; "tables" of so many "points", the read in
                 "bank" choosing one of them (or, with a single table, a row of
                 it); "scale" makes the entry a linear gain; "falling" when the
                 table runs from the knob's top down, or the values of the read
                 in "side" for which it does; "through" those that pass at 1
  color_fx       {type: name, null for off}
  beatfx         {type: name}, the type it has while it is "off", the effects
                 whose time is a percentage, the reading of a full depth and
                 {channel: deck}, 0 for the master
"""
import json
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import stick_tracks
from .chain import say

MARK = object()     # in the queue of what came from the player: a TRACK MARK
EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD = os.path.join(EMU, "mods", "set_recorder")
SWITCH = "CDJ_SET_RECORDER"         # the mod's knob
CONVERTER = os.path.join(MOD, "daw", "set2flp.py")
HEAD = struct.Struct("<BBHI")       # record.c's RecordHead
NO_LENGTH = 24 * 3600 * 1000        # ms; a player without a track gives a length beyond this
# A position that is off by more samples than this between two blocks was moved, not played.
JUMP = 2048
STEM_MAX = 80
NEAR_MS = 3                         # the player's times are whole ms, its positions samples
STILL_S = 0.02
POS_S = 0.05
# How long a line waits for one that belongs before it.
SORT_S = 0.5


def load(model_id):
    with open(os.path.join(MOD, model_id, "record.json"), encoding="utf-8") as f:
        return json.load(f)


def button(model_id):
    """The record key of a player that can be recorded (record.json "button"), else None."""
    try:
        return load(model_id).get("button")
    except FileNotFoundError:
        return None


class Asked:
    """The numbers the reads and tables of a record.json go by on the port."""

    def __init__(self, spec):
        self.reads, self.tables, self.lines = [], [], []
        for name, symbol in spec["objects"].items():
            self.lines.append("object %s %s" % (name, symbol))
        for name, (symbol, kind, length) in spec["tables"].items():
            self.lines.append("table %d %s %d" % (len(self.tables), symbol, length * struct.calcsize(_CODES[kind])))
            self.tables.append((name, kind))
        for deck, number in spec["decks"].items():
            for name, read in spec["deck_reads"].items():
                self._read(int(deck), name, read.replace("$deck", str(number)))
        for name, read in spec["mixer_reads"].items():
            self._read(0, name, read)
        self.lines.append("go")

    def _read(self, deck, name, read):
        self.lines.append("read %d %s" % (len(self.reads), read))
        self.reads.append((deck, name, read.split()[1]))

    def value(self, number, data):
        """(deck, name, value) of a value as it came."""
        deck, name, kind = self.reads[number]
        if kind == "str":
            return deck, name, data.decode("utf-8", "replace")
        value = struct.unpack("<f" if kind == "f32" else "<i", data)[0]
        return deck, name, bool(value) if kind == "u8" else value

    def table(self, number, data):
        name, kind = self.tables[number]
        return name, [v for (v,) in struct.iter_unpack("<" + _CODES[kind], data)]


_CODES = {"u16": "H", "f32": "f"}


class Deck:
    """Where a deck is in its track, from its positions."""

    def __init__(self):
        self.at = self.sample = None    # its last position, and the frame that came with
        self.moved = None               # (frame, sample) before a first move from standstill, and the move's frame
        self.playing = False
        self.told = 0                   # the frame of the last pos line


class Lines:
    """The lines of set.jsonl on their way to the file, which gets them in the order
    of their times. A value may be a future."""

    def __init__(self, write):
        self.write, self.waiting, self.count = write, [], 0

    def add(self, at, line, before=False):
        """`before` puts it before the other lines of its time."""
        self.count += 1
        self.waiting.append(((at, not before, self.count), line))

    def write_until(self, at):
        """Writes the lines up to `at`, every one with None."""
        self.waiting.sort(key=lambda waiting: waiting[0])
        while self.waiting and (at is None or self.waiting[0][0][0] <= at):
            line = self.waiting[0][1]
            if hasattr(line["value"], "result"):
                # A track still being read off the stick holds up what follows it.
                if at is not None and not line["value"].done():
                    return
                line["value"] = line["value"].result()
            self.write(json.dumps(line, ensure_ascii=False))
            del self.waiting[0]


class SetLog:
    """Turns the values into the lines of set.jsonl. `write` takes a line;
    `track` gives a load line's value for the player's path of a file, off
    this thread."""

    def __init__(self, spec, player, write, track):
        self.spec, self.track = spec, track
        self.asked = Asked(spec)
        self.rate = 44100
        self.tables, self.values, self.told = {}, {}, {}
        self.decks = {int(d): Deck() for d in spec["decks"]}
        self.files = {d: "" for d in self.decks}
        self.touched, self.frame = set(), 0
        self.lines = Lines(write)
        self.reader = ThreadPoolExecutor(1)
        self.player, self.effect = player, None

    def begin(self, rate):
        self.rate = rate
        self._line(0, 0, "set", {"version": 1, "clock": "master_frames", "rate": rate, "player": self.player})
        self._line(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0})

    def table(self, number, data):
        name, values = self.asked.table(number, data)
        self.tables[name] = values

    def value(self, number, frame, data):
        deck, name, value = self.asked.value(number, data)
        self.advance(frame)
        self.values[deck, name] = value
        self.touched.add((deck, name))

    def mark(self):
        self._line(self.frame, 0, "mark", 1)

    def advance(self, frame):
        """Everything before `frame` has come."""
        if frame <= self.frame:
            return
        self._settle()
        self.frame = frame
        for n, deck in self.decks.items():
            if deck.playing and frame - deck.at > STILL_S * self.rate:
                self._line(deck.at, n, "stop", self._seconds(deck.sample))
                deck.playing = False
        self.lines.write_until(frame - SORT_S * self.rate)

    def close(self):
        self._settle()
        for n, deck in self.decks.items():
            if deck.playing:
                self._line(self.frame, n, "stop", self._seconds(deck.sample))
        self.lines.write_until(None)
        self.reader.shutdown()

    def _line(self, frame, deck, event, value, **more):
        self.lines.add(frame, dict({"t": round(frame / self.rate, 6), "deck": deck, "event": event, "value": value},
                                   **more))

    def _seconds(self, sample):
        return round(sample / self.spec["position_rate"], 6)

    def _tell(self, deck, event, value, **more):
        """A line when the value is another than the last."""
        if self.told.get((deck, event), "") != (value, more):
            self.told[deck, event] = value, more
            self._line(self.frame, deck, event, value, **more)
            return True
        return False

    def _loop_began(self, n, loop):
        """The jump that closed the loop came just before the player said it loops."""
        for (frame, _before, _count), line in self.lines.waiting:
            if (line["deck"] == n and line["event"] == "jump" and line["value"]["why"] == "?"
                    and loop["in"] <= line["value"]["to"] < loop["out"] and self.frame - frame < 0.1 * self.rate):
                line["value"]["why"] = "loop"

    def _settle(self):
        """The values of one moment are all in."""
        if not self.touched:
            return
        moved, others = [], False
        for deck, name in self.touched:
            if name == "position":
                moved.append(deck)
            else:
                others = True
        self.touched.clear()
        if others:
            for n in self.decks:
                self._load(n)
                self._deck(n)
            self._mixer()
        for n in sorted(moved):
            self._position(n, self.decks[n], self.values[n, "position"])

    def _load(self, n):
        get = lambda name: self.values.get((n, name))
        path, length = get("file") or "", get("length_ms")
        if not get("loaded"):
            path = ""
        if path == self.files[n] or (path and not (length and 0 < length < NO_LENGTH)):
            return
        self.files[n] = path
        if path:
            self._line(self.frame, n, "load", self.reader.submit(self.track, path, length / 1000))
            if self.decks[n].sample is not None:
                self._line(self.frame, n, "pos", self._seconds(self.decks[n].sample))
        else:
            self._line(self.frame, n, "unload", None)

    def _deck(self, n):
        get = lambda name: self.values.get((n, name))
        if get("tempo") is not None:
            self._tell(n, "rate", self._speed(n))
        if get("keylock") is not None:
            self._tell(n, "keylock", get("keylock"))
        loop = None
        if get("looping") and get("loop_out_ms") is not None and get("loop_out_ms") > get("loop_in_ms") >= 0:
            loop = {"in": get("loop_in_ms") / 1000, "out": get("loop_out_ms") / 1000}
        if loop or (n, "loop") in self.told:
            if self._tell(n, "loop", loop) and loop:
                self._loop_began(n, loop)
        for band in ("eq_low", "eq_mid", "eq_high"):
            if get(band) is not None:
                self._tell(n, band, round(get(band), 2))
        if get("color_knob") is not None:
            self._tell(n, "color", round(2 * get("color_knob") - 1, 3))
        if get("color_type") is not None:
            kind = str(get("color_type"))
            self._tell(n, "color_fx", self.spec["color_fx"].get(kind, "type " + kind))
        for event, law in self.spec["gains"].items():
            if (n, law["knob"]) in self.values or "side" in law:
                self._gain(n, event, law)

    def _mixer(self):
        get = lambda name: self.values.get((0, name))
        if get("xfader_knob") is not None:
            self._tell(0, "xfader", round(2 * get("xfader_knob") - 1, 4))
        for event, law in self.spec["gains"].items():
            if "side" not in law and (0, law["knob"]) in self.values:
                self._gain(0, event, law)
        kind, fx = get("beatfx_type"), self.spec.get("beatfx")
        if not fx or kind is None:
            return
        on, depth = kind != fx["off"], get("beatfx_depth")
        if on:
            self.effect = fx["names"].get(str(kind), "type %d" % kind)
        self._tell(0, "beatfx", {
            "name": self.effect, "on": on, "deck": fx["decks"].get(str(get("beatfx_channel"))),
            "time_ms": None if self.effect in fx["in_percent"] else get("beatfx_ms"),
            "depth": None if depth is None or depth < 0 else round(min(depth / fx["full_depth"], 1), 3)})

    def _gain(self, n, event, law):
        """The linear gain of a knob, by the player's own table."""
        of = lambda name: self.values.get((n, name), self.values.get((0, name)))
        knob, side, bank = of(law["knob"]), of(law.get("side")), of(law.get("bank")) or 0
        if knob is None or not all(name in self.tables for name in law["tables"]):
            return
        if "side" in law and side is None:
            return
        falling = law.get("falling", False)
        if isinstance(falling, list):
            falling = side in falling
        if side is not None and side in law.get("through", ()):
            gain = 1.0
        else:
            points = law["points"]
            travel = min(max(1 - knob if falling else knob, 0), 1)
            at = int(0.5 + travel * (points - 1))
            if len(law["tables"]) > 1:
                table = self.tables[law["tables"][min(max(bank, 0), len(law["tables"]) - 1)]]
            else:
                table, at = self.tables[law["tables"][0]], at + points * bank
            if at >= len(table):
                return
            gain = table[at] * law["scale"]
        self._tell(n, event, round(gain, 5), knob=round(knob, 4))

    def _speed(self, n):
        return round(1 + (self.values.get((n, "tempo")) or 0), 6)

    def _why(self, n, sample):
        """What a jump to `sample` was, by where it went."""
        ms = 1000 * sample / self.spec["position_rate"]
        near = lambda name: (self.values.get((n, name)) is not None and self.values[n, name] >= 0
                             and -NEAR_MS <= ms - self.values[n, name] <= NEAR_MS + 1000 * STILL_S / 4)
        if self.values.get((n, "looping")) and near("loop_in_ms"):
            return "loop"
        if near("cue_ms"):
            return "cue"
        return "hotcue" if any(near(name) for _n, name in self.values if name.startswith("hotcue")) else "?"

    def _position(self, n, deck, sample):
        frame, was, at = self.frame, deck.sample, deck.at
        deck.sample, deck.at = sample, frame
        if was is None:
            if self.files[n]:
                self._line(frame, n, "pos", self._seconds(sample))
            return
        if not deck.playing:
            if abs(sample - was) > JUMP:
                # Moved while it stood still: a cue, a search or another track.
                deck.moved = None
                self._line(frame, n, "pos", self._seconds(sample))
            elif deck.moved and frame - at < STILL_S * self.rate:
                # The second move tells how long before the first one it began.
                start, first = deck.moved
                self._line(max(at - (frame - at), 0), n, "play", self._seconds(first))
                deck.playing, deck.moved, deck.told = True, None, start
            else:
                deck.moved = frame, was
            return
        ran = (frame - at) * self._speed(n) * self.spec["position_rate"] / self.rate
        why = self._why(n, sample) if sample < was else ""
        if abs(sample - was - ran) > JUMP or why == "loop":
            self._line(frame, n, "jump", {"from": self._seconds(was + ran), "to": self._seconds(sample),
                                          "why": why or self._why(n, sample)})
        elif frame - deck.told < POS_S * self.rate:
            return
        deck.told = frame
        self._line(frame, n, "pos", self._seconds(sample))


class Wav:
    """The master in 24 bits, with silence for the frames that did not come."""

    def __init__(self, path):
        self.file = open(path, "wb")
        self.rate, self.frames, self.lost, self.sized = 44100, 0, 0, 0
        self.bytes, self.bits, self.is_float = 4, 32, 0
        self._head()

    def _head(self):
        size = self.frames * 6
        self.file.seek(0)
        self.file.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 2, self.rate,
                                    self.rate * 6, 6, 24, b"data", size))
        self.file.seek(0, os.SEEK_END)

    def format(self, data):
        self.rate, self.bytes, self.bits, self.is_float = struct.unpack("<4I", data)
        self._head()

    def sound(self, frame, data):
        if frame > self.frames:
            self.lost += frame - self.frames
            self.file.write(bytes(6 * (frame - self.frames)))
        self.frames = frame + len(data) // (2 * self.bytes)
        self.file.write(self._pcm24(data))
        if self.frames - self.sized > 10 * self.rate:
            # What is written so far plays, whatever ends the recording.
            self.sized = self.frames
            self._head()

    def _pcm24(self, data):
        if self.is_float:
            top = (1 << 23) - 1
            samples = (min(max(round(v * (1 << 23)), -top - 1), top) for (v,) in struct.iter_unpack("<f", data))
            return b"".join(v.to_bytes(3, "little", signed=True) for v in samples)
        out = bytearray(len(data) // self.bytes * 3)
        first = self.bits // 8 - 3      # the lowest byte of a sample that is kept
        for i in range(3):
            if first + i >= 0:
                out[i::3] = data[first + i::self.bytes]
        return bytes(out)

    def close(self):
        self._head()
        self.file.close()


class Tracks:
    """The loaded tracks off the sticks: their details, and a copy of each in
    the set's folder. `sticks` is [(where the player mounts it, the stick)]."""

    def __init__(self, folder, sticks):
        self.folder, self.sticks = folder, sticks
        self.open, self.copied = {}, {}

    def __call__(self, path, seconds):
        value = {"file": path, "duration": seconds}
        for mount, stick in self.sticks:
            if path.startswith(mount + "/"):
                try:
                    self._look(stick, path[len(mount):], value)
                except (OSError, ValueError) as e:
                    say("the recording has no copy of %s: %s" % (path, e))
        return value

    def by_id(self, number, seconds):
        """The load line's value for the track with that rekordbox id on the first stick."""
        value = {"file": "track %d" % number, "duration": seconds}
        path = self.sticks[0][1]
        try:
            track = next((t for t in self._stick(path).tracks if t["id"] == number), None)
            if track:
                self._look(path, track["audio"], value)
            else:
                say("the recording has no copy of track %d: it is not on the stick" % number)
        except (OSError, ValueError) as e:
            say("the recording has no copy of track %d: %s" % (number, e))
        return value

    def _stick(self, path):
        if path not in self.open:
            self.open[path] = stick_tracks.Stick(path)
        return self.open[path]

    def _look(self, path, name, value):
        stick = self._stick(path)
        track = stick.track(name)
        if track:
            grid = stick.grid(track)
            value.update(title=track["title"], artist=track["artist"])
            if stick_tracks.tempo(grid):
                value["bpm"] = round(stick_tracks.tempo(grid), 2)
            value["beats"] = [[beat, ms / 1000] for beat, ms in grid]
        if (path, name) not in self.copied:
            self.copied[path, name] = self._copy(name, stick.read(name))
        value["file"] = self.copied[path, name]

    def _copy(self, name, data):
        stem, ext = os.path.splitext(re.sub(r'[<>:"/\\|?*]', "_", name.rsplit("/", 1)[1]))
        stem = stem[:STEM_MAX].rstrip(" .")     # a set in a deep folder stays within Windows' path limit
        taken, copy = {c.lower() for c in self.copied.values()}, "tracks/" + stem + ext
        n = 1
        while copy.lower() in taken:
            n += 1
            copy = "tracks/%s (%d)%s" % (stem, n, ext)
        os.makedirs(os.path.join(self.folder, "tracks"), exist_ok=True)
        with open(os.path.join(self.folder, copy), "wb") as f:
            f.write(data)
        return copy


def new_folder(base, now=None):
    """A folder for one more set under `base`, named after the date and time; never one
    that is there already."""
    name = time.strftime("set-%Y-%m-%d-%H%M", time.localtime(now))
    folder, n = os.path.join(base, name), 1
    while os.path.exists(folder):
        n += 1
        folder = os.path.join(base, "%s-%d" % (name, n))
    return folder


def export(folder):
    """The FL Studio project of the set in `folder`, written beside it. The recording
    stays as it is when this fails."""
    command = [sys.executable, CONVERTER, folder]
    done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    for line in done.stdout.splitlines():
        say(line)
    if done.returncode:
        say("the recording is kept, but no FL Studio project could be written from it:")
        say((done.stderr.strip().splitlines() or ["exit code %d" % done.returncode])[-1])
        say('to try again: "%s" "%s" "%s"' % tuple(command))


def folder_problem(folder):
    """Why a set cannot be recorded into `folder`, or ""."""
    if os.path.exists(os.path.join(folder, "set.jsonl")) or os.path.exists(os.path.join(folder, "master.wav")):
        return "%s already holds a recording; name another folder" % folder
    if os.path.exists(folder) and not os.path.isdir(folder):
        return "%s is not a folder" % folder
    if not os.path.isdir(folder) and not os.path.isdir(os.path.dirname(os.path.abspath(folder))):
        return "there is no folder %s to make it in" % os.path.dirname(os.path.abspath(folder))
    return ""


class Recorder:
    """The far end of the port, for as long as the player runs."""

    def __init__(self, folder, model, sticks, port):
        self.folder, self.port = folder, port
        os.makedirs(folder, exist_ok=True)
        self.set = open(os.path.join(folder, "set.jsonl"), "w", 1, encoding="utf-8", newline="\n")
        self.wav = Wav(os.path.join(folder, "master.wav"))
        self.log = SetLog(load(model.id), model.title, lambda line: self.set.write(line + "\n"), Tracks(folder, sticks))
        self.chunks = queue.SimpleQueue()
        self.sock = None
        self.started = self.closed = self.begun = False
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.writer = threading.Thread(target=self._write, daemon=True)

    def start(self):
        self.started = True
        self.reader.start()
        self.writer.start()

    def _read(self):
        """Only takes what comes: a busy disk must not hold up the player."""
        while not self.closed and not self.sock:
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
            except OSError:
                time.sleep(0.5)
        try:
            self.sock.settimeout(None)
            self.sock.sendall("".join(line + "\n" for line in self.log.asked.lines).encode())
            for data in iter(lambda: self.sock.recv(1 << 18), b""):
                self.chunks.put(data)
        except (AttributeError, OSError):
            pass
        self.chunks.put(b"")

    def _write(self):
        left = b""
        for data in iter(self.chunks.get, b""):
            if data is MARK:
                self.log.mark()
                continue
            left += data
            at = 0
            while len(left) - at >= HEAD.size:
                kind, number, size, frame = HEAD.unpack_from(left, at)
                if len(left) - at < HEAD.size + size:
                    break
                self._take(chr(kind), number, frame, left[at + HEAD.size:at + HEAD.size + size])
                at += HEAD.size + size
            left = left[at:]

    def _take(self, kind, number, frame, data):
        if kind == "S":
            self.wav.sound(frame, data)
            self.log.advance(frame)
        elif kind == "V":
            self.log.value(number, frame, data)
        elif kind == "T":
            self.log.table(number, data)
        elif kind == "F":
            self.wav.format(data)
            self.log.begin(self.wav.rate)
            self.begun = True
            say("recording to %s" % self.folder)
        elif kind == "E":
            say("the recording goes without %s, which this version of the player does not have" % data.decode())

    def mark(self):
        self.chunks.put(MARK)

    def close(self):
        """While the player runs, or once QEMU has ended."""
        self.closed = True
        if self.started:
            try:
                # The player stops sending when it sees this end go; what is on the way still arrives.
                self.sock.shutdown(socket.SHUT_WR)
            except (AttributeError, OSError):
                pass
            self.reader.join(5)
            self.writer.join(30)
        self.log.close()
        self.set.close()
        self.wav.close()
        if not self.begun:
            say("nothing was recorded: the player did not get as far as playing sound")
        elif self.wav.lost:
            say("the recording misses %.2f s of sound, silent in master.wav" % (self.wav.lost / self.wav.rate))
        if self.begun:
            say("the set is in %s: %s of sound" % (self.folder, time.strftime("%H:%M:%S", time.gmtime(
                self.wav.frames / self.wav.rate))))
            export(self.folder)


def port_args(port):
    """The player's QEMU options for it."""
    return ["-chardev", "socket,id=record,host=127.0.0.1,port=%d,server=on,wait=off" % port,
            "-device", "virtserialport,chardev=record,name=cdj.record"]

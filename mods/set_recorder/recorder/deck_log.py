# SPDX-License-Identifier: GPL-2.0-or-later
"""Reads the set logs a deck writes by itself, NNNN.SET in a folder of its stick or
card. The records are described at the top of the main_setlog.s that writes them.
What a deck heard from the others goes to heard.jsonl in the set folder.

In the player's record.json:

  log  {"reader": "deck_log"; "folder": where the logs are; "sticks": {a stick's
       name: how the player's paths to it begin}, the first being the one a track
       is looked for by its number; "full_speed": the speed word at 100 %;
       "states": the play states that are "playing", "looping" and "cue"}
"""
import bisect
import json
import os
import struct

from . import lay, setfolder

SIZE = 32
MAGIC = b"\0CDJSET1"
HEAD, STATE, LOAD, TEXT, END, HEARD = range(6)
PATH = 0
MASTER_TEMPO, REVERSE = 1, 2
ON_AIR = 8                  # of the link flags
BEAT, STATUS = 1, 2
NO_BEAT = 0xFFFFFFFF
JUMP_S = 0.03               # a position this far from where the last one leads is a jump


def player_of(data):
    """The name of the player that wrote a log."""
    return name(rows(data)[0])


def rows(data):
    """The whole records of a log: one that was cut off ends at its last."""
    if data[:len(MAGIC)] != MAGIC:
        raise ValueError("not a set log of a deck")
    return [data[at:at + SIZE] for at in range(0, len(data) - SIZE + 1, SIZE)]


def name(head):
    """The player's name, from the first record."""
    return head[8:24].rstrip(b"\0").decode("ascii", "replace")


class Deck:
    """The records of one deck as the lines of a set log. `spec` is its record.json's
    "log"; `track`(path, id, seconds) gives a load line's value."""

    def __init__(self, found, spec, track):
        self.full, self.states = spec["full_speed"], spec["states"]
        self.player = found[0][24]
        self.began, = struct.unpack_from("<I", found[0], 28)
        self.track, self.lines, self.heard, self.told = track, [], [], {}
        self.last = None        # (t, position, speed) of the last state
        self.runs = []          # (from, to, position, speed, load line) of each stretch between two of them
        self.playing = False
        # A mixer that is linked lets the deck be heard at some time; without one it is never on air.
        self.mixer = any(row[0] == STATE and row[3] & ON_AIR for row in found)
        self.loaded = None
        self.t = 0.0
        self.line("set", {"version": 1, "clock": "deck", "player": name(found[0])}, deck=0)
        at = 1
        while at < len(found):
            row, at = found[at], at + 1
            if row[0] == LOAD:
                texts = {}
                while at < len(found) and found[at][0] == TEXT:
                    piece = found[at]
                    texts[piece[1]] = texts.get(piece[1], b"") + piece[4:4 + 2 * piece[3]]
                    at += 1
                self.load(row, texts.get(PATH, b"").decode("utf-16-le", "replace"))
            elif row[0] == STATE:
                self.state(row)
            elif row[0] == HEARD:
                self.hear(row)
            elif row[0] == END:
                self.time(row)
        self.stop(self.t)

    def time(self, row):
        self.t = (struct.unpack_from("<I", row, 4)[0] - self.began & 0xFFFFFFFF) / 1000
        return self.t

    def line(self, event, value, t=None, deck=None):
        self.lines.append({"t": self.t if t is None else t, "deck": self.player if deck is None else deck,
                           "event": event, "value": value})

    def hear(self, row):
        player, what, code = row[1:4]
        value = {"player": player, "what": "beat", "beat": code}
        if what == STATUS:
            beat, _, number = struct.unpack_from("<III", row, 8)
            value = {"player": player, "what": "status", "playing": code in self.states["playing"], "track": number}
            if beat != NO_BEAT:
                value["beat_number"] = beat
        self.heard.append({"t": self.time(row), "deck": self.player, "event": "heard", "value": value})

    def tell(self, event, value):
        if self.told.get(event, None) != value:
            self.told[event] = value
            self.line(event, value)

    def load(self, row, path):
        self.stop(self.time(row))
        self.last = None
        self.told.pop("loop", None)
        number, seconds = struct.unpack_from("<II", row, 8)
        self.loaded = None
        if number or path:
            self.loaded = self.track(path, number, seconds)
            self.line("load", self.loaded)
        else:
            self.line("unload", None)

    def stop(self, t):
        if self.playing:
            self.line("stop", round(self.goes_to(t), 4), t)
            self.playing = False

    def beat_times(self):
        """[(t, number of the beat in the track, beat in the bar)] of the beats this deck played."""
        out = []
        for start, stop, position, speed, loaded in self.runs:
            beats = (loaded or {}).get("beats") or []
            at = bisect.bisect_left(beats, position, key=lambda beat: beat[1])
            while at < len(beats) and beats[at][1] < position + speed * (stop - start):
                out.append((start + (beats[at][1] - position) / speed, at + 1, beats[at][0]))
                at += 1
        return out

    def goes_to(self, t):
        last_t, position, speed = self.last
        return position + speed * (t - last_t)

    def state(self, row):
        code, flags = row[1], row[2]
        position, speed, bpm, pitch, loop_in, loop_out = struct.unpack_from("<iIIIII", row, 8)
        t, position, speed = self.time(row), position / 1000, (speed / self.full
                                                                  if code in self.states["playing"] else 0.0)
        if flags & REVERSE:
            speed = -speed
        self.tell("rate", round(pitch / self.full, 6))
        self.tell("keylock", bool(flags & MASTER_TEMPO))
        if self.mixer:
            self.tell("on_air", bool(row[3] & ON_AIR))
        self.tell("loop", {"in": loop_in / 1000, "out": loop_out / 1000} if code == self.states["looping"] else None)
        if self.playing and self.last[2] > 0:
            self.runs.append((self.last[0], t, self.last[1], self.last[2], self.loaded))
        jumped = self.last and abs(position - self.goes_to(t)) > JUMP_S
        if self.playing and jumped:
            why = "loop" if code == self.states["looping"] else "cue" if code in self.states["cue"] else "?"
            self.line("jump", {"from": round(self.goes_to(t), 4), "to": round(position, 4), "why": why})
        if self.playing and not speed:
            self.last = t, position, 0.0
            self.stop(t)
        elif speed and not self.playing:
            self.playing = True
            self.line("play", round(position, 4))
        else:
            self.line("pos", round(position, 4))
        self.last = t, position, speed


def beside(spec, data):
    """The files that belong to a log, in its folder: a deck writes no sound."""
    return []


def sticks(player, spec, path):
    """{name: (how the player's paths to it begin, where it is)}: the log is on
    the stick or card it was played from, unless another one is named."""
    root = setfolder.stick_of(path, spec["log"]["folder"])
    return {stick: (begin, root) for stick, begin in spec["log"]["sticks"].items()}


def read(player, spec, paths, folder, tracks):
    """The lines for set.jsonl of these logs; tracks[i] finds the tracks of paths[i]."""
    decks = []
    for path, find in zip(paths, tracks):
        with open(path, "rb") as f:
            found = rows(f.read())

        def track(name, number, seconds, find=find):
            return find(name, seconds) if name else find.by_id(number, seconds)

        decks.append(Deck(found, spec["log"], track))
    players = [deck.player for deck in decks]
    if len(set(players)) < len(players):
        raise ValueError("two of these logs are of a player with the same number")
    for deck in lay.lay_together(decks):
        print("player %d: nothing in the logs says when it began beside player %d; it is put at the start"
              % (deck.player, players[0]))
    heard = sorted((line for deck in decks for line in deck.heard), key=lambda line: line["t"])
    with open(os.path.join(folder, "heard.jsonl"), "w", encoding="utf-8", newline="\n") as out:
        out.writelines(json.dumps(line) + "\n" for line in heard)
    return decks[0].lines[:1] + sorted((line for deck in decks for line in deck.lines[1:]), key=lambda line: line["t"])

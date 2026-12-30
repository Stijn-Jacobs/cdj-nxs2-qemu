# SPDX-License-Identifier: GPL-2.0-or-later
"""Reads the set logs a deck writes by itself, NNNN.SET in a folder of its stick or
card. The records are described at the top of the main_setlog.s that writes them.
What a deck heard from the others goes to heard.jsonl in the set folder. A log has
the records of linked players too when these have the mod: they are put on its clock.

In the player's record.json:

  log  {"reader": "deck_log"; "folder": where the logs are; "sticks": {a stick's
       name: how the player's paths to it begin}, the first being the one a track
       is looked for by its number; "full_speed": the speed word at 100 %;
       "states": the play states that are "playing", "looping", "cue" and
       "paused"}
"""
import bisect
import json
import os
import struct

from . import lay, setfolder

SIZE = 32
MAGIC = b"\0CDJSET1"
HEAD, STATE, LOAD, TEXT, END, HEARD, MIXER, OTHERS = range(8)
THROWN_AWAY = 6             # why a log ended
PATH = 0
MASTER_TEMPO, REVERSE = 1, 2
ON_AIR = 8                  # of the link flags
BEAT, STATUS = 1, 2
NO_BEAT = 0xFFFFFFFF
LINKED = range(1, 7)        # the numbers a player can have
# A position this far from where the last one leads is a jump. A log that tells of moves at once says so in
# its head: a scratch goes further in the 10 ms between two of its records than one of the older logs' jumps.
JUMP_S, OLD_JUMP_S = 0.12, 0.03


def player_of(data):
    """The name of the player that wrote a log."""
    found = rows(data)
    if not found:
        raise ValueError("the log ends before its first record")
    return name(found[0])


def rows(data):
    """The whole records of a log: one that was cut off ends at its last."""
    if data[:len(MAGIC)] != MAGIC:
        raise ValueError("not a set log of a deck")
    return [data[at:at + SIZE] for at in range(0, len(data) - SIZE + 1, SIZE)]


def thrown_away(data):
    """Whether the DJ said NO to this log on the player."""
    own, _ = apart(rows(data))
    return any(row[0] == END and row[1] == THROWN_AWAY for row in own)


class Stream:
    """The records of a linked player in the log of another one."""

    def __init__(self):
        self.rows, self.clocks, self.missing, self.number = [], [], [], None

    def add(self, row, found):
        there, sent, trip, _first, number, lost = struct.unpack_from("<6I", row, 4)
        self.clocks.append((sent, there - trip // 2 - sent & 0xFFFFFFFF, trip))
        if lost or self.number not in (None, number):
            self.missing.append(len(self.rows))
        self.number = number
        self.rows += found

    def clock(self):
        """A function from that player's tick to the tick of the one that wrote the
        log. The answers that came back fastest know best, one a minute."""
        start, base = self.clocks[0][:2]
        best = {}
        for sent, ahead, trip in self.clocks:
            minute = (sent - start & 0xFFFFFFFF) // 60000
            best[minute] = min(best.get(minute, (trip, 0, 0)), (trip, sent - start & 0xFFFFFFFF, signed(ahead - base)))
        points = [(at, ahead) for _trip, at, ahead in (best[minute] for minute in sorted(best))]

        def to(tick):
            at = signed(tick - start)
            n = min(max(bisect.bisect(points, (at,)), 1), len(points) - 1)
            ahead = points[0][1]
            if len(points) > 1:
                (a, x), (b, y) = points[n - 1:n + 1]
                ahead = x + (y - x) * (at - a) / (b - a)
            return tick + base + ahead
        return to


def signed(ticks):
    return (ticks + 0x80000000 & 0xFFFFFFFF) - 0x80000000


def apart(found):
    """(the player's own records, {another player: its Stream})."""
    own, streams, at = [], {}, 0
    while at < len(found):
        row, at = found[at], at + 1
        if row[0] == OTHERS:
            streams.setdefault(row[1], Stream()).add(row, found[at:at + row[2]])
            at += row[2]
        else:
            own.append(row)
    return own, streams


def name(head):
    """The player's name, from the first record."""
    return head[8:24].rstrip(b"\0").decode("ascii", "replace")


class Deck:
    """The records of one deck as the lines of a set log. `spec` is its record.json's
    "log"; `track`(path, id, seconds, source player) gives a load line's value."""

    def __init__(self, found, spec, track):
        self.full, self.states = spec["full_speed"], spec["states"]
        self.player = found[0][24]
        self.jump = JUMP_S if found[0][25] else OLD_JUMP_S
        self.began, = struct.unpack_from("<I", found[0], 28)
        self.track, self.lines, self.heard, self.told = track, [], [], {}
        self.last = None        # (t, position, speed) of the last state
        self.runs = []          # (from, to, position, speed, load line) of each stretch between two of them
        self.playing = False
        # A mixer that is linked lets the deck be heard at some time; without one it is never on air.
        self.mixer = any(row[0] == STATE and row[3] & ON_AIR for row in found)
        self.loaded, self.number, self.again = None, 0, False
        self.t = 0.0
        self.line("set", {"version": 1, "clock": "deck", "player": name(found[0])}, deck=0)
        at = 1
        while at < len(found):
            row, at = found[at], at + 1
            if row[0] == HEAD:              # another player began to read here: what holds is said again
                self.again = True
            elif row[0] == LOAD:
                texts = {}
                while at < len(found) and found[at][0] == TEXT:
                    piece = found[at]
                    texts[piece[1]] = texts.get(piece[1], b"") + piece[4:4 + 2 * piece[3]]
                    at += 1
                if not self.again or struct.unpack_from("<I", row, 8)[0] != self.number:
                    self.load(row, texts.get(PATH, b"").decode("utf-16-le", "replace"))
            elif row[0] == STATE:
                self.again = False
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
        self.loaded, self.number = None, number
        if number or path:
            self.loaded = self.track(path, number, seconds, row[1])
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
        # A paused deck has its set tempo as its speed, or 0; at any other it still turns, by the VINYL brake or a hand.
        turns = code in self.states["playing"] or code in self.states.get("paused", ()) and abs(speed - pitch) > self.full / 1000
        t, position, speed = self.time(row), position / 1000, speed / self.full if turns else 0.0
        if flags & REVERSE:
            speed = -speed
        self.tell("rate", round(pitch / self.full, 6))
        self.tell("keylock", bool(flags & MASTER_TEMPO))
        if self.mixer:
            self.tell("on_air", bool(row[3] & ON_AIR))
        self.tell("loop", {"in": loop_in / 1000, "out": loop_out / 1000} if code == self.states["looping"] else None)
        if self.playing and self.last[2] > 0:
            self.runs.append((self.last[0], t, self.last[1], self.last[2], self.loaded))
        jumped = self.last and abs(position - self.goes_to(t)) > self.jump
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


def of_stream(writer, number, stream, spec, track):
    """The lines of a linked player, on the clock of the one that wrote the log."""
    begin = next((n for n, row in enumerate(stream.rows) if row[0] == HEAD), None)
    if begin is None:
        print("player %d: its records have no beginning; they are left out" % number)
        return []
    to = stream.clock()
    deck = Deck(stream.rows[begin:], spec, track)

    def seconds(t):
        return round(max(signed(round(to(round(deck.began + 1000 * t))) - writer.began) / 1000, 0), 3)

    for at in stream.missing:
        near = [seconds(signed(struct.unpack_from("<I", row, 4)[0] - deck.began) / 1000)
                for row in stream.rows[max(at - 1, 0):at + 1] if row[0] in (STATE, LOAD, HEARD)]
        if near:
            print("player %d: records are missing between %.1f and %.1f s" % (number, near[0], near[-1]))
    for line in deck.lines[1:]:
        line["t"] = seconds(line["t"])
    return deck.lines[1:]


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
    decks, linked = [], []
    for path, find in zip(paths, tracks):
        with open(path, "rb") as f:
            found = rows(f.read())

        writer, asked = found[0][24], set()

        def track(name, number, seconds, source, find=find, writer=writer, asked=asked):
            own = source in (0, writer)
            there = find if own else find.others.get(source, find)
            if there is find and not own and source not in asked:
                asked.add(source)
                print("player %d's stick is not named (--stick %d:<name>=<stick>): "
                      "its tracks are looked for on this one" % (source, source))
            if name:
                return there(name, seconds)
            if there is find and not own:       # its number means another track on this stick
                return {"file": "track %d of player %d" % (number, source), "duration": seconds}
            return there.by_id(number, seconds)

        own, streams = apart(found)
        decks.append(Deck(own, spec["log"], track))
        linked.append((decks[-1], streams, track))
    players = [deck.player for deck in decks]
    if len(set(players)) < len(players):
        raise ValueError("two of these logs are of a player with the same number")
    for deck, streams, track in linked:
        for number in sorted(set(streams) - set(players)):
            players.append(number)
            deck.lines += of_stream(deck, number, streams[number], spec["log"], track)
    for deck in lay.lay_together(decks):
        print("player %d: nothing in the logs says when it began beside player %d; it is put at the start"
              % (deck.player, players[0]))
    heard = sorted((line for deck in decks for line in deck.heard), key=lambda line: line["t"])
    for number in sorted({line["value"]["player"] for line in heard} - set(players)):
        if number in LINKED:            # a mixer's beats have a higher number
            print("player %d was linked, but nothing here has its records: it has no set_recorder, "
                  "or its own log is on its own stick" % number)
    with open(os.path.join(folder, "heard.jsonl"), "w", encoding="utf-8", newline="\n") as out:
        out.writelines(json.dumps(line) + "\n" for line in heard)
    return decks[0].lines[:1] + sorted((line for deck in decks for line in deck.lines[1:]), key=lambda line: line["t"])

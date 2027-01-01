# SPDX-License-Identifier: GPL-2.0-or-later
"""The lines of set.jsonl from the values a player's library wrote down
(library_log.py): what each means, and where a deck was played, moved or stopped.

In the player's record.json:

  position_rate  the positions' samples a second
  decks          {deck: the number the player knows it by}
  sounds         the decks whose sound with effects is in the log; 0 is the
                 master, of which only the times are
  by_hand        {a value of a deck: what it is called}: moves of the platter
                 and reverse play, which a project can only have as recorded
  sound_unit     what a sample of a track is there, with every knob at 1
  full_knob      what a knob of the player's panel gives at its end
  gains          {event: the table a knob's travel (0..1) goes through}: "knob",
                 the value it is; "tables" of so many "points", the value in
                 "bank" choosing one of them (or, with a single table, a row of
                 it); "scale" makes the entry a linear gain; "falling" when the
                 table runs from the knob's top down, or the values of the one
                 in "side" for which it does; "through" those that pass at 1
                 A mixer whose tables are not in the player's program has
                 "curves" in place of "tables", measured on this mixer: {a
                 value of "bank", or "0" without one: [[travel, dB], ...]},
                 straight lines between. "unit" is "dB" for an EQ. There is
                 always an <event>_position, the travel; without a curve for
                 where the switch stands that is all
  eq_mode        {what the player says its EQ/ISOLATOR setting is, of a deck or
                 of the whole mixer ("eq_curve"): "EQ" or "ISOLATOR"}
  color_fx       {type: name, null for off}
  beatfx         {type: name}, the type it has while it is "off", the effects
                 whose time is a percentage and {channel: deck}, 0 for the
                 master
"""
import bisect

from . import setfolder, wet

NO_LENGTH = 24 * 3600 * 1000        # ms; a player without a track gives a length beyond this
# A position that is off by more samples than this between two blocks was moved, not played.
JUMP = 2048
NEAR_MS = 3                         # the player's times are whole ms, its positions samples
STILL_S = 0.02
POS_S = 0.05                        # between two positions of a deck that runs at its own speed
BENT_S, BENT_POS_S = 0.001, 0.01    # so far off that, by hand or by a brake, they come this often
COLOR_REST = 0.02                   # a SOUND COLOR FX knob this near its middle does nothing
OFF_DB = -90                        # a measured level at or below it is silence
SHUT_DB = -96                       # what the log says of an EQ band that is shut
# How long a line waits for one that belongs before it.
SORT_S = 0.5


def level(curve, travel, unit):
    """What a measured curve gives at a knob's travel."""
    n = min(max(bisect.bisect(curve, [travel]), 1), len(curve) - 1)
    (x0, y0), (x1, y1) = curve[n - 1], curve[n]
    db = y0 + (y1 - y0) * min(max((travel - x0) / (x1 - x0), 0), 1)
    if unit == "dB":
        return round(db, 2) if db > OFF_DB else SHUT_DB
    return round(10 ** (db / 20), 5) if db > OFF_DB else 0.0


class Deck:
    """Where a deck is in its track, from its positions."""

    def __init__(self):
        self.at = self.sample = None    # its last position, and the frame that came with
        self.moved = None               # (frame, sample) before a first move from standstill, and the move's frame
        self.playing = self.back = False        # back: its last move was backwards
        self.told, self.told_at = 0, None       # the frame of the last pos line, and its sample
        self.bent = False               # it was off its own speed there
        self.straight = None            # (frame, sample) where it was last at its own speed since


class SetLog:
    """Turns the values into the lines of set.jsonl. `asked` says what the
    numbers of the values are (library_log.Asked); `write` takes a line; `track`
    gives a load line's value for the player's path of a file; `mixer` is what
    players.mixer() says. The decks' sound with effects goes to `folder`;
    `master` is what else is to be said of a piece of the master."""

    def __init__(self, spec, asked, write, track, folder, mixer=None, master=()):
        self.spec, self.asked, self.track, self.mixer = spec, asked, track, mixer
        self.folder, self.master, self.wet, self.hand = folder, master, {}, {}
        self.rate = 44100
        self.tables, self.values, self.told = {}, {}, {}
        self.decks = {int(d): Deck() for d in spec["decks"]}
        self.files = {d: "" for d in self.decks}
        self.touched, self.frame = set(), 0
        self.lines = setfolder.Lines(write)
        self.effect = None

    def begin(self, rate):
        self.rate = rate
        self.wet = {deck: wet.Wet(deck, self.folder, rate, setfolder.MASTER, 1 / self.spec["sound_unit"],
                                  lambda n, value: self._line(self.frame, n, "audio", value), self.master)
                    for deck in self.spec["sounds"]}
        self._line(0, 0, "set", {"version": 1, "clock": "master_frames", "rate": rate, "player": self.asked.player})
        self._line(0, 0, "audio", {"file": setfolder.MASTER, "role": "master", "start": 0})
        if self.mixer:
            self._line(0, 0, "mixer", self.mixer)

    def table(self, number, data):
        name, values = self.asked.table(number, data)
        self.tables[name] = values

    def value(self, number, frame, data):
        deck, name, value = self.asked.value(number, data)
        self.advance(frame)
        self.values[deck, name] = value
        self.touched.add((deck, name))

    def sound(self, deck, frame, data):
        """A block of a deck with its effects (0: how much the master has of them)."""
        self.wet[deck].block(frame, data)

    def _pieces(self):
        for deck, piece in self.wet.items():
            piece.works(self.frame, self._effects(deck))

    def _effects(self, deck):
        """The names of what works on a deck, or on the master as 0, and is kept as it sounds."""
        told = lambda n, event: self.told.get((n, event), (None,))[0]
        names, beat = [], told(0, "beatfx")
        if told(deck, "color_fx") and abs(told(deck, "color") or 0) >= COLOR_REST:
            names.append(told(deck, "color_fx"))
        if beat and beat["on"] and beat["deck"] == deck:
            names.append(beat["name"])
        # The player says a move is over when the hand lets go; the deck may run backwards for a while yet.
        moves = [name for read, name in self.spec.get("by_hand", {}).items() if self.values.get((deck, read))]
        if moves or not (deck and self.decks[deck].back):
            self.hand[deck] = moves
        names += self.hand.get(deck, [])
        return list(dict.fromkeys(names))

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
        for piece in self.wet.values():
            piece.close()
        self.lines.write_until(None)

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
            self._pieces()
        for n in sorted(moved):
            self._position(n, self.decks[n], self.values[n, "position"])
        if any(self.hand.get(n) for n in moved):
            self._pieces()

    def _load(self, n):
        get = lambda name: self.values.get((n, name))
        path, length = get("file") or "", get("length_ms")
        if not get("loaded"):
            path = ""
        if path == self.files[n] or (path and not (length and 0 < length < NO_LENGTH)):
            return
        self.files[n] = path
        if path:
            self._line(self.frame, n, "load", self.track(path, length / 1000))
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
        mode = self.spec.get("eq_mode", {}).get(str(get("eq_mode") if get("eq_mode") is not None else self.values.get((0, "eq_curve"))))
        if mode:
            self._tell(n, "eq_mode", mode)
        for band in ("eq_low", "eq_mid", "eq_high"):
            if get(band) is not None:
                self._tell(n, band, round(get(band), 2))
        if get("color_knob") is not None:
            self._tell(n, "color", round(2 * get("color_knob") - 1, 4))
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
        if get("color_parameter") is not None and get("color_parameter") >= 0:
            self._tell(0, "color_parameter", round(min(get("color_parameter") / self.spec["full_knob"], 1), 3))
        kind, fx = get("beatfx_type"), self.spec.get("beatfx")
        if not fx or kind is None:
            return
        on, depth = kind != fx["off"], get("beatfx_depth")
        if on:
            self.effect = fx["names"].get(str(kind), "type %d" % kind)
        # A log from before the library wrote them lacks these two.
        more = {} if get("beatfx_quantize") is None else {"quantize": bool(get("beatfx_quantize"))}
        if self.effect in fx["in_percent"] and get("beatfx_percent") is not None:
            more["percent"] = get("beatfx_percent")
        self._tell(0, "beatfx", {
            "name": self.effect, "on": on, "deck": fx["decks"].get(str(get("beatfx_channel"))),
            "time_ms": None if self.effect in fx["in_percent"] else get("beatfx_ms"),
            "depth": None if depth is None or depth < 0 else round(min(depth / self.spec["full_knob"], 1), 3), **more})

    def _gain(self, n, event, law):
        """The linear gain of a knob, by the player's own table or a measured curve."""
        of = lambda name: self.values.get((n, name), self.values.get((0, name)))
        knob, side, bank = of(law["knob"]), of(law.get("side")), of(law.get("bank")) or 0
        if knob is None:
            return
        curve = None
        if "curves" in law:
            if "side" not in law:       # the crossfader's own is "xfader"
                self._tell(n, event + "_position", round(knob, 4))
            curve = law["curves"].get(str(of(law["bank"])) if "bank" in law else "0")
            if not curve:
                return
        elif not all(name in self.tables for name in law["tables"]):
            return
        if "side" in law and side is None:
            return
        falling = law.get("falling", False)
        if isinstance(falling, list):
            falling = side in falling
        if side is not None and side in law.get("through", ()):
            gain = 1.0
        elif curve:
            gain = level(curve, 1 - knob if falling else knob, law.get("unit"))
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
        if self.values.get((n, "looping")) and self._near(n, "loop_in_ms", sample):
            return "loop"
        if self._near(n, "cue_ms", sample):
            return "cue"
        return "hotcue" if self._hot_cues(n, sample) else "?"

    def _near(self, n, name, sample):
        """Whether a deck at `sample` is where the read of that name says, in ms."""
        ms, at = 1000 * sample / self.spec["position_rate"], self.values.get((n, name))
        return at is not None and at >= 0 and -NEAR_MS <= ms - at <= NEAR_MS + 1000 * STILL_S / 4

    def _hot_cues(self, n, sample):
        """The numbers of the deck's hot cues that are at `sample`."""
        return sorted(int(name[len("hotcue"):-len("_ms")]) for deck, name in self.values
                      if deck == n and name.startswith("hotcue") and self._near(n, name, sample))

    def _position(self, n, deck, sample):
        frame, was, at = self.frame, deck.sample, deck.at
        deck.sample, deck.at = sample, frame
        deck.back = was is not None and sample < was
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
                deck.playing, deck.moved, deck.told, deck.told_at = True, None, start, first
            else:
                deck.moved = frame, was
            return
        ran = (frame - at) * self._speed(n) * self.spec["position_rate"] / self.rate
        why = self._why(n, sample) if sample < was else ""
        if abs(sample - was - ran) > JUMP or why == "loop":
            why = why or self._why(n, sample)
            value = {"from": self._seconds(was + ran), "to": self._seconds(sample), "why": why}
            if why == "hotcue":
                value["number"] = self._hot_cues(n, sample)[0]
            self._line(frame, n, "jump", value)
        else:
            since = frame - deck.told
            line = (deck.told_at or 0) + since * self._speed(n) * self.spec["position_rate"] / self.rate
            bent = deck.told_at is not None and abs(sample - line) > BENT_S * self.spec["position_rate"]
            if not bent:
                deck.straight = frame, sample
            if since < (BENT_POS_S if bent else POS_S) * self.rate:
                return
            if bent and not deck.bent and deck.straight:
                self._line(deck.straight[0], n, "pos", self._seconds(deck.straight[1]))     # where the bend began
            deck.bent = bent
        deck.told, deck.told_at, deck.straight = frame, sample, None
        self._line(frame, n, "pos", self._seconds(sample))

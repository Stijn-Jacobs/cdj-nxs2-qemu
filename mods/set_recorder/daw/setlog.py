# SPDX-License-Identifier: GPL-2.0-or-later
"""A set log (set.jsonl) as a DAW needs it: what each deck played as straight
pieces, the set's tempo, where each piece sits in beats, and the controls.

One JSON object a line, sorted by time: "t" seconds into the set, "deck" 1-4
(0 the mixer and the whole set), "event", "value". SETLOG.md has the events.
"""
import bisect
import copy
import itertools
import json
import math
import os
import re

import effects as own_effects
import lengths
import turned

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = "set.jsonl"
VERSION = 1             # of the log's format; SETLOG.md says what raises it
RECORDING = "RECORDING%s"               # its track; played beside the deck tracks everything is heard twice
FIT_S = 0.008           # a deck position this far off a straight line starts a new piece
LOST_S = 0.25           # a position this far from where the deck was going is an unlogged jump
BPM_STEP = 0.5          # a tempo change smaller than this is none: two decks matched by ear differ by less
STEADY_S = 5.0          # a deck gives the set's tempo once it has held a speed this long: not on CUE, not under the jog
TAP_S = 2.5             # a run shorter than this is a tap on CUE or a push of the jog
UNHEARD = 0.01          # a deck's gain below this is silence
DRIFT_S = 0.010         # how far a clip may run off where the deck was by playing at a speed other clips have
SHORT_DRIFT_S = 0.025   # the same for a clip under SHORT_CLIP_S
SHORT_CLIP_S = 6.0
TAP_OFF = 0.1           # and for one under TAP_S, of its length: a tap is over at once, but not at another speed altogether
STAMP_S = 0.008         # how far the two ends of a run may be off, so how much a short run says about tempo
SHORT_S = 0.05          # pieces shorter than this are nothing to hear
SLOWEST = 0.25          # a deck slower than this has a hand on its platter and is next to silent: in a
                        # recording 30 dB down at 0.07 of the speed. Not every DAW has a clip slower than this either
BY_HAND = 0.15          # a deck this far from its track's own speed and tempo is bent, braked or scratched
FINE_S = 0.002          # and then a new piece starts this far off a straight line, as its speed is never still
SCRATCH = (0.5, 2.0)    # outside these a platter is turned by hand, and then key lock does nothing
SCRATCH_GAP_S = 0.3     # turns of a scratch closer than this are one
STILL = 0.02            # a platter slower than this is held: nothing to hear
HAND = {"scratch", "reverse"}           # the names of a recorded piece that was only turned by hand
HAND_EDGE_S = 0.02      # a rendered move is this much longer at both ends, as a DAW starts a clip on its own ticks
HAND_STOP_S = 0.05       # a deck stands no longer than this where a hand lands on its platter or leaves it
HAND_JOIN_S = 0.04      # over so long a rendered move goes from the line of the clip beside it to its own places
HAND_OFF_S = 0.025      # a clip further off than this is not where the move began: the deck jumped
HICCUP_LONG_S = 0.08    # within so long a log makes up for a place that it had late,
HICCUP_S = 0.012        # to so near where the deck would have been
HELD = ((0.0, 0.0), (0.01, 1.0))        # (speed, gain) of a slow platter on a player it was not measured on
EFFECT_GAP_S = 1.0      # an effect that rests for less than this is told as one
PROJECT_BPM = 120.0     # for a set with no analysed tempo at all
BEAT_GAINS = ("trim", "fader", "xfader_gain")
EQ = ("eq_low", "eq_mid", "eq_high")
COLOR_REST = 0.02       # a SOUND COLOR FX knob this near its middle does nothing
EFFECT_KNOBS = ("color", "color_fx", "color_parameter", "beatfx")
NOT_EXPORTED = ("color", "color_fx", "beatfx")
NO_TEXT = re.compile("[\0-\x1f\ud800-\udfff\ufffe\uffff]")
SLOW_STEP_S = 0.012     # the shortest clips a deck that is stopped is cut into
EFFECTS = ("recorded", "daw", "similar", "none")   # what a project can do with them


def read(path):
    with open(path, encoding="utf-8") as f:
        return sorted((json.loads(line) for line in f if line.strip()), key=lambda row: row["t"])


def daw(name):
    """What a DAW has and how it counts: daw/<name>.json."""
    with open(os.path.join(HERE, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def record_of(player):
    """What the recorder knows of a player by its name on the unit; {} when it is not known."""
    path = os.path.join(HERE, "..", re.sub(r"\W", "", player).lower(), "record.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class Load:
    """One track on one deck, and the straight runs it played."""

    def __init__(self, deck, value):
        self.deck = deck
        self.file = value["file"]
        # No project can hold a control character, which a title off a file's tags may have.
        self.title = NO_TEXT.sub(" ", value.get("title") or "").strip() or os.path.splitext(os.path.basename(self.file))[0]
        self.bpm = value.get("bpm") or 0.0
        self.duration = value.get("duration") or 0.0
        self.beats = value.get("beats") or []
        self.of = self          # the load a rendered move is of
        self.keylock = False
        self.runs = []          # [(t, seconds into the track)] without stop or jump
        self.open = None

    def sample(self, t, position):
        if self.open is None:
            self.open = []
            self.runs.append((self.keylock, self.open))
        elif self.open:
            last_t, last = self.open[-1]
            first_t, first = self.open[max(0, len(self.open) - 10)]
            speed = (last - first) / (last_t - first_t) if last_t - first_t > 0.3 else None
            if speed is not None and abs(position - (last + speed * (t - last_t))) > LOST_S:
                self.cut()
                self.sample(t, position)
                return
        if self.open and t - self.open[-1][0] < 1e-6:
            self.open[-1] = (t, position)
        else:
            self.open.append((t, position))

    def cut(self):
        self.open = None

    def unbroken(self):
        """[[(t, seconds into the track)]] of the runs, those as one that a stop is between but no jump."""
        out = []
        for _, run in self.runs:
            if out:
                (t0, s0), (t1, s1) = out[-1][-1], run[0]
                if abs(s1 - s0) < (LOST_S if t1 - t0 > 0.001 else FIT_S):
                    out[-1] += [p for p in run if p[0] > t0 + 1e-6]
                    continue
            out.append(list(run))
        return out


class Set:
    def __init__(self, rows):
        self.loads, self.audio, self.controls, self.skipped = [], [], {}, set()
        self.knobs = {}         # controls the same way, of what an effect hears
        self.marks = []         # [t] of TRACK MARK
        self.cues = []          # [(t, deck, number)] of a hot cue that was played
        self.effects = []       # the "audio" lines of role "effects": what an effect worked on, as heard
        self.unheard = 0        # taps on CUE that are left out
        self.mixer, player = None, ""
        self.isolator = False   # whether the EQ knobs worked as an isolator
        current, keylock = {}, {}
        for row in rows:
            t, deck, event, value = row["t"], row["deck"], row["event"], row.get("value")
            load = current.get(deck)
            if event == "set":
                player = value.get("player") or ""
                if value.get("version", VERSION) > VERSION:
                    raise ValueError("%s is of version %s, made by a newer set_recorder" % (LOG, value["version"]))
            elif event == "mixer":
                self.mixer = value
            elif event == "mark":
                self.marks.append(t)
            elif event == "audio":
                (self.effects if value["role"] == "effects" else self.audio).append(dict(value, deck=deck))
            elif event == "load":
                if load:
                    load.cut()
                current[deck] = Load(deck, value)
                current[deck].keylock = keylock.get(deck, False)
                self.loads.append(current[deck])
            elif event == "unload":
                current.pop(deck, None)
            elif event == "keylock":
                keylock[deck] = value
                if load and load.keylock != value:
                    load.keylock = value
                    if load.open:
                        t_last, at = load.open[-1]
                        load.cut()
                        load.sample(t_last, at)
            elif load and event in ("play", "pos", "stop"):
                if event == "play":
                    load.cut()
                if event == "play" or load.open is not None:
                    load.sample(t, value)
                if event == "stop":
                    load.cut()
            elif load and event == "jump":
                if load.open is not None:
                    load.sample(t, value["from"])
                    load.cut()
                    load.sample(t, value["to"])
                    if value.get("number"):
                        self.cues.append((t, deck, value["number"]))
            elif event in BEAT_GAINS or event in EQ or event == "master":
                self.controls.setdefault((deck, event), []).append((t, value))
            elif event == "eq_mode":
                self.isolator |= value == "ISOLATOR"
            elif event in EFFECT_KNOBS:
                self.knobs.setdefault((deck, event), []).append((t, value))
            if event == "color" and abs(value) < COLOR_REST:
                pass
            elif event in NOT_EXPORTED and value not in (0, None, False) and not (
                    isinstance(value, dict) and not value.get("on")):
                self.skipped.add(event)
        known = record_of(player)
        # What is to be said of a piece of its recording. The recorder that wrote no mixer line took the player's output.
        self.recording = (known.get("log") or {}).get("master") or {} if self.mixer else {}
        self.held = known.get("slow_platter") or HELD
        known = known.get("mixer") or {}    # for a log from before it had that line
        self.mixer = known if self.mixer is None else dict(
            self.mixer, own_effects=known.get("own_effects"),
            **{k: known.get(k) or self.mixer.get(k) or {} for k in ("eq", "top")})
        for load in self.loads:
            load.runs = [(lock, run) for lock, run in load.runs
                         if len(run) > 1 and run[-1][0] - run[0][0] >= SHORT_S]
            load.runs = [run for i, run in enumerate(load.runs) if not self._unheard_tap(load, i)]
        self.loads = [load for load in self.loads if load.runs]
        for load in self.loads:
            if not load.duration:
                load.duration = max(at for _, run in load.runs for _, at in run)
        self._start_at_the_first_track()

    def _unheard_tap(self, load, i):
        """Whether a run is a DJ looking for the beat with CUE, the deck not in the mix yet: short,
        with a stop on both sides, and the deck's gain at nothing all the while."""
        run = load.runs[i][1]
        t0, t1 = run[0][0], run[-1][0]
        alone = all(abs(gap) > 0.01 for gap in
                    [t0 - r[-1][0] for _, r in load.runs[max(0, i - 1):i]] + [r[0][0] - t1 for _, r in load.runs[i + 1:i + 2]])
        if t1 - t0 >= TAP_S or not alone or self.top_gain(load.deck, t0, t1) >= UNHEARD:
            return False
        self.unheard += 1
        return True

    def nearest(self, deck, t, part):
        """When the deck was on the `part` of a beat of its track that is nearest to where it was at t."""
        for load in self.loads:
            for _, run in load.runs if load.deck == deck and len(load.beats) > 1 else ():
                if not run[0][0] <= t <= run[-1][0]:
                    continue
                i = min(max(bisect.bisect_right([at for at, _ in run], t), 1), len(run) - 1)
                (t0, s0), (t1, s1) = run[i - 1], run[i]
                speed = (s1 - s0) / (t1 - t0)
                here = s0 + (t - t0) * speed
                n = min(max(bisect.bisect_right([s for _, s in load.beats], here), 1), len(load.beats) - 1)
                before, after = load.beats[n - 1][1], load.beats[n][1]
                whole = before + round((here - before) / (after - before) / part) * part * (after - before)
                return t + (whole - here) / speed if speed else t
        return t

    def top_gain(self, deck, t0, t1):
        """The most the deck let through from t0 to t1; all of it for a player that logs no mixer."""
        top = 1.0
        for event in BEAT_GAINS:
            changes = self.controls.get((deck, event), [])
            before = [v for t, v in changes if t <= t0][-1:]
            top *= max(before + [v for t, v in changes if t0 < t <= t1], default=1.0)
        return top

    def _start_at_the_first_track(self):
        """Count time from the first sound of a deck: a recording starts long before it."""
        if not self.loads:
            return
        skip = min(run[0][0] for load in self.loads for _, run in load.runs)
        for load in self.loads:
            load.runs = [(lock, [(t - skip, at) for t, at in run]) for lock, run in load.runs]
        self.controls, self.knobs = ({key: [(t - skip, value) for t, value in changes] for key, changes in some.items()}
                                     for some in (self.controls, self.knobs))
        self.marks = [t - skip for t in self.marks]
        self.cues = [(t - skip, deck, number) for t, deck, number in self.cues]
        for audio in self.audio + self.effects:
            audio["start"] = audio.get("start", 0.0) - skip
        for piece in self.effects:
            piece["begin"], piece["end"] = max(piece["begin"] - skip, 0.0), piece["end"] - skip
        self.effects = without_master(p for p in self.effects if p["end"] > p["begin"])


def without_master(pieces):
    """The pieces with no deck's inside one of the master, in which every deck is heard already."""
    pieces = sorted(pieces, key=lambda p: (p["deck"], p["begin"]))
    out = [p for p in pieces if not p["deck"]]
    for piece in pieces[len(out):]:
        begin = piece["begin"]
        for whole in [p for p in out if not p["deck"]] + [{"begin": piece["end"], "end": piece["end"]}]:
            until = min(whole["begin"], piece["end"])
            if until > begin:
                out.append(dict(piece, begin=begin, end=until))
            begin = max(begin, whole["end"])
    return out


def fit(points, tolerance):
    """The corners of the straight lines that pass within `tolerance` of every (x, y)."""
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x0, y0), (x1, y1) = points[a], points[b]
        worst, at = tolerance, None
        for i in range(a + 1, b):
            x, y = points[i]
            off = abs(y - (y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)))
            if off > worst:
                worst, at = off, i
        if at is not None:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def curve(changes, tempo, end, value_of, tolerance=0.003):
    """[(beat, value)] of a control that holds each value until the next one. Changes
    less than a quarter of a second apart are one movement, drawn through."""
    points = [(0.0, value_of(changes[0][1]))]
    last_t = None
    for t, value in changes:
        beat = max(tempo.beat(t), points[-1][0])
        if last_t is None or t - last_t > 0.25:
            points.append((beat, points[-1][1]))
        points.append((beat, value_of(value)))
        last_t = t
    points.append((max(tempo.beat(end), points[-1][0]), points[-1][1]))
    return fit(points, tolerance)


def moves(values):
    return max(values) - min(values) > 0.001


class Eq:
    """The three EQ knobs of a deck in a DAW: each a band, or several set alike. `bands` is what
    the DAW stores for each knob's, low, mid, high. They are those of the mixer in the log, fitted in
    this DAW; without them there is no EQ, as another mixer's or a plain one would sound otherwise."""

    def __init__(self, mixer, daw, share=1):
        laws = mixer.get("eq") or {}
        fitted = laws.get(daw)
        self.fitted = bool(fitted)
        self.bands = fitted["bands"] if fitted else ()
        self.knob_db = laws["knob_db"] if fitted else None
        self.set_db = fitted["set_db"] if fitted else None
        self.top_db = laws.get("top_db") if fitted else None
        self.share = share      # how many bands add up to the knob

    def gain(self, band, db):
        """What each band of a knob is set to for what the player logs, in dB. A boost was not
        measured on any player: the bands take equal parts of it."""
        if db >= 0:
            return db / self.share
        (half, full), (at_half, at_full) = self.knob_db, self.set_db[band]
        if db >= half:
            return at_half * db / half
        return at_half + (at_full - at_half) * min(1.0, (db - half) / (full - half))

    def ends(self, band):
        """What each band of a knob is set to with the knob at its bottom and at its top, in dB;
        None where the top is not known."""
        return (self.gain(band, self.knob_db[1]), self.gain(band, self.top_db)) if self.top_db else None

    def beyond(self, changes):
        """Whether a knob was turned further down than an EQ goes: then it was an isolator."""
        return self.fitted and any(v < self.knob_db[1] - 0.1 for _, v in changes)


def lines(points, tolerance=FIT_S):
    """(x0, y0, x1, y1) of each straight piece of (x, y) samples: cut at the corners `fit` finds,
    then each the least-squares line of its samples, so that the jitter of the stamps averages out."""
    corners = [p[0] for p in fit(points, tolerance)]
    out = []
    for x0, x1 in zip(corners, corners[1:]):
        part = [(x, y) for x, y in points if x0 <= x <= x1]
        mx, my = (sum(column) / len(part) for column in zip(*part))
        spread = sum((x - mx) ** 2 for x, _ in part)
        slope = sum((x - mx) * (y - my) for x, y in part) / spread if spread else 0.0
        out.append((x0, my + slope * (x0 - mx), x1, my + slope * (x1 - mx)))
    return out


def same_beat(bpm, to):
    """`bpm`, halved or doubled until it is nearest `to`: a grid analysed at 205 and one
    at 102.5 are the same speed."""
    while bpm > to * 1.5:
        bpm /= 2
    while bpm < to / 1.5:
        bpm *= 2
    return bpm


class Tempo:
    """The set's tempo and the beat each moment is on: the one tempo that was held longest or, to
    `follow` the DJ, that of the deck that has played longest, wherever it held another one."""

    def __init__(self, loads, follow=False):
        runs = []
        for load in loads:
            for _, run in load.runs:
                runs.append((run[0][0], run[-1][0], load, lines(run)))
        times = sorted({t for start, end, _, parts in runs for t in [start, end] + [p[0] for p in parts]})
        self.steps, master = [(0.0, None)], None
        for a, b in zip(times, times[1:]):
            playing = [r for r in runs if r[0] <= a + 1e-6 and r[1] >= b - 1e-6 and r[2].bpm]
            if not playing:
                continue
            mine = [r for r in playing if r[2].deck == master]
            start, _, load, parts = mine[0] if mine else min(playing, key=lambda r: r[0])
            master = load.deck
            t0, s0, t1, s1 = next(p for p in parts if p[2] >= b - 1e-6)
            bpm = load.bpm * (s1 - s0) / (t1 - t0)
            if bpm <= 0 or t1 - t0 < STEADY_S:
                continue
            if self.steps[-1][1] is not None:
                bpm = same_beat(bpm, self.steps[-1][1])
            if self.steps[-1][1] is None:
                self.steps = [(0.0, bpm)]
            elif abs(self.steps[-1][1] - bpm) > max(BPM_STEP, bpm * STAMP_S / (t1 - t0)):
                self.steps.append((a, bpm))
        if self.steps[0][1] is None:
            self.steps = [(0.0, PROJECT_BPM)]
        if not follow:
            self.steps = [(0.0, self._held_longest(max(r[1] for r in runs)))]
        self.lead = 0.0         # beats before the set starts, so that bars fall on bar lines

    def _held_longest(self, end):
        """The tempo of the most time, all the stretches at it counted together."""
        held = [(until - at, bpm) for (at, bpm), (until, _) in zip(self.steps, self.steps[1:] + [(end, None)])]
        return round(max(held, key=lambda h: sum(s for s, bpm in held if abs(bpm - h[1]) <= BPM_STEP))[1], 2)

    def beat(self, t):
        total = self.lead
        for i, (at, bpm) in enumerate(self.steps):
            if t <= at and i:
                break
            until = self.steps[i + 1][0] if i + 1 < len(self.steps) else t
            total += (min(t, until) - at) * bpm / 60
        return total

    def time(self, beat):
        total = self.lead
        for i, (at, bpm) in enumerate(self.steps):
            if i + 1 == len(self.steps) or total + (self.steps[i + 1][0] - at) * bpm / 60 >= beat:
                return at + (beat - total) * 60 / bpm
            total += (self.steps[i + 1][0] - at) * bpm / 60

    def per_beat(self, t):
        """Seconds in a beat of the project at that time."""
        return 60 / [bpm for at, bpm in self.steps if at <= max(t, 0.0)][-1]

    def align(self, loads):
        """Move the set along so that the first track's first bar starts a bar."""
        first = min(loads, key=lambda load: load.runs[0][1][0][0])
        # By a part of its first run at one speed: a backspin or a brake may be at the end of it.
        parts = lines(first.runs[0][1])
        t0, s0, t1, s1 = next((p for p in parts if p[2] - p[0] >= STEADY_S), max(parts, key=lambda p: p[2] - p[0]))
        downbeat = min((s for beat, s in first.beats if beat == 1), key=lambda s: abs(s - s0), default=None)
        if downbeat is None:
            return
        speed = (s1 - s0) / (t1 - t0)
        if speed > 0:
            at = self.beat(t0 + (downbeat - s0) / speed)
            self.lead = -at % 4 if min(-at % 4, at % 4) > 0.02 else 0.0


class Piece:
    """A stretch of a track that plays at one speed: one clip. `speed` is 1 where the track is at its own."""

    def __init__(self, load, keylock, beat0, beat1, s0, s1, seconds, drift=None):
        """`drift` is how far a clip of it may run off, for a short one inside a run."""
        self.load, self.drift = load, drift
        self.beat0, self.beat1, self.s0, self.s1 = beat0, beat1, s0, s1
        self.speed = (s1 - s0) / seconds
        self.keylock = keylock and SCRATCH[0] <= self.speed <= SCRATCH[1]

    @property
    def per_beat(self):
        """Seconds of the track a beat of the project plays."""
        return (self.s1 - self.s0) / (self.beat1 - self.beat0)


def without_hiccups(straight, seconds):
    """The lines of a run without a few short ones after which the deck is where it would have been anyway: there
    the log had a place late. The line before goes on over them."""
    out = []
    for i, line in enumerate(straight):
        out.append(line)
        whole = seconds(line[0], line[2]) >= HICCUP_LONG_S
        if not whole and i < len(straight) - 1:
            continue
        since = next((k for k in range(len(out) - 1 - whole, -1, -1) if seconds(out[k][0], out[k][2]) >= HICCUP_LONG_S), None)
        if since is None or since == len(out) - 1 - whole:
            continue
        x0, y0, x1, y1 = out[since]
        end, place = line[:2] if whole else line[2:]
        there = y0 + (y1 - y0) * (end - x0) / (x1 - x0)
        if seconds(x1, end) < HICCUP_LONG_S and abs(there - place) < HICCUP_S:
            out[since:len(out) - whole] = [(x0, y0, end, there)]
    return out


def pieces(load, tempo):
    """The track's runs in the project's beats. A deck that moved with the set's tempo is
    one piece however the tempo went."""
    out = []
    for keylock, run in load.runs:
        cuts = [at for at, _ in tempo.steps if run[0][0] < at < run[-1][0]]
        samples = list(run)
        for at in cuts:
            (t0, s0), (t1, s1) = next((p, q) for p, q in zip(run, run[1:]) if q[0] >= at)
            samples.append((at, s0 + (s1 - s0) * (at - t0) / (t1 - t0)))
        points = [(tempo.beat(t), s) for t, s in sorted(samples)]
        straight = [line for line in lines(points) if line[2] > line[0]]
        seconds = lambda b0, b1: tempo.time(b1) - tempo.time(b0)
        straight = without_hiccups(straight, seconds)
        longest = max(straight, key=lambda line: line[2] - line[0], default=None)
        for line in straight:
            b0, s0, b1, s1 = line
            usual = 1.0 if longest is line else (longest[3] - longest[1]) / seconds(longest[0], longest[2])
            speed = (s1 - s0) / seconds(b0, b1)
            if len(straight) == 1:
                out.append(Piece(load, keylock, b0, b1, s0, s1, seconds(b0, b1)))
            elif min(abs(speed - usual), abs(speed - 1)) < BY_HAND:
                out.append(Piece(load, keylock, b0, b1, s0, s1, seconds(b0, b1), FIT_S))
            else:
                turns = fit([(b, s) for b, s in points if b0 <= b <= b1], FINE_S)
                out += [Piece(load, keylock, b, e, at, to, seconds(b, e), FINE_S) for (b, at), (e, to) in zip(turns, turns[1:]) if e > b]
    return out


class Speed:
    """The speed some clips of a file share. A sampler of a DAW stretches a file to it once."""

    def __init__(self, per_beat, keylock, own=False):
        self.per_beat, self.keylock = per_beat, keylock     # seconds of the file in a beat of the project
        self.own = own          # the file's own speed: not stretched at all


class Clip:
    def __init__(self, piece, speed):
        self.load, self.speed = piece.load, speed
        self.beat0, self.beat1, self.s0 = piece.beat0, piece.beat1, piece.s0

    def part(self, beat0, beat1):
        clip = copy.copy(self)
        clip.beat0, clip.beat1, clip.s0 = beat0, beat1, self.at(beat0)
        return clip

    def at(self, beat):
        return self.s0 + (beat - self.beat0) * self.speed.per_beat

    def settle(self, parts):
        """Moves what plays so that it is as far before as after where the deck was, over all the parts of the clip:
        its first may be a short one, and that says little. A tap stays right where it begins."""
        spans = [part.beat1 - part.beat0 for part in parts]
        if sum(part.s1 - part.s0 for part in parts) >= TAP_S:
            self.s0 += sum(span * ((part.s0 + part.s1) / 2 - self.at((part.beat0 + part.beat1) / 2))
                           for span, part in zip(spans, parts)) / sum(spans)


def limit(seconds):
    """How far a clip that long may run off."""
    return max(SHORT_DRIFT_S, TAP_OFF * seconds) if seconds < TAP_S else SHORT_DRIFT_S if seconds < SHORT_CLIP_S else DRIFT_S


def clips(parts, own):
    """The clips of the pieces of one file, at as few speeds as can be: the file's own speed (`own`,
    None where the tempo moves) before any other, then one that a longer clip has already."""
    speeds, chosen = [own] if own else [], {}
    for piece in sorted(parts, key=lambda p: p.s0 - p.s1):
        seconds = piece.s1 - piece.s0

        def off(speed, piece=piece, seconds=seconds):
            return abs(speed.per_beat / piece.per_beat - 1) * seconds
        most = piece.drift if piece.drift and seconds < TAP_S else limit(seconds)
        fits = [s for s in speeds if off(s) < most and
                (seconds < TAP_S or s.own or s.keylock == piece.keylock)]
        if own in fits and off(own) < DRIFT_S:
            chosen[piece] = own
        elif fits:
            chosen[piece] = min(fits, key=off)
        else:
            chosen[piece] = Speed(piece.per_beat, piece.keylock)
            speeds.append(chosen[piece])
    out, made_of = [], []
    for piece in sorted(parts, key=lambda p: p.beat0):
        last = out[-1] if out else None
        if (last and last.load is piece.load and last.speed is chosen[piece] and abs(last.beat1 - piece.beat0) < 1e-3 and
                abs(last.at(piece.beat0) - piece.s0) < DRIFT_S and abs(last.at(piece.beat1) - piece.s1) < DRIFT_S):
            last.beat1 = piece.beat1
            made_of[-1].append(piece)
        else:
            out.append(Clip(piece, chosen[piece]))
            made_of.append([piece])
    for clip, its in zip(out, made_of):
        clip.settle(its)
    return out


def meet(clip, after, edge):
    """Two clips next to each other are each on a line of their own, some ms apart where the one ends: a click. The
    one ends where the lines cross instead, or the first moment after it that is an edge() for the DAW, and the
    other goes on from there."""
    slower = after.speed.per_beat - clip.speed.per_beat
    off = clip.at(clip.beat1) - after.at(after.beat0)
    if after.load is not clip.load or abs(after.beat0 - clip.beat1) > 1e-3 or not slower or abs(off) > SHORT_DRIFT_S:
        return
    beat = edge(clip.beat1 + off / slower)
    if (clip.beat0 + clip.beat1) / 2 < beat < (after.beat0 + after.beat1) / 2:
        clip.beat1, after.s0, after.beat0 = beat, clip.at(beat), beat


class Arranged:
    """A set folder on the project's time line."""

    def __init__(self, folder, follow_tempo=False, effects="recorded", daw=None):
        """`daw` is its file, with what it has for effects of its own (daw/effects.py)."""
        self.folder = os.path.abspath(folder)
        self.set = Set(read(os.path.join(self.folder, LOG)))
        if not self.set.loads:
            raise ValueError("no deck plays anything in %s" % LOG)
        self.tempo = Tempo(self.set.loads, follow_tempo)
        self.tempo.align(self.set.loads)
        self.clips, self.by_hand = [], []       # by_hand: the pieces no clip can play, too slow, too fast or backwards
        bent = []               # those that go with them when they are next to one
        for deck, file in dict.fromkeys((load.deck, load.file) for load in self.set.loads):
            parts = [p for load in self.set.loads if (load.deck, load.file) == (deck, file)
                     for p in pieces(load, self.tempo)]
            own = Speed(60 / self.tempo.steps[0][1], False, own=True) if len(self.tempo.steps) == 1 else None
            self.by_hand += [p for p in parts if p.speed < SLOWEST or p.speed > SCRATCH[1]]
            bent += [p for p in parts if p.drift == FINE_S]
            played = clips([p for p in parts if p.speed >= SLOWEST], own)
            for clip, after in zip(played, played[1:]):
                meet(clip, after, self.edge)
            self.clips += played
        self.end = max(run[-1][0] for load in self.set.loads for _, run in load.runs)
        self.dry = []           # the clips an effect worked on, to be heard only without it
        self.own = {}           # {deck: {(group, effect): what makes it}}, of the DAW's own
        self.left = {}          # {(deck, (group, effect)): [(from, to)]} where it does not make them all the same
        self.short = []         # what of an effect the DAW cannot follow to its end
        self.no_eq = ""         # why the project does not follow the EQ knobs
        self.kept = []          # why the DAW did not make the others, a line for each piece
        self.missed = []        # an effect that is not in the project at all, the same way
        self.unsure = []        # and one that is, but may sweep from another moment
        self.instead = effects == "recorded" and not self.set.effects       # the DAW's, as nothing was recorded
        recorded = bool(self.set.effects)
        self.turned, self.unturned = [], []     # [Load] of the rendered moves; [(deck, begin, end, why)] of the others
        self._turn(bent)
        can = own_effects.own(self.set.mixer, daw or {})
        self.clip_bpm = (daw or {}).get("clip_bpm", math.inf)
        if effects == "none":
            self.set.effects = []
        else:
            unrecorded = self._unrecorded()
            if effects in ("daw", "similar") or not recorded:
                self._own_unrecorded(can, unrecorded, effects != "daw")
            else:
                self.missed += [self._told(piece, "its sound was not recorded") for piece in unrecorded]
        if effects in ("daw", "similar"):
            self._own_effects(can, effects == "similar")
        if effects != "none":
            self._scratches()
        self._repeat()
        self._slow()
        self._replace()

    def knobs_of(self, deck, key, spec):
        """What the log says of an effect the DAW makes on a deck, but for where it is not to make it."""
        return own_effects.Knobs(self.set.knobs, deck, key[1], spec, self.set.nearest, self.left.get((deck, key), ()))

    def _moves(self, bent):
        """[(load, the unbroken run it is in, from, to)] of what a hand or a brake did with a platter."""
        out = []
        for load in self.set.loads:
            spans = sorted((self.tempo.time(p.beat0), self.tempo.time(p.beat1), hand) for some, hand in (
                (self.by_hand, True), (set(bent) - set(self.by_hand), False))
                for p in some if p.load is load and abs(p.speed) >= STILL)
            for run in load.unbroken():
                joined = []
                for begin, end, hand in spans:
                    if not run[0][0] - 1e-3 <= (begin + end) / 2 <= run[-1][0] + 1e-3:
                        continue
                    if joined and begin - joined[-1][1] < SCRATCH_GAP_S:
                        joined[-1] = joined[-1][0], max(end, joined[-1][1]), hand or joined[-1][2]
                    else:
                        joined.append((begin, end, hand))
                out += [(load, run, begin, end) for begin, end, hand in joined if hand and end - begin >= SHORT_S and
                        self.set.top_gain(load.deck, begin, end) >= UNHEARD]
        return sorted(out, key=lambda move: move[2])

    def _beside(self, load, run, begin, end):
        """The clips that a move goes on from and into, None for one that is not there, and the move from the one
        to the other: over the moment that the deck stands when a hand lands or leaves."""
        time = self.tempo.time
        clips = sorted((c for c in self.clips if c.load is load), key=lambda c: c.beat0)
        before = [c for c in clips if time(c.beat0) < begin]
        after = [c for c in clips if time(c.beat1) > end][::-1]
        # A clip shorter than the moment itself is a part of it.
        while len(before) > 1 and time(before[-1].beat1) - time(before[-1].beat0) < HAND_STOP_S and (
                time(before[-1].beat0) - time(before[-2].beat1) < HAND_STOP_S):
            begin = max(time(before.pop().beat0), run[0][0])
        while len(after) > 1 and time(after[-1].beat1) - time(after[-1].beat0) < HAND_STOP_S and (
                time(after[-2].beat0) - time(after[-1].beat1) < HAND_STOP_S):
            end = min(time(after.pop().beat1), run[-1][0])
        gap = begin - time(before[-1].beat1) if before else HAND_STOP_S
        before = before[-1] if gap < HAND_STOP_S else None
        begin = max(begin - max(gap, 0.0), run[0][0]) if before else begin
        gap = time(after[-1].beat0) - end if after else HAND_STOP_S
        after = after[-1] if gap < HAND_STOP_S else None
        end = min(end + max(gap, 0.0), run[-1][0]) if after else end
        return before, after, *(time(self.edge(self.tempo.beat(t))) for t in (begin, end))

    def _turn(self, bent):
        """Puts what the track sounds like under a hand in the place of the clips there: no clip plays backwards,
        or at a speed that is never still. It is a clip of the deck like the others, so its controls work on it."""
        tracks = {}
        for load, run, begin, end in self._moves(bent):
            path = os.path.join(self.folder, load.file)
            try:
                if path not in tracks:
                    tracks[path] = turned.sound(path, lengths.read(path)[1])
                rate, track = tracks[path]
                was = begin, end
                before, after, begin, end = self._beside(load, run, begin, end)
                where = turned.places(run, begin - HAND_EDGE_S, end + HAND_EDGE_S)
                for clip, at, way in ((before, begin, 1), (after, end, -1)):
                    if clip:
                        turned.join(where[::way], [clip.at(self.tempo.beat(at + way * t)) for t in (-HAND_EDGE_S, 0.0)],
                                    HAND_EDGE_S, min(HAND_JOIN_S, (end - begin) / 2), HAND_OFF_S)
                # Its edges are in the name: another DAW's project of the same set may have them on other moments.
                name = "scratches/deck%d-%d.%07.4f-%.4f.wav" % (load.deck, begin // 60, begin % 60, end - begin)
                os.makedirs(os.path.join(self.folder, "scratches"), exist_ok=True)
                turned.write(os.path.join(self.folder, name), turned.turned(track, rate, where, self.set.held))
            except (OSError, turned.Unreadable) as e:
                why = e if isinstance(e, turned.Unreadable) else "there is no copy of it"
                self.unturned.append((load.deck, begin, end, "%s: %s" % (load.title, why)))
                continue
            move = Load(load.deck, {"file": name, "title": "scratch %d:%05.2f" % (begin // 60, begin % 60),
                                    "duration": end - begin + 2 * HAND_EDGE_S})
            move.of, move.runs = load, [(False, [(begin, HAND_EDGE_S), (end, HAND_EDGE_S + end - begin)])]
            self.turned.append(move)
            first = min(self.tempo.beat(min(begin, was[0])), before.beat1 if before else math.inf)
            self._cut(load.deck, first, self.tempo.beat(max(end, was[1])))
            if before:
                # Up to the move, which begins where the DAW can begin a clip.
                max((c for c in self.clips if c.load is load and c.beat0 < self.tempo.beat(begin)),
                    key=lambda c: c.beat0).beat1 = self.tempo.beat(begin)
            edges = [begin] + [at for at, _ in self.tempo.steps if begin < at < end] + [end]
            for t0, t1 in zip(edges, edges[1:]):
                part = Piece(move, False, self.tempo.beat(t0), self.tempo.beat(t1), t0 - begin + HAND_EDGE_S,
                             t1 - begin + HAND_EDGE_S, t1 - t0)
                self.clips.append(Clip(part, Speed(self.tempo.per_beat(t0), False, own=len(self.tempo.steps) == 1)))
        self.clips.sort(key=lambda c: c.beat0)
        # The player's own sound of a move has the mixer in it, and can no longer be mixed.
        self.set.effects = [p for p in self.set.effects if not p["deck"] or not p.get("names") or set(p["names"]) - HAND or
                            self._unturned(p["deck"], p["begin"], p["end"])]

    def _unturned(self, deck, begin, end):
        """The moves of a deck in that time that could not be rendered."""
        return [move for move in self.unturned if move[0] == deck and move[1] < end and move[2] > begin]

    def _scratches(self):
        """A scratch or reverse play that could not be rendered and has no recording of its own: the recorded
        master plays there, with all decks in it."""
        master = next((audio for audio in self.set.audio if audio["role"] == "master"), None)
        turns = []
        for piece in sorted(self.by_hand, key=lambda p: p.beat0) if master else ():
            begin, end = self.tempo.time(piece.beat0), self.tempo.time(piece.beat1)
            if (abs(piece.speed) < SLOWEST or not self._unturned(piece.load.deck, begin, end) or
                    self.set.top_gain(piece.load.deck, begin, end) < UNHEARD):
                continue
            if turns and begin - turns[-1][1] < SCRATCH_GAP_S:
                turns[-1][1] = max(end, turns[-1][1])
            else:
                turns.append([begin, end])
        for begin, end in turns:
            if end - begin >= SHORT_S and not any(p["begin"] < end and p["end"] > begin for p in self.set.effects):
                self.set.effects.append(dict(self.set.recording, deck=0, file=master["file"], role="effects", by_hand=True,
                                             start=master.get("start", 0.0), begin=begin, end=end, names=["scratch"]))

    def _unrecorded(self):
        """What worked on a deck by the log, like the recorded pieces, where there is no sound of it: a log from before
        the recorder kept that, or a stick that was too slow for it."""
        out = []
        for deck in sorted({load.deck for load in self.set.loads} | {0}):
            told = [("color_fx", name) for _, name in self.set.knobs.get((deck, "color_fx"), []) if name]
            told += [("beat_fx", v.get("name")) for _, v in self.set.knobs.get((0, "beatfx"), []) if v.get("on")]
            for source, name in dict.fromkeys(told):
                knobs = own_effects.Knobs(self.set.knobs, deck, name, {"knobs": source})
                spans = []
                for a, b in knobs.spans(self.end):
                    turns = self.set.knobs.get((deck, "color"), []) if source == "color_fx" else [(a, 1)]
                    for (t, v), (until, _) in zip(turns, turns[1:] + [(b, 0)]):
                        if abs(v) >= COLOR_REST and min(b, until) > max(a, t):
                            spans.append((max(a, t), min(b, until)))
                for a, b in self._heard(deck, spans):
                    if not any(p["deck"] in (0, deck) and p["begin"] < b and p["end"] > a for p in self.set.effects):
                        out.append({"deck": deck, "begin": a, "end": b, "names": [name], "source": source})
        return sorted(out, key=lambda p: p["begin"])

    def _heard(self, deck, spans):
        """The spans in which a deck (0: any) plays, those close to each other as one."""
        out = []
        for a, b in spans:
            for clip in self.clips:
                begin, end = max(a, self.tempo.time(clip.beat0)), min(b, self.tempo.time(clip.beat1))
                if deck in (0, clip.load.deck) and end > begin and (
                        self.set.top_gain(clip.load.deck, begin, end) >= UNHEARD):
                    out.append((begin, end))
        joined = []
        for a, b in sorted(out):
            if joined and a - joined[-1][1] < EFFECT_GAP_S:
                joined[-1] = joined[-1][0], max(b, joined[-1][1])
            else:
                joined.append((a, b))
        return joined

    def _told(self, piece, why):
        return "%s, %s to %s, %s: %s" % ("deck %d" % piece["deck"] if piece["deck"] else "the whole set", clock(piece["begin"]),
                                         clock(piece["end"]), ", ".join(piece["names"]), why)

    def _own_unrecorded(self, can, pieces, similar):
        """The DAW's own effects where there is no recorded sound to choose instead."""
        for piece in pieces:
            deck, (name,) = piece["deck"], piece["names"]
            if not deck:
                self.missed.append(self._told(piece, "it worked on the master, on all decks at once"))
            elif (piece["source"], name) not in can:
                self.missed.append(self._told(piece, "the DAW has no effect that comes close"))
            else:
                key = piece["source"], name
                knobs = own_effects.Knobs(self.set.knobs, deck, name, can[key], self.set.nearest)
                spans = knobs.within(piece["begin"], piece["end"], self.end)
                why = self._only_similar(can[key], similar) or next(filter(None, (knobs.cannot(*span) for span in spans)), "")
                if why:
                    self.missed.append(self._told(piece, why))
                    self.left.setdefault((deck, key), []).append((piece["begin"], piece["end"]))
                else:
                    self.own.setdefault(deck, {})[key] = can[key]
                    self.unsure += [self._told(piece, knobs.unsure(on)) for on, _ in spans if knobs.unsure(on)]

    @staticmethod
    def _only_similar(spec, similar):
        if similar or spec.get("alike") != "similar":
            return ""
        return "the DAW's own is only similar to %s, --effects similar takes it" % spec["name"]

    def _own_effects(self, can, similar):
        """Leaves the recorded sound out where the DAW can make all that worked on a deck, those that only
        come near the player's too if `similar`."""
        def why_not(name, piece):
            """Why the DAW does not make this effect here: another effect may have the name too."""
            worked = {}
            for source in ("color_fx", "beat_fx"):
                knobs = own_effects.Knobs(self.set.knobs, piece["deck"], name, can.get((source, name)) or {"knobs": source},
                                          self.set.nearest)
                spans = knobs.within(piece["begin"], piece["end"], self.end)
                if spans:
                    worked[source] = [knobs.cannot(*span) or knobs.unsure(span[0]) for span in spans]
                    used.add((source, name))
            if not worked and every and name not in every:
                return "%s is the deck moved by hand" % name
            if not worked or any((source, name) not in can for source in worked):
                return "the DAW has no effect that comes close to %s" % name
            return next(filter(None, [self._only_similar(can[source, name], similar) for source in worked] +
                               sum(worked.values(), [])), "")

        every = [name for kinds in (self.set.mixer.get("effects") or {}).values() for name in kinds]
        recorded = []
        for piece in self.set.effects:
            names, used = piece.get("names") or [], set()
            if not piece["deck"]:
                why = ["the effect worked on the master, on all decks at once"]
            else:
                why = [reason for reason in (why_not(name, piece) for name in names) if reason]
                why += [] if names else ["the log does not name the effect"]
            if why:
                self.kept.append("%s, %s to %s as recorded (%s): %s" % (
                    "deck %d" % piece["deck"] if piece["deck"] else "the whole set", clock(piece["begin"]),
                    clock(piece["end"]), ", ".join(names) or "an effect", "; ".join(why)))
            if not why:
                self.own.setdefault(piece["deck"], {}).update((key, spec) for key, spec in can.items() if key in used)
            else:
                recorded.append(piece)
                for key in used:
                    self.left.setdefault((piece["deck"], key), []).append((piece["begin"], piece["end"]))
        self.set.effects = recorded

    def edge(self, beat):
        """Where a clip that is to begin at `beat` begins in the project, never before it."""
        return beat

    def _spans(self):
        """[(deck, first beat, last beat)] of what is there as recorded."""
        return [(p["deck"], self.tempo.beat(p["begin"]), self.tempo.beat(p["end"])) for p in self.set.effects]

    def _repeat(self):
        """Puts clips in the place of an effect that repeats a part of the deck's track."""
        for deck, used in self.own.items():
            for key, spec in used.items():
                if spec.get("block") != own_effects.REPEAT:
                    continue
                knobs = self.knobs_of(deck, key, spec)
                for on, off in knobs.spans(self.end):
                    begin = knobs.sweeps_from(on)
                    period = knobs.at(on)[spec["sweep"]["period"]] / 1000
                    if begin + period < off:
                        self._again(deck, self.tempo.beat(begin), self.tempo.beat(begin + period), self.tempo.beat(off))

    def _again(self, deck, beat0, beat1, end):
        """What the deck plays from beat0 to beat1 goes on up to `end`, again and again."""
        once = self._between(deck, beat0, beat1)
        self._cut(deck, beat1, end)
        for n in range(1, math.ceil((end - beat1) / (beat1 - beat0)) + 1):
            later = n * (beat1 - beat0)
            for clip in once:
                if clip.beat0 + later < end:
                    clip = clip.part(clip.beat0, min(clip.beat1, end - later))
                    clip.beat0, clip.beat1 = clip.beat0 + later, clip.beat1 + later
                    self.clips.append(clip)
        self.clips.sort(key=lambda c: c.beat0)

    def _between(self, deck, beat0, beat1):
        """What the deck plays from beat0 to beat1."""
        return [c.part(max(c.beat0, beat0), min(c.beat1, beat1)) for c in self.clips
                if c.load.deck == deck and c.beat0 < beat1 and c.beat1 > beat0]

    def _cut(self, deck, beat0, beat1):
        """Takes out what the deck plays from beat0 to beat1."""
        clips, self.clips = self.clips, []
        for clip in clips:
            if clip.load.deck != deck or clip.beat1 <= beat0 or clip.beat0 >= beat1:
                self.clips.append(clip)
                continue
            if clip.beat0 < beat0:
                self.clips.append(clip.part(clip.beat0, beat0))
            if clip.beat1 > beat1:
                self.clips.append(clip.part(beat1, clip.beat1))

    def _slow(self):
        """Puts clips in the place of an effect that stops the deck, each slower than the one before."""
        speeds = {}
        for deck, used in self.own.items():
            for key, spec in used.items():
                if "slows" not in spec.get("sweep", {}):
                    continue
                knobs = self.knobs_of(deck, key, spec)
                for on, off in knobs.spans(self.end):
                    points = own_effects.slowed(spec["sweep"], knobs, on, off)
                    stop = next((t for t, v in points if not v), off)
                    steps = next((n for n in (32, 16) if (stop - on) / n > SLOW_STEP_S), 8)
                    pieces, heard, cut = [], self.tempo.beat(on), None
                    for n, some in itertools.groupby(points, lambda p: min(int(p[1] * steps), steps - 1)):
                        begin = next(some)[0]
                        end = next((t for t, v in points if t > begin and min(int(v * steps), steps - 1) != n), off)
                        end = min(end, stop)
                        beat0, beat1, slower = self.tempo.beat(begin), self.tempo.beat(end), (n + 0.5) / steps
                        to = heard + (beat1 - beat0) * slower
                        for clip in self._between(deck, heard, to) if beat1 > beat0 else ():
                            if 60 / (clip.speed.per_beat * slower) > self.clip_bpm:
                                cut = cut or begin
                                continue
                            at = beat0 + (clip.beat0 - heard) / slower
                            last = beat0 + (clip.beat1 - heard) / slower
                            clip.beat0, clip.beat1 = at, last
                            clip.speed = speeds.setdefault((clip.speed, slower), Speed(clip.speed.per_beat * slower, False))
                            pieces.append(clip)
                        heard = to
                    if cut:
                        self.short.append("deck %d, %s: the last %.1f s of %s, which the DAW plays no clip slow enough for" % (
                            deck, clock(on), stop - cut, key[1]))
                    self._cut(deck, self.tempo.beat(on), self.tempo.beat(off))
                    self.clips += pieces
        self.clips.sort(key=lambda c: c.beat0)

    def _replace(self):
        """Takes out of the clips what is there as recorded."""
        for piece in self.set.effects:
            for edge in ("begin", "end"):
                piece[edge] = self.tempo.time(self.edge(self.tempo.beat(piece[edge])))
        spans = self._spans()
        clips, self.clips = self.clips, []
        for clip in clips:
            at = clip.beat0
            for beat0, beat1 in sorted((b0, b1) for deck, b0, b1 in spans if deck in (0, clip.load.deck)):
                beat0, beat1 = max(beat0, at), min(beat1, clip.beat1)
                if beat1 <= beat0:
                    continue
                if beat0 > at:
                    self.clips.append(clip.part(at, beat0))
                self.dry.append(clip.part(beat0, beat1))
                at = beat1
            if at == clip.beat0:
                self.clips.append(clip)
            elif at < clip.beat1:
                self.clips.append(clip.part(at, clip.beat1))

    def fitted_eq(self, daw, share=1):
        """The Eq of this set's mixer in a DAW. Without one the EQ knobs are taken out of the
        controls, and left_out() says so."""
        eq = Eq(self.set.mixer, daw, share)
        turned = {key: changes for key, changes in self.set.controls.items() if key[1] in EQ}
        isolator = self.set.isolator or any(eq.beyond(changes) for changes in turned.values())
        if isolator or not eq.fitted:
            for key in turned:
                del self.set.controls[key]
            if isolator:
                self.no_eq = "the player's EQ was set to ISOLATOR, which was not fitted"
            elif any(abs(v) > 0.1 for changes in turned.values() for _, v in changes):
                self.no_eq = "the EQ of this mixer is not known for this DAW"
        return eq

    def markers(self):
        """[(t, name)]"""
        return [(t, "Mark %d" % (i + 1)) for i, t in enumerate(self.set.marks)] + [
            (t, "Deck %d hot cue %d" % (deck, number)) for t, deck, number in self.set.cues]

    def transitions(self):
        """The set times where the number of decks playing changes."""
        heard = {}
        for clip in self.clips + self.dry:
            lo, hi = heard.get(clip.load.of, (clip.beat0, clip.beat1))
            heard[clip.load.of] = (min(lo, clip.beat0), max(hi, clip.beat1))
        return [self.tempo.time(round(edge / 4) * 4) for span in heard.values() for edge in span]

    def left_out(self):
        """What the log has and the project has not, a line each."""
        out = []
        if self.set.unheard:
            out.append("left out: %d short plays with the deck's fader closed (CUE before the mix)" % self.set.unheard)
        if self.turned:
            out.append("%s by hand, made from the tracks" % turns_of(len(self.turned)))
        spans = self._spans()
        why = [move[3] for move in self.unturned if not any(
            deck in (0, move[0]) and b0 < self.tempo.beat(move[2]) and b1 > self.tempo.beat(move[1]) for deck, b0, b1 in spans)]
        out += ["not in the project: %s by hand, %s" % (turns_of(why.count(line)), line) for line in dict.fromkeys(why)]
        if self.no_eq:
            out.append("not in the project, the EQ knobs: " + self.no_eq)
        names = {}
        scratches = [p for p in self.set.effects if p.get("by_hand")]
        if scratches:
            out.append("a platter turned by hand, as recorded, with all decks in it: " + ", ".join(
                "%s to %s" % (clock(p["begin"]), clock(p["end"])) for p in scratches))
        for piece in self.set.effects:
            if piece.get("by_hand"):
                continue
            names.setdefault(piece["deck"], {}).update(dict.fromkeys(piece.get("names") or ["an effect"]))
        out += self.kept
        for deck, used in sorted(names.items()) if not self.kept else ():
            out.append("%s, as recorded: %s" % ("deck %d" % deck if deck else "the whole set", ", ".join(used)))
        for deck, used in sorted(self.own.items()):
            out.append("deck %d, made by the project's own effects%s: %s" % (
                deck, ", as the log has no sound of them" if self.instead else "", ", ".join(map(said, used.items()))))
        out += ["not in the project, " + line for line in self.short]
        out += ["not known for certain, " + line for line in self.unsure]
        out += ["not in the project (it is in the recording), " + line for line in self.missed]
        if self.set.skipped and not names and not self.own and not self.missed:
            out.append("not in the project (they are in the recording): " + ", ".join(sorted(self.set.skipped)))
        return out


def said(effect):
    """An effect the DAW makes, and how far that is to be trusted."""
    (_, name), spec = effect
    how = [word for word, so in (("only similar", spec.get("alike") == "similar"),
                                 ("by calculation, not compared with the player's sound", not spec.get("compared"))) if so]
    return "%s (%s)" % (name, "; ".join(how)) if how else name


def turns_of(count):
    return "%d move%s of a platter" % (count, "" if count == 1 else "s")


def clock(t):
    return "%d:%02d" % divmod(int(t), 60)


def path_from(full, project):
    """How a project file names a sound: from its own folder, or in full when that is on another
    drive, as a track is that the recorder found on no stick."""
    if os.path.splitdrive(full)[0].lower() != os.path.splitdrive(project)[0].lower():
        return full
    return os.path.relpath(full, os.path.dirname(project))


def wav_seconds(path):
    return lengths.seconds(path)

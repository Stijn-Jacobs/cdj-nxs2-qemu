# SPDX-License-Identifier: GPL-2.0-or-later
"""A set log (set.jsonl) as a DAW needs it: what each deck played as straight
pieces, the set's tempo, where each piece sits in beats, and the controls.

One JSON object a line, sorted by time: "t" seconds into the set, "deck" 1-4
(0 the mixer and the whole set), "event", "value". SETLOG.md has the events.
"""
import bisect
import copy
import json
import os
import re

import effects as own_effects
import lengths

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
SHORT_DRIFT_S = 0.025   # the same for a clip under SHORT_CLIP_S; a tap has no limit, it is over at once
SHORT_CLIP_S = 6.0
STAMP_S = 0.008         # how far the two ends of a run may be off, so how much a short run says about tempo
SHORT_S = 0.05          # pieces shorter than this are nothing to hear
PROJECT_BPM = 120.0     # for a set with no analysed tempo at all
BEAT_GAINS = ("trim", "fader", "xfader_gain")
EQ = ("eq_low", "eq_mid", "eq_high")
COLOR_REST = 0.02       # a SOUND COLOR FX knob this near its middle does nothing
EFFECT_KNOBS = ("color", "color_fx", "color_parameter", "beatfx")
NOT_EXPORTED = ("color", "color_fx", "beatfx")
EFFECTS = ("recorded", "daw", "none")   # what a project can do with them


def read(path):
    with open(path, encoding="utf-8") as f:
        return sorted((json.loads(line) for line in f if line.strip()), key=lambda row: row["t"])


def daw(name):
    """What a DAW has and how it counts: daw/<name>.json."""
    with open(os.path.join(HERE, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def mixer_of(player):
    """The mixer line of a player by its name on the unit, for a log from before it had
    that line; {} when it is not known."""
    path = os.path.join(HERE, "..", re.sub(r"\W", "", player).lower(), "record.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("mixer") or {}


class Load:
    """One track on one deck, and the straight runs it played."""

    def __init__(self, deck, value):
        self.deck = deck
        self.file = value["file"]
        self.title = value.get("title") or os.path.splitext(os.path.basename(self.file))[0]
        self.bpm = value.get("bpm") or 0.0
        self.duration = value.get("duration") or 0.0
        self.beats = value.get("beats") or []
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


class Set:
    def __init__(self, rows):
        self.loads, self.audio, self.controls, self.skipped = [], [], {}, set()
        self.knobs = {}         # controls the same way, of what an effect hears
        self.marks = []         # [t] of TRACK MARK
        self.cues = []          # [(t, deck, number)] of a hot cue that was played
        self.effects = []       # the "audio" lines of role "effects": what an effect worked on, as heard
        self.unheard = 0        # taps on CUE that are left out
        self.mixer, player = None, ""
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
            elif event in EFFECT_KNOBS:
                self.knobs.setdefault((deck, event), []).append((t, value))
            if event == "color" and abs(value) < COLOR_REST:
                pass
            elif event in NOT_EXPORTED and value not in (0, None, False) and not (
                    isinstance(value, dict) and not value.get("on")):
                self.skipped.add(event)
        known = mixer_of(player)
        self.mixer = known if self.mixer is None else dict(self.mixer, own_effects=known.get("own_effects"))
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
    the DAW stores for each knob's, low, mid, high. A player's mixer line has them for the DAWs
    they were fitted in; any other mixer gets the DAW's plain ones."""

    def __init__(self, mixer, daw, plain, share=1):
        laws = mixer.get("eq") or {}
        fitted = laws.get(daw)
        self.fitted = bool(fitted)
        self.bands = fitted["bands"] if fitted else plain
        self.knob_db = laws["knob_db"] if fitted else None
        self.set_db = fitted["set_db"] if fitted else None
        self.share = share      # how many bands add up to the knob

    def gain(self, band, db):
        """What each band of a knob is set to for what the player logs, in dB. A boost was not
        measured on any player: the bands take equal parts of it."""
        if db >= 0 or not self.fitted:
            return db / self.share
        (half, full), (at_half, at_full) = self.knob_db, self.set_db[band]
        if db >= half:
            return at_half * db / half
        return at_half + (at_full - at_half) * min(1.0, (db - half) / (full - half))

    def beyond(self, changes):
        """Whether a knob was turned further down than its bands were fitted for."""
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
        downbeat = next((s for beat, s in first.beats if beat == 1), None)
        run = first.runs[0][1]
        if downbeat is None:
            return
        speed = (run[-1][1] - run[0][1]) / (run[-1][0] - run[0][0])
        if speed > 0:
            at = self.beat(run[0][0] + (downbeat - run[0][1]) / speed)
            self.lead = -at % 4 if min(-at % 4, at % 4) > 0.02 else 0.0


class Piece:
    """A stretch of a track that plays at one speed: one clip."""

    def __init__(self, load, keylock, beat0, beat1, s0, s1):
        self.load, self.keylock = load, keylock
        self.beat0, self.beat1, self.s0, self.s1 = beat0, beat1, s0, s1

    @property
    def per_beat(self):
        """Seconds of the track a beat of the project plays."""
        return (self.s1 - self.s0) / (self.beat1 - self.beat0)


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
        out += [Piece(load, keylock, b0, b1, s0, s1) for b0, s0, b1, s1 in lines(points)
                if b1 > b0 and s1 > s0]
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


def limit(seconds):
    """How far a clip that long may run off."""
    return float("inf") if seconds < TAP_S else SHORT_DRIFT_S if seconds < SHORT_CLIP_S else DRIFT_S


def clips(parts, own):
    """The clips of the pieces of one file, at as few speeds as can be: the file's own speed (`own`,
    None where the tempo moves) before any other, then one that a longer clip has already."""
    speeds, chosen = [own] if own else [], {}
    for piece in sorted(parts, key=lambda p: p.s0 - p.s1):
        seconds = piece.s1 - piece.s0

        def off(speed, piece=piece, seconds=seconds):
            return abs(speed.per_beat / piece.per_beat - 1) * seconds
        fits = [s for s in speeds if off(s) < limit(seconds) and
                (seconds < TAP_S or s.own or s.keylock == piece.keylock)]
        if own in fits and off(own) < DRIFT_S:
            chosen[piece] = own
        elif fits:
            chosen[piece] = min(fits, key=off)
        else:
            chosen[piece] = Speed(piece.per_beat, piece.keylock)
            speeds.append(chosen[piece])
    out = []
    for piece in sorted(parts, key=lambda p: p.beat0):
        last = out[-1] if out else None
        if (last and last.load is piece.load and last.speed is chosen[piece] and abs(last.beat1 - piece.beat0) < 1e-3 and
                abs(last.at(piece.beat0) - piece.s0) < DRIFT_S and abs(last.at(piece.beat1) - piece.s1) < DRIFT_S):
            last.beat1 = piece.beat1
        else:
            out.append(Clip(piece, chosen[piece]))
    return out


class Arranged:
    """A set folder on the project's time line."""

    def __init__(self, folder, follow_tempo=False, effects="recorded", plugins=()):
        """`plugins` are what the DAW has for effects of its own (daw/effects.py)."""
        self.folder = os.path.abspath(folder)
        self.set = Set(read(os.path.join(self.folder, LOG)))
        if not self.set.loads:
            raise ValueError("no deck plays anything in %s" % LOG)
        self.tempo = Tempo(self.set.loads, follow_tempo)
        self.tempo.align(self.set.loads)
        self.clips = []
        for deck, file in dict.fromkeys((load.deck, load.file) for load in self.set.loads):
            parts = [p for load in self.set.loads if (load.deck, load.file) == (deck, file)
                     for p in pieces(load, self.tempo)]
            own = Speed(60 / self.tempo.steps[0][1], False, own=True) if len(self.tempo.steps) == 1 else None
            self.clips += clips(parts, own)
        self.end = max(run[-1][0] for load in self.set.loads for _, run in load.runs)
        self.dry = []           # the clips an effect worked on, to be heard only without it
        self.own = {}           # {deck: {effect: what makes it}}, of the DAW's own
        self.kept = []          # why the DAW did not make the others, a line for each piece
        if effects == "none":
            self.set.effects = []
        elif effects == "daw":
            self._own_effects(own_effects.own(self.set.mixer, plugins))
        self._replace()

    def _own_effects(self, can):
        """Leaves the recorded sound out where the DAW can make all that worked on a deck."""
        def why_not(name, piece):
            """Why the DAW does not make this effect here: another effect may have the name too."""
            worked = {}
            for source in ("color_fx", "beat_fx"):
                knobs = own_effects.Knobs(self.set.knobs, piece["deck"], name, dict(can.get(name) or {}, knobs=source),
                                          self.set.nearest)
                ons = [on for on, off in knobs.spans(self.end) if on < piece["end"] and off > piece["begin"]]
                if ons:
                    worked[source] = [knobs.unsure(on) for on in ons]
            if not worked and every and name not in every:
                return "%s is the deck moved by hand" % name
            if name not in can or set(worked) != {can[name]["knobs"]}:
                return "the DAW has no effect that comes close to %s" % name
            return next(filter(None, worked[can[name]["knobs"]]), "")

        every = [name for kinds in (self.set.mixer.get("effects") or {}).values() for name in kinds]
        recorded = []
        for piece in self.set.effects:
            names = piece.get("names") or []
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
                self.own.setdefault(piece["deck"], {}).update((name, can[name]) for name in names)
            else:
                recorded.append(piece)
        self.set.effects = recorded

    def edge(self, beat):
        """Where a clip that is to begin at `beat` begins in the project, never before it."""
        return beat

    def _replace(self):
        """Takes out of the clips what is there as recorded."""
        for piece in self.set.effects:
            for edge in ("begin", "end"):
                piece[edge] = self.tempo.time(self.edge(self.tempo.beat(piece[edge])))
        spans = [(p["deck"], self.tempo.beat(p["begin"]), self.tempo.beat(p["end"])) for p in self.set.effects]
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

    def markers(self):
        """[(t, name)]"""
        return [(t, "Mark %d" % (i + 1)) for i, t in enumerate(self.set.marks)] + [
            (t, "Deck %d hot cue %d" % (deck, number)) for t, deck, number in self.set.cues]

    def transitions(self):
        """The set times where the number of decks playing changes."""
        heard = {}
        for clip in self.clips + self.dry:
            lo, hi = heard.get(clip.load, (clip.beat0, clip.beat1))
            heard[clip.load] = (min(lo, clip.beat0), max(hi, clip.beat1))
        return [self.tempo.time(round(edge / 4) * 4) for span in heard.values() for edge in span]

    def left_out(self):
        """What the log has and the project has not, a line each."""
        out = []
        if self.set.unheard:
            out.append("left out: %d short plays with the deck's fader closed (CUE before the mix)" % self.set.unheard)
        names = {}
        for piece in self.set.effects:
            names.setdefault(piece["deck"], {}).update(dict.fromkeys(piece.get("names") or ["an effect"]))
        out += self.kept
        for deck, used in sorted(names.items()) if not self.kept else ():
            out.append("%s, as recorded: %s" % ("deck %d" % deck if deck else "the whole set", ", ".join(used)))
        for deck, used in sorted(self.own.items()):
            out.append("deck %d, made by the project's own effects: %s" % (deck, ", ".join(used)))
        if self.set.skipped and not names and not self.own:
            out.append("not in the project (they are in the recording): " + ", ".join(sorted(self.set.skipped)))
        return out


def clock(t):
    return "%d:%02d" % divmod(int(t), 60)


def wav_seconds(path):
    return lengths.seconds(path)

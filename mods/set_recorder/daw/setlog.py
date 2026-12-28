# SPDX-License-Identifier: GPL-2.0-or-later
"""A set log (set.jsonl) as a DAW needs it: what each deck played as straight
pieces, the set's tempo, where each piece sits in beats, and the controls.

One JSON object a line, sorted by time: "t" seconds into the set, "deck" 1-4
(0 the mixer and the whole set), "event", "value". README.md has the events.
"""
import json
import os
import wave

LOG = "set.jsonl"
FIT_S = 0.008           # a deck position this far off a straight line starts a new piece
LOST_S = 0.25           # a position this far from where the deck was going is an unlogged jump
BPM_STEP = 0.05         # a tempo change smaller than this is none
STAMP_S = 0.008         # how far the two ends of a run may be off, so how much a short run says about tempo
SHORT_S = 0.05          # pieces shorter than this are nothing to hear
PROJECT_BPM = 120.0     # for a set with no analysed tempo at all
BEAT_GAINS = ("trim", "fader", "xfader_gain")
EQ = ("eq_low", "eq_mid", "eq_high")
EQ_KNOB_DB = (-4.26, -26.38)     # what the XDJ-RX3 logs for an EQ knob at half and at full down
COLOR_REST = 0.02       # a SOUND COLOR FX knob this near its middle does nothing
NOT_EXPORTED = ("color", "color_fx", "beatfx")


def read(path):
    with open(path, encoding="utf-8") as f:
        return sorted((json.loads(line) for line in f if line.strip()), key=lambda row: row["t"])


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
        self.marks = []         # [t] of TRACK MARK
        current, keylock = {}, {}
        for row in rows:
            t, deck, event, value = row["t"], row["deck"], row["event"], row.get("value")
            load = current.get(deck)
            if event == "mark":
                self.marks.append(t)
            elif event == "audio":
                self.audio.append(dict(value, deck=deck))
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
            elif event in BEAT_GAINS or event in EQ or event == "master":
                self.controls.setdefault((deck, event), []).append((t, value))
            elif event == "color" and abs(value) < COLOR_REST:
                pass
            elif event in NOT_EXPORTED and value not in (0, None, False) and not (
                    isinstance(value, dict) and not value.get("on")):
                self.skipped.add(event)
        for load in self.loads:
            load.runs = [(lock, run) for lock, run in load.runs
                         if len(run) > 1 and run[-1][0] - run[0][0] >= SHORT_S]
        self.loads = [load for load in self.loads if load.runs]
        for load in self.loads:
            if not load.duration:
                load.duration = max(at for _, run in load.runs for _, at in run)
        self._start_at_the_first_track()

    def _start_at_the_first_track(self):
        """Count time from the first sound of a deck: a recording starts long before it."""
        if not self.loads:
            return
        skip = min(run[0][0] for load in self.loads for _, run in load.runs)
        for load in self.loads:
            load.runs = [(lock, [(t - skip, at) for t, at in run]) for lock, run in load.runs]
        self.controls = {key: [(t - skip, value) for t, value in changes] for key, changes in self.controls.items()}
        self.marks = [t - skip for t in self.marks]
        for audio in self.audio:
            audio["start"] = audio.get("start", 0.0) - skip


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


def cut(db, at_half, at_full):
    """What an equalizer is set to for an EQ knob turned down to `db`, from what it needs with
    the knob at half and at full down."""
    half, full = EQ_KNOB_DB
    if db >= half:
        return at_half * db / half
    return at_half + (at_full - at_half) * min(1.0, (db - half) / (full - half))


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
    """The set's tempo, that of the deck that has played longest, and the beat each moment is on."""

    def __init__(self, loads):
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
            if bpm <= 0:
                continue
            if self.steps[-1][1] is not None:
                bpm = same_beat(bpm, self.steps[-1][1])
            if self.steps[-1][1] is None:
                self.steps = [(0.0, bpm)]
            elif abs(self.steps[-1][1] - bpm) > max(BPM_STEP, bpm * STAMP_S / (t1 - t0)):
                self.steps.append((a, bpm))
        if self.steps[0][1] is None:
            self.steps = [(0.0, PROJECT_BPM)]
        self.lead = 0.0         # beats before the set starts, so that bars fall on bar lines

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


class Arranged:
    """A set folder on the project's time line."""

    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.set = Set(read(os.path.join(self.folder, LOG)))
        if not self.set.loads:
            raise ValueError("no deck plays anything in %s" % LOG)
        self.tempo = Tempo(self.set.loads)
        self.tempo.align(self.set.loads)
        self.pieces = [p for load in self.set.loads for p in pieces(load, self.tempo)]
        self.end = max(run[-1][0] for load in self.set.loads for _, run in load.runs)

    def transitions(self):
        """The set times where the number of decks playing changes."""
        heard = {}
        for piece in self.pieces:
            lo, hi = heard.get(piece.load, (piece.beat0, piece.beat1))
            heard[piece.load] = (min(lo, piece.beat0), max(hi, piece.beat1))
        return [self.tempo.time(round(edge / 4) * 4) for span in heard.values() for edge in span]


def wav_seconds(path):
    with wave.open(path) as w:
        return w.getnframes() / w.getframerate()

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write a recorded set as an FL Studio project.

    python daw/set2flp.py <set folder> [out.flp] [--full-paths]

The set folder holds set.jsonl and the sound it names: the tracks, the
recorded master and, from a player that gives them, the unmixed decks. The
project goes beside them and names them from there, so the folder can be moved.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import flp  # noqa: E402
import mp3  # noqa: E402
import setlog  # noqa: E402

LOG = "set.jsonl"
COLORS = {1: 0xE08F5A, 2: 0xF0A040, 3: 0x70C060, 4: 0xC080C0, 0: 0x909090}     # 0xBBGGRR
TEMPO_COLOR = 0x3060C0
# Each deck's chain of inserts into the master: trim and EQ, fader, crossfader, then one bus
# for MASTER, which the recorded sound goes past.
FADER_INSERT, XFADER_INSERT, BUS_INSERT = 4, 8, 13
NAMES = {"trim": "trim", "fader": "fader", "xfader_gain": "crossfader", "eq_low": "EQ low",
         "eq_mid": "EQ mid", "eq_high": "EQ high", "master": "Master"}
# A deck's EQ knob is one band of the same kind on each of two inserts (trim + EQ, fader), both on
# one lane, so the lane stays one thing to draw. (frequency, width) of each as FL stores them, low,
# mid, high, fitted to the XDJ-RX3's EQ: white noise through FL gave the filters, a recording with
# one band held gave the player's cut at half and at full down (what it logs as EQ_KNOB_DB).
EQ_BANDS = (((6543, 40000), (12189, 35939)), ((28198, 21896), (28349, 5822)), ((52646, 26650), (38949, 22723)))
EQ_KNOB_DB = (-4.26, -26.38)
EQ_LANE_DB = ((-4.54, -10.84), (-2.82, -12.59), (-4.36, -12.26))      # what each of the two is set to there
DRIFT_S = 0.004         # a clip shares a channel if it ends this close to where its own speed would


def curve(changes, tempo, end, value_of):
    """[(beat, 0..1)] of a control that holds each value until the next one. Changes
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
    return setlog.fit(points, 0.003)


def eq_lane(band, db):
    """The gain of each of a knob's two FL bands for what the player logs. A boost adds up in the
    two, so each takes half; the player's own shape there is not measured."""
    if db >= 0:
        return db / 2
    (half, full), (at_half, at_full) = EQ_KNOB_DB, EQ_LANE_DB[band]
    if db >= half:
        return at_half * db / half
    return at_half + (at_full - at_half) * min(1.0, (db - half) / (full - half))


def moves(values):
    return max(values) - min(values) > 0.001


class Export:
    def __init__(self, folder, out, full_paths):
        self.folder, self.full_paths = os.path.abspath(folder), full_paths
        self.out = os.path.abspath(out)
        self.set = setlog.Set(setlog.read(os.path.join(self.folder, LOG)))
        if not self.set.loads:
            raise ValueError("no deck plays anything in %s" % LOG)
        self.tempo = setlog.Tempo(self.set.loads)
        self.tempo.align(self.set.loads)
        self.pieces = [p for load in self.set.loads for p in setlog.pieces(load, self.tempo)]
        self.end = max(run[-1][0] for load in self.set.loads for _, run in load.runs)
        self.end_tick = self.tick(self.tempo.beat(self.end))
        self.project = flp.Project(os.path.basename(self.folder), self.tempo.steps[0][1])
        self.notes = []

    @staticmethod
    def tick(beat):
        return round(beat * flp.PPQ)

    def path(self, name):
        """How the project names a file of the set folder."""
        full = os.path.join(self.folder, name)
        if not os.path.isfile(full):
            self.notes.append("missing: %s" % name)
        if len(full) > 259:
            self.notes.append("path too long for Windows programs, move the set to a shorter folder: %s" % full)
        if not self.full_paths:
            full = os.path.relpath(full, os.path.dirname(self.out))
        return full.replace("/", "\\")

    def run(self):
        self.add_tempo()
        offset = self.offset()
        for deck in sorted({load.deck for load in self.set.loads}):
            self.add_deck(deck, offset)
        self.add_master(offset)
        self.add_exact()
        for i, t in enumerate(self.set.marks):
            self.project.marker(self.tick(self.tempo.beat(max(0.0, t))), "Mark %d" % (i + 1))
        if self.set.skipped:
            self.notes.append("not in the project (hear the EXACT master): " + ", ".join(sorted(self.set.skipped)))
        self.project.save(self.out)
        return self.notes

    def add_tempo(self):
        track = self.project.track("Tempo", TEMPO_COLOR)
        points = [(0.0, flp.tempo_of(self.tempo.steps[0][1]))]
        for t, bpm in self.tempo.steps[1:]:
            beat = self.tempo.beat(t)
            points += [(beat, points[-1][1]), (beat, flp.tempo_of(bpm))]
        points.append((self.end_tick / flp.PPQ, points[-1][1]))
        self.project.automation("Tempo", [flp.TEMPO_TARGET], points, TEMPO_COLOR, track, self.end_tick)

    def offset(self):
        """What TRIM is turned down and MASTER up by, so that no insert has to go past its top."""
        over = max([1.0] + [v / flp.MAX_GAIN for (_, event), changes in self.set.controls.items()
                            if event == "trim" for _, v in changes])
        top = max([1.0] + [v for _, v in self.set.controls.get((0, "master"), [])]) * over
        if top > flp.MAX_GAIN:
            self.notes.append("MASTER and TRIM together go past the mixer's top: the loudest parts are lower")
        return over

    def add_control(self, inserts, deck, event, value_of, target, grouped=True):
        """A control of the log on some inserts: a knob at rest sets them, one that moved gets a lane.
        Returns the insert's starting value, 0..1."""
        changes = self.set.controls.get((deck, event))
        if not changes:
            return None
        values = [value_of(v) for _, v in changes]
        if moves(values):
            name = ("Deck %d %s" % (deck, NAMES[event])) if deck else NAMES[event]
            track = self.project.track(name, COLORS[deck], grouped=grouped)
            self.project.automation(name, [target(i) for i in inserts], curve(changes, self.tempo, self.end, value_of),
                                    COLORS[deck], track, self.end_tick)
        return values[0]

    def add_deck(self, deck, offset):
        project = self.project
        project.track("Deck %d" % deck, COLORS[deck])
        first = project.insert(deck, "Deck %d trim + EQ" % deck, COLORS[deck], to=FADER_INSERT + deck)
        fader = project.insert(FADER_INSERT + deck, "Deck %d fader" % deck, COLORS[deck], to=XFADER_INSERT + deck)
        cross = project.insert(XFADER_INSERT + deck, "Deck %d crossfader" % deck, COLORS[deck], to=BUS_INSERT)
        for load in sorted((l for l in self.set.loads if l.deck == deck), key=lambda l: l.runs[0][1][0][0]):
            self.add_track(load, deck)
        for insert, event in ((first, "trim"), (fader, "fader"), (cross, "xfader_gain")):
            number = {"trim": deck, "fader": FADER_INSERT + deck, "xfader_gain": XFADER_INSERT + deck}[event]
            scale = offset if event == "trim" else 1.0
            value = self.add_control((number,), deck, event, lambda g: flp.volume_of(g / scale), flp.volume_target)
            if value is not None:
                insert.volume = round(value * flp.VOLUME_MAX)
            elif event == "trim":
                insert.volume = round(flp.volume_of(1 / scale) * flp.VOLUME_MAX)
        for band, event in enumerate(setlog.EQ):
            value = self.add_control((deck, FADER_INSERT + deck), deck, event,
                                     lambda db: flp.eq_of(eq_lane(band, db)), lambda i: flp.eq_target(i, band))
            if value is None:
                continue
            for insert, (hz, width) in zip((first, fader), EQ_BANDS[band]):
                insert.eq[band] = round((value - 0.5) * 3600)
                insert.eq_freq[band], insert.eq_q[band] = hz, width
            if any(v < EQ_KNOB_DB[1] - 0.1 for _, v in self.set.controls[(deck, event)]):
                self.notes.append("deck %d %s is cut deeper than the project goes" % (deck, NAMES[event]))

    def add_track(self, load, deck):
        project = self.project
        track = project.track(load.title, COLORS[deck], grouped=True)
        channels = []       # (units, mode, channel)
        seconds, lead = self.file_times(load)
        for piece in (p for p in self.pieces if p.load is load):
            # The whole file in beats of the project, at this piece's speed.
            units = round(seconds / piece.per_beat * 192)
            mode = flp.STRETCH if piece.keylock else flp.RESAMPLE
            channel = next((c for u, m, c in channels
                            if m == mode and abs(u / units - 1) * (piece.s1 - piece.s0) < DRIFT_S), None)
            if channel is None:
                channel = project.sample(load.title, self.path(load.file), COLORS[deck], units, mode, deck)
                channels.append((units, mode, channel))
            self.add_clip(channel, track, piece.beat0, piece.beat1, piece.s0 + lead, piece.per_beat)

    def file_times(self, load):
        """The length of a loaded track's file as FL will read it, and how far FL's time
        in it is ahead of the player's."""
        full = os.path.join(self.folder, load.file)
        if full.lower().endswith(".mp3") and os.path.isfile(full):
            return mp3.seconds(full) or load.duration, mp3.lead(full)
        return load.duration, 0.0

    def add_clip(self, channel, track, beat0, beat1, at, per_beat):
        """A clip from beat0 to beat1 whose file is at `at` seconds on beat0. Clips start on
        whole ticks, several milliseconds apart, so the offset into the file makes up the rest."""
        tick, last = self.tick(beat0), self.tick(beat1)
        start = max(0.0, at + (tick / flp.PPQ - beat0) * per_beat)
        end = start + (last - tick) / flp.PPQ * per_beat
        self.project.clip(channel, track, tick, last - tick, start * 1000, end * 1000)

    def add_master(self, offset):
        bus = self.project.insert(BUS_INSERT, "MASTER", COLORS[0])
        if not self.set.controls.get((0, "master")):
            bus.volume = round(flp.volume_of(offset) * flp.VOLUME_MAX)
            return
        value = self.add_control((BUS_INSERT,), 0, "master", lambda g: flp.volume_of(g * offset),
                                 flp.volume_target, grouped=False)
        bus.volume = round(value * flp.VOLUME_MAX)

    def transitions(self):
        """The set times where the number of decks playing changes."""
        heard = {}
        for piece in self.pieces:
            lo, hi = heard.get(piece.load, (piece.beat0, piece.beat1))
            heard[piece.load] = (min(lo, piece.beat0), max(hi, piece.beat1))
        return [self.tempo.time(round(edge / 4) * 4) for span in heard.values() for edge in span]

    def add_exact(self):
        """The recorded sound as it was, muted: the master cut at the transitions, on bar lines.

        FL measures an unstretched clip at the tempo the project opens with and, saving,
        shortens or lengthens it to that. So a clip in another tempo is stretched to it, which
        plays it at its own speed, and clips are cut where the tempo changes."""
        first = True
        for audio in sorted(self.set.audio, key=lambda a: a["deck"]):
            master = audio["role"] == "master"
            name = "EXACT master" if master else "EXACT deck %d" % audio["deck"]
            track = self.project.track(name, COLORS[0], muted=True, grouped=not first)
            first = False
            start = audio.get("start", 0.0)
            seconds = setlog.wav_seconds(os.path.join(self.folder, audio["file"]))
            end = start + seconds
            first_t = max(0.0, start)
            cuts = [t for t in self.transitions() if first_t + 0.5 < t < end - 0.5] if master else []
            cuts += [t for t, _ in self.tempo.steps if first_t < t < end]
            times = sorted({round(t, 4) for t in [first_t, end] + cuts})
            channels = {}       # units: channel
            for a, b in zip(times, times[1:]):
                b0, b1 = self.tempo.beat(a), self.tempo.beat(b)
                per_beat = (b - a) / (b1 - b0)
                units = round(seconds / per_beat * 192)
                units = next((u for u in channels if u and abs(u / units - 1) * (b - a) < DRIFT_S), units)
                if abs(per_beat * self.tempo.steps[0][1] / 60 - 1) < 1e-6:
                    units = 0       # the opening tempo: unstretched, sample for sample
                if units not in channels:
                    channels[units] = self.project.sample(name, self.path(audio["file"]), COLORS[0], units)
                self.add_clip(channels[units], track, b0, b1, a - start, per_beat)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the set folder, with " + LOG)
    parser.add_argument("out", nargs="?", help="the project to write (default: <folder>/<folder name>.flp)")
    parser.add_argument("--full-paths", action="store_true", help="name the sound files by their full path")
    args = parser.parse_args(argv)
    folder = os.path.abspath(args.folder)
    out = args.out or os.path.join(folder, os.path.basename(folder) + ".flp")
    try:
        notes = Export(folder, out, args.full_paths).run()
    except (OSError, ValueError, KeyError) as e:
        sys.exit("set2flp: %s" % e)
    for note in notes:
        print(note)
    print(out)


if __name__ == "__main__":
    main()

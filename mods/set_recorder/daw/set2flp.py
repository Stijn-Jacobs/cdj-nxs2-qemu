#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write a recorded set as an FL Studio project.

    python daw/set2flp.py <set folder> [out.flp] [--follow-tempo] [--effects recorded|daw|similar|none] [--full-paths]

The set folder holds set.jsonl and the sound it names: the tracks, the
recorded master and, from a player that gives them, the unmixed decks. The
project goes beside them and names them from there, so the folder can be moved.
"""
import argparse
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import effects as own_effects  # noqa: E402
import flp  # noqa: E402
import lengths  # noqa: E402
import mp3  # noqa: E402
import setlog  # noqa: E402

COLORS = {1: 0xE08F5A, 2: 0xF0A040, 3: 0x70C060, 4: 0xC080C0, 0: 0x909090}     # 0xBBGGRR
TEMPO_COLOR = 0x3060C0
# Each deck's chain of inserts into the master: trim and EQ, fader, crossfader, then one bus
# for MASTER, which the recorded sound goes past. The recorded effects have been through a deck's
# fader and crossfader, not through MASTER.
FADER_INSERT, XFADER_INSERT, BUS_INSERT, EFFECTS_INSERT = 4, 8, 13, 14
NAMES = {"trim": "trim", "fader": "fader", "xfader_gain": "crossfader", "eq_low": "EQ low",
         "eq_mid": "EQ mid", "eq_high": "EQ high", "master": "Master"}
OWN_INSERTS = 15        # the first insert of the effects FL makes itself, one each
KNOB_FIT = 0.0005       # how far a lane of theirs may be off, of its whole travel
PLUGINS = flp.FL["plugins"]
DRIFT_S = 0.004         # a clip shares a channel if it ends this close to where its own speed would


class Bend:
    """A lane that goes `down` below a control's middle at its bottom and `up` above it at its top."""

    def __init__(self, down, up):
        self.down, self.up = down, up
        self.formula = "%s(0.5+(Input-0.5)*%.9f,0.5+(Input-0.5)*%.9f)" % ("Min" if down > up else "Max", 2 * down, 2 * up)

    def lane(self, points):
        """The points a lane has to have to give these."""
        out = []
        for beat, value in points:
            if out and (value - 0.5) * (last[1] - 0.5) < 0:
                out.append((last[0] + (beat - last[0]) * (0.5 - last[1]) / (value - last[1]), 0.5))
            out.append((beat, min(1.0, max(0.0, 0.5 + (value - 0.5) / (2 * (self.up if value > 0.5 else self.down))))))
            last = beat, value
        return out


class Export(setlog.Arranged):
    def __init__(self, folder, out, full_paths=False, follow_tempo=False, effects="recorded"):
        super().__init__(folder, follow_tempo, effects, flp.FL)
        self.full_paths, self.out = full_paths, os.path.abspath(out)
        self.end_tick = self.tick(self.tempo.beat(self.end))
        # A deck's EQ knob is one band of the same kind on each of two inserts (trim + EQ, fader),
        # both on one lane, so the lane stays one thing to draw.
        self.eq = self.fitted_eq("flstudio", share=2)
        self.tops = {"fader": 1.0, "xfader_gain": 1.0, **self.set.mixer.get("top", {})}
        self.project = flp.Project(os.path.basename(self.folder), self.tempo.steps[0][1])
        self.channels = {}      # the sampler channel of each setlog.Speed
        self.notes = []

    @staticmethod
    def tick(beat):
        return round(beat * flp.PPQ)

    def edge(self, beat):
        """Clips start on whole ticks."""
        return math.ceil(beat * flp.PPQ - 0.001) / flp.PPQ

    def path(self, name):
        """How the project names a file of the set folder."""
        full = os.path.join(self.folder, name)
        if not os.path.isfile(full):
            self.notes.append("missing: %s" % name)
        if len(full) > 259:
            self.notes.append("path too long for Windows programs, move the set to a shorter folder: %s" % full)
        if not self.full_paths:
            full = setlog.path_from(full, self.out)
        return full.replace("/", "\\")

    def run(self):
        if len(self.tempo.steps) > 1:
            self.add_tempo()
        offset = self.offset()
        for deck in sorted({load.deck for load in self.set.loads}):
            self.add_deck(deck, offset)
        self.add_master(offset)
        self.add_effects(offset)
        self.add_exact()
        for t, name in self.markers():
            self.project.marker(self.tick(self.tempo.beat(max(0.0, t))), name)
        self.notes += self.left_out()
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
        trims = [[v for _, v in changes] for (_, event), changes in self.set.controls.items() if event == "trim"]
        over = max([1.0] + [v / flp.MAX_GAIN for values in trims for v in values])
        master = max([1.0] + [v for _, v in self.set.controls.get((0, "master"), [])])
        whole = self.tops.get("trim", 0) / flp.MAX_GAIN
        if whole > over and max(master, self.tops.get("master", 0)) * whole <= flp.MAX_GAIN and any(map(setlog.moves, trims)):
            over = whole        # room for all of the knob's travel on its lane
        top = master * over
        if top > flp.MAX_GAIN:
            self.notes.append("MASTER and TRIM together go past the mixer's top: the loudest parts are lower")
        return over

    def add_control(self, inserts, deck, event, value_of, target, grouped=True, bend=None):
        """A control of the log on some inserts: a knob at rest sets them, one that moved gets a lane,
        whose top is the control's own. Returns the insert's starting value, 0..1."""
        changes = self.set.controls.get((deck, event))
        if not changes:
            return None
        values = [value_of(v) for _, v in changes]
        if setlog.moves(values):
            name = ("Deck %d %s" % (deck, NAMES[event])) if deck else NAMES[event]
            track = self.project.track(name, COLORS[deck], grouped=grouped)
            points = setlog.curve(changes, self.tempo, self.end, value_of)
            top = max(value_of(self.tops[event]), *values) if event in self.tops and not bend else 1.0
            self.project.automation(name, [target(i) for i in inserts], bend.lane(points) if bend else points,
                                    COLORS[deck], track, self.end_tick, top, bend and bend.formula)
        return values[0]

    def add_deck(self, deck, offset):
        project = self.project
        project.track("Deck %d" % deck, COLORS[deck])
        first = project.insert(deck, "Deck %d trim + EQ" % deck, COLORS[deck],
                               to=self.add_own(deck, "before_fader", FADER_INSERT + deck))
        fader = project.insert(FADER_INSERT + deck, "Deck %d fader" % deck, COLORS[deck], to=XFADER_INSERT + deck)
        cross = project.insert(XFADER_INSERT + deck, "Deck %d crossfader" % deck, COLORS[deck],
                               to=self.add_own(deck, "after_fader", BUS_INSERT))
        for load in sorted((l for l in self.set.loads if l.deck == deck), key=lambda l: l.runs[0][1][0][0]):
            self.add_track(load, deck)
        dry = [clip for clip in self.dry if clip.load.deck == deck]
        if dry:
            track = project.track("Deck %d without effects" % deck, COLORS[deck], muted=True, grouped=True)
            for load in dict.fromkeys(clip.load for clip in dry):
                self.add_clips(load, deck, track, dry)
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
                                     lambda db: flp.eq_of(self.eq.gain(band, db)), lambda i: flp.eq_target(i, band),
                                     bend=self.eq_bend(band))
            if value is None:
                continue
            for insert, (hz, width) in zip((first, fader), self.eq.bands[band]):
                insert.eq[band] = round((value - 0.5) * 3600)
                insert.eq_freq[band], insert.eq_q[band] = hz, width

    def eq_bend(self, band):
        """An EQ lane has the knob's own ends at its bottom and its top and 0 dB in the middle. None
        where the knob's top is not known: the lane is then FL's whole band."""
        ends = self.eq.ends(band)
        return Bend(*(abs(flp.eq_of(db) - 0.5) for db in ends)) if ends else None

    def add_own(self, deck, place, to):
        """The effects of a deck that FL makes itself, each in an insert of its own or in one for each of its
        parts, one into the next and the last into insert `to`. Returns where the deck goes in."""
        for key, spec in reversed(self.own.get(deck, {}).items()):
            if spec["place"] != place:
                continue
            numbers = {}
            for part in own_effects.towards(spec):
                numbers[part.get("part")] = self.add_plugin(deck, key, part, numbers[part["to"]] if "to" in part else to)
            fed = {part.get("to") for part in own_effects.parts(spec)}
            to = [number for part, number in numbers.items() if part not in fed - {None}]
        return to

    def add_plugin(self, deck, key, spec, to):
        name = " ".join(filter(None, (key[1], spec.get("part"))))
        number = next(n for n in range(OWN_INSERTS, flp.INSERTS - 1) if n not in self.project.inserts)
        plugin = PLUGINS[spec["block"]]
        insert = self.project.insert(number, "Deck %d %s" % (deck, name), COLORS[deck], to=to)
        state = list(plugin.get("values", ()))
        lanes = own_effects.lanes(spec, plugin, self.knobs_of(deck, key, spec), self.tempo, self.end)
        for knob, lane in lanes.items():
            law = plugin["knobs"].get(knob)
            if law:
                targets = [flp.knob_target(number, n) for n in law["lane"]]
                for at in law["at"]:
                    state[at] = own_effects.off_lane(law, lane[0][1])
            elif knob == "mix":
                targets = [flp.mix_target(number)]
                insert.mix = round(lane[0][1] * flp.MIX_MAX)
            else:
                lane, targets = [(t, flp.volume_of(v)) for t, v in lane], [flp.volume_target(number)]
                insert.volume = round(lane[0][1] * flp.VOLUME_MAX)
            if setlog.moves([v for _, v in lane]):
                label = "Deck %d %s %s" % (deck, name, knob)
                self.project.automation(label, targets,
                                        setlog.fit([(0.0, lane[0][1])] + [(self.tempo.beat(t), v) for t, v in lane],
                                                   KNOB_FIT),
                                        COLORS[deck], self.project.track(label, COLORS[deck], grouped=True), self.end_tick)
        if "state" in plugin:
            insert.plugin = plugin["name"], struct.pack(plugin["state"], *state)
        return number

    def add_track(self, load, deck):
        track = self.project.track(load.title, COLORS[deck], grouped=True)
        for sound in [load] + [move for move in self.turned if move.of is load]:
            self.add_clips(sound, deck, track, self.clips)

    def add_clips(self, load, deck, track, clips):
        seconds, lead = self.file_times(load)
        for clip in (c for c in clips if c.load is load):
            speed = clip.speed
            if speed not in self.channels:
                # The whole file in beats of the project, at this speed.
                units = 0 if speed.own else round(seconds / speed.per_beat * 192)
                mode = flp.STRETCH if speed.keylock else flp.RESAMPLE
                self.channels[speed] = self.project.sample(load.title, self.path(load.file), COLORS[deck], units, mode, deck)
            self.add_clip(self.channels[speed], track, clip.beat0, clip.beat1, clip.s0 + lead, speed.per_beat)

    def file_times(self, load):
        """The length of a loaded track's file as FL will read it, and how far FL's time
        in it is ahead of the player's."""
        full = os.path.join(self.folder, load.file)
        lead = mp3.lead(full) if full.lower().endswith(".mp3") and os.path.isfile(full) else 0.0
        return lengths.seconds(full) or load.duration, lead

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

    def add_effects(self, offset):
        """What an effect worked on, as it was heard, in the place of the clips there."""
        if any(piece["deck"] or piece.get("before_master") for piece in self.set.effects):
            self.project.insert(EFFECTS_INSERT, "effects, as recorded", COLORS[0],
                                to=BUS_INSERT).volume = round(flp.volume_of(1 / offset) * flp.VOLUME_MAX)
        channels = {}
        for deck in sorted({piece["deck"] for piece in self.set.effects}):
            track = self.project.track("Deck %d effects" % deck if deck else "Effects on MASTER", COLORS[deck])
            for piece in (p for p in self.set.effects if p["deck"] == deck):
                name = " + ".join(piece.get("names") or ["effect"]) + " (recorded)"
                cuts = [t for t, _ in self.tempo.steps if piece["begin"] < t < piece["end"]]
                self.add_sound(name, piece, track, [piece["begin"], piece["end"]] + cuts,
                               channels.setdefault(piece["file"], {}), COLORS[deck],
                               EFFECTS_INSERT if deck or piece.get("before_master") else 0)

    def add_exact(self):
        """The recorded sound as it was, muted: the master cut at the transitions, on bar lines.

        FL measures an unstretched clip at the tempo the project opens with and, saving,
        shortens or lengthens it to that. So a clip in another tempo is stretched to it, which
        plays it at its own speed, and clips are cut where the tempo changes."""
        first = True
        for audio in sorted(self.set.audio, key=lambda a: a["deck"]):
            master = audio["role"] == "master"
            name = setlog.RECORDING % ("" if master else " deck %d" % audio["deck"])
            track = self.project.track(name, COLORS[0], muted=True, grouped=not first)
            first = False
            start = audio.get("start", 0.0)
            seconds = setlog.wav_seconds(os.path.join(self.folder, audio["file"]))
            end = start + seconds
            first_t = max(0.0, start)
            cuts = [t for t in self.transitions() if first_t + 0.5 < t < end - 0.5] if master else []
            cuts += [t for t, _ in self.tempo.steps if first_t < t < end]
            self.add_sound(name, audio, track, [first_t, end] + cuts, {}, COLORS[0], 0)

    def add_sound(self, name, audio, track, times, channels, color, insert):
        """Recorded sound at its own speed, cut at `times`. `channels` are the file's so far, by their units."""
        seconds = setlog.wav_seconds(os.path.join(self.folder, audio["file"]))
        times = sorted({round(t, 4) for t in times})
        for a, b in zip(times, times[1:]):
            b0, b1 = self.tempo.beat(a), self.tempo.beat(b)
            per_beat = (b - a) / (b1 - b0)
            units = round(seconds / per_beat * 192)
            units = next((u for u in channels if u and abs(u / units - 1) * (b - a) < DRIFT_S), units)
            if abs(per_beat * self.tempo.steps[0][1] / 60 - 1) < 1e-6:
                units = 0       # the opening tempo: unstretched, sample for sample
            if units not in channels:
                channels[units] = self.project.sample(name, self.path(audio["file"]), color, units, insert=insert)
            self.add_clip(channels[units], track, b0, b1, a - audio.get("start", 0.0), per_beat)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the set folder, with " + setlog.LOG)
    parser.add_argument("out", nargs="?", help="the project to write (default: <folder>/<folder name>.flp)")
    parser.add_argument("--follow-tempo", action="store_true",
                        help="move the project's tempo with the DJ's (default: the one tempo held longest)")
    parser.add_argument("--effects", choices=setlog.EFFECTS, default="recorded",
                        help="what an effect worked on: as it was recorded (default; without a recording the DAW's own), by the DAW's own effects where they are the same (daw), also where they are only similar (similar), or the track without it (none)")
    parser.add_argument("--full-paths", action="store_true", help="name the sound files by their full path")
    args = parser.parse_args(argv)
    folder = os.path.abspath(args.folder)
    out = args.out or os.path.join(folder, os.path.basename(folder) + ".flp")
    try:
        notes = Export(folder, out, args.full_paths, args.follow_tempo, args.effects).run()
    except (OSError, ValueError, KeyError) as e:
        sys.exit("set2flp: %s" % e)
    for note in notes:
        print(note)
    print(out)


if __name__ == "__main__":
    main()

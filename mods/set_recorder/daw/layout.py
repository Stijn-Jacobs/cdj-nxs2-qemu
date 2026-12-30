# SPDX-License-Identifier: GPL-2.0-or-later
"""A set as tracks in groups, for a DAW that has both: each deck's clips on one track with TRIM
and the EQ, its fader and its crossfader as groups round it, MASTER round all decks, and the
recorded sound past it. A DAW's writer says how a track, a lane and a clip are written."""
import os

import lengths
import setlog

RECORDED_HZ = 44100     # what a player records in


class Layout(setlog.Arranged):
    """The writer gives `master`, the track that everything comes out of, and:

    new_track(name, into, group=, color=, muted=, volume=, bands=)  a track or a group that plays into
        another track; {"volume", "bands": what add_lane takes for its controls, ...}. `gain`= is given
        by a writer that has a lift(): a fixed gain before the volume
    add_lane(track, control, points, unit)  the [(beat, value)] of a control, "linear" or "decibel"
    new_clips(track)  what add_clip puts a track's clips into
    add_clip(clips, title, beat0, beat1, start, sound, warps, algorithm)  `start` is where in its
        content the clip begins: in beats with `warps`, [(beat, second)], in seconds without
    """

    def __init__(self, folder, daw, follow_tempo=False, effects="recorded"):
        self.daw, self.notes = setlog.daw(daw), []
        super().__init__(folder, follow_tempo, effects, self.daw)
        self.max_gain = self.daw["max_gain"]            # the top of a channel's volume
        self.eq_top = self.daw["eq_range_db"]
        self.eq = self.fitted_eq(daw, self.daw.get("eq_share", 1))
        # What each control lets through all the way open.
        self.tops = {"fader": 1.0, "xfader_gain": 1.0, **self.set.mixer.get("top", {})}

    def lift(self, top):
        """What a volume lane whose control gives at most `top` is drawn higher by, with that much less
        gain before it: 1 where a DAW has nothing to turn that down with."""
        return 1.0

    def own_around(self, deck, mix, over):
        """Where a deck goes in that the DAW's own effects work on after its fader."""
        return mix

    def own_on(self, deck, track, outer, over):
        """The DAW's own effects on a deck's track, and on the outermost of its groups."""

    def add_tracks(self):
        controls = self.set.controls
        # TRIM goes past a channel's top: it is turned down and MASTER up by as much.
        over = max([1.0] + [v / self.max_gain for (_, event), changes in controls.items() if event == "trim"
                            for _, v in changes])
        level = controls.get((0, "master"))
        mix = self.master
        if level or over > 1:
            # MASTER has a group of its own: the recorded sound goes past it.
            mix = self.add_group("MASTER", mix, 0, level or [(0.0, 1.0)], over, self.tops.get("master"))
        for deck in sorted({load.deck for load in self.set.loads}):
            self.add_deck(deck, mix, over)
        self.add_effects(mix, over)
        self.add_exact()

    def add_control(self, track, control, changes, value_of, unit, tolerance):
        """A lane for a control of the log that moved."""
        if setlog.moves([value_of(v) for _, v in changes]):
            self.add_lane(track, control, setlog.curve(changes, self.tempo, self.end, value_of, tolerance), unit)

    def add_volume(self, track, changes, scale=1.0):
        self.add_control(track, track["volume"], changes, lambda gain: min(gain * scale, self.max_gain), "linear", 0.003)

    def add_group(self, name, into, deck, changes, scale=1.0, top=None):
        """`top` is what the control lets through all the way open, where that is known: a lane has it at its top."""
        lift = self.lift(max([top] + [v for _, v in changes]) * scale) if top and setlog.moves([v for _, v in changes]) else 1.0
        group = self.new_track(name, into, group=True, color=deck, volume=changes[0][1] * scale * lift,
                               **({"gain": 1 / lift} if lift != 1 else {}))
        self.add_volume(group, changes, scale * lift)
        if max(v for _, v in changes) * scale > self.max_gain * 1.001:
            self.notes.append("%s goes past the top of a channel: the loudest parts are lower" % name)
        return group

    def edge(self, beat):
        """In the middle of a frame of the recording: at its beginning a rounded time could give a DAW the frame twice."""
        return self.tempo.beat(self.tempo.time(beat) + 0.5 / RECORDED_HZ)

    def add_deck(self, deck, mix, over):
        """Its clips on one track, with TRIM and the EQ; the fader and the crossfader are groups round it."""
        controls = {event: self.set.controls.get((deck, event)) for event in setlog.BEAT_GAINS + setlog.EQ}
        mix, outer = self.own_around(deck, mix, over), None
        for event, name in (("xfader_gain", "crossfader"), ("fader", "fader")):
            if controls[event] and any(abs(v - 1) > 0.001 for _, v in controls[event]):
                mix = self.add_group("Deck %d %s" % (deck, name), mix, deck, controls[event], top=self.tops[event])
                outer = outer or mix

        def gain(band, db):
            return max(-self.eq_top, min(self.eq.gain(band, db), self.eq_top))
        moved = [controls[event] or [(0.0, 0.0)] for event in setlog.EQ]
        bands = [gain(i, changes[0][1]) for i, changes in enumerate(moved)] if any(
            controls[event] for event in setlog.EQ) else ()
        trim = controls["trim"] or [(0.0, 1.0)]
        track = self.new_track("Deck %d" % deck, mix, color=deck, volume=trim[0][1] / over, bands=bands)
        self.add_pieces(track, [clip for clip in self.clips if clip.load.deck == deck])
        dry = [clip for clip in self.dry if clip.load.deck == deck]
        if dry:
            # A track of their own: not every DAW can mute one clip.
            self.add_pieces(self.new_track("Deck %d without effects" % deck, mix, color=deck, muted=True,
                                           volume=trim[0][1] / over), dry)
        self.add_volume(track, trim, 1 / over)
        for i, control in enumerate(track["bands"]):
            self.add_control(track, control, moved[i], lambda db: gain(i, db), "decibel", 0.1)
        self.own_on(deck, track, outer or track, over)

    def add_pieces(self, track, pieces):
        clips = self.new_clips(track)
        for piece in sorted(pieces, key=lambda p: p.beat0):
            self.add_piece(clips, piece)

    def add_piece(self, clips, piece):
        """A clip whose content is the whole file: in seconds at its own speed, else in beats of the
        project at the speed it was played at."""
        load = piece.load
        file = os.path.join(self.folder, load.file)
        seconds, rate, channels = lengths.read(file)
        seconds = seconds or load.duration
        per_beat, s0 = piece.speed.per_beat, piece.s0 + self.lead(file)
        late = max(0.0, -s0 / per_beat)
        sound = (load.file, seconds, rate, channels)
        if piece.speed.own:
            self.add_clip(clips, load.title, piece.beat0 + late, piece.beat1, s0 + late * per_beat, sound)
        else:
            self.add_clip(clips, load.title, piece.beat0 + late, piece.beat1, s0 / per_beat + late, sound,
                          [(0.0, 0.0), (seconds / per_beat, seconds)], "stretch" if piece.speed.keylock else "repitch")

    def lead(self, file):
        """The seconds the DAW's time in a file is ahead of the player's, where that is known."""
        return 0.0

    def full_path(self, name):
        """Of a sound of the set; a note when it is not there."""
        full = os.path.join(self.folder, name)
        note = "missing: %s" % name
        if not os.path.isfile(full) and note not in self.notes:
            self.notes.append(note)
        return full

    def add_effects(self, mix, over):
        """What an effect worked on, as it was heard: past the deck's own controls, and past
        MASTER when it worked on that."""
        for deck in sorted({piece["deck"] for piece in self.set.effects}):
            if deck:
                track = self.new_track("Deck %d effects" % deck, mix, color=deck, volume=1 / over)
            else:
                before = any(piece.get("before_master") for piece in self.set.effects if not piece["deck"])
                track = self.new_track("Effects on MASTER", mix if before else self.master,
                                       volume=1 / over if before else 1.0)
            clips = self.new_clips(track)
            for piece in (p for p in self.set.effects if p["deck"] == deck):
                seconds, rate, channels = lengths.read(os.path.join(self.folder, piece["file"]))
                self.add_sound(clips, " + ".join(piece.get("names") or ["effect"]) + " (recorded)", piece["start"],
                               piece["begin"], piece["end"], (piece["file"], seconds, rate, channels))

    def add_sound(self, clips, name, start, first, last, sound):
        """Recorded sound at its own speed from `first` to `last`; its file begins at `start`."""
        self.add_clip(clips, name, self.tempo.beat(first), self.tempo.beat(last), first - start, sound)

    def add_exact(self):
        """The recorded sound as it was, muted."""
        for audio in sorted(self.set.audio, key=lambda a: a["deck"]):
            name = setlog.RECORDING % ("" if audio["role"] == "master" else " deck %d" % audio["deck"])
            seconds, rate, channels = lengths.read(os.path.join(self.folder, audio["file"]))
            if not seconds:
                self.notes.append("not a sound file: %s" % audio["file"])
                continue
            start = audio.get("start", 0.0)
            self.add_sound(self.new_clips(self.new_track(name, self.master, muted=True)), name, start, max(0.0, start),
                           start + seconds, (audio["file"], seconds, rate, channels))

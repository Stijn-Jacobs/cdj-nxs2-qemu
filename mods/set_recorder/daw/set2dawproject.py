#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write a recorded set as a DAWproject, the open exchange format of several DAWs.

    python daw/set2dawproject.py <set folder> [out.dawproject] [--follow-tempo] [--effects recorded|daw|none] [--embed | --full-paths]

The set folder holds set.jsonl and the sound it names. The project goes beside
them and names them from there; --embed puts the sound into the project file.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lengths  # noqa: E402
import setlog  # noqa: E402

COLORS = {1: "#5a8fe0", 2: "#40a0f0", 3: "#60c070", 4: "#c080c0", 0: "#909090"}
DAW = setlog.daw("dawproject")
RECORDED_HZ = 44100     # what a player records in
MAX_GAIN = DAW["max_gain"]          # the top of a channel's volume
EQ_TOP_DB = DAW["eq_range_db"]


def number(value):
    return "%.9g" % value


class Export(setlog.Arranged):
    def __init__(self, folder, out, embed=False, full_paths=False, follow_tempo=False, effects="recorded"):
        super().__init__(folder, follow_tempo, effects)
        self.out, self.embed, self.full_paths = os.path.abspath(out), embed, full_paths
        self.notes, self.embedded, self.ids = [], {}, 0
        self.eq = setlog.Eq(self.set.mixer, "dawproject", DAW["eq_default"])     # one band for each EQ knob
        self.root = ET.Element("Project", version="1.0")
        ET.SubElement(self.root, "Application", name="CDJ emulator", version="1.0")
        transport = ET.SubElement(self.root, "Transport")
        self.tempo_id = self.parameter(transport, "Tempo", self.tempo.steps[0][1], "bpm", *DAW["bpm"])
        ET.SubElement(transport, "TimeSignature", numerator="4", denominator="4", id=self.id())
        self.structure = ET.SubElement(self.root, "Structure")
        self.arrangement = ET.SubElement(self.root, "Arrangement", id=self.id())
        self.lanes = ET.SubElement(self.arrangement, "Lanes", timeUnit="beats", id=self.id())
        # The one that everything comes out of is written last.
        self.master = self.new_track("Master", "audio", "master", None)

    def id(self):
        self.ids += 1
        return "id%d" % self.ids

    def parameter(self, parent, tag, value, unit, low, high):
        """A parameter and its id, for a lane that moves it."""
        name = self.id()
        ET.SubElement(parent, tag, id=name, name=tag, unit=unit, value=number(value), min=number(low), max=number(high))
        return name

    def new_track(self, name, content, role, destination, color=0, muted=False, volume=1.0, bands=()):
        """{"track", "channel": its ids, "volume", "bands": those of its controls, "element", "lanes"}."""
        track = ET.Element("Track", id=self.id(), name=name, color=COLORS[color], contentType=content, loaded="true")
        channel = ET.SubElement(track, "Channel", id=self.id(), role=role, audioChannels="2", solo="false")
        if destination:
            channel.set("destination", destination["channel"])
        gains = []
        if bands:
            devices = ET.SubElement(channel, "Devices")
            eq = ET.SubElement(devices, "Equalizer", id=self.id(), name="EQ", deviceName="EQ", deviceRole="audioFX")
            for i, ((kind, hz, q), db) in enumerate(zip(self.eq.bands, bands)):
                band = ET.SubElement(eq, "Band", type=kind, order=str(i))
                self.parameter(band, "Freq", hz, "hertz", 20, 20000)
                gains.append(self.parameter(band, "Gain", db, "decibel", -EQ_TOP_DB, EQ_TOP_DB))
                self.parameter(band, "Q", q, "linear", 0.1, 10)
        ET.SubElement(channel, "Mute", id=self.id(), name="Mute", value="true" if muted else "false")
        self.parameter(channel, "Pan", 0.5, "normalized", 0, 1)
        return {"track": track.get("id"), "channel": channel.get("id"), "bands": gains, "element": track, "lanes": None,
                "volume": self.parameter(channel, "Volume", min(volume, MAX_GAIN), "linear", 0, MAX_GAIN)}

    def lane(self, track):
        """The track's own lanes in the arrangement."""
        if track["lanes"] is None:
            track["lanes"] = ET.SubElement(self.lanes, "Lanes", track=track["track"], id=self.id())
        return track["lanes"]

    def run(self):
        self.add_tempo()
        controls = self.set.controls
        # TRIM goes past a channel's top: it is turned down and MASTER up by as much.
        over = max([1.0] + [v / MAX_GAIN for (_, event), changes in controls.items() if event == "trim"
                            for _, v in changes])
        level = controls.get((0, "master"))
        mix, parent = self.master, self.structure
        if level or over > 1:
            # MASTER has a group of its own: the recorded sound goes past it.
            mix = self.add_group("MASTER", self.master, parent, 0, level or [(0.0, 1.0)], over)
            parent = mix["element"]
        for deck in sorted({load.deck for load in self.set.loads}):
            self.add_deck(deck, mix, parent, over)
        self.add_effects(mix, parent, over)
        self.add_exact()
        self.structure.append(self.master["element"])
        if self.markers():
            markers = ET.SubElement(self.arrangement, "Markers", id=self.id())
            for t, name in self.markers():
                ET.SubElement(markers, "Marker", time=number(self.tempo.beat(max(0.0, t))), name=name)
        # The format has the tempo after the lanes and the markers.
        self.arrangement.remove(self.tempo_points)
        self.arrangement.append(self.tempo_points)
        self.notes += self.left_out()
        self.save()
        return self.notes

    def add_tempo(self):
        points = self.tempo_points = ET.SubElement(self.arrangement, "TempoAutomation", id=self.id(), timeUnit="beats",
                                                   unit="bpm")
        ET.SubElement(points, "Target", parameter=self.tempo_id)
        for i, (t, bpm) in enumerate(self.tempo.steps):
            ET.SubElement(points, "RealPoint", time=number(self.tempo.beat(t) if i else 0.0), value=number(bpm),
                          interpolation="hold")

    def add_control(self, track, parameter, changes, value_of, unit, tolerance):
        """A lane for a control of the log that moved."""
        if not setlog.moves([value_of(v) for _, v in changes]):
            return
        points = ET.SubElement(self.lane(track), "Points", id=self.id(), unit=unit)
        ET.SubElement(points, "Target", parameter=parameter)
        for beat, value in setlog.curve(changes, self.tempo, self.end, value_of, tolerance):
            ET.SubElement(points, "RealPoint", time=number(beat), value=number(value), interpolation="linear")

    def add_volume(self, track, changes, scale=1.0):
        self.add_control(track, track["volume"], changes, lambda gain: min(gain * scale, MAX_GAIN), "linear", 0.003)

    def add_group(self, name, destination, parent, deck, changes, scale=1.0):
        group = self.new_track(name, "tracks", "submix", destination, deck, volume=changes[0][1] * scale)
        parent.append(group["element"])
        self.add_volume(group, changes, scale)
        if max(v for _, v in changes) * scale > MAX_GAIN * 1.001:
            self.notes.append("%s goes past the top of a channel: the loudest parts are lower" % name)
        return group

    def edge(self, beat):
        """In the middle of a frame of the recording: at its beginning a rounded time could give a DAW the frame twice."""
        return self.tempo.beat(self.tempo.time(beat) + 0.5 / RECORDED_HZ)

    def add_deck(self, deck, mix, parent, over):
        """Its clips on one track, with TRIM and the EQ; the fader and the crossfader are groups round it."""
        controls = {event: self.set.controls.get((deck, event)) for event in setlog.BEAT_GAINS + setlog.EQ}
        for event, name in (("xfader_gain", "crossfader"), ("fader", "fader")):
            if controls[event] and any(abs(v - 1) > 0.001 for _, v in controls[event]):
                mix = self.add_group("Deck %d %s" % (deck, name), mix, parent, deck, controls[event])
                parent = mix["element"]

        def gain(band, db):
            return max(-EQ_TOP_DB, min(self.eq.gain(band, db), EQ_TOP_DB))
        moved = [controls[event] or [(0.0, 0.0)] for event in setlog.EQ]
        bands = [gain(i, changes[0][1]) for i, changes in enumerate(moved)] if any(
            controls[event] for event in setlog.EQ) else ()
        trim = controls["trim"] or [(0.0, 1.0)]
        track = self.new_track("Deck %d" % deck, "audio", "regular", mix, deck, volume=trim[0][1] / over, bands=bands)
        parent.append(track["element"])
        clips = ET.SubElement(self.lane(track), "Clips", id=self.id())
        for clip in sorted((c for c in self.clips if c.load.deck == deck), key=lambda c: c.beat0):
            self.add_piece(clips, clip)
        dry = [clip for clip in self.dry if clip.load.deck == deck]
        if dry:
            # The format cannot mute one clip.
            other = self.new_track("Deck %d without effects" % deck, "audio", "regular", mix, deck, muted=True,
                                   volume=trim[0][1] / over)
            parent.append(other["element"])
            clips = ET.SubElement(self.lane(other), "Clips", id=self.id())
            for clip in sorted(dry, key=lambda c: c.beat0):
                self.add_piece(clips, clip)
        self.add_volume(track, trim, 1 / over)
        for i, parameter in enumerate(track["bands"]):
            self.add_control(track, parameter, moved[i], lambda db: gain(i, db), "decibel", 0.1)

    def add_piece(self, clips, piece):
        """A clip whose content is the whole file: in seconds at its own speed, else in beats of the
        project at the speed it was played at."""
        load = piece.load
        file = os.path.join(self.folder, load.file)
        seconds, rate, channels = lengths.read(file)
        seconds = seconds or load.duration
        per_beat = piece.speed.per_beat
        late = max(0.0, -piece.s0 / per_beat)
        sound = (load.file, seconds, rate, channels)
        if piece.speed.own:
            self.add_clip(clips, load.title, piece.beat0 + late, piece.beat1, piece.s0 + late * per_beat, sound)
        else:
            self.add_clip(clips, load.title, piece.beat0 + late, piece.beat1, piece.s0 / per_beat + late, sound,
                          [(0.0, 0.0), (seconds / per_beat, seconds)], "stretch" if piece.speed.keylock else "repitch")

    def add_clip(self, clips, title, beat0, beat1, start, sound, warps=(), algorithm=None):
        """`start` is where in its content the clip begins: in beats with `warps`, in seconds without."""
        file, seconds, rate, channels = sound
        clip = ET.SubElement(clips, "Clip", name=title, time=number(beat0), duration=number(beat1 - beat0),
                             contentTimeUnit="beats" if warps else "seconds", playStart=number(start))
        content = ET.SubElement(clip, "Warps", id=self.id(), timeUnit="beats",
                                contentTimeUnit="seconds") if warps else clip
        audio = ET.SubElement(content, "Audio", id=self.id(), timeUnit="seconds", duration=number(seconds),
                              sampleRate=str(rate), channels=str(channels))
        if algorithm:
            audio.set("algorithm", algorithm)
        self.add_file(audio, file)
        for beat, at in warps:
            ET.SubElement(content, "Warp", time=number(beat), contentTime=number(at))

    def add_file(self, audio, name):
        full = os.path.join(self.folder, name)
        if not os.path.isfile(full):
            note = "missing: %s" % name
            if note not in self.notes:
                self.notes.append(note)
        elif self.embed:
            path = "audio/" + name.replace("\\", "/")
            self.embedded[path] = full
            ET.SubElement(audio, "File", path=path)
            return
        path = full if self.full_paths else os.path.relpath(full, os.path.dirname(self.out))
        ET.SubElement(audio, "File", path=path.replace("\\", "/"), external="true")

    def add_effects(self, mix, parent, over):
        """What an effect worked on, as it was heard: past the deck's own controls, and past
        MASTER when it worked on that."""
        for deck in sorted({piece["deck"] for piece in self.set.effects}):
            if deck:
                track = self.new_track("Deck %d effects" % deck, "audio", "regular", mix, deck, volume=1 / over)
                parent.append(track["element"])
            else:
                before = any(piece.get("before_master") for piece in self.set.effects if not piece["deck"])
                track = self.new_track("Effects on MASTER", "audio", "regular", mix if before else self.master,
                                       volume=1 / over if before else 1.0)
                (parent if before else self.structure).append(track["element"])
            clips = ET.SubElement(self.lane(track), "Clips", id=self.id())
            for piece in (p for p in self.set.effects if p["deck"] == deck):
                seconds, rate, channels = lengths.read(os.path.join(self.folder, piece["file"]))
                self.add_sound(clips, " + ".join(piece.get("names") or ["effect"]) + " (recorded)", piece["start"],
                               piece["begin"], piece["end"], (piece["file"], seconds, rate, channels))

    def add_sound(self, clips, name, start, first, last, sound):
        """Recorded sound at its own speed from `first` to `last`; its file begins at `start`."""
        if len(self.tempo.steps) == 1:
            self.add_clip(clips, name, self.tempo.beat(first), self.tempo.beat(last), first - start, sound)
            return
        end = start + sound[1]
        times = [start] + [t for t, _ in self.tempo.steps if max(start, 0) < t < end] + [end]
        zero = self.tempo.beat(start)
        self.add_clip(clips, name, self.tempo.beat(first), self.tempo.beat(last), self.tempo.beat(first) - zero, sound,
                      [(self.tempo.beat(t) - zero, t - start) for t in times])

    def add_exact(self):
        """The recorded sound as it was, muted: one clip each, tied to the beats where the tempo changes."""
        for audio in sorted(self.set.audio, key=lambda a: a["deck"]):
            name = setlog.RECORDING % ("" if audio["role"] == "master" else " deck %d" % audio["deck"])
            seconds, rate, channels = lengths.read(os.path.join(self.folder, audio["file"]))
            if not seconds:
                self.notes.append("not a sound file: %s" % audio["file"])
                continue
            track = self.new_track(name, "audio", "regular", self.master, muted=True)
            self.structure.append(track["element"])
            clips = ET.SubElement(self.lane(track), "Clips", id=self.id())
            start = audio.get("start", 0.0)
            self.add_sound(clips, name, start, max(0.0, start), start + seconds, (audio["file"], seconds, rate, channels))

    def save(self):
        about = ET.Element("MetaData")
        ET.SubElement(about, "Title").text = os.path.basename(self.folder)
        part = self.out + ".part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                for name, root in (("project.xml", self.root), ("metadata.xml", about)):
                    ET.indent(root)
                    z.writestr(name, ET.tostring(root, "UTF-8", xml_declaration=True))
                for path, full in sorted(self.embedded.items()):
                    z.write(full, path, zipfile.ZIP_STORED)
            os.replace(part, self.out)
        finally:
            if os.path.exists(part):
                os.remove(part)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the set folder, with " + setlog.LOG)
    parser.add_argument("out", nargs="?", help="the project to write (default: <folder>/<folder name>.dawproject)")
    parser.add_argument("--follow-tempo", action="store_true",
                        help="move the project's tempo with the DJ's (default: the one tempo held longest)")
    parser.add_argument("--effects", choices=setlog.EFFECTS, default="recorded",
                        help="what an effect worked on: as it was recorded (default), or the track without it")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--embed", action="store_true", help="put the sound files into the project file")
    how.add_argument("--full-paths", action="store_true", help="name the sound files by their full path")
    args = parser.parse_args(argv)
    folder = os.path.abspath(args.folder)
    out = args.out or os.path.join(folder, os.path.basename(folder) + ".dawproject")
    try:
        notes = Export(folder, out, args.embed, args.full_paths, args.follow_tempo, args.effects).run()
    except (OSError, ValueError, KeyError) as e:
        sys.exit("set2dawproject: %s" % e)
    for note in notes:
        print(note)
    print(out)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write a recorded set as a DAWproject, the open exchange format of several DAWs.

    python daw/set2dawproject.py <set folder> [out.dawproject] [--follow-tempo] [--effects recorded|daw|similar|none] [--embed | --full-paths]

The set folder holds set.jsonl and the sound it names. The project goes beside
them and names them from there; --embed puts the sound into the project file.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import setlog  # noqa: E402
from layout import Layout  # noqa: E402

COLORS = {1: "#5a8fe0", 2: "#40a0f0", 3: "#60c070", 4: "#c080c0", 0: "#909090"}


def number(value):
    return "%.9g" % value


class Export(Layout):
    def __init__(self, folder, out, embed=False, full_paths=False, follow_tempo=False, effects="recorded"):
        super().__init__(folder, "dawproject", follow_tempo, effects)
        self.out, self.embed, self.full_paths = os.path.abspath(out), embed, full_paths
        self.embedded, self.ids = {}, 0
        self.root = ET.Element("Project", version="1.0")
        ET.SubElement(self.root, "Application", name="CDJ emulator", version="1.0")
        transport = ET.SubElement(self.root, "Transport")
        self.tempo_id = self.parameter(transport, "Tempo", self.tempo.steps[0][1], "bpm", *self.daw["bpm"])
        ET.SubElement(transport, "TimeSignature", numerator="4", denominator="4", id=self.id())
        self.structure = ET.SubElement(self.root, "Structure")
        self.arrangement = ET.SubElement(self.root, "Arrangement", id=self.id())
        self.lanes = ET.SubElement(self.arrangement, "Lanes", timeUnit="beats", id=self.id())
        # The one that everything comes out of is written last.
        self.master = self.new_track("Master", None)

    def id(self):
        self.ids += 1
        return "id%d" % self.ids

    def parameter(self, parent, tag, value, unit, low, high):
        """A parameter and its id, for a lane that moves it."""
        name = self.id()
        ET.SubElement(parent, tag, id=name, name=tag, unit=unit, value=number(value), min=number(low), max=number(high))
        return name

    def new_track(self, name, into, group=False, color=0, muted=False, volume=1.0, bands=()):
        """{"track", "channel": its ids, "volume", "bands": those of its controls, "element", "lanes"}."""
        track = ET.Element("Track", id=self.id(), name=name, color=COLORS[color],
                           contentType="tracks" if group else "audio", loaded="true")
        channel = ET.SubElement(track, "Channel", id=self.id(), role="submix" if group else "regular" if into else "master",
                                audioChannels="2", solo="false")
        if into:
            channel.set("destination", into["channel"])
            (self.structure if into is self.master else into["element"]).append(track)
        gains = []
        if bands:
            devices = ET.SubElement(channel, "Devices")
            eq = ET.SubElement(devices, "Equalizer", id=self.id(), name="EQ", deviceName="EQ", deviceRole="audioFX")
            for i, ((kind, hz, q), db) in enumerate(zip(self.eq.bands, bands)):
                band = ET.SubElement(eq, "Band", type=kind, order=str(i))
                self.parameter(band, "Freq", hz, "hertz", 20, 20000)
                gains.append(self.parameter(band, "Gain", db, "decibel", -self.eq_top, self.eq_top))
                self.parameter(band, "Q", q, "linear", 0.1, 10)
        ET.SubElement(channel, "Mute", id=self.id(), name="Mute", value="true" if muted else "false")
        self.parameter(channel, "Pan", 0.5, "normalized", 0, 1)
        return {"track": track.get("id"), "channel": channel.get("id"), "bands": gains, "element": track, "lanes": None,
                "volume": self.parameter(channel, "Volume", min(volume, self.max_gain), "linear", 0, self.max_gain)}

    def lane(self, track):
        """The track's own lanes in the arrangement."""
        if track["lanes"] is None:
            track["lanes"] = ET.SubElement(self.lanes, "Lanes", track=track["track"], id=self.id())
        return track["lanes"]

    def run(self):
        self.add_tempo()
        self.add_tracks()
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

    def add_lane(self, track, control, points, unit):
        lane = ET.SubElement(self.lane(track), "Points", id=self.id(), unit=unit)
        ET.SubElement(lane, "Target", parameter=control)
        for beat, value in points:
            ET.SubElement(lane, "RealPoint", time=number(beat), value=number(value), interpolation="linear")

    def new_clips(self, track):
        return ET.SubElement(self.lane(track), "Clips", id=self.id())

    def add_sound(self, clips, name, start, first, last, sound):
        """Tied to the beats where the tempo changes: not every DAW keeps a clip in seconds at its own speed there."""
        if len(self.tempo.steps) == 1:
            super().add_sound(clips, name, start, first, last, sound)
            return
        end = start + sound[1]
        times = [start] + [t for t, _ in self.tempo.steps if max(start, 0) < t < end] + [end]
        zero = self.tempo.beat(start)
        self.add_clip(clips, name, self.tempo.beat(first), self.tempo.beat(last), self.tempo.beat(first) - zero, sound,
                      [(self.tempo.beat(t) - zero, t - start) for t in times])

    def add_clip(self, clips, title, beat0, beat1, start, sound, warps=(), algorithm=None):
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
        full = self.full_path(name)
        if self.embed and os.path.isfile(full):
            path = "audio/" + name.replace("\\", "/")
            self.embedded[path] = full
            ET.SubElement(audio, "File", path=path)
            return
        path = full if self.full_paths else setlog.path_from(full, self.out)
        ET.SubElement(audio, "File", path=path.replace("\\", "/"), external="true")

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
                        help="what an effect worked on: as it was recorded (default), by clips of the track where those can make it (daw), or the track without it (none)")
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

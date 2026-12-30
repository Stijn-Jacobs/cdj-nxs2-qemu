#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write a recorded set as a Live Set, for Ableton Live 11 and later.

    python daw/set2als.py <set folder> [out.als] [--follow-tempo] [--effects recorded|daw|similar|none] [--no-eq]

The set folder holds set.jsonl and the sound it names. The Live Set goes beside them.
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import als  # noqa: E402
import effects as own_effects  # noqa: E402
import mp3  # noqa: E402
import setlog  # noqa: E402
from layout import Layout  # noqa: E402

COLORS = {1: 9, 2: 8, 3: 5, 4: 11, 0: 13}       # by their place in Live's palette
STEP_DB = 1.0           # the most a volume lane moves between two points
FIRST_MARKER = 1 / 32   # beats to the second marker of a clip that is not warped, as Live has it
KNOB_FIT = 0.0005       # how far a lane of an effect may be off, of its whole travel
BY_THE_SET = "1"        # a RelativePath from the folder the set is in


class Export(Layout):
    def __init__(self, folder, out, follow_tempo=False, effects="recorded", no_eq=False):
        super().__init__(folder, "ableton", follow_tempo, effects)
        turned = [key for key in self.set.controls if key[1] in setlog.EQ] if no_eq else ()
        for key in turned:
            del self.set.controls[key]
        if turned:
            self.no_eq = "made without EQ Eight"
        self.out, self.doc = os.path.abspath(out), als.Document()
        self.live_set = self.doc.new("LiveSet")
        self.tracks = []        # [(element, the group it is in)]
        self.returns = []       # [(a return track, the track that sends to it, the points of the send, before its volume)]
        self.under = {}         # {(deck, effect): the group that turns the deck down under it}
        master = self.live_set.find("MasterTrack")
        for track, name in ((master, "Master"), (self.live_set.find("PreHearTrack"), "Master")):
            als.put(track, "Name/EffectiveName", name)
            als.put(track, "Color", COLORS[0])
        for track in (master, self.live_set.find("PreHearTrack")):
            self.route(track, "AudioOut/External/S0", "Ext. Out", "1/2")
        self.master = {"element": master, "id": None}

    @staticmethod
    def route(track, target, upper, lower=""):
        for tag, value in (("Target", target), ("UpperDisplayString", upper), ("LowerDisplayString", lower)):
            als.put(track, "DeviceChain/AudioOutputRouting/" + tag, value)

    def run(self):
        self.add_tempo()
        self.add_tracks()
        self.place(self.master)
        self.add_sends()
        self.show()
        locators = self.live_set.find("Locators/Locators")
        for t, name in sorted(self.markers()):
            locator = self.doc.new("Locator")
            als.put(locator, "Time", self.tempo.beat(max(0.0, t)))
            als.put(locator, "Name", name)
            als.add(locators, locator)
        # The first number that is free.
        als.put(self.live_set, "NextPointeeId", str(self.doc.ids + 1))
        self.notes += self.left_out()
        als.save(self.out, self.live_set, self.daw["version"])
        return self.notes

    def show(self):
        """The whole set in sight, and under each track a lane for each control that moved."""
        navigator = self.live_set.find("SequencerNavigator")
        width = float(navigator.find("ClientSize").get("X"))
        als.put(navigator, "BeatTimeHelper/CurrentZoom", self.tempo.beat(self.end) / width)      # beats to a pixel
        for track in self.live_set.find("Tracks"):
            lanes = track.find("DeviceChain/AutomationLanes/AutomationLanes")
            for i, control in enumerate(als.moved(track)):
                if i:
                    als.add(lanes, self.doc.new("lane"))
                for tag, number in zip(("SelectedDevice", "SelectedEnvelope"), als.chooser(track, control)):
                    als.put(lanes[i], tag, str(number))

    def place(self, into):
        """The tracks in the order Live has them: a group, then what is in it."""
        for track, group in self.tracks:
            if group is into:
                self.live_set.find("Tracks").append(track["element"])
                self.place(track)

    def add_tempo(self):
        master, points = self.master["element"], []
        low, high = self.daw["bpm"]
        steps = [(self.tempo.beat(t) if i else 0.0, max(low, min(bpm, high))) for i, (t, bpm) in enumerate(self.tempo.steps)]
        for i, (beat, bpm) in enumerate(steps):
            if i:
                points.append((beat, points[-1][1]))
            points.append((beat, bpm))
        target = als.control(master.find("DeviceChain/Mixer/Tempo"), steps[0][1])
        self.doc.envelope(master, target, points if len(steps) > 1 else [], steps[0][1])
        signature = master.find("DeviceChain/Mixer/TimeSignature")
        self.doc.envelope(master, signature.find("AutomationTarget").get("Id"), [],
                          float(signature.find("Manual").get("Value")), "EnumEvent")

    def new_track(self, name, into, group=False, color=0, muted=False, volume=1.0, bands=(), gain=None,
                  part=None):
        element = self.doc.new(part or ("GroupTrack" if group else "AudioTrack"))
        als.put(element, "Name/EffectiveName", name)
        als.put(element, "Name/UserName", name)
        als.put(element, "Color", COLORS[color])
        if into is not self.master:
            als.put(element, "TrackGroupId", into["element"].get("Id"))
            self.route(element, "AudioOut/GroupTrack", "Group")
        chain = element.find("DeviceChain")
        als.put(chain, "Mixer/Speaker/Manual", "false" if muted else "true")
        if element.tag == "AudioTrack":
            for sequencer in ("MainSequencer", "FreezeSequencer"):
                self.doc.fill(chain.find(sequencer + "/ClipSlotList"), "slot")
        track = {"element": element, "volume": als.control(chain.find("Mixer/Volume"), self.volume(volume)),
                 "bands": self.add_eq(chain.find("DeviceChain/Devices"), bands) if bands else []}
        if gain:
            als.put(self.add_device(track, "StereoGain"), "Gain/Manual", gain)
        if element.tag != "ReturnTrack":
            self.tracks.append((track, into))
        return track

    def add_device(self, track, part):
        device = self.doc.new(part)
        als.add(track["element"].find("DeviceChain/DeviceChain/Devices"), device)
        return device

    def lift(self, top):
        """A Utility turns down what the lane is higher by."""
        return max(1.0, self.max_gain / top)

    def lead(self, file):
        """Live decodes every frame of an MP3."""
        return mp3.lead(file) if file.lower().endswith(".mp3") and os.path.isfile(file) else 0.0

    def volume(self, gain):
        return max(self.daw["min_gain"], min(gain, self.max_gain))

    def add_eq(self, devices, bands):
        """An EQ Eight; for each knob the numbers of the bands that make it."""
        eq, knobs = self.doc.new("Eq8"), []
        als.add(devices, eq)
        for i, ((kind, hz, q), db) in enumerate(zip(self.eq.bands, bands)):
            knobs.append([])
            for k in range(self.eq.share):
                band = eq.find("Bands.%d/ParameterA" % (i * self.eq.share + k))
                als.put(band, "IsOn/Manual", "true")
                als.put(band, "Mode/Manual", self.daw["eq_modes"][kind])
                als.put(band, "Freq/Manual", hz)
                als.put(band, "Q/Manual", self.stored_q(kind, q))
                knobs[-1].append(als.control(band.find("Gain"), db))
        return knobs

    def stored_q(self, kind, q):
        """What Live stores for a band that has to have this Q."""
        if kind == "bell":
            return q
        table = [(math.log(has), math.log(stored)) for stored, has in self.daw["shelf_q"]]
        x = min(max(math.log(q), table[0][0]), table[-1][0])
        (x0, y0), (x1, y1) = next((a, b) for a, b in zip(table, table[1:]) if x <= b[0])
        return round(math.exp(y0 + (y1 - y0) * (x - x0) / (x1 - x0)), 4)

    def add_lane(self, track, control, points, unit):
        if unit == "linear":
            points = self.by_steps([(beat, self.volume(gain)) for beat, gain in points])
        for target in control if isinstance(control, list) else [control]:
            self.doc.envelope(track["element"], target, points)

    @staticmethod
    def by_steps(points):
        """The same lines with a point for each STEP_DB of them: Live may draw a volume lane straight
        in dB, and a set names gains."""
        out = points[:1]
        for (beat0, gain0), (beat1, gain1) in zip(points, points[1:]):
            count = math.ceil(abs(20 * math.log10(gain1 / gain0)) / STEP_DB) if beat1 > beat0 else 1
            for k in range(1, count):
                gain = gain0 * (gain1 / gain0) ** (k / count)
                out.append((beat0 + (beat1 - beat0) * (gain - gain0) / (gain1 - gain0), gain))
            out.append((beat1, gain1))
        return out

    def own_lanes(self, deck, key, spec):
        """{parameter: [(beat, value)]} of an effect Live makes itself, or of one part of it."""
        plugin, knobs = self.daw["plugins"][spec["block"]], self.knobs_of(deck, key, spec)
        lanes = own_effects.lanes(spec, plugin, knobs, self.tempo, self.end)
        if "open" in spec.get("sweep", {}):
            lanes["level"] = self.sooner(lanes["level"], plugin["late_ms"])
        out = {}
        for knob, points in lanes.items():
            points = [(0.0, points[0][1])] + [(self.tempo.beat(t), v) for t, v in points]
            out[knob] = points if plugin["knobs"].get(knob, {}).get("words") else setlog.fit(points, KNOB_FIT)
        if "past" in plugin["knobs"].get("damping", {}):
            out["bell"] = self.bell_past(spec, plugin, knobs)
        return out

    @staticmethod
    def sooner(points, late):
        """The [(t, gain)] of a gate, earlier by what Live is late with it: it smooths a gain, the way up more than down."""
        out = []
        for i, (t, v) in enumerate(points):
            step = v - points[max(i - 1, 0)][1] or points[min(i + 1, len(points) - 1)][1] - v
            t -= late["up" if step > 0 else "down"] / 1000 if step else 0
            out.append((max(t, out[-1][0] if out else 0.0), v))
        return out

    def bell_past(self, spec, plugin, knobs):
        """{control: [(beat, value)]} of the bell of an EQ that makes up for a damping higher than the filter goes to,
        (s2 + most s + 1) / (s2 + damping s + 1) at the filter's frequency; {} if it never is."""
        most, found = plugin["knobs"]["damping"]["table"][-1][0], own_effects.moves(spec, knobs, self.end)
        if "without_mix" in plugin:
            found = own_effects.without_mix(plugin["without_mix"], found)
        rows = [(self.tempo.beat(t), max(damping, most) if on else most, hz)
                for (t, damping), (_, on), (_, hz) in zip(found["damping"], found["mix"], found["hz"])]
        if max(damping for _, damping, _ in rows) < most * 1.01:
            return {}
        rows = [(0.0, *rows[0][1:])] + rows
        return {"Gain": setlog.fit([(beat, 20 * math.log10(most / damping)) for beat, damping, _ in rows], KNOB_FIT),
                "Q": setlog.fit([(beat, 1 / math.sqrt(most * damping)) for beat, damping, _ in rows], KNOB_FIT),
                "Freq": [(beat, min(max(hz, 30.0), 22000.0)) for beat, _, hz in rows]}

    def own_row(self, deck, key, spec):
        """[(part, its lanes)] of an effect, each part into the next. One that differs by side only is one device,
        whose controls of the right side have lanes of their own."""
        parts = own_effects.towards(spec)[::-1]
        row = [(part, self.own_lanes(deck, key, part)) for part in parts]
        if "side" not in parts[0]["laws"]:
            return row
        (part, lanes), (_, right) = sorted(row, key=lambda one: one[0]["laws"]["side"])
        for knob, law in self.daw["plugins"][part["block"]]["knobs"].items():
            lanes.update((control, right[knob]) for control in law.get("right", ()))
        return [(part, lanes)]

    def set_knob(self, track, control, points):
        """A control of a device: where it starts and, if it moves, its lane."""
        if control.find("MidiControllerRange") is None:         # a switch or a choice, that holds each value
            event = "BoolEvent" if control.find("MidiCCOnOffThresholds") is not None else "EnumEvent"
            held = [p for i, p in enumerate(points) if not i or p[1] != points[i - 1][1]]
            first = held[0][1]
            target = als.control(control, first if event == "EnumEvent" else "true" if first else "false")
            if len(held) > 1:
                self.doc.envelope(track["element"], target, held, event=event)
            return
        target = als.control(control, points[0][1])
        if setlog.moves([v for _, v in points]):
            self.doc.envelope(track["element"], target, points)

    def add_plugin(self, track, spec, lanes):
        plugin = self.daw["plugins"][spec["block"]]
        if "device" not in plugin:
            return
        device = self.add_device(track, plugin["device"])
        for knob, law in plugin["knobs"].items():
            low = law.get("from", 0)
            for name in law["lane"]:
                self.set_knob(track, device.find(name), [(beat, low + v * (law["full"] - low))
                                                         for beat, v in lanes.get(name) or lanes[knob]])
        if "without_mix" in plugin:
            self.set_knob(track, device.find("On"), [(beat, bool(v)) for beat, v in lanes["mix"]])
        if lanes.get("bell"):
            band = self.add_device(track, "Eq8").find("Bands.0/ParameterA")
            als.put(band, "IsOn/Manual", "true")
            als.put(band, "Mode/Manual", self.daw["eq_modes"]["bell"])
            for control, points in lanes["bell"].items():
                self.set_knob(track, band.find(control), points)

    def add_gain(self, track, points):
        """A Utility whose gain follows the points."""
        if all(abs(v - 1) < 0.001 for _, v in points):
            return
        points = self.by_steps([(beat, self.volume(v)) for beat, v in points])
        self.set_knob(track, self.add_device(track, "StereoGain").find("Gain"), points)

    def own_around(self, deck, mix, over):
        """Where the player turns a deck down under its echoes: a group round all of the deck, past
        which it still sends to them."""
        for key, spec in self.own.get(deck, {}).items():
            if spec["place"] == "after_fader":
                [(_, lanes)], name = self.own_row(deck, key, spec), key[1]
                dry = together(lanes["mix"], lanes["dry"], lambda mix, dry: 1 - mix + mix * dry)
                if any(v < 0.999 for _, v in dry):
                    mix = self.new_track("Deck %d under %s" % (deck, name), mix, group=True, color=deck, volume=dry[0][1])
                    self.add_lane(mix, mix["volume"], dry, "linear")
                    self.under[deck, name] = mix
        return mix

    def own_on(self, deck, track, outer, over):
        for key, spec in self.own.get(deck, {}).items():
            if spec["place"] == "before_fader":
                for part, lanes in self.own_row(deck, key, spec):
                    self.add_plugin(track, part, lanes)
                    self.add_gain(track, lanes["level"])
            if spec["place"] != "after_fader":
                continue
            [(part, lanes)], name = self.own_row(deck, key, spec), key[1]
            # The send is what goes into the effect. Live turns one down with every group its track is in, MASTER too, but
            # not one from before a track's volume. A deck that is turned down under its echoes sends from before that,
            # and then the return has a lane for MASTER.
            under = self.under.get((deck, name))
            level = under and self.set.controls.get((0, "master")) or [(0.0, 1.0)]
            scale = over if under else 1.0
            back = self.new_track("Deck %d %s" % (deck, name), self.master, color=deck, part="ReturnTrack", volume=level[0][1] * scale)
            self.add_plugin(back, part, lanes)
            self.add_gain(back, together(lanes["mix"], lanes["wet"], lambda mix, wet: mix * wet))
            self.add_volume(back, level, scale)
            self.returns.append((back, under or outer, lanes["input"], bool(under)))

    def add_sends(self):
        """Every track has a send to every return, and the returns come after all other tracks."""
        tracks = self.live_set.find("Tracks")
        tracks.extend(back["element"] for back, *_ in self.returns)
        for i, (_, sender, points, before) in enumerate(self.returns):
            als.ET.SubElement(self.live_set.find("SendsPre"), "SendPreBool", Id=str(i), Value="true" if before else "false")
            for element in tracks:
                send = self.doc.new("send")
                als.add(element.find("DeviceChain/Mixer/Sends"), send)
                if element.tag == "ReturnTrack":
                    als.put(send, "Active", "false")
                elif element is sender["element"]:
                    points = self.by_steps([(beat, max(self.daw["min_gain"], v)) for beat, v in points])
                    self.set_knob(sender, send.find("Send"), points)

    def new_clips(self, track):
        return track["element"]

    def add_clip(self, track, title, beat0, beat1, start, sound, warps=(), algorithm=None):
        file, seconds, rate, _channels = sound
        clip = self.doc.new("AudioClip")
        clip.set("Time", als.number(beat0))
        content = warps[-1][0] if warps else seconds
        length = beat1 - beat0 if warps else self.tempo.time(beat1) - self.tempo.time(beat0)
        for path, value in (
                ("CurrentStart", beat0), ("CurrentEnd", beat1), ("Name", title), ("Loop/LoopStart", start),
                ("Loop/LoopEnd", start + length), ("Loop/OutMarker", content), ("Loop/HiddenLoopEnd", content),
                ("ScrollerTimePreserver/RightTime", content), ("Color", track.find("Color").get("Value")),
                ("SampleRef/DefaultDuration", str(round(seconds * rate))), ("SampleRef/DefaultSampleRate", str(rate)),
                ("IsWarped", "true" if warps else "false"), ("WarpMode", self.daw["warp_modes"][algorithm or "repitch"])):
            als.put(clip, path, value)
        self.add_file(clip.find("SampleRef/FileRef"), file)
        markers = clip.find("WarpMarkers")
        for beat, second in warps or [(0.0, 0.0), (FIRST_MARKER, FIRST_MARKER * 60 / self.tempo.steps[0][1])]:
            als.ET.SubElement(markers, "WarpMarker", Id=str(len(markers)), SecTime=als.number(second),
                              BeatTime=als.number(beat))
        als.add(track.find("DeviceChain/MainSequencer/Sample/ArrangerAutomation/Events"), clip)

    def add_file(self, ref, name):
        """By its full path, and from the set's folder, so the folder can be moved as a whole."""
        full = self.full_path(name)
        als.put(ref, "Path", full.replace("\\", "/"))
        if os.path.splitdrive(full)[0].lower() == os.path.splitdrive(self.out)[0].lower():
            als.put(ref, "RelativePathType", BY_THE_SET)
            als.put(ref, "RelativePath", os.path.relpath(full, os.path.dirname(self.out)).replace("\\", "/"))


def together(some, others, value):
    """[(beat, value of both)] of two controls at every point of either; both step where one does."""
    def at(points, i, beat):
        """Of the lines from point i on: point i itself at its beat."""
        (b0, v0), (b1, v1) = points[i], points[min(i + 1, len(points) - 1)]
        return v0 if beat <= b0 or b1 <= b0 else v0 + (v1 - v0) * (beat - b0) / (b1 - b0)
    out, i, k = [], 0, 0
    while True:
        beat = max(some[i][0], others[k][0])
        out.append((beat, value(at(some, i, beat), at(others, k, beat))))
        if i + 1 == len(some) and k + 1 == len(others):
            return out
        next_some = some[i + 1][0] if i + 1 < len(some) else math.inf
        next_other = others[k + 1][0] if k + 1 < len(others) else math.inf
        ahead = min(next_some, next_other)
        i, k = i + (next_some == ahead), k + (next_other == ahead)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="the set folder, with " + setlog.LOG)
    parser.add_argument("out", nargs="?", help="the Live Set to write (default: <folder>/<folder name>.als)")
    parser.add_argument("--follow-tempo", action="store_true",
                        help="move the project's tempo with the DJ's (default: the one tempo held longest)")
    parser.add_argument("--effects", choices=setlog.EFFECTS, default="recorded",
                        help="what an effect worked on: as it was recorded (default; without a recording Live's own), by Live's own effects where they come close (daw), also where they are only similar (similar), or the track without it (none)")
    parser.add_argument("--no-eq", action="store_true", help="leave out the EQ knobs: for a Live without EQ Eight")
    args = parser.parse_args(argv)
    folder = os.path.abspath(args.folder)
    out = args.out or os.path.join(folder, os.path.basename(folder) + ".als")
    try:
        notes = Export(folder, out, args.follow_tempo, args.effects, args.no_eq).run()
    except (OSError, ValueError, KeyError) as e:
        sys.exit("set2als: %s" % e)
    for note in notes:
        print(note)
    print(out)


if __name__ == "__main__":
    main()

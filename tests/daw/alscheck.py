# SPDX-License-Identifier: GPL-2.0-or-later
"""What a Live Set has to be for Live to open it, without a Live:

    python tests/daw/alscheck.py <set.als> ...

The rules are what sets saved by Live 11 and 12 have in common, and what a Live is known to refuse
or to crash on. A set that passes can still be refused by a rule nobody has written down."""
import collections
import gzip
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "mods", "set_recorder", "daw"))
import als  # noqa: E402

BEFORE = -63072000      # the time of an envelope's first event
POINTED = re.compile("Target$|^Pointee$|^ControllerTargets")      # what shares one row of numbers
ROUTES = {"AudioInputRouting": "AudioIn/", "MidiInputRouting": "MidiIn/", "AudioOutputRouting": "AudioOut/",
          "MidiOutputRouting": "MidiOut/"}
OUTPUTS = re.compile(r"AudioOut/(Master|Main|GroupTrack|None|External/\w+|Track\.\d+/TrackIn)$")
LIMITS = {"Volume": (0.0003, 1.9953), "Send": (0.0003, 1.0), "Pan": (-1, 1), "Tempo": (20, 999)}
EVENTS = {"MidiControllerRange": "FloatEvent", "MidiCCOnOffThresholds": "BoolEvent", None: "EnumEvent"}
LISTS = ("Tracks", "Scenes", "Devices", "Envelopes", "Events", "WarpMarkers", "ClipSlotList", "Slots", "Sends",
         "SendsPre", "AutomationLanes", "Locators")


def value(element, path, default=None):
    found = element.find(path)
    return default if found is None else found.get("Value", default)


def read(path):
    with open(path, "rb") as f:
        data = f.read()
    return ET.fromstring(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)


class Check:
    def __init__(self, path):
        self.found, self.folder = [], os.path.dirname(os.path.abspath(path))
        root = read(path)
        self.need(root.tag == "Ableton" and re.match(r"\d+\.\d+_\d+$", root.get("MinorVersion", "")), "no version of a Live")
        self.root, self.set = root, root.find("LiveSet")
        self.main = next((t for t in map(self.set.find, ("MasterTrack", "MainTrack")) if t is not None), None)
        self.returns = self.set.findall("Tracks/ReturnTrack")
        self.tracks = list(self.set.find("Tracks"))
        self.parents = {child: parent for parent in root.iter() for child in parent}
        self.numbers()
        self.opens()
        self.lists()
        self.order_of_tracks()
        for track in self.tracks:
            self.slots(track)
            self.lanes(track)
        for track in [*self.tracks, self.main, self.set.find("PreHearTrack")]:
            self.mixer(track)
            self.routing(track)
            self.envelopes(track)
            self.clips(track)
        self.ranges()

    def need(self, holds, what):
        if not holds:
            self.found.append(what)

    def numbers(self):
        """One number is one thing, and the next free one is past them all. Tracks are numbered apart."""
        pointed = [int(e.get("Id")) for e in self.root.iter() if e.get("Id") and POINTED.search(e.tag.split(".")[0])]
        for what, ids in (("number", pointed), ("track", [int(t.get("Id")) for t in self.tracks])):
            for number, count in collections.Counter(ids).items():
                self.need(count == 1, "the %s %d is there %d times" % (what, number, count))
        self.need(int(value(self.set, "NextPointeeId", "0")) > max(pointed), "NextPointeeId is too low")
        targets = set(map(str, pointed))
        for pointer in self.root.iter("PointeeId"):
            self.need(pointer.get("Value") in targets, "an envelope of %s, which is not there" % pointer.get("Value"))

    def opens(self):
        """In the Arrangement, that then plays: opened in the Session view, Live 12 had every clip of it off."""
        self.need(value(self.set, "ChooserBar") == "0", "opens in the Session view, with the Arrangement off")
        for track in self.tracks:
            slot = value(track, "SavedPlayingSlot", "-1")
            self.need(slot == "-1", "%s follows the Session, slot %s" % (value(track, "Name/EffectiveName"), slot))

    def lanes(self, track):
        """What moved is what the lanes show."""
        shown = [(int(value(lane, "SelectedDevice")), int(value(lane, "SelectedEnvelope")))
                 for lane in track.findall("DeviceChain/AutomationLanes/AutomationLanes/AutomationLane")]
        wanted = [als.chooser(track, control) for control in als.moved(track)]
        self.need(shown == (wanted or [(0, 0)]), "%s shows the lanes %s of %s" % (value(track, "Name/EffectiveName"), shown, wanted))

    def lists(self):
        for tag in LISTS:
            for held in self.root.iter(tag):
                ids = [e.get("Id") for e in held if e.get("Id") is not None]
                self.need(len(ids) == len(set(ids)), "two of one Id in %s" % tag)

    def order_of_tracks(self):
        """A group is before what is in it, that follows it at once, and the returns come last."""
        opened, returns = [], False
        for track in self.tracks:
            group = value(track, "TrackGroupId")
            name = value(track, "Name/EffectiveName")
            returns |= track.tag == "ReturnTrack"
            self.need(track.tag == "ReturnTrack" or not returns, "%s is after a return" % name)
            while opened and opened[-1].get("Id") != group:
                opened.pop()
            self.need(group == "-1" or opened, "%s is not right after its group" % name)
            if track.tag == "GroupTrack":
                opened.append(track)

    def slots(self, track):
        scenes, name = len(self.set.find("Scenes")), value(track, "Name/EffectiveName")
        if track.tag in ("AudioTrack", "MidiTrack"):
            for sequencer in ("MainSequencer", "FreezeSequencer"):
                slots = track.find("DeviceChain/%s/ClipSlotList" % sequencer)
                self.need(slots is not None and len(slots) == scenes, "%s has not one slot for each scene" % name)
        elif track.tag == "GroupTrack":
            self.need(len(track.find("Slots")) == scenes, "%s has not one slot for each scene" % name)

    def mixer(self, track):
        name, mixer = value(track, "Name/EffectiveName"), track.find("DeviceChain/Mixer")
        if track in self.tracks:
            self.need(len(mixer.findall("Sends/TrackSendHolder")) == len(self.returns), "%s has not a send for each return" % name)
        else:
            pre = self.set.find("SendsPre")
            self.need(pre is not None and len(pre) == len(self.returns), "SendsPre has not one for each return")

    def routing(self, track):
        name = value(track, "Name/EffectiveName")
        for tag, begins in ROUTES.items():
            target = value(track, "DeviceChain/%s/Target" % tag, "")
            self.need(target.startswith(begins), "%s: %s is %r" % (name, tag, target))
        out = value(track, "DeviceChain/AudioOutputRouting/Target", "")
        self.need(OUTPUTS.match(out), "%s plays into %r" % (name, out))
        to = re.match(r"AudioOut/Track\.(\d+)/", out)
        self.need(not to or to[1] in {t.get("Id") for t in self.tracks}, "%s plays into a track that is not there" % name)
        grouped = value(track, "TrackGroupId", "-1") != "-1"
        self.need(grouped or not out.endswith("GroupTrack"), "%s plays into a group and is in none" % name)

    def envelopes(self, track):
        """On the track's own controls, one for each, with events of the control's kind in order."""
        name = value(track, "Name/EffectiveName")
        own = {e.get("Id"): e for e in track.iter() if e.tag.endswith("Target") and e.get("Id")}
        seen = set()
        for envelope in track.findall("AutomationEnvelopes/Envelopes/AutomationEnvelope"):
            target = value(envelope, "EnvelopeTarget/PointeeId")
            self.need(target in own, "%s automates another track's control" % name)
            self.need(target not in seen, "%s automates one control twice" % name)
            seen.add(target)
            events = envelope.find("Automation/Events")
            times = [float(e.get("Time")) for e in events]
            self.need(times and times[0] == BEFORE and min(times[1:], default=0) >= 0 and times == sorted(times),
                      "%s has an envelope out of order" % name)
            if target not in own:
                continue
            control = self.parents[own[target]]
            kind = next((EVENTS[tag] for tag in ("MidiControllerRange", "MidiCCOnOffThresholds")
                         if control.find(tag) is not None and control.tag != "TimeSignature"), EVENTS[None])
            for event in events:
                self.need(event.tag == kind, "%s: %s in an envelope of %s" % (name, event.tag, control.tag))
                if kind == "FloatEvent":
                    self.within(name, control, float(event.get("Value")))

    def limits(self, control):
        """MIDI's range of a control is all it has, but for a few of the mixer that a user may set."""
        low, high = (float(value(control, "MidiControllerRange/" + end)) for end in ("Min", "Max"))
        of_mixer = self.parents[control].tag in ("Mixer", "TrackSendHolder")
        return LIMITS.get(control.tag, (low, high)) if of_mixer else (low, high)

    def within(self, name, control, number):
        low, high = self.limits(control)
        slack = 1e-6 * max(1, abs(low), abs(high))
        self.need(low - slack <= number <= high + slack, "%s: %s is %s, past %s to %s" % (name, control.tag, number, low, high))

    def ranges(self):
        for control in self.root.iter():
            if control.find("MidiControllerRange") is not None and control.find("Manual") is not None:
                self.within("a control", control, float(value(control, "Manual")))
        for element in self.root.iter():
            for number in element.attrib.values():
                self.need(not re.fullmatch("[-+]?(nan|inf|infinity)", number, re.I), "%s is %s" % (element.tag, number))

    def clips(self, track):
        name, last = value(track, "Name/EffectiveName"), None
        for clip in sorted(track.findall("DeviceChain/MainSequencer/Sample/ArrangerAutomation/Events/AudioClip"),
                           key=lambda c: float(value(c, "CurrentStart"))):
            title = "%s, %s" % (name, value(clip, "Name"))
            start, end = (float(value(clip, tag)) for tag in ("CurrentStart", "CurrentEnd"))
            self.need(start < end and float(clip.get("Time")) == start, "%s has no length" % title)
            self.need(last is None or start >= last - 1e-6, "%s begins before the clip before it ends" % title)
            last = end
            first, stop = (float(value(clip, "Loop/" + tag)) for tag in ("LoopStart", "LoopEnd"))
            self.need(first < stop, "%s begins after its end" % title)
            warped = value(clip, "IsWarped") == "true"
            if value(clip, "Loop/LoopOn") == "false" and warped:
                self.need(abs((stop - first) - (end - start)) < 1e-3, "%s is not as long as what is in it" % title)
            markers = [(float(m.get("SecTime")), float(m.get("BeatTime"))) for m in clip.findall("WarpMarkers/WarpMarker")]
            self.need(len(markers) >= 2, "%s has fewer than two warp markers" % title)
            self.need(all(a < c and b < d for (a, b), (c, d) in zip(markers, markers[1:])), "%s: warp markers out of order" % title)
            self.need(0 <= int(value(clip, "WarpMode")) <= 6, "%s: no such warp mode" % title)
            frames, rate = (int(value(clip, "SampleRef/Default" + tag)) for tag in ("Duration", "SampleRate"))
            self.need(frames > 0 and rate > 0, "%s: a sound of no length" % title)
            if not warped and frames and rate:
                self.need(-1e-6 <= first and stop <= frames / rate + 0.002, "%s goes past its file" % title)
            self.file(title, clip.find("SampleRef/FileRef"))

    def file(self, title, ref):
        """By its full path, and the same file from the set's folder."""
        full, relative, kind = (value(ref, tag, "") for tag in ("Path", "RelativePath", "RelativePathType"))
        self.need(re.match(r"([A-Za-z]:)?[/\\]", full), "%s: %r is no full path" % (title, full))
        if kind == "1" and relative:
            there = os.path.normpath(os.path.join(self.folder, relative))
            self.need(os.path.normcase(there) == os.path.normcase(os.path.normpath(full)),
                      "%s: %r is not its file from the set's folder" % (title, relative))


def problems(path):
    return list(dict.fromkeys(Check(path).found))


def main():
    bad = False
    for path in sys.argv[1:]:
        found = problems(path)
        bad |= bool(found)
        print("%s: %s" % (path, "nothing found" if not found else ""))
        for problem in found[:20]:
            print("   " + problem)
    sys.exit(bad)


if __name__ == "__main__":
    main()

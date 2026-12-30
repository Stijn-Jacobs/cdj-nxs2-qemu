# SPDX-License-Identifier: GPL-2.0-or-later
"""Ableton Live's file (.als): XML, packed with gzip. Ableton documents none of it; the parts in
ableton.parts and their order were read off sets saved by Live 11. A Live refuses a set in which
two targets have one number, and can crash on one that points at a number that is not there or
where a track has another number of clip slots than the set has scenes."""
import gzip
import os
import re
import xml.etree.ElementTree as ET

PARTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ableton.parts")
# Controls that are in the file only: Live's choosers leave them out.
UNLISTED = re.compile("Legacy|MidSideBalance$|SimpleDelayTime|PingPongDelayTime")
BEFORE = -63072000      # the time of an envelope's first event: its value until the next one


def _outline():
    """{part: [(depth, line)]}"""
    parts, lines = {}, None
    with open(PARTS, encoding="utf-8") as f:
        for line in f.read().splitlines():
            text = line.strip()
            if text.startswith("["):
                lines = parts[text[1:-1]] = []
            elif text and not text.startswith("#"):
                lines.append(((len(line) - len(text)) // 2, text))
    return parts


def number(value):
    return "%.15g" % value


class Document:
    """The parts of one set, with numbers of their own."""

    def __init__(self):
        self.outline, self.ids = _outline(), 0

    def id(self):
        self.ids += 1
        return str(self.ids)

    def new(self, name):
        """The one element of a part."""
        holder = ET.Element("part")
        self.fill(holder, name)
        return holder[0]

    def fill(self, parent, name):
        inside = [parent]
        for depth, text in self.outline[name]:
            del inside[depth + 1:]
            if text.startswith("+"):
                self.fill(inside[-1], text[1:])
            else:
                inside.append(self.element(inside[-1], *text.split(" ", 1)))

    def element(self, parent, tag, rest=""):
        kind, _, values = rest.partition(" ")
        if kind == "target":
            return self.target(parent, tag)
        element = ET.SubElement(parent, tag)
        if kind in ("number", "switch", "choice"):
            self.control(element, kind, *values.split())
        elif "=" in rest:
            for name, value in (pair.split("=") for pair in rest.split()):
                element.set(name, self.id() if value == "new" else value)
        elif rest:
            element.set("Value", "" if rest == '""' else rest)
        return element

    def target(self, parent, tag):
        target = ET.SubElement(parent, tag, Id=self.id())
        ET.SubElement(target, "LockEnvelope", Value="0")
        return target

    def control(self, element, kind, value, low="64", high="127"):
        def limits(tag):
            both = ET.SubElement(element, tag)
            ET.SubElement(both, "Min", Value=low)
            ET.SubElement(both, "Max", Value=high)
        ET.SubElement(element, "LomId", Value="0")
        ET.SubElement(element, "Manual", Value=value)
        if kind == "number":
            limits("MidiControllerRange")
        self.target(element, "AutomationTarget")
        if kind == "number":
            self.target(element, "ModulationTarget")
        if kind == "switch":
            limits("MidiCCOnOffThresholds")

    def envelope(self, track, target, points, first=None, event="FloatEvent"):
        """Automation of the control with that target: [(beat, value)], straight lines between them."""
        envelopes = track.find("AutomationEnvelopes/Envelopes")
        envelope = self.new("AutomationEnvelope")
        add(envelopes, envelope)
        put(envelope, "EnvelopeTarget/PointeeId", target)
        events = envelope.find("Automation/Events")
        for beat, value in [(BEFORE, points[0][1] if first is None else first)] + points:
            if event == "BoolEvent":
                value = "true" if value else "false"
            ET.SubElement(events, event, Id=str(len(events)), Time=number(beat),
                          Value=value if isinstance(value, str) else number(value))


def put(element, path, value):
    element.find(path).set("Value", value if isinstance(value, str) else number(value))


def add(parent, element):
    """In a list, whose elements are numbered from 0."""
    element.set("Id", str(len(parent)))
    parent.append(element)


def control(element, value):
    """Set a control; the number automation of it points at."""
    put(element, "Manual", value)
    return element.find("AutomationTarget").get("Id")


def moved(track):
    """The controls of a track that have automation, in the order of its envelopes."""
    held = {element.find("AutomationTarget").get("Id"): element for element in track.iter()
            if element.find("AutomationTarget") is not None}
    pointers = track.findall("AutomationEnvelopes/Envelopes/*/EnvelopeTarget/PointeeId")
    return [held[pointer.get("Value")] for pointer in pointers if pointer.get("Value") in held]


def chooser(track, control):
    """(device, control) of a control in the two choosers of a track's lane: 0 is None, then the devices as they
    come, then the mixer. A device lists its controls as the set does, the mixer in an order of its own."""
    devices = list(track.find("DeviceChain/DeviceChain/Devices"))
    for i, device in enumerate(devices):
        controls = [e for e in device.iter() if e.find("AutomationTarget") is not None and not UNLISTED.search(e.tag)]
        adaptive = [e for e in controls if e.tag == "AdaptiveQ"]        # EQ Eight lists it before the bands, after Scale
        if adaptive:
            controls.remove(adaptive[0])
            controls.insert(3, adaptive[0])
        if control in controls:
            return i + 1, controls.index(control)
    sends = track.findall("DeviceChain/Mixer/Sends/TrackSendHolder/Send")
    return len(devices) + 1, 4 + sends.index(control) if control in sends else {"Speaker": 0, "Pan": 1, "Volume": 2}[control.tag]


def save(path, live_set, version):
    root = ET.Element("Ableton", version)
    root.append(live_set)
    ET.indent(root, "\t")
    part = path + ".part"
    try:
        with open(part, "wb") as f, gzip.GzipFile("", "wb", fileobj=f, mtime=0) as z:
            z.write(ET.tostring(root, "UTF-8", xml_declaration=True))
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)

# SPDX-License-Identifier: GPL-2.0-or-later
"""FL Studio's project file (.flp): the container, and a writer for a project
of audio clips and automation clips on playlist tracks into mixer inserts.

A project is a header and a list of events, each an id and its data; the id's
range gives the data's size. Image-Line documents none of it. The meaning of
the events used here, and the values they have in a channel or a track nothing
was changed on, were read off projects saved by FL Studio 24; the ids of the
mixer's and the tempo's automation targets are those of FL's scripting
(midi.py, REC_*). Everything written is built here: no template project.
The scales of FL's own controls are in flstudio.json.
"""
import json
import math
import os
import struct

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "flstudio.json"), encoding="utf-8") as _file:
    FL = json.load(_file)

PPQ = 96
VERSION = "24.1.0.4212"
BUILD = 4212

TRACKS = 500
INSERTS = 127               # the master, 125 inserts and the "current" one
SLOTS = 10
VOLUME_UNITY, VOLUME_MAX = FL["volume_unity"], FL["volume_max"]
CLIP_UNITY = FL["clip_unity"]
FADER_CURVE = FL["fader_curve"]
MIX_MAX = 12800
CLIP_MAX = 12800            # an automation clip's own MAX that lets it reach a control's top
EQ_RANGE_DB = FL["eq_range_db"]     # of an insert's three EQ bands, 100 steps a dB
EQ_FREQ_DEFAULT, EQ_Q_DEFAULT = zip(*FL["eq_default"])

TEMPO_TARGET = 0x40000005
BPM_MIN, BPM_MAX = FL["bpm"]        # the ends of a tempo automation clip
VOLUME, PAN, SEPARATION, EQ_GAIN, EQ_FREQ, EQ_Q = 192, 193, 194, 208, 216, 224

# A sampler channel's time stretching mode: the pitch goes with the speed, or stays.
RESAMPLE, STRETCH = 0, 5


# -- the container ----------------------------------------------------------------

def read(path):
    """(format, channels, timebase), [(id, data)] of a project."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"FLhd" or data[14:18] != b"FLdt":
        raise ValueError("%s is not an FL Studio project" % path)
    head = struct.unpack_from("<hHH", data, 8)
    at, events = 22, []
    while at < len(data):
        eid = data[at]
        at += 1
        if eid < 192:
            size = 1 if eid < 64 else 2 if eid < 128 else 4
        else:
            size, shift = 0, 0
            while True:
                byte = data[at]
                at += 1
                size |= (byte & 0x7F) << shift
                shift += 7
                if byte < 128:
                    break
        events.append((eid, data[at:at + size]))
        at += size
    return head, events


def write(path, channels, events):
    body = bytearray()
    for eid, data in events:
        body.append(eid)
        if eid >= 192:
            size = len(data)
            while True:
                body.append(size & 0x7F | (0x80 if size > 0x7F else 0))
                size >>= 7
                if not size:
                    break
        body += data
    with open(path, "wb") as f:
        f.write(b"FLhd" + struct.pack("<IhHH", 6, 0, channels, PPQ))
        f.write(b"FLdt" + struct.pack("<I", len(body)) + body)


def num(eid, value):
    return eid, (value % (1 << 32)).to_bytes(4, "little")[:1 if eid < 64 else 2 if eid < 128 else 4]


def blob(eid, *words):
    """Data of 32-bit words."""
    return eid, struct.pack("<%dI" % len(words), *(w % (1 << 32) for w in words))


def text(eid, value):
    return eid, (value + "\0").encode("utf-16le")


ONE = 0x3F800000            # 1.0 as a float


# -- a channel --------------------------------------------------------------------

def _channel(iid, kind, name, color, group, insert, stretch_units=0, stretch_mode=RESAMPLE, points=None,
             sample=None, top=0):
    """One channel of the rack: kind 4 an audio clip, 5 an automation clip, whose top gives `top`
    of CLIP_MAX."""
    audio = sample is not None
    wrapper = (0, 0, -1, 0, 80, 3 if audio else 5, 0, 0, 0, 618, 6, 0, 0)
    ev = [num(64, iid), num(21, kind), text(201, ""), blob(212, *wrapper), text(203, name),
          num(155, 0), num(128, color), num(41, 1), num(0, 1),
          blob(209, 0, 6400, 0, 4, 144),
          num(138, 0x00800080), num(139, 0x00010000), num(89, 0), num(97, 128), num(48, 0), num(69, 128),
          num(86, 256), num(71, 1024), num(83, 0), num(74, 0), num(75, 0), num(76, 0), num(85, 2048),
          num(131, 0x00800000), num(70, 0), num(22, insert)]
    levels = (6400, CLIP_UNITY, 0, 256, 0, 0) if audio else (0, top, 0, 256, 0, 0)
    ev += [blob(219, *levels), blob(229, 0, 12800, 0, 0, 0), (221, struct.pack("<IIB", 0 if audio else 1, 500, 0))]
    ev.append((215, _parameters(audio, stretch_units, stretch_mode)))
    # 143, the sampler's flags, stays 2: with bit 8 set FL does not stretch the sample.
    ev += [num(132, 0), num(144, 0), num(145, group)]
    if points is not None:
        ev.append((234, points))
    ev += [num(32, 0), blob(228, 100, 0, 0, 0), blob(228, 60, 0, 0, 0)]
    for i in range(5):
        # Envelope and LFO of panning, volume, cutoff, resonance and pitch, all off.
        ev.append(blob(218, 4 if i == 1 else 0, 0, 100, 20000, 20000, 30000, 50, 20000, 0, 100, 20000, 0,
                       32950, 0, 0, 0, -101 if i == 1 else 0))
    ev += [num(143, 2 if audio else 3), num(20, 0)]
    if audio:
        ev.append(text(196, sample))
    return ev


def _parameters(audio, stretch_units, stretch_mode):
    words = [0] * 42
    words[0], words[2], words[3], words[4] = 140 if audio else -1, 1, -1, 60
    words[5:10] = [ONE] * 5
    words[11], words[12] = (3, 0) if audio else (1, -1)
    words[13], words[14], words[15], words[16], words[18] = 1024, 48, 65536, 1447, 256
    words[20], words[23] = 0x01000000 if audio else 0, 1
    # Time (in 1/192 beat), pitch, multiplier and mode of the stretching.
    words[24], words[27] = stretch_units, stretch_mode
    words[28], words[29], words[30] = 2, -2, -1
    words[35], words[38], words[39], words[41] = 0x3FF00000, -1, 257, 0x3FE00000
    return blob(215, *words)[1]


def _automation(points):
    """The data of an automation clip: points (beat, 0..1), straight lines between."""
    out = bytearray(struct.pack("<IIBII", 1, 64, 0, 4, 3))
    out += struct.pack("<I", len(points))
    last = 0.0
    for i, (beat, value) in enumerate(points):
        out += struct.pack("<ddfI", beat - last if i else beat, value, 0.0, 0x02000000 if i else 0)
        last = beat
    tail = (1, -1, -1, -1, -1, 128, 128, 0, 128, 5, 3, 1, 0, 0, 0, 0x3FF00000, 0, 0, 1, 0, -1, -1, -1,
            0, 0, 0, 0, 0)
    return bytes(out + blob(0, *tail)[1])


# -- the project ------------------------------------------------------------------

class Insert:
    def __init__(self, name, color=0x565148, to=(0,)):
        self.name, self.color, self.to = name, color, to
        self.volume, self.eq = VOLUME_UNITY, [0, 0, 0]
        self.eq_freq, self.eq_q = list(EQ_FREQ_DEFAULT), list(EQ_Q_DEFAULT)
        self.plugin = None      # (name, state) of the effect in its first slot
        self.mix = MIX_MAX      # how much of the sound goes through that


class Project:
    """A project being put together; `save` writes it."""

    def __init__(self, title, bpm):
        self.title, self.bpm = title, bpm
        self.channels, self.links, self.clips, self.tracks = [], [], [], []
        self.markers = []        # (tick, name)
        self.inserts = {}

    def track(self, name, color, muted=False, grouped=False):
        """A playlist track, its number. A grouped one belongs to the group of the track above it."""
        self.tracks.append((name, color, muted, grouped))
        return len(self.tracks)

    def insert(self, number, name, color, to=0):
        """The mixer insert of that number, which plays into insert `to`, or into several."""
        if number not in self.inserts:
            self.inserts[number] = Insert(name, color, (to,) if isinstance(to, int) else tuple(to))
        return self.inserts[number]

    def sample(self, name, path, color, stretch_units=0, stretch_mode=RESAMPLE, insert=0):
        """An audio clip channel; `stretch_units` is what the whole sample lasts, in 1/192 beat."""
        iid = len(self.channels)
        self.channels.append(_channel(iid, 4, name, color, 0, insert, stretch_units, stretch_mode, sample=path))
        return iid

    def automation(self, name, targets, points, color, track, end_tick, top=1.0, formula=None):
        """An automation clip over the whole project. Every one of `targets` follows it: the points
        are what they get, and `top` is what they get at the clip's very top. Or, with a mapping
        `formula` on the way, the points are what goes into that."""
        iid = len(self.channels)
        most = min(CLIP_MAX, math.ceil(top * CLIP_MAX - 1e-6))
        points = [(beat, min(1.0, value * CLIP_MAX / most)) for beat, value in points]
        self.channels.append(_channel(iid, 5, name, color, 1, 0, points=_automation(points), top=most))
        for target in targets:
            self.links.append((227, struct.pack("<HHIIII", 0, iid, 0, target, 8, 0x1D5)))
            if formula:
                self.links.append(text(230, formula))
        self.clip(iid, track, 0, end_tick, 0.0, end_tick / PPQ)

    def clip(self, iid, track, tick, length, start, end):
        """A clip on the playlist. `start` and `end` are what it plays: milliseconds into
        an audio file as recorded, beats into an automation clip."""
        self.clips.append((tick, struct.pack("<IHHIHHIIff", tick, 20480, iid, length, TRACKS - track, 0,
                                             0x00400078, 0x80806440, start, end)
                           + struct.pack("<I16xfI", 0x40 + len(self.clips), 1.0, 0)))

    def marker(self, tick, name):
        """A time marker above the playlist."""
        self.markers.append((tick, name))

    def save(self, path):
        events = [(199, VERSION.encode() + b"\0"), num(159, BUILD), num(28, 1), num(37, 1),
                  num(156, round(self.bpm * 1000)),
                  num(67, 1), num(9, 1), num(11, 0), num(80, 0), num(17, 4), num(18, 4), num(35, 1),
                  num(23, 0), num(44, 1), num(30, 1), num(10, 0), text(194, self.title), text(206, ""),
                  num(167, 1), text(231, "Audio"), text(231, "Automation"), num(146, -1)]
        events += self.links
        for channel in self.channels:
            events += channel
        events += [num(99, 0), text(241, "Arrangement"), num(36, 0),
                   (233, b"".join(item for _, item in sorted(self.clips, key=lambda c: c[0])))]
        for tick, name in self.markers:
            events += [num(148, tick), text(205, name)]
        events += self._track_events()
        events += self._mixer_events()
        write(path, len(self.channels), events)

    def _track_events(self):
        out = []
        for i in range(TRACKS):
            name, color, muted, grouped = self.tracks[i] if i < len(self.tracks) else (None, 0x565148, False, False)
            data = struct.pack("<IIIBfiBIIIIIIBB", i + 1, color, 0, not muted, 1.0, -1, 0, 0, 0, 5, 0, 1, 0,
                               grouped, 0)
            out += [(238, data + bytes(6) + b"\xff" * 8 + b"\x01" + bytes(4)), num(43, 1 if name else 0)]
            if name:
                out.append(text(239, name))
        return out

    def _mixer_events(self):
        out = [num(100, 0), num(29, 1), num(39, 1), num(40, 0), num(31, 0), num(38, 1)]
        for number in range(INSERTS):
            insert = self.inserts.get(number)
            if insert and number:
                out += [blob(149, insert.color), num(42, 0), text(204, insert.name)]
            else:
                out.append(num(42, 0))
            out.append((236, struct.pack("<III", 0, 0x4C if number else 0x0C, 0)))
            for slot in range(SLOTS):
                if insert and insert.plugin and not slot:
                    name, state = insert.plugin
                    out += [text(201, name), blob(212, number, slot, 2, 0, 0x140, *[0] * 8),
                            num(155, 0), num(128, 0x565148), num(41, 0), (213, state)]
                out.append(num(98, slot))
            routes = bytearray(INSERTS)
            if number:
                for to in insert.to if insert else (0,):
                    routes[to] = 1
            # 154 and 147 are the audio input and output. FL asks about a project whose
            # master has no output; 0 is the first one.
            out += [(235, bytes(routes)), num(165, 3), num(166, 0), num(154, -1), num(147, -1 if number else 0)]
        return out + [(225, self._mixer_values()), num(133, 935), blob(243, -2, 0), num(47, 0)]

    def _mixer_values(self):
        """The knobs of the master and of every insert in use: 12 bytes each."""
        out = bytearray()
        for number in sorted({0} | set(self.inserts)):
            insert = self.inserts.get(number) or Insert("")
            values = [(0, 1), (1, insert.mix), (VOLUME, insert.volume), (PAN, 0), (SEPARATION, 0)]
            values += [(EQ_GAIN + band, insert.eq[band]) for band in range(3)]
            values += [(EQ_FREQ + band, insert.eq_freq[band]) for band in range(3)]
            values += [(EQ_Q + band, insert.eq_q[band]) for band in range(3)]
            for param, value in values:
                out += struct.pack("<IBBHi", 0, param, 0x1F, 0x2000 + number * 64, value)
        return bytes(out)


def volume_target(insert):
    return ((0x2000 + insert * 64) << 16) + 0x1F00 + VOLUME


def mix_target(insert):
    return ((0x2000 + insert * 64) << 16) + 0x1F00 + 1


def knob_target(insert, knob):
    """A knob of the effect in an insert's first slot."""
    return ((0x2000 + insert * 64) << 16) + 0x8000 + knob


def eq_target(insert, band):
    """`band` 0 low, 1 mid, 2 high."""
    return ((0x2000 + insert * 64) << 16) + 0x1F00 + EQ_GAIN + band


def gain_of(volume):
    """The linear gain of a mixer volume, 0..1 of its travel."""
    return math.expm1(FADER_CURVE * volume) / math.expm1(FADER_CURVE * VOLUME_UNITY / VOLUME_MAX)


MAX_GAIN = gain_of(1.0)


def volume_of(gain):
    """The mixer volume, 0..1 of its travel, that gives a linear gain."""
    full = math.expm1(FADER_CURVE * VOLUME_UNITY / VOLUME_MAX)
    return min(1.0, math.log1p(max(gain, 0.0) * full) / FADER_CURVE)


def eq_of(db):
    return min(1.0, max(0.0, 0.5 + db / (2 * EQ_RANGE_DB)))


def tempo_of(bpm):
    return min(1.0, max(0.0, (bpm - BPM_MIN) / (BPM_MAX - BPM_MIN)))

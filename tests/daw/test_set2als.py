# SPDX-License-Identifier: GPL-2.0-or-later
"""The Live Set of a set log, read back: numbers, references, where each clip plays, lanes, files.
No Live is needed, and none has opened one: this is the file against its own structure."""
import copy
import gzip
import math
import os
import xml.etree.ElementTree as ET

import pytest

import als
import alscheck
import effects
import set2als
import setlog
from test_set2flp import MIXER, Log, two_decks, wav, with_effects

RECORDING = setlog.RECORDING % ""
LIVE = setlog.daw("ableton")


def value(element, path):
    return element.find(path).get("Value")


class Project:
    def __init__(self, log, **how):
        log.export()        # writes set.jsonl
        self.path = os.path.join(log.folder, "set.als")
        self.notes = set2als.Export(log.folder, self.path, **how).run()
        with gzip.open(self.path) as f:
            self.root = ET.fromstring(f.read())
        self.set = self.root.find("LiveSet")
        self.master = self.set.find("MasterTrack")
        self.tracks = {value(t, "Name/EffectiveName"): t for t in self.set.find("Tracks")}
        assert not alscheck.problems(self.path)
        self.tempo = self.lane(self.master, "DeviceChain/Mixer/Tempo")

    def elements(self, name):
        return self.tracks[name].findall("DeviceChain/MainSequencer/Sample/ArrangerAutomation/Events/AudioClip")

    def clips(self, name):
        """[(first beat, last beat, what plays at a beat of the project in seconds of the file)]"""
        out = []
        for clip in self.elements(name):
            first, last = float(value(clip, "CurrentStart")), float(value(clip, "CurrentEnd"))
            start, end = float(value(clip, "Loop/LoopStart")), float(value(clip, "Loop/LoopEnd"))
            if value(clip, "IsWarped") == "false":      # in seconds, whatever the tempo does
                out.append((first, last, lambda beat, a=first, b=last, s=start, e=end: s + (beat - a) / (b - a) * (e - s)))
                continue
            assert end - start == pytest.approx(last - first)
            (s0, b0), (s1, b1) = [(float(m.get("SecTime")), float(m.get("BeatTime"))) for m in clip.iter("WarpMarker")]
            out.append((first, last, lambda beat, a=first, s=start, r=(s1 - s0) / (b1 - b0): (beat - a + s) * r))
        return out

    def lane(self, track, control):
        """[(beat, value)] of a control's automation, without the event before all others."""
        target = track.find(control + "/AutomationTarget").get("Id")
        for envelope in track.iter("AutomationEnvelope"):
            if value(envelope, "EnvelopeTarget/PointeeId") == target:
                return [(float(e.get("Time")), float(e.get("Value"))) for e in envelope.iter("FloatEvent")][1:]

    def device(self, name, tag):
        return self.tracks[name].find("DeviceChain/DeviceChain/Devices/" + tag)

    def knob(self, name, control):
        """What a control of a track is at a beat."""
        element = self.tracks[name].find("DeviceChain/" + control)
        target = element.find("AutomationTarget").get("Id")
        for envelope in self.tracks[name].iter("AutomationEnvelope"):
            if value(envelope, "EnvelopeTarget/PointeeId") == target:
                events = list(envelope.find("Automation/Events"))
                points = [(float(e.get("Time")), e.get("Value")) for e in events]
                if events[0].tag != "FloatEvent":
                    return lambda beat: [v for at, v in points if at <= beat][-1]
                points = [(at, float(v)) for at, v in points]
                return lambda beat: next(v0 + (v1 - v0) * (beat - b0) / (b1 - b0) for (b0, v0), (b1, v1) in
                                         zip(points, points[1:] + [(1e9, points[-1][1])]) if b0 <= beat < b1)
        still = value(element, "Manual")
        return lambda beat: still if element.find("MidiControllerRange") is None else float(still)

    def gain(self, name, beat):
        """From a track's devices to its output, but for the EQ and the effects."""
        gain = self.knob(name, "Mixer/Volume")(beat)
        utility = self.device(name, "StereoGain")
        return gain * (1 if utility is None else self.knob(name, "DeviceChain/Devices/StereoGain/Gain")(beat))

    def way(self, name):
        """The track, and the groups it goes through."""
        by_id, out = {t.get("Id"): name for name, t in self.tracks.items()}, []
        while name:
            out.append(name)
            name = by_id.get(value(self.tracks[name], "TrackGroupId"))
        return out

    def volume(self, name):
        volume = "DeviceChain/Mixer/Volume"
        return float(value(self.tracks[name], volume + "/Manual")), self.lane(self.tracks[name], volume)

    def muted(self, name):
        return value(self.tracks[name], "DeviceChain/Mixer/Speaker/Manual") == "false"


@pytest.fixture
def log(tmp_path):
    return Log(tmp_path)


def test_two_decks_in_step_each_play_their_own_file_at_their_own_speed(log):
    log.load(1, "a.wav", 120, 100)
    log.load(2, "b.wav", 126, 100, keylock=True)
    log.play(1, 0, 50, 10, 1.0, jitter=0.002)
    log.play(2, 20, 60, 5, 120 / 126)
    project = Project(log)
    assert float(value(project.master, "DeviceChain/Mixer/Tempo/Manual")) == pytest.approx(120, abs=0.02)
    first, last, at = project.clips("Deck 1")[0]
    assert (at(first), at(first + 60)) == (pytest.approx(10, abs=0.004), pytest.approx(40, abs=0.004))
    begin, end, at = project.clips("Deck 2")[0]
    assert begin - first == pytest.approx(40, abs=0.02) and end - begin == pytest.approx(80, abs=0.04)
    assert at(begin) == pytest.approx(5, abs=0.004) and at(end) == pytest.approx(5 + 40 * 120 / 126, abs=0.01)
    (one,), (two,) = project.elements("Deck 1"), project.elements("Deck 2")
    assert (value(one, "IsWarped"), value(two, "IsWarped"), value(two, "WarpMode")) == ("false", "true", "6")
    assert (value(one, "SampleRef/DefaultDuration"), value(one, "SampleRef/DefaultSampleRate")) == ("800000", "8000")


def test_a_deck_without_key_lock_changes_pitch(log):
    log.load(1, "a.wav", 120, 100)
    log.load(2, "b.wav", 126, 100)
    log.play(1, 0, 50, 0, 1.0)
    log.play(2, 20, 60, 5, 120 / 126)
    clip, = Project(log).elements("Deck 2")
    assert (value(clip, "IsWarped"), value(clip, "WarpMode")) == ("true", "3")


def test_a_jump_is_two_clips_on_the_same_beat(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 10, 0, 1.0)
    log.rows.pop()          # it plays on
    log.add(10, 1, "jump", {"from": 10, "to": 50, "why": "cue"})
    for k in range(1, 200):
        log.add(10 + k / 20, 1, "pos", 50 + k / 20)
    log.add(20, 1, "stop", 60)
    before, after = Project(log).clips("Deck 1")
    assert before[2](before[1]) == pytest.approx(10, abs=0.01)
    assert after[0] == pytest.approx(before[1], abs=0.01) and after[2](after[0]) == pytest.approx(50, abs=0.01)
    assert after[2](after[1]) == pytest.approx(60, abs=0.01)


def test_the_tempo_steps_and_the_recording_keeps_its_own_speed(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 2, 20, 0, 1.0)
    log.rows.pop()
    for k in range(200):
        log.add(20 + k / 20, 1, "pos", 18 + k / 20 * 1.05)
    log.add(30, 1, "stop", 28.5)
    wav(os.path.join(log.folder, "master.wav"), 33)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    assert Project(log).tempo == []         # one tempo: only the event before all others
    project = Project(log, follow_tempo=True)
    (at0, bpm0), (at1, held), (at2, bpm2) = project.tempo
    assert at0 == 0 and bpm0 == held == pytest.approx(120, abs=0.05) and at1 == at2 and bpm2 == pytest.approx(126, abs=0.3)
    first, last, at = project.clips(RECORDING)[0]
    assert (at(first), at(last)) == (pytest.approx(2, abs=0.01), pytest.approx(33, abs=0.001))
    # The beats it covers last as long as the sound by the set's own tempo.
    assert (at1 - first) * 60 / bpm0 + (last - at1) * 60 / bpm2 == pytest.approx(at(last) - at(first), abs=0.001)
    assert project.muted(RECORDING) and value(project.elements(RECORDING)[0], "IsWarped") == "false"


def test_every_gain_is_on_the_way_to_the_master_once(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(0, 1, "trim", 2.5)
    for t, gain in ((0, 0.0), (10, 0.0), (10.1, 0.5), (10.2, 1.0)):
        log.add(t, 1, "fader", gain)
    log.add(0, 1, "xfader_gain", 0.7)
    log.add(0, 0, "master", 0.4)
    project = Project(log)
    way = project.way("Deck 1")
    assert way == ["Deck 1", "Deck 1 fader", "Deck 1 crossfader", "MASTER"]
    assert list(project.tracks) == way[::-1]
    for beat, fader in ((0, 0), (20.2, 0.5), (60, 1)):
        assert math.prod(project.gain(name, beat) for name in way) == pytest.approx(2.5 * 0.7 * 0.4 * fader, rel=0.02, abs=3e-4)
    # The fader all the way open is at the top of its lane, all the way shut at the bottom.
    start, lane = project.volume("Deck 1 fader")
    assert start == LIVE["min_gain"] and lane[-1][1] == LIVE["max_gain"]
    assert project.device("Deck 1 crossfader", "StereoGain") is None    # it did not move: it has no lane
    # No step of a line is so large that it matters whether Live draws it in gain or in dB.
    assert all(abs(20 * math.log10(b / a)) <= set2als.STEP_DB + 1e-6 for (_, a), (_, b) in zip(lane, lane[1:]))
    half = next(beat for beat, v in lane if v >= LIVE["max_gain"] / 2)
    assert max(beat for beat, v in lane if v == start) <= half <= lane[-1][0]


def test_a_line_keeps_its_course_through_the_points_put_in_it():
    points = set2als.Export.by_steps([(0, 0.1), (10, 1.0), (10, 0.5), (12, 0.5)])
    assert points[0] == (0, 0.1) and points[-3:] == [(10, 1.0), (10, 0.5), (12, 0.5)]
    assert all(v == pytest.approx(0.1 + 0.09 * beat) for beat, v in points[:-2]) and len(points) == 23


def test_an_eq_kill_moves_the_bands_of_its_own_knob(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    for t, db in ((0, 0.0), *zip((10, 20), MIXER["eq"]["knob_db"])):
        log.add(t, 1, "eq_low", db)
    project = Project(log)
    track = project.tracks["Deck 1"]
    eq = track.find("DeviceChain/DeviceChain/Devices/Eq8")
    bands = [eq.find("Bands.%d/ParameterA" % i) for i in range(8)]
    assert [value(b, "IsOn/Manual") for b in bands] == ["true"] * 6 + ["false"] * 2
    assert [value(b, "Mode/Manual") for b in bands[:6]] == ["2", "2", "3", "3", "5", "5"]
    lanes = [project.lane(track, "DeviceChain/DeviceChain/Devices/Eq8/Bands.%d/ParameterA/Gain" % i) for i in range(8)]
    half, full = MIXER["eq"]["ableton"]["set_db"][0]
    assert sorted({v for _, v in lanes[0]}) == [full, half, 0]
    assert lanes[1] == lanes[0] and lanes[2:] == [None] * 6


def test_a_set_from_before_live_was_a_choice_has_its_players_eq(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(0, 1, "eq_low", -4.26)
    log.rows[1]["value"] = {"eq": {k: v for k, v in MIXER["eq"].items() if k != "ableton"}}
    assert list(Project(log).root.iter("Eq8"))
    log.rows[0]["value"]["player"] = "a deck of tomorrow"
    project = Project(log)
    assert not list(project.root.iter("Eq8")) and [n for n in project.notes if "EQ" in n]


def test_a_set_without_a_mixer_has_only_the_decks(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(5, 0, "mark", None)
    project = Project(log)
    assert list(project.tracks) == ["Deck 1"] and not list(project.root.iter("Eq8"))
    mark, = project.set.find("Locators/Locators")
    assert (value(mark, "Name"), float(value(mark, "Time"))) == ("Mark 1", pytest.approx(10))


def test_the_sound_is_named_by_its_path_and_from_the_sets_folder(log):
    log.load(1, "a & b.wav", 120, 4)
    log.play(1, 0, 3, 0, 1.0)
    ref = next(Project(log).root.iter("FileRef"))
    assert (value(ref, "RelativePathType"), value(ref, "RelativePath")) == ("1", "tracks/a & b.wav")
    assert os.path.samefile(value(ref, "Path"), os.path.join(log.folder, "tracks", "a & b.wav"))
    next(r for r in log.rows if r["event"] == "load")["value"]["file"] = "tracks/gone.wav"
    assert Project(log).notes == ["missing: tracks/gone.wav"]


def test_an_effect_is_the_recorded_deck_in_place_of_the_track(tmp_path):
    log = with_effects(tmp_path)
    project = Project(log)
    at = lambda name: sorted((round(first / 2, 3), round(last / 2, 3)) for first, last, _ in project.clips(name))
    assert at("Deck 1 effects") == [(10, 12)] and at("Effects on MASTER") == [(12, 20)]
    assert at("Deck 2") == [(0, 12), (20, 60)] and at("Deck 2 without effects") == [(12, 20)]
    assert project.muted("Deck 2 without effects") and not project.muted("Deck 1 effects")
    assert [value(m, "Name") for m in project.set.find("Locators/Locators")] == ["Deck 1 hot cue 3"]
    _first, _last, sound = project.clips("Effects on MASTER")[0]
    assert sound(24) == pytest.approx(12, abs=1e-4)
    assert "Deck 1 effects" not in Project(log, effects="none").tracks


def test_it_says_it_is_of_the_oldest_live_that_can_find_the_sound(log):
    log.load(1, "a.wav", 120, 4)
    log.play(1, 0, 3, 0, 1.0)
    project = Project(log)
    assert project.root.tag == "Ableton" and project.root.attrib == LIVE["version"]
    assert project.root.get("MinorVersion").startswith("11.0_")
    with open(project.path, "rb") as f:
        first = f.read()
    assert first[:2] == b"\x1f\x8b"
    Project(log)
    with open(project.path, "rb") as f:
        assert f.read() == first            # the same set gives the same file


def with_own(folder, beat_fx="ECHO"):
    """Deck 1 at 120 with FILTER from 1 to 6 s, its knob turned down from 2 to 4 s, and a BEAT FX of half a second from
    10 to 14 s whose depth goes past where it takes the deck away at 12 s."""
    log = two_decks(folder)
    for t, deck, event, v in ((0, 1, "fader", 0.5), (5, 1, "fader", 1.0), (0, 0, "master", 0.4), (0, 0, "color_parameter", 0.5),
                              (0, 1, "color", 0.0), (1, 1, "color_fx", "FILTER"), (6, 1, "color_fx", None)):
        log.add(t, deck, event, v)
    for k in range(41):
        log.add(2 + k / 20, 1, "color", -k / 50)
    for t, on, depth in ((0, False, 0.5), (10, True, 0.5), (12, True, 0.9), (14, False, 0.9)):
        log.add(t, 0, "beatfx", {"name": beat_fx, "on": on, "deck": 1, "depth": depth, "time_ms": 500})
    wav(os.path.join(log.folder, "piece.wav"), 12)
    for begin, end, name in ((1.0, 6.5, "FILTER"), (10.0, 17.0, beat_fx)):
        log.add(end, 1, "audio", {"file": "piece.wav", "role": "effects", "start": begin, "begin": begin, "end": end, "names": [name]})
    return log


def test_the_filter_is_lives_own_with_the_players_knob_in_its_lanes(tmp_path):
    log = with_own(tmp_path)
    log.add(0.5, 0, "color_parameter", 0.85)
    project = Project(log, effects="daw")
    assert "Deck 1 effects" not in project.tracks and len(project.clips("Deck 1")) == 1
    knob = lambda name: project.knob("Deck 1", "DeviceChain/Devices/" + name)
    laws = effects.parts(effects.own(MIXER, LIVE)["color_fx", "FILTER"])[0]["laws"]
    for t in (3.025, 3.625, 4.5, 5.5):
        inputs = {"color": -min(t - 2, 2) / 2.5, "color_parameter": 0.85}
        said = {name: effects.value(laws[name], inputs) for name in laws}
        beat = t * 2
        assert knob("AutoFilter/On")(beat) == "true" and knob("AutoFilter/FilterType")(beat) == "0"
        # one step of the player's knob is up to 3 % of the frequency
        assert 440 * 2 ** ((knob("AutoFilter/Cutoff")(beat) - 69) / 12) == pytest.approx(said["hz"], rel=0.04)
        x = knob("AutoFilter/Resonance")(beat)
        assert 1 / (0.5 + 2 * x / (1 - x)) == pytest.approx(said["damping"], rel=0.01)
        assert knob("StereoGain/Gain")(beat) == pytest.approx(said["level"], abs=0.02)
    assert knob("AutoFilter/On")(1) == knob("AutoFilter/On")(20) == "false"
    assert knob("StereoGain/Gain")(1) == knob("StereoGain/Gain")(20) == 1
    assert (knob("AutoFilter/Slope")(0), knob("AutoFilter/CircuitLpHp")(0)) == ("false", "0")     # 12 dB, Clean


@pytest.mark.parametrize("color, on", [(-0.005, False), (-0.02, True), (-0.05, True), (-0.08, True), (-0.1, True), (0.05, False), (0.1, True)])
def test_a_filter_that_is_partly_dry_is_one_that_sounds_close(tmp_path, color, on):
    """Near its middle the player's knob mixes, and Auto Filter cannot."""
    log = two_decks(tmp_path)
    for event, v in (("color_fx", "FILTER"), ("color", color), ("color_parameter", 0.5)):
        log.add(0, 1, event, v)
    wav(os.path.join(log.folder, "piece.wav"), 12)
    log.add(6, 1, "audio", {"file": "piece.wav", "role": "effects", "start": 0, "begin": 0, "end": 6, "names": ["FILTER"]})
    project = Project(log, effects="daw")
    knob = lambda name: project.knob("Deck 1", "DeviceChain/Devices/AutoFilter/" + name)(4)
    laws = effects.parts(effects.own(MIXER, LIVE)["color_fx", "FILTER"])[0]["laws"]
    said = {name: effects.value(law, {"color": color, "color_parameter": 0.5}) for name, law in laws.items()}
    assert knob("On") == str(on).lower()
    if color > 0:
        return
    x = knob("Resonance")
    written = 440 * 2 ** ((knob("Cutoff") - 69) / 12), 1 / (0.5 + 2 * x / (1 - x)), 1.0 if on else 0.0
    for f in (100, 1000, 4000, 8000, 10000, 12000):
        level = []
        for hz, damping, mix in (written, (said["hz"], said["damping"], said["mix"])):
            s = 1j * math.tan(math.pi * f / 44100) / math.tan(math.pi * hz / 44100)
            level.append(20 * math.log10(abs(1 - mix + mix / (s * s + damping * s + 1))))
        assert level[0] == pytest.approx(level[1], abs=0.5 if f <= 4000 else 2.6), f


def test_a_track_opens_with_a_lane_for_each_control_that_moved(tmp_path):
    """By the numbers Live 12 has for them: seen in it, and the EQ's in a set it saved."""
    log = with_own(tmp_path)
    log.add(0.5, 0, "color_parameter", 0.85)
    for t, trim, low in ((0, 1.0, 0.0), (5, 1.5, -10.0)):
        log.add(t, 1, "trim", trim)
        log.add(t, 1, "eq_low", low)
    project = Project(log, effects="daw")
    shown = {name: [(value(lane, "SelectedDevice"), value(lane, "SelectedEnvelope")) for lane in
                    track.find("DeviceChain/AutomationLanes/AutomationLanes")] for name, track in project.tracks.items()}
    # EQ Eight, Auto Filter, Utility and the mixer: volume, the gain of two bands, then cutoff, on, resonance and gain
    assert set(shown["Deck 1"]) >= {("4", "2"), ("1", "7"), ("1", "17"), ("2", "5"), ("2", "0"), ("3", "9")}
    assert shown["Deck 1 fader"] == [("2", "2")] and ("1", "4") in shown["Deck 1 under ECHO"] and shown["Deck 2"] == [("0", "0")]
    assert value(project.set, "AutomationMode") == "true" and value(project.set, "ChooserBar") == "0"
    navigator = project.set.find("SequencerNavigator")
    ends = [float(value(clip, "CurrentEnd")) for clip in project.set.iter("AudioClip")]
    assert float(value(navigator, "BeatTimeHelper/CurrentZoom")) * float(navigator.find("ClientSize").get("X")) >= max(ends) * 0.99


def test_a_filter_damped_more_than_lives_has_a_bell_beside_it(tmp_path):
    """Auto Filter and the bell together are the player's filter, and the bell is flat while the effect is off."""
    log = with_own(tmp_path)
    log.add(3, 0, "color_parameter", 0.0)
    project = Project(log, effects="daw")
    auto, bell = (lambda name, at=at: project.knob("Deck 1", "DeviceChain/Devices/" + at + name)(10)
                  for at in ("AutoFilter/", "Eq8/Bands.0/ParameterA/"))
    assert auto("Resonance") == pytest.approx(0, abs=0.001) and bell("Mode") == str(LIVE["eq_modes"]["bell"])
    hz, a = 440 * 2 ** ((auto("Cutoff") - 69) / 12), 10 ** (bell("Gain") / 40)
    laws = effects.parts(effects.own(MIXER, LIVE)["color_fx", "FILTER"])[0]["laws"]
    damping = effects.value(laws["damping"], {"color": -0.8, "color_parameter": 0.0})
    assert damping > 2.2 and bell("Freq") == pytest.approx(hz, rel=0.01)
    assert (a / bell("Q"), 1 / (a * bell("Q"))) == (pytest.approx(2, rel=0.01), pytest.approx(damping, rel=0.01))
    assert project.knob("Deck 1", "DeviceChain/Devices/Eq8/Bands.0/ParameterA/Gain")(20) == 0


def test_a_gate_is_earlier_by_what_live_is_late():
    points = [(1.0, 1.0), (2.0, 1.0), (2.003, 0.0), (3.0, 0.0), (3.003, 1.0), (4.0, 1.0)]
    early = set2als.Export.sooner(points, {"up": 2, "down": 1})
    assert [round((t - u) * 1000, 6) for (t, _), (u, _) in zip(points, early)] == [0, 1, 1, 2, 2, 0]
    assert [v for _, v in early] == [v for _, v in points]


@pytest.mark.parametrize("name, feedback, tail", [("ECHO", 0.7, 1), ("DELAY", 0.0, 0)])
def test_an_echo_is_a_return_the_deck_sends_to(tmp_path, name, feedback, tail):
    project = Project(with_own(tmp_path, name), effects="daw")
    back, under = "Deck 1 " + name, "Deck 1 under " + name
    assert list(project.tracks)[-1] == back and project.tracks[back].tag == "ReturnTrack"
    assert project.way("Deck 1") == ["Deck 1", "Deck 1 fader", under, "MASTER"]
    # From the group that turns the deck down, before its volume: past the fader, not past MASTER, that the return has itself.
    send = project.knob(under, "Mixer/Sends/TrackSendHolder/Send")
    assert value(project.set, "SendsPre/SendPreBool") == "true"
    assert [send(beat) for beat in (19, 21, 27, 29)] == [LIVE["min_gain"], 1, 1, LIVE["min_gain"]]
    assert value(project.tracks["Deck 2"], "DeviceChain/Mixer/Sends/TrackSendHolder/Send/Manual") == str(LIVE["min_gain"])
    knob = lambda control: project.knob(back, "DeviceChain/Devices/Delay/" + control)
    assert knob("DelayLine_TimeL")(22) == knob("DelayLine_TimeR")(22) == pytest.approx(0.5)
    assert knob("Feedback")(22) == pytest.approx(feedback) and knob("DryWet")(22) == 1 and knob("Filter_On")(22) == "false"
    wet = effects.value(effects.own(MIXER, LIVE)["beat_fx", name]["laws"]["wet"], {"depth": 0.5})
    # The deck without what its fader and MASTER do, before the first echo, after it, turned past the middle, and switched off.
    for beat, dry, echo in ((20.5, 1, wet), (23, 1, wet), (26, 1 - (0.9 - 0.75) / (0.99023 - 0.75), 1), (30, 1, tail)):
        assert project.gain(under, beat) == pytest.approx(dry, abs=0.01)
        assert project.gain(back, beat) / project.gain("MASTER", beat) == pytest.approx(max(echo, LIVE["min_gain"]), rel=0.01)


def test_an_echo_that_leaves_the_deck_as_loud_is_sent_past_the_fader(tmp_path):
    """Live turns such a send down with every group round it, so the return has no lane for MASTER."""
    log = with_own(tmp_path)
    for row in log.rows:
        if row["event"] == "beatfx":
            row["value"]["depth"] = 0.5
    log.add(20, 0, "master", 0.2)
    project = Project(log, effects="daw")
    assert project.way("Deck 1") == ["Deck 1", "Deck 1 fader", "MASTER"]
    assert value(project.set, "SendsPre/SendPreBool") == "false"
    assert project.knob("Deck 1 fader", "Mixer/Sends/TrackSendHolder/Send")(22) == 1
    assert project.volume("Deck 1 ECHO") == (1, None) and project.volume("MASTER")[1]


@pytest.mark.parametrize("encoder, lead", [(b"LAME3.100", 0.0), (b"Lavc60.31", 1152 / 44100)])
def test_an_mp3_begins_where_live_has_the_players_position(tmp_path, encoder, lead):
    """Rendered by Live 12: it decodes the information frame, whoever wrote it."""
    log = Log(tmp_path)
    log.load(1, "Track.mp3", 120.0, 8.0)
    log.play(1, 0, 4, 2.0, 1.0)
    frame = b"\xff\xfb\x90\x00".ljust(417, b"\0")
    info = bytearray(frame)
    info[36:44], info[44:53] = b"Info\0\0\0\0", encoder
    with open(os.path.join(log.folder, "tracks", "Track.mp3"), "wb") as f:
        f.write(bytes(info) + frame * 306)
    [(_, _, plays)] = Project(log).clips("Deck 1")
    assert plays(4) == pytest.approx(4.0 + lead, abs=1e-4)


def test_a_ping_pong_is_one_delay_with_a_time_for_each_side(tmp_path):
    project = Project(with_own(tmp_path, "PING PONG"), effects="daw")
    knob = lambda control: project.knob("Deck 1 PING PONG", "DeviceChain/Devices/Delay/" + control)(22)
    assert (knob("DelayLine_TimeL"), knob("DelayLine_TimeR")) == (pytest.approx(0.5), pytest.approx(0.375))
    assert knob("Feedback") == pytest.approx(0.7) and len(list(project.root.iter("ReturnTrack"))) == 1
    # the deck turns down at LEVEL 0.9, as with ECHO
    assert project.gain("Deck 1 under PING PONG", 26) == pytest.approx(1 - (0.9 - 0.75) / (0.99023 - 0.75), abs=0.01)


def with_beat_fx(tmp_path, name, **more):
    """A deck at 120 with this effect on it from beat 20 to 28."""
    log = with_own(tmp_path, name)
    log.rows = [row for row in log.rows if row["event"] not in ("beatfx", "color", "color_fx")]
    log.rows = [row for row in log.rows if row["event"] != "audio" or row["value"]["names"] == [name]]
    next(row for row in log.rows if row["event"] == "load")["value"]["beats"] = [[n % 4 + 1, n / 2] for n in range(120)]
    fx = {"name": name, "deck": 1, "time_ms": 500, "depth": 0.5, "quantize": True, **more}
    log.add(10, 0, "beatfx", dict(fx, on=True))
    log.add(14, 0, "beatfx", dict(fx, on=False))
    return log


def test_a_trans_is_the_gain_of_a_utility(tmp_path):
    project = Project(with_beat_fx(tmp_path, "TRANS"), effects="daw")
    gain = project.knob("Deck 1", "DeviceChain/Devices/StereoGain/Gain")
    assert "Deck 1 effects" not in project.tracks
    for beat, open_ in ((19, 1), (20.3, 1), (20.8, 0), (21.3, 1), (21.8, 0), (27.8, 0), (29, 1)):
        assert gain(beat) == pytest.approx(open_, abs=0.01), beat
    assert not any("by calculation" in note for note in project.notes)


def test_a_sweep_is_four_filters_in_a_row(tmp_path):
    log = two_decks(tmp_path)
    for t, name, color in ((2, "SWEEP", 0.6), (6, None, 0.0)):
        log.add(t, 1, "color_fx", name)
        log.add(t, 1, "color", color)
    log.add(0, 0, "color_parameter", 0.5)
    wav(os.path.join(log.folder, "piece.wav"), 12)
    log.add(6, 1, "audio", {"file": "piece.wav", "role": "effects", "start": 2, "begin": 2, "end": 6.5, "names": ["SWEEP"]})
    project = Project(log, effects="daw")
    filters = [d for d in project.tracks["Deck 1"].find("DeviceChain/DeviceChain/Devices") if d.tag == "AutoFilter"]
    assert [value(f, "FilterType/Manual") for f in filters] == ["0", "0", "1", "1"]
    assert "Deck 1 effects" not in project.tracks
    assert not project.tracks["Deck 1"].findall("DeviceChain/DeviceChain/Devices/Eq8")     # Auto Filter can damp as much


def test_a_roll_is_clips_of_one_stretch_of_the_track(tmp_path):
    clips = Project(with_beat_fx(tmp_path, "ROLL"), effects="daw").clips("Deck 1")
    rolled = [(at, plays) for at, end, plays in clips if 20.5 < at < 28]
    assert [round(at) for at, _ in rolled] == list(range(21, 28))
    assert all(plays(at) == pytest.approx(rolled[0][1](rolled[0][0]), abs=1e-3) for at, plays in rolled)


def test_a_brake_in_a_fast_set_ends_where_live_has_no_slower_clip(tmp_path):
    log = with_beat_fx(tmp_path, "VINYL BRAKE")
    project = Project(log, effects="similar")
    slower = [c for c in project.clips("Deck 1") if 20 <= c[0] < 28]
    speeds = [(plays(end) - plays(at)) / (end - at) for at, end, plays in slower]
    assert speeds == sorted(speeds, reverse=True) and len(speeds) > 20
    assert 60 / min(speeds) <= LIVE["clip_bpm"]
    assert any("VINYL BRAKE, which the DAW plays no clip slow enough for" in note for note in project.notes)
    assert "Deck 1 effects" in Project(log, effects="daw").tracks


def test_an_effect_no_live_has_stays_as_recorded(tmp_path):
    project = Project(with_own(tmp_path, "FLANGER"), effects="daw")
    assert "Deck 1 effects" in project.tracks and not list(project.root.iter("ReturnTrack"))
    assert any("FLANGER" in note for note in project.notes)


def test_two_lanes_together_keep_the_steps_of_both():
    points = set2als.together([(0, 1), (4, 1), (4, 0), (8, 1)], [(0, 1), (2, 0.5), (4, 0.5), (4, 1)], lambda a, b: a * b)
    assert points == [(0, 1), (2, 0.5), (4, 0.5), (4, 0), (8, 1)]


def test_without_eq_eight_there_is_none(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(5, 1, "eq_low", -10.0)
    project = Project(log, no_eq=True)
    assert not list(project.root.iter("Eq8")) and [n for n in project.notes if "EQ Eight" in n]


@pytest.mark.parametrize("has, stored", [(0.3014, 0.1), (0.7083, 0.71), (1.9696, 18), (0.58, 0.45)])
def test_a_shelf_gets_the_q_live_makes_the_wanted_one_of(log, has, stored):
    log.load(1, "a.wav", 120, 4)
    log.play(1, 0, 3, 0, 1.0)
    log.export()
    export = set2als.Export(log.folder, os.path.join(log.folder, "set.als"))
    assert export.stored_q("lowShelf", has) == export.stored_q("highShelf", has) == pytest.approx(stored, rel=0.01)
    assert export.stored_q("bell", has) == has


@pytest.mark.parametrize("effect, follow", [("daw", False), ("none", True)])
def test_a_set_of_an_unknown_mixer_or_of_three_decks_holds_together(tmp_path, effect, follow):
    log = two_decks(tmp_path)
    log.load(3, "three.wav", 124, 30)
    log.play(3, 10, 30, 0, 1.05)
    Project(log, effects=effect, follow_tempo=follow)
    log.rows[0]["value"] = {"version": 1, "player": "a deck of tomorrow"}
    log.rows[1]["value"] = {}
    log.add(3, 1, "eq_low", -20.0)
    project = Project(log, effects=effect, follow_tempo=follow)
    assert not list(project.root.iter("Eq8")) and [n for n in project.notes if "EQ" in n]


def test_a_set_in_which_no_deck_plays_is_refused_and_writes_nothing(log):
    with open(os.path.join(log.folder, "set.jsonl"), "w", encoding="utf-8") as f:
        f.write('{"t": 0, "deck": 0, "event": "set", "value": {"version": 1, "player": "XDJ-RX3"}}\n')
    with pytest.raises(SystemExit, match="no deck plays"):
        set2als.main([log.folder])
    assert not [name for name in os.listdir(log.folder) if name.endswith((".als", ".part"))]


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    return Project(with_own(tmp_path_factory.mktemp("whole")), effects="daw")


def number_twice(live_set):
    targets = list(live_set.iter("AutomationTarget"))
    targets[1].set("Id", targets[0].get("Id"))


@pytest.mark.parametrize("damage, said", [
    (number_twice, "is there 2 times"),
    (lambda s: als.put(s, "NextPointeeId", "5"), "too low"),
    (lambda s: next(s.iter("PointeeId")).set("Value", "999999"), "not there"),
    (lambda s: s.find("Tracks/AudioTrack/DeviceChain/MainSequencer/ClipSlotList").clear(), "one slot for each scene"),
    (lambda s: s.find("Tracks").append(s.find("Tracks")[0]), "is there 2 times"),
    (lambda s: s.find("Tracks/AudioTrack/DeviceChain/Mixer/Sends").clear(), "send for each return"),
    (lambda s: als.put(s, "ChooserBar", "1"), "Session view"),
    (lambda s: als.put(s.find("Tracks/AudioTrack"), "SavedPlayingSlot", "0"), "follows the Session"),
    (lambda s: als.put(next(s.iter("AutomationLane")), "SelectedDevice", "3"), "shows the lanes"),
    (lambda s: als.put(s.find("Tracks/AudioTrack"), "DeviceChain/AudioOutputRouting/Target", "AudioOut/Nowhere"), "plays into"),
    (lambda s: als.put(s.find("Tracks/AudioTrack"), "DeviceChain/Mixer/Volume/Manual", 3.0), "past"),
    (lambda s: next(s.iter("Slope")).find("Manual").set("Value", "nan"), "is nan"),
    (lambda s: next(s.iter("WarpMarker")).set("BeatTime", "99999"), "out of order"),
    (lambda s: als.put(next(s.iter("AudioClip")), "CurrentEnd", -5.0), "no length"),
    (lambda s: als.put(next(s.iter("FileRef")), "RelativePath", "elsewhere.wav"), "from the set's folder"),
    (lambda s: list(s.iter("FloatEvent"))[-1].set("Time", "1"), "out of order")])
def test_the_checker_sees(whole, damage, said):
    live_set = copy.deepcopy(whole.set)
    damage(live_set)
    path = whole.path + ".damaged"
    als.save(path, live_set, LIVE["version"])
    assert any(said in problem for problem in alscheck.problems(path))


def test_a_title_with_control_characters_leaves_a_set_that_can_be_read(log):
    log.load(1, "a.wav", 120, 100)
    log.rows[-2]["value"]["title"] = "One\x0b\0 & <Two>\n"
    log.play(1, 0, 50, 10, 1.0)
    assert value(Project(log).elements("Deck 1")[0], "Name") == "One   & <Two>"

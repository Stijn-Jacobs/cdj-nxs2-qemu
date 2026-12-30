# SPDX-License-Identifier: GPL-2.0-or-later
"""The DAWproject of a set log, read back: where each clip plays, routing, lanes, files.
Each one is also checked against the published schemas (dawproject/)."""
import json
import os
import xml.etree.ElementTree as ET
import zipfile

import pytest
from lxml import etree

import set2dawproject
import set2flp
import setlog
from test_set2flp import MIXER, Log, two_decks, wav, with_effects

RECORDING = setlog.RECORDING % ""
HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMAS = {name: etree.XMLSchema(etree.parse(os.path.join(HERE, "dawproject", schema)))
           for name, schema in (("project.xml", "Project.xsd"), ("metadata.xml", "MetaData.xsd"))}


class Project:
    def __init__(self, log, **how):
        log.export()        # writes set.jsonl
        self.path = os.path.join(log.folder, "set.dawproject")
        self.notes = set2dawproject.Export(log.folder, self.path, **how).run()
        self.zip = zipfile.ZipFile(self.path)
        for name, schema in SCHEMAS.items():
            schema.assertValid(etree.fromstring(self.zip.read(name)))
        self.root = ET.fromstring(self.zip.read("project.xml"))
        self.tracks = {t.get("name"): t for t in self.root.iter("Track")}
        self.lanes = {lanes.get("track"): lanes for lanes in self.root.find("Arrangement/Lanes")}
        self.tempo = [(float(p.get("time")), float(p.get("value")))
                      for p in self.root.findall("Arrangement/TempoAutomation/RealPoint")]

    def lane(self, name):
        return self.lanes.get(self.tracks[name].get("id"))

    def clips(self, name):
        """[(first beat, last beat, what plays at a beat of the project in seconds of the file)]"""
        out = []
        for clip in self.lane(name).iter("Clip"):
            time, start = float(clip.get("time")), float(clip.get("playStart"))
            if clip.get("contentTimeUnit") == "seconds":
                per_beat = 60 / self.tempo[0][1]
                out.append((time, time + float(clip.get("duration")),
                            lambda beat, time=time, start=start: start + (beat - time) * per_beat))
                continue
            warps = [(float(w.get("time")), float(w.get("contentTime"))) for w in clip.iter("Warp")]

            def at(beat, time=time, start=start, warps=warps):
                x = beat - time + start
                (x0, y0), (x1, y1) = next((p for p in zip(warps, warps[1:]) if x <= p[1][0]), warps[-2:])
                return y0 + (x - x0) * (y1 - y0) / (x1 - x0)
            out.append((time, time + float(clip.get("duration")), at))
        return out

    def points(self, parameter):
        for points in self.root.iter("Points"):
            if points.find("Target").get("parameter") == parameter:
                return [(float(p.get("time")), float(p.get("value"))) for p in points.iter("RealPoint")]

    def volume(self, name):
        volume = self.tracks[name].find("Channel/Volume")
        return float(volume.get("value")), self.points(volume.get("id"))


@pytest.fixture
def log(tmp_path):
    return Log(tmp_path)


def test_two_decks_in_step_each_play_their_own_file_at_their_own_speed(log):
    log.load(1, "a.wav", 120, 100)
    log.load(2, "b.wav", 126, 100, keylock=True)
    log.play(1, 0, 50, 10, 1.0, jitter=0.002)
    log.play(2, 20, 60, 5, 120 / 126)
    project = Project(log)
    assert project.tempo == [(0, pytest.approx(120, abs=0.02))]
    first, last, at = project.clips("Deck 1")[0]
    assert (at(first), at(first + 60)) == (pytest.approx(10, abs=0.004), pytest.approx(40, abs=0.004))
    begin, end, at = project.clips("Deck 2")[0]
    assert begin - first == pytest.approx(40, abs=0.02) and end - begin == pytest.approx(80, abs=0.04)
    assert at(begin) == pytest.approx(5, abs=0.004) and at(end) == pytest.approx(5 + 40 * 120 / 126, abs=0.01)
    assert [a.get("algorithm") for a in project.root.iter("Audio")] == [None, "stretch"]
    assert [c.get("contentTimeUnit") for c in project.root.iter("Clip")] == ["seconds", "beats"]
    audio = next(project.root.iter("Audio"))
    assert (audio.get("duration"), audio.get("sampleRate"), audio.get("channels")) == ("100", "8000", "2")


def test_a_jump_is_two_clips_on_the_same_beat(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 10, 0, 1.0)
    log.rows.pop()          # it plays on
    log.add(10, 1, "jump", {"from": 10, "to": 50, "why": "cue"})
    for k in range(1, 200):
        log.add(10 + k / 20, 1, "pos", 50 + k / 20)
    log.add(20, 1, "stop", 60)
    project = Project(log)
    clips = project.clips("Deck 1")
    assert len(clips) == 2
    before, after = clips
    assert before[2](before[1]) == pytest.approx(10, abs=0.01)
    assert after[0] == pytest.approx(before[1], abs=0.01) and after[2](after[0]) == pytest.approx(50, abs=0.01)
    assert after[2](after[1]) == pytest.approx(60, abs=0.01)


def test_the_recorded_master_keeps_its_own_speed_over_a_tempo_change(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 2, 20, 0, 1.0)
    log.rows.pop()
    for k in range(200):
        log.add(20 + k / 20, 1, "pos", 18 + k / 20 * 1.05)
    log.add(30, 1, "stop", 28.5)
    wav(os.path.join(log.folder, "master.wav"), 33)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    assert Project(log).tempo == [(0, pytest.approx(120, abs=0.05))]
    project = Project(log, follow_tempo=True)
    assert [bpm for _, bpm in project.tempo] == [pytest.approx(120, abs=0.05), pytest.approx(126, abs=0.3)]
    # Seconds since the first beat, by the project's own tempo, are seconds in the file.
    first, last, at = project.clips(RECORDING)[0]
    beat, elapsed = first, at(first)
    assert elapsed == pytest.approx(2, abs=0.01)        # the recording began two seconds before the deck
    steps = project.tempo + [(last, None)]
    for (_, bpm), (until, _) in zip(steps, steps[1:]):
        elapsed += (until - beat) * 60 / bpm
        beat = until
        assert at(beat) == pytest.approx(elapsed, abs=0.001)
    assert elapsed == pytest.approx(33, abs=0.001)
    assert project.tracks[RECORDING].find("Channel/Mute").get("value") == "true"


def test_every_gain_is_on_the_way_to_the_master_once(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(0, 1, "trim", 2.5)
    for t, gain in ((0, 0.0), (10, 0.0), (10.1, 0.5), (10.2, 1.0)):
        log.add(t, 1, "fader", gain)
    log.add(0, 1, "xfader_gain", 0.7)
    log.add(0, 0, "master", 0.4)
    project = Project(log)
    gain, name = 1.0, project.tracks["Deck 1"].find("Channel").get("id")
    channels = {c.get("id"): c for c in project.root.iter("Channel")}
    way = []
    while name:
        way.append(channels[name].get("role"))
        if project.points(channels[name].find("Volume").get("id")) is None:
            gain *= float(channels[name].find("Volume").get("value"))
        name = channels[name].get("destination")
    assert way == ["regular", "submix", "submix", "submix", "master"]
    assert gain == pytest.approx(2.5 * 0.7 * 0.4)
    start, lane = project.volume("Deck 1 fader")
    assert start == 0 and lane[0] == (0, 0) and lane[-1][1] == 1
    beats = [b for b, v in lane if v == 0]
    assert max(beats) == pytest.approx(lane[-1][0] / 4, abs=0.5)
    assert project.volume("Deck 1")[1] is None and project.volume("MASTER")[1] is None


def test_an_eq_kill_moves_its_own_band(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    for t, db in ((0, 0.0), *zip((10, 20), MIXER["eq"]["knob_db"])):
        log.add(t, 1, "eq_low", db)
    project = Project(log)
    bands = project.tracks["Deck 1"].findall("Channel/Devices/Equalizer/Band")
    assert [b.get("type") for b in bands] == ["lowShelf", "bell", "highShelf"]
    lanes = [project.points(b.find("Gain").get("id")) for b in bands]
    assert sorted({v for _, v in lanes[0]}) == [-24.75, -8.87, 0] and lanes[1:] == [None, None]


def test_a_set_without_a_mixer_has_only_the_decks(log):
    log.load(1, "a.wav", 120, 100)
    log.play(1, 0, 40, 0, 1.0)
    log.add(5, 0, "mark", None)
    project = Project(log)
    assert list(project.tracks) == ["Deck 1", "Master"] and not list(project.root.iter("Equalizer"))
    assert [m.get("name") for m in project.root.iter("Marker")] == ["Mark 1"]


def test_the_schema_is_the_one_of_the_version_the_project_names(log):
    log.load(1, "a.wav", 120, 4)
    log.play(1, 0, 3, 0, 1.0)
    root = etree.fromstring(Project(log).zip.read("project.xml"))
    assert root.get("version") == "1.0"
    root.find(".//Clip").attrib.pop("time")
    assert not SCHEMAS["project.xml"].validate(root)


def test_ids_are_unique_and_every_reference_is_there(log):
    for deck in (1, 2):
        log.load(deck, "%d.wav" % deck, 120, 100)
        log.play(deck, deck, 40, 0, 1.0)
        log.add(0, deck, "eq_mid", -3.0)
        log.add(9, deck, "eq_mid", 0.0)
    root = Project(log).root
    ids = [e.get("id") for e in root.iter() if e.get("id")]
    assert len(ids) == len(set(ids))
    used = {e.get(name) for e in root.iter() for name in ("track", "destination", "parameter") if e.get(name)}
    assert used <= set(ids)
    assert [e.tag for e in root] == ["Application", "Transport", "Structure", "Arrangement"]


def test_the_sound_is_named_from_the_project_or_put_into_it(log):
    log.load(1, "a b.wav", 120, 4)
    log.play(1, 0, 3, 0, 1.0)
    file = next(Project(log).root.iter("File"))
    assert file.attrib == {"path": "tracks/a b.wav", "external": "true"}
    project = Project(log, embed=True)
    path = next(project.root.iter("File")).get("path")
    with open(os.path.join(log.folder, "tracks", "a b.wav"), "rb") as f:
        assert project.zip.read(path) == f.read()
    os.remove(os.path.join(log.folder, "tracks", "a b.wav"))
    project.zip.close()
    next(r for r in log.rows if r["event"] == "load")["value"]["file"] = "tracks/gone.wav"
    assert Project(log).notes == ["missing: tracks/gone.wav"]


def test_an_effect_is_the_recorded_deck_in_place_of_the_track(tmp_path):
    log = with_effects(tmp_path)
    project = Project(log)
    at = lambda name: sorted((round(first / 2, 3), round(last / 2, 3)) for first, last, _ in project.clips(name))
    assert at("Deck 1 effects") == [(10, 12)] and at("Effects on MASTER") == [(12, 20)]
    assert at("Deck 2") == [(0, 12), (20, 60)] and at("Deck 2 without effects") == [(12, 20)]
    mute = lambda name: project.tracks[name].find("Channel/Mute").get("value")
    assert (mute("Deck 2 without effects"), mute("Deck 1 effects")) == ("true", "false")
    assert [m.get("name") for m in project.root.iter("Marker")] == ["Deck 1 hot cue 3"]
    _first, _last, sound = project.clips("Effects on MASTER")[0]
    assert sound(24) == pytest.approx(12)
    project.zip.close()
    assert "Deck 1 effects" not in Project(log, effects="none").tracks


def test_a_recorded_piece_begins_inside_a_frame_where_the_track_ends(tmp_path):
    log = with_effects(tmp_path)
    project = Project(log)
    first, _, at = project.clips("Deck 1 effects")[0]
    track = project.clips("Deck 1")[0]
    assert first == pytest.approx(track[1], abs=1e-6)
    assert at(first) * 44100 % 1 == pytest.approx(0.5, abs=0.05)


@pytest.mark.skipif(os.name != "nt", reason="only Windows has drives")
@pytest.mark.parametrize("writer", [set2dawproject, set2flp])
def test_a_track_that_is_on_no_stick_does_not_cost_the_project(tmp_path, writer):
    """The log then has the player's own path of it, with a drive letter that is another here."""
    log = two_decks(tmp_path)
    gone = ("B:" if log.folder[:2].upper() != "B:" else "C:") + "/Contents/gone.mp3"
    next(row for row in log.rows if row["event"] == "load")["value"]["file"] = gone
    with open(os.path.join(log.folder, "set.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(row) + "\n" for row in log.rows)
    out = os.path.join(log.folder, "out")
    assert "missing: " + gone in writer.Export(log.folder, out).run() and os.path.getsize(out)

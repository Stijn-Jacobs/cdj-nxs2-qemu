# SPDX-License-Identifier: GPL-2.0-or-later
"""The FL Studio project of a set log, read back: clips, stretching, lanes, paths."""
import json
import math
import os
import random
import shutil
import struct
import wave

import numpy as np
import pytest

import flp
import set2flp
import setlog
import turned

RATE = 8000
RECORDING = setlog.RECORDING % ""


def wav(path, seconds):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(4 * int(seconds * RATE)))


with open(os.path.join(os.path.dirname(setlog.HERE), "xdjrx3", "record.json"), encoding="utf-8") as _file:
    MIXER = json.load(_file)["mixer"]


def levels(values):
    """The different values among `values`, lowest first; what differs by a rounding is one."""
    found = []
    for v in sorted(values):
        if not found or v - found[-1] > 3e-4:
            found.append(v)
    return found


class Log:
    def __init__(self, folder):
        self.folder, self.rows = str(folder), []
        self.add(0, 0, "set", {"version": 1, "player": "XDJ-RX3"})
        self.add(0, 0, "mixer", MIXER)

    def add(self, t, deck, event, value):
        self.rows.append({"t": t, "deck": deck, "event": event, "value": value})

    def load(self, deck, name, bpm, seconds, keylock=False):
        wav(os.path.join(self.folder, "tracks", name), seconds)
        self.add(0, deck, "load", {"file": "tracks/" + name, "title": name[:-4], "bpm": bpm, "duration": seconds,
                                   "beats": [[1, 0.0]]})
        self.add(0, deck, "keylock", keylock)

    def play(self, deck, t0, t1, start, speed, jitter=0.0):
        noise = random.Random(deck)
        self.add(t0, deck, "play", start)
        for k in range(1, int((t1 - t0) * 20)):
            self.add(t0 + k / 20, deck, "pos", start + k / 20 * speed + noise.uniform(-jitter, jitter))
        self.add(t1, deck, "stop", start + (t1 - t0) * speed)

    def export(self, **kw):
        with open(os.path.join(self.folder, "set.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in sorted(self.rows, key=lambda r: r["t"]))
        out = os.path.join(self.folder, "set.flp")
        notes = set2flp.Export(self.folder, out, kw.get("full_paths", False), kw.get("follow_tempo", False),
                               kw.get("effects", "recorded")).run()
        return Project(out, notes)


class Project:
    def __init__(self, path, notes):
        (_, count, self.ppq), events = flp.read(path)
        self.notes, self.channels, self.clips, self.values, targets = notes, [], [], {}, {}
        self.formulas = {}
        self.tracks, self.markers, self.routes = [], [], []
        channel = None
        for eid, data in events:
            if eid == 156:
                self.bpm = int.from_bytes(data, "little") / 1000
            elif eid == 64:
                channel = {}
                self.channels.append(channel)
            elif eid == 99:
                channel = None
            elif eid == 227:
                target = struct.unpack_from("<I", data, 8)[0]
                targets[target] = struct.unpack_from("<H", data, 2)[0]
            elif eid == 230:
                self.formulas[target] = data.decode("utf-16le").rstrip("\0")
            elif eid == 233:
                for i in range(0, len(data), 60):
                    tick, _, iid, length, track = struct.unpack_from("<IHHIH", data, i)
                    so, eo = struct.unpack_from("<ff", data, i + 24)
                    self.clips.append({"beat": tick / self.ppq, "beats": length / self.ppq, "channel": iid,
                                       "track": flp.TRACKS - track, "start": so, "end": eo})
            elif eid == 238:
                self.tracks.append({"muted": not data[12], "grouped": bool(data[46])})
            elif eid == 239:
                self.tracks[-1]["name"] = data.decode("utf-16le").rstrip("\0")
            elif eid == 205:
                self.markers.append(data.decode("utf-16le").rstrip("\0"))
            elif eid == 235:
                self.routes.append(data.find(1))
            elif eid == 225:
                for i in range(0, len(data), 12):
                    _, param, _, slot, value = struct.unpack_from("<IBBHi", data, i)
                    self.values[((slot - 0x2000) // 64, param)] = value
            elif channel is not None:
                channel[eid] = data
        assert count == len(self.channels)
        # Of each target: what is drawn in its clip, and what it gets.
        self.drawn = {target: self.points(self.channels[iid]) for target, iid in targets.items()}
        self.lanes = {target: [(beat, self.given(value, self.channels[targets[target]], self.formulas.get(target)))
                               for beat, value in points] for target, points in self.drawn.items()}

    @staticmethod
    def points(channel):
        data, beat, out = channel[234], 0.0, []
        for i in range(struct.unpack_from("<I", data, 17)[0]):
            step, value = struct.unpack_from("<dd", data, 21 + 24 * i)
            beat += step
            out.append((beat, value))
        return out

    @staticmethod
    def given(value, channel, formula):
        low, high = struct.unpack_from("<2i", channel[219])
        value = (low + value * (high - low)) / flp.CLIP_MAX
        return eval(formula, {"Min": min, "Max": max, "Input": value}) if formula else value

    def on(self, name):
        number = 1 + [t.get("name") for t in self.tracks].index(name)
        return [c for c in self.clips if c["track"] == number]

    def sample(self, clip):
        return self.channels[clip["channel"]][196].decode("utf-16le").rstrip("\0")

    def stretch(self, clip):
        """(beats the whole file lasts, mode)"""
        units, _, _, mode = struct.unpack_from("<Iiii", self.channels[clip["channel"]][215], 96)
        return units / 192, mode


def two_decks(folder):
    log = Log(folder)
    log.load(1, "one.wav", 120, 40.0)
    log.load(2, "two.wav", 126, 64 * 60 / 126, keylock=True)
    log.play(1, 0.0, 32.0, 0.0, 1.0)
    log.play(2, 16.0, 40.0, 0.0, 120 / 126)
    return log


def test_synced_deck_is_stretched_to_the_set(tmp_path):
    project = two_decks(tmp_path).export()
    assert project.bpm == 120
    clip, = project.on("two")
    assert (clip["beat"], clip["beats"]) == (32, 48)
    beats, mode = project.stretch(clip)
    assert beats == pytest.approx(64, abs=0.02) and mode == flp.STRETCH
    assert clip["start"] == pytest.approx(0, abs=1)
    assert clip["end"] == pytest.approx(48 * 60 / 126 * 1000, abs=2)        # milliseconds of the file
    assert project.channels[clip["channel"]][22] == bytes([2])
    assert struct.unpack("<I", project.channels[clip["channel"]][143]) == (2,)


def test_the_fader_law_as_fl_renders_it():
    for volume, db in ((1.0, 5.59), (0.8, 0.0), (0.5, -9.18), (0.1, -29.13)):
        assert 20 * math.log10(flp.gain_of(volume)) == pytest.approx(db, abs=0.02)
        assert flp.volume_of(flp.gain_of(volume)) == pytest.approx(volume)


def test_only_the_master_has_an_audio_output(tmp_path):
    two_decks(tmp_path).export()
    outputs = [int.from_bytes(data, "little") for eid, data in flp.read(str(tmp_path / "set.flp"))[1] if eid == 147]
    assert outputs == [0] + [0xFFFFFFFF] * (flp.INSERTS - 1)


def test_the_set_starts_at_the_first_track_not_at_the_recording(tmp_path):
    log = Log(tmp_path)
    log.load(1, "one.wav", 120, 40.0)
    log.play(1, 60.0, 80.0, 0.0, 1.0)
    wav(os.path.join(log.folder, "master.wav"), 80.0)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    project = log.export()
    assert project.on("one")[0]["beat"] == 0
    exact, = project.on(RECORDING)
    assert (exact["beat"], exact["start"]) == (0, pytest.approx(60000, abs=1))


def test_jog_and_stamp_jitter_do_not_cut_the_clip(tmp_path):
    log = Log(tmp_path)
    log.load(1, "one.wav", 120, 70.0)
    log.play(1, 0.0, 60.0, 0.0, 1.0, jitter=0.003)
    clip, = log.export().on("one")
    assert clip["beats"] == pytest.approx(120, abs=0.05)


def test_a_loop_is_clips_that_replay_the_bar(tmp_path):
    log = Log(tmp_path)
    log.load(1, "one.wav", 120, 40.0)
    log.add(0, 1, "play", 0.0)
    for k in range(1, 240):
        t = k / 20
        log.add(t, 1, "pos", t if t < 6 else 4 + (t - 4) % 2)
        if k in (120, 160, 200):
            log.add(t, 1, "jump", {"from": 6.0, "to": 4.0, "why": "loop"})
    log.add(12, 1, "stop", 6.0)
    clips = log.export().on("one")
    assert [c["beat"] for c in clips] == [0, 12, 16, 20]
    assert [round(c["start"] / 1000, 1) for c in clips] == [0, 4, 4, 4]


def test_a_tempo_ride_is_automation_and_one_clip(tmp_path):
    log = Log(tmp_path)
    log.load(1, "one.wav", 120, 80.0)
    position = 0.0
    log.add(0, 1, "play", 0.0)
    for k in range(1, 1200):
        position += (120 if k < 400 else 126) / 120 / 20
        log.add(k / 20, 1, "pos", position)
    project = log.export(follow_tempo=True)
    assert len(project.on("one")) == 1
    lane = project.lanes[flp.TEMPO_TARGET]
    assert flp.tempo_of(120) == pytest.approx(lane[0][1]) and flp.tempo_of(126) == pytest.approx(lane[-1][1], abs=1e-4)


def test_only_moved_controls_get_a_lane(tmp_path):
    log = two_decks(tmp_path)
    log.add(0, 0, "master", 0.44)
    log.add(0, 1, "trim", 1.5)
    log.add(0, 1, "fader", 1.0)
    for k in range(41):
        log.add(20 + k / 40, 1, "fader", 1 - k / 40)
    project = log.export()
    assert flp.volume_target(5) in project.lanes and flp.volume_target(1) not in project.lanes
    assert project.lanes[flp.volume_target(5)][-1][1] == 0
    assert project.values[(1, flp.VOLUME)] == pytest.approx(flp.volume_of(1.5) * flp.VOLUME_MAX, abs=1)
    assert project.values[(13, flp.VOLUME)] == pytest.approx(flp.volume_of(0.44) * flp.VOLUME_MAX, abs=1)


def test_a_control_all_open_is_at_the_top_of_its_clip_and_shut_at_the_bottom(tmp_path):
    log = two_decks(tmp_path)
    travel = {("trim", 1): (0.0, 1.0, 2.724), ("fader", 1): (0.0, 0.3, 1.0), ("xfader_gain", 1): (0.0, 0.7, 1.0),
              ("master", 0): (0.0, 0.1, 0.4418)}
    for (event, deck), values in travel.items():
        for i, value in enumerate(values):
            log.add(10 * i, deck, event, value)
    project = log.export()
    got = {}
    for (event, _), insert in zip(travel, (1, 5, 9, 13)):
        drawn, given = (lanes[flp.volume_target(insert)] for lanes in (project.drawn, project.lanes))
        assert min(v for _, v in drawn) == 0 and max(v for _, v in drawn) == pytest.approx(1, abs=2e-4)
        got[event] = levels(v for _, v in given)
    assert not project.notes
    for event, insert in (("fader", 5), ("xfader_gain", 9)):
        assert [flp.gain_of(v) for v in got[event]] == pytest.approx(travel[event, 1], abs=1e-3)
    # What TRIM is turned down by, MASTER is turned up by.
    over = 0.4418 / flp.gain_of(got["master"][-1])
    assert over < 1
    assert [flp.gain_of(v) * over for v in got["master"]] == pytest.approx(travel["master", 0], abs=1e-3)
    assert [flp.gain_of(v) / over for v in got["trim"]] == pytest.approx(travel["trim", 1], abs=2e-3)


def test_an_eq_knob_has_its_ends_at_those_of_its_clip_and_its_middle_in_the_middle(tmp_path):
    log = two_decks(tmp_path)
    for i, db in enumerate((0.0, -26.38, 6.0, 0.0)):
        log.add(10 * i, 1, "eq_mid", db)
    project = log.export()
    drawn, given = (lanes[flp.eq_target(1, 1)] for lanes in (project.drawn, project.lanes))
    assert levels(v for _, v in drawn) == pytest.approx([0, 0.5, 1], abs=3e-4)
    assert levels(v for _, v in given) == pytest.approx([0.5 + db / 36 for db in (-12.59, 0, 3)], abs=3e-4)
    assert [beat for beat, _ in drawn] == sorted(beat for beat, _ in drawn)


def test_an_eq_lane_drives_the_same_band_of_two_inserts(tmp_path):
    log = two_decks(tmp_path)
    log.add(0, 1, "eq_low", 0.0)
    log.add(10, 1, "eq_low", -4.26)
    log.add(20, 1, "eq_low", -26.38)
    log.add(30, 1, "eq_low", 0.0)
    log.add(0, 2, "eq_high", 0.0)
    project = log.export()
    first, fader = (project.lanes[flp.eq_target(i, 0)] for i in (1, 5))
    assert first == fader
    assert levels(v for _, v in first) == pytest.approx([0.5 + db / 36 for db in (-10.84, -4.54, 0)], abs=3e-4)
    for insert in (2, 6):
        assert project.values[(insert, flp.EQ_GAIN + 2)] == 0
        assert project.values[(insert, flp.EQ_FREQ + 2)] != flp.EQ_FREQ_DEFAULT[2]
    assert project.values[(1, flp.EQ_FREQ)] != project.values[(5, flp.EQ_FREQ)]
    assert flp.eq_target(2, 2) not in project.lanes


def eq_project(tmp_path, *head):
    log = two_decks(tmp_path)
    log.rows[:2] = []
    for event, value in head:
        log.add(0, 0, event, value)
    for t, db in ((0, 0.0), (10, -4.26), (20, -12.0)):
        log.add(t, 1, "eq_low", db)
    return log.export()


def test_a_log_from_before_the_mixer_line_gets_its_players(tmp_path):
    with_line, without = (eq_project(tmp_path, *head) for head in (
        [("mixer", MIXER)], [("set", {"version": 1, "player": "XDJ-RX3"})]))
    assert with_line.lanes == without.lanes and with_line.values == without.values


def flat(project):
    return all(project.values[(insert, flp.EQ_GAIN + band)] == 0 for insert in (1, 5) for band in range(3)) and not (
        {flp.eq_target(insert, band) for insert in (1, 5) for band in range(3)} & set(project.lanes))


def test_an_eq_that_is_not_known_is_left_out_and_said(tmp_path):
    project = eq_project(tmp_path, ("set", {"version": 1, "player": "a deck of tomorrow"}))
    assert flat(project) and [n for n in project.notes if "the EQ of this mixer is not known" in n]


def test_the_eq_of_an_isolator_is_not_that_of_the_eq(tmp_path):
    said = eq_project(tmp_path / "said", ("mixer", MIXER), ("eq_mode", "ISOLATOR"))
    assert flat(said) and [n for n in said.notes if "ISOLATOR" in n]
    log = two_decks(tmp_path / "old")          # an older log does not say it, but no EQ goes this deep
    log.add(0, 1, "eq_low", 0.0)
    log.add(10, 1, "eq_low", -52.4)
    old = log.export()
    assert flat(old) and [n for n in old.notes if "ISOLATOR" in n]
    assert not flat(eq_project(tmp_path / "eq", ("mixer", MIXER), ("eq_mode", "EQ")))


def test_a_newer_log_is_refused_and_an_unknown_event_is_not(tmp_path):
    log = two_decks(tmp_path)
    log.add(3, 1, "something new", {"a": 1})
    log.export()
    log.rows[0]["value"]["version"] = setlog.VERSION + 1
    with pytest.raises(ValueError, match="newer"):
        log.export()


def test_a_trim_past_the_mixer_top_moves_to_the_master(tmp_path):
    log = two_decks(tmp_path)
    log.add(0, 0, "master", 0.44)
    log.add(0, 1, "trim", 2.7)
    project = log.export()
    gains = [flp.gain_of(project.values[(n, flp.VOLUME)] / flp.VOLUME_MAX) for n in (1, 13)]
    assert gains[0] * gains[1] == pytest.approx(2.7 * 0.44, rel=1e-3)
    assert project.values[(1, flp.VOLUME)] <= flp.VOLUME_MAX


def test_exact_master_is_muted_at_its_own_speed_and_cut_at_the_transitions(tmp_path):
    log = two_decks(tmp_path)
    wav(os.path.join(log.folder, "master.wav"), 40.0)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    project = log.export()
    clips = project.on(RECORDING)
    assert [c["beat"] for c in clips] == [0, 32, 64]
    assert all(c["start"] == pytest.approx(c["beat"] * 500, abs=1) for c in clips)
    assert project.stretch(clips[0])[0] == 0
    assert project.tracks[clips[0]["track"] - 1]["muted"]


def test_the_exact_master_keeps_its_length_in_time_where_the_tempo_changes(tmp_path):
    log = Log(tmp_path)
    log.load(1, "one.wav", 120.0, 40)
    log.play(1, 0, 10, 0.0, 1.0)
    log.add(10, 1, "play", 10.0)
    for k in range(1, 201):
        log.add(10 + k / 20, 1, "pos", 10 + k / 20 * 1.05)
    wav(os.path.join(log.folder, "master.wav"), 20.0)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    project = log.export(follow_tempo=True)
    first, second = project.on(RECORDING)
    assert project.stretch(first)[0] == 0
    assert project.stretch(second)[0] == pytest.approx(20 * 126 / 60, abs=0.1)
    for clip, bpm in ((first, 120.0), (second, 126.0)):
        assert clip["beats"] * 60 / bpm == pytest.approx((clip["end"] - clip["start"]) / 1000, abs=0.03)


def test_an_mp3_is_stretched_by_all_the_frames_it_holds(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Track.mp3", 120.0, 8.0)
    frame = b"\xff\xfb\xe0\x00" + bytes(1040)       # 320 kbit/s at 44100 Hz: 1152 samples
    with open(os.path.join(log.folder, "tracks", "Track.mp3"), "wb") as f:
        f.write(b"ID3\x04\x00\x00\x00\x00\x00\x0a" + bytes(10) + frame * 320)
    log.play(1, 0, 6, 0.0, 1.0)
    log.load(2, "Grid.wav", 128.0, 20)
    log.play(2, 0, 20, 0.0, 1.0)
    p = log.export()
    assert p.stretch(p.on("Track")[0])[0] == 0
    log.rows = [r for r in log.rows if not (r["deck"] == 1 and r["event"] in ("play", "pos", "stop"))]
    log.play(1, 0, 6, 0.0, 128 / 120)
    p = log.export()
    assert p.stretch(p.on("Track")[0])[0] == pytest.approx(320 * 1152 / 44100 * 2, abs=0.05)


@pytest.mark.parametrize("encoder, lead", [(b"Lavc58.54", 1152 / 44100), (b"LAME3.100", 0.0), (None, 0.0)])
def test_an_mp3_clip_starts_where_fl_has_the_players_position(tmp_path, encoder, lead):
    log = Log(tmp_path)
    log.load(1, "Track.mp3", 120.0, 8.0)
    frame = b"\xff\xfb\xe0\x00" + bytes(1040)
    info = frame[:36] + b"Info" + bytes(4) + encoder + frame[53:] if encoder else frame
    with open(os.path.join(log.folder, "tracks", "Track.mp3"), "wb") as f:
        f.write(info + frame * 320)
    log.play(1, 0, 6, 1.0, 1.0)
    p = log.export()
    assert p.on("Track")[0]["start"] == pytest.approx(1000 + lead * 1000, abs=0.5)


def test_the_folder_can_be_moved(tmp_path):
    project = two_decks(tmp_path / "set").export()
    assert project.sample(project.on("one")[0]) == "tracks\\one.wav"
    shutil.move(str(tmp_path / "set"), str(tmp_path / "moved"))
    assert os.path.isfile(str(tmp_path / "moved" / "tracks" / "one.wav"))
    full = two_decks(tmp_path / "full").export(full_paths=True)
    assert full.sample(full.on("one")[0]).endswith("full\\tracks\\one.wav")


def test_a_log_with_no_playing_deck_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="no deck plays"):
        (tmp_path / "set.jsonl").write_text("", encoding="utf-8")
        set2flp.main([str(tmp_path)])


def test_one_speed_analysed_at_205_and_102_5_keeps_one_tempo(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Fast [VIP]!.wav", 205.0, 20)
    log.load(2, "Café Halb.mp3", 102.5, 20)
    log.play(1, 0, 8, 0.0, 1.0)
    log.play(2, 4, 16, 0.0, 1.0)
    p = log.export()
    assert p.bpm == pytest.approx(205.0, abs=0.01)
    assert flp.TEMPO_TARGET not in p.lanes
    clip = p.on("Café Halb")[0]
    assert p.sample(clip).endswith("Café Halb.mp3")
    assert p.stretch(clip)[0] == 0 and clip["beats"] == pytest.approx(12 * 205 / 60, abs=0.05)


def test_a_track_without_a_bpm_plays_at_its_own_speed(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Grid.wav", 128.0, 30)
    log.load(2, "Jingle.wav", 0.0, 10)
    log.play(1, 0, 20, 0.0, 1.0)
    log.play(2, 5, 12, 1.0, 1.0)
    p = log.export()
    clip = p.on("Jingle")[0]
    beats, _ = p.stretch(clip)
    assert beats == 0
    assert clip["start"] == pytest.approx(1000, abs=10) and clip["end"] == pytest.approx(8000, abs=10)


def test_a_set_of_tracks_without_a_bpm_still_exports(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Jingle.wav", 0.0, 10)
    log.play(1, 2, 8, 0.0, 1.0)
    p = log.export()
    assert p.bpm == 120.0
    assert p.stretch(p.on("Jingle")[0])[0] == 0


def test_a_track_mark_is_a_marker_on_its_beat(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Grid.wav", 120.0, 30)
    log.play(1, 1, 20, 0.0, 1.0)
    log.add(9, 0, "mark", 1)
    log.export()
    _, events = flp.read(os.path.join(str(tmp_path), "set.flp"))
    marks = [(int.from_bytes(a[1], "little"), b[1].decode("utf-16le"))
             for a, b in zip(events, events[1:]) if a[0] == 148 and b[0] == 205]
    assert marks == [(16 * flp.PPQ, "Mark 1\0")]


def by_hand(folder):
    """Two decks as a DJ plays them: CUE presses with the fader closed and with it open, the jog,
    a TEMPO that is not quite the other deck's."""
    log = Log(folder)
    log.load(1, "one.wav", 120, 200.0)
    log.load(2, "two.wav", 118, 200.0, keylock=True)
    for deck in (1, 2):
        log.add(0, deck, "fader", 0.0)
        log.add(0, deck, "trim", 1.0)
        for k in range(20):
            log.play(deck, (deck - 1) * 40 + k / 4, (deck - 1) * 40 + k / 4 + 0.08, 1.0, 1.0)
    log.add(6, 1, "fader", 1.0)
    log.add(50, 2, "fader", 1.0)
    log.play(1, 6, 90, 1.0, 1.0)
    log.add(48, 2, "play", 1.0)
    position = 1.0
    for k in range(1, 1640):
        t = 48 + k / 20
        speed = 1.0 if t < 60 else 1.0165
        speed += 0.04 if 70 < t < 70.6 or 80 < t < 80.4 else 0.0002 if t > 100 else 0
        position += speed / 20
        log.add(t, 2, "pos", position)
    log.add(130, 2, "stop", position)
    for k in range(6):
        log.play(2, 131 + k / 2, 131 + k / 2 + 0.15, 30.0, 1.0165)
    wav(os.path.join(log.folder, "master.wav"), 140)
    log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    return log


def test_a_set_played_by_hand_has_one_tempo_and_few_channels(tmp_path):
    project = by_hand(tmp_path).export()
    assert project.bpm == 120
    assert flp.TEMPO_TARGET not in project.lanes and "Tempo" not in [t.get("name") for t in project.tracks]
    samples = [c for c in project.channels if c.get(196) and c[196].decode("utf-16le").rstrip("\0").endswith(".wav")]
    assert len(samples) <= 5
    assert {project.stretch(c)[0] for c in project.on(RECORDING)} == {0}
    assert {project.stretch(c)[0] for c in project.on("one")} == {0}


def test_cue_presses_are_left_out_only_where_nobody_heard_them(tmp_path):
    project = by_hand(tmp_path).export()
    assert len(project.on("one")) == 1
    taps = [c for c in project.on("two") if c["start"] == pytest.approx(30000, abs=2)]
    assert len(taps) == 6
    assert any(note.startswith("left out: 40 short plays") for note in project.notes)


def test_no_clip_is_far_from_where_the_deck_was(tmp_path):
    log = by_hand(tmp_path)
    project = log.export()
    first = min(r["t"] for r in log.rows if r["event"] == "play" and r["t"] >= 6)
    heard = [(r["t"] - first, r["value"]) for r in log.rows if r["deck"] == 2 and r["event"] == "pos" and 48 < r["t"] < 130]
    worst = 0.0
    for t, at in heard:
        beat = t * 2 + project.on("one")[0]["beat"]
        clip = next(c for c in project.on("two") if c["beat"] - 0.02 <= beat <= c["beat"] + c["beats"] + 0.02)
        part = (beat - clip["beat"]) / clip["beats"]
        worst = max(worst, abs(clip["start"] + part * (clip["end"] - clip["start"]) - at * 1000))
    assert worst < 40


@pytest.mark.parametrize("follow", [False, True])
def test_a_set_that_goes_faster_once(tmp_path, follow):
    log = Log(tmp_path)
    for i in range(6):
        name, deck = "t%d.wav" % i, 1 + i % 2
        log.load(deck, name, 205, 60)
        log.rows[-2]["t"] = log.rows[-1]["t"] = i * 20
        log.play(deck, i * 20 + 0.01, i * 20 + 30, 0.0, 1.0 if i < 3 else 210 / 205)
    project = log.export(follow_tempo=follow)
    assert project.bpm == pytest.approx(205, abs=0.01)
    lane = project.lanes.get(flp.TEMPO_TARGET, [])
    assert levels(v for _, v in lane) == (pytest.approx([flp.tempo_of(b) for b in (205, 210)], abs=1e-4) if follow else [])
    # Following, the track that plays on over the change is there at both tempos.
    assert len({c["channel"] for i in range(6) for c in project.on("t%d" % i)}) == (7 if follow else 6)


def with_effects(tmp_path):
    """Two decks at 120 from 0 to 60 s; an effect on deck 1 at 10 to 14 s, and one on the master at 12 to 20 s."""
    log = Log(tmp_path)
    for deck in (1, 2):
        log.load(deck, "t%d.wav" % deck, 120, 60)
        log.play(deck, 0, 60, 0.0, 1.0)
    wav(os.path.join(log.folder, "deck1-1.wav"), 9)
    log.add(20, 1, "audio", {"file": "deck1-1.wav", "role": "effects", "start": 10.0, "begin": 10.0, "end": 14.0,
                             "names": ["FILTER"]})
    log.add(26, 0, "audio", {"file": "master.wav", "role": "effects", "start": 0, "begin": 12.0, "end": 20.0,
                             "names": ["ECHO"]})
    wav(os.path.join(log.folder, "master.wav"), 60)
    log.add(5, 1, "jump", {"from": 5.0, "to": 5.0, "why": "hotcue", "number": 3})
    return log


def test_an_effect_is_the_recorded_deck_in_place_of_the_track(tmp_path):
    log = with_effects(tmp_path)
    project = log.export()
    at = lambda name: sorted((c["beat"] / 2, (c["beat"] + c["beats"]) / 2) for c in project.on(name))
    insert = lambda name: project.channels[project.on(name)[0]["channel"]][22][0]
    assert at("Deck 1 effects") == [(10, 12)]       # after that the master's has deck 1 in it
    assert at("Effects on MASTER") == [(12, 20)]
    assert at("Deck 2 without effects") == [(12, 20)]
    assert at("t2") == [(0, 12), (20, 60)]
    assert at("Deck 1 without effects")[0][0] == 10 and at("Deck 1 without effects")[-1][1] == 20
    assert not [c for c in at("t1") if c[0] < 20 and c[1] > 10]
    muted = {t["name"]: t["muted"] for t in project.tracks if "name" in t}
    assert muted["Deck 1 without effects"] and not muted["Deck 1 effects"]
    # Past the deck's own controls, but not past MASTER; the master's past everything.
    assert (insert("Deck 1 effects"), project.routes[14], insert("Effects on MASTER")) == (14, 13, 0)
    piece, = project.on("Effects on MASTER")
    assert piece["start"] == pytest.approx(12000, abs=1)
    assert "Deck 1 hot cue 3" in project.markers
    assert "deck 1, as recorded: FILTER" in project.notes


def test_a_project_can_leave_the_effects_out(tmp_path):
    log = with_effects(tmp_path)
    project = log.export(effects="none")
    assert not [t for t in project.tracks if "effects" in t.get("name", "").lower()]
    assert sum(c["beats"] for c in project.on("t2")) == 120


def with_beat_fx(tmp_path, *names, **more):
    """A deck at 120 from 0 to 60 s, with these effects on it at 10 to 14 s, one after the other."""
    log = Log(tmp_path)
    log.add(0, 0, "mixer", {"player": "xdjrx3"})
    log.load(1, "t1.wav", 120, 60)
    log.play(1, 0, 60, 0.0, 1.0)
    wav(os.path.join(log.folder, "deck1-1.wav"), 9)
    wav(os.path.join(log.folder, "master.wav"), 60)
    for i, name in enumerate(names):
        fx = {"name": name, "deck": 1, "time_ms": 500, "depth": 0.5, **more}
        log.add(10 + i, 0, "beatfx", dict(fx, on=True))
        log.add(14 if name == names[-1] else 11 + i, 0, "beatfx", dict(fx, on=False))
    log.add(20, 1, "audio", {"file": "deck1-1.wav", "role": "effects", "start": 10.0, "begin": 10.0, "end": 15.0,
                             "names": list(names)})
    return log


def test_an_echo_is_the_daws_own_with_its_input_open_while_it_was_on(tmp_path):
    project = with_beat_fx(tmp_path, "ECHO").export(effects="daw")
    assert "Deck 1 effects" not in [t.get("name") for t in project.tracks]
    assert [(c["beat"], c["beats"]) for c in project.on("t1")] == [(0, 120)]
    assert "deck 1, made by the project's own effects: ECHO" in project.notes
    lane = project.lanes[flp.knob_target(set2flp.OWN_INSERTS, 1)]
    at = lambda beat: [v for b, v in lane if b <= beat][-1]
    assert (at(19), at(24) > 0.5, at(29)) == (0, True, 0)


def test_an_effect_the_daw_cannot_make_keeps_the_whole_stretch_as_recorded(tmp_path):
    project = with_beat_fx(tmp_path, "ECHO", "REVERB").export(effects="daw")
    assert project.on("Deck 1 effects")
    assert "deck 1, 0:10 to 0:15 as recorded (ECHO, REVERB): the DAW has no effect that comes close to REVERB" in project.notes


def test_a_sweep_that_cannot_be_placed_is_as_recorded_and_says_why(tmp_path):
    project = with_beat_fx(tmp_path, "FLANGER").export(effects="daw")
    assert project.on("Deck 1 effects")
    assert any("FLANGER" in note and "QUANTIZE" in note for note in project.notes)


def test_a_roll_is_the_same_beat_of_the_track_again_and_again(tmp_path):
    log = with_beat_fx(tmp_path, "ROLL", quantize=True)
    next(row for row in log.rows if row["event"] == "load")["value"]["beats"] = [[n % 4 + 1, n / 2] for n in range(120)]
    project = log.export(effects="daw")
    clips = project.on("t1")
    assert len(clips) == 1 + 7 + 1
    assert [c["beat"] for c in clips] == pytest.approx([0] + [21 + n for n in range(7)] + [28], abs=0.03)
    assert [round(c["start"], -1) for c in clips] == [0] + [10000] * 7 + [14000]


def test_a_deck_that_is_stopped_is_slower_clips_and_goes_on_where_it_would_have_been(tmp_path):
    project = with_beat_fx(tmp_path, "VINYL BRAKE").export(effects="similar")
    clips = project.on("t1")
    before, *slower, after = clips
    assert (before["beat"], before["beats"]) == (0, 20) and len(slower) == 32
    assert (after["beat"], after["start"]) == (28, pytest.approx(14000))
    assert slower[0]["start"] == pytest.approx(10000)
    for one, next_one in zip(slower, slower[1:]):
        assert one["beat"] + one["beats"] == pytest.approx(next_one["beat"])
        assert one["start"] < next_one["start"] == pytest.approx(one["end"], abs=6)
    # 0.33 s from the full speed to an eighth of it, 0.66 s from there to nothing
    assert slower[-1]["end"] - 10000 == pytest.approx(328 * 0.5625 + 661 * 0.0625, abs=6)
    assert slower[-1]["beat"] + slower[-1]["beats"] == pytest.approx(20 + 2 * 0.989, abs=0.02)


def with_dub_echo(tmp_path):
    log = with_effects(tmp_path)
    log.rows = [row for row in log.rows if not (row["event"] == "audio" and not row["deck"])]
    next(row for row in log.rows if row["event"] == "audio")["value"]["names"] = ["DUB ECHO"]
    log.add(0, 0, "mixer", {"player": "xdjrx3"})
    for t, name, color in ((10, "DUB ECHO", -0.8), (14, None, 0)):
        log.add(t, 1, "color_fx", name)
        log.add(t, 1, "color", color)
    return log


def test_an_effect_of_several_plugins_goes_from_one_into_the_next(tmp_path):
    project = with_dub_echo(tmp_path).export(effects="similar")
    assert "Deck 1 effects" not in [t.get("name") for t in project.tracks]
    first = set2flp.OWN_INSERTS             # three echoes and the deck, then the two filters before each echo
    assert [project.routes[first + n] - first for n in range(4, 10)] == [0, 1, 2, 4, 5, 6]
    assert len({project.routes[first + n] for n in range(4)}) == 1 and project.routes[first] < first


def test_an_effect_that_is_only_similar_is_asked_for(tmp_path):
    project = with_dub_echo(tmp_path).export(effects="daw")
    assert project.on("Deck 1 effects")
    assert any("--effects similar" in note for note in project.notes)


def test_two_effects_with_one_name_are_told_apart(tmp_path):
    """The deck's own FILTER is the DAW's, the moving one of BEAT FX is only similar."""
    project = with_beat_fx(tmp_path, "FILTER", quantize=True).export(effects="daw")
    assert any("0:10 to 0:15 as recorded" in note and "only similar to FILTER" in note for note in project.notes)


def test_an_effect_on_a_master_without_its_volume_goes_through_it(tmp_path):
    log = with_effects(tmp_path)
    for row in log.rows:
        if row["event"] == "audio" and not row["deck"]:
            row["value"]["before_master"] = True
    project = log.export()
    piece, = project.on("Effects on MASTER")
    assert project.channels[piece["channel"]][22][0] == 14


def test_a_recorded_piece_is_never_early_and_leaves_no_gap(tmp_path):
    log = with_effects(tmp_path)
    for row in log.rows:
        if row["event"] == "audio" and row["deck"]:
            row["value"].update(start=10.0031, begin=10.0031)     # between two ticks, nearer to the first
    project = log.export()
    piece, = project.on("Deck 1 effects")
    assert piece["beat"] / 2 >= 10.003
    assert piece["start"] / 1000 == pytest.approx(piece["beat"] / 2 - 10.0031, abs=0.0001)
    assert piece["beat"] in [pytest.approx(c["beat"] + c["beats"]) for c in project.on("t1")]


def moved(log, deck, t, start, *speeds):
    """The deck from t on, its position every 50 ms, at each (seconds, speed) in turn."""
    log.add(t, deck, "play", start)
    k = 0
    for seconds, speed in speeds:
        for _ in range(round(seconds * 20)):
            k += 1
            start += speed / 20
            log.add(round(t + k / 20, 3), deck, "pos", round(start, 6))
    log.add(round(t + k / 20, 3), deck, "stop", round(start, 6))
    return start


def heard(folder, recording=True):
    log = Log(folder)
    log.load(1, "one.wav", 120, 200.0)
    log.add(0, 1, "fader", 1.0)
    if recording:
        wav(os.path.join(log.folder, "master.wav"), 60)
        log.add(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0.0})
    return log


def test_a_hand_on_the_platter_is_rendered_and_a_cue_stutter_is_not(tmp_path):
    log = heard(tmp_path)
    log.play(1, 0, 10, 1.0, 1.0)
    for k, (long, speed) in enumerate([(0.15, -0.07), (0.1, 0.05), (0.25, 0.08), (0.05, 0.005), (0.2, -0.05)]):
        moved(log, 1, 11 + k, 11.0, (long, speed))
    for k in range(4):
        moved(log, 1, 17 + k / 2, 30.0, (0.15, 1.0))
    project = log.export()
    assert [round(c["start"]) for c in project.on("one")] == [1000] + [20] * 4 + [30000] * 4
    assert "4 moves of a platter by hand, made from the tracks" in project.notes


def sweep(path, seconds, rate=44100):
    """A track that tells its place by its tone."""
    t = np.arange(int(seconds * rate)) / rate
    data = (np.sin(2 * np.pi * (400 * t + 10 * t * t)) * 16000).astype("<i2")
    with wave.open(path, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes(data.tobytes())


def test_a_scratch_is_a_clip_on_the_track_of_its_deck_made_from_the_track(tmp_path):
    log = heard(tmp_path)
    sweep(os.path.join(log.folder, "tracks", "one.wav"), 60)
    moved(log, 1, 0, 1.0, (10, 1.0), *[(0.1, 1.8), (0.1, -1.8)] * 5, (10, 1.0))
    log.add(0, 1, "audio", {"file": "x.wav", "role": "effects", "start": 9.0, "begin": 10.0, "end": 11.0, "names": ["scratch"]})
    project = log.export()
    before, scratch, after = project.on("one")
    assert not {"Deck 1 effects", "Effects on MASTER"} & {t.get("name") for t in project.tracks}
    assert "1 move of a platter by hand, made from the tracks" in project.notes
    assert scratch["beat"] / 2 == pytest.approx(before["beat"] / 2 + 10, abs=0.06)
    assert scratch["beats"] / 2 == pytest.approx(1.0, abs=0.06)
    name, = os.listdir(os.path.join(log.folder, "scratches"))
    rate, sound = turned.sound(os.path.join(log.folder, "scratches", name), 0)
    assert rate == 48000
    # Up and down again five times, between 11 and 11.18 s of the track, whose tone is 620 to 623.6 Hz there: 1.8 times that.
    middle = sound[4800:4800 + 38400, 0]
    crossings = np.flatnonzero((middle[:-1] < 0) & (middle[1:] >= 0))
    assert len(crossings) / 0.8 == pytest.approx(1.8 * 622, rel=0.03)


def test_the_track_is_read_at_the_places_backwards_too(tmp_path):
    path = os.path.join(str(tmp_path), "sweep.wav")
    sweep(path, 20)
    rate, track = turned.sound(path, 0)
    points = [(k / 100, 10 - 2 * k / 100) for k in range(101)]
    where = turned.places(points, 0.2, 0.8)
    out = turned.turned(track, rate, where, setlog.HELD)[:, 0]
    at = 10 - 2 * (0.2 + np.arange(len(out)) / 48000)
    assert np.abs(out - np.sin(2 * np.pi * (400 * at + 10 * at * at)) * 16000 / 32768).max() < 0.005
    held = turned.turned(track, rate, np.full(4800, 5.0001), setlog.HELD)
    assert not held.any()


def test_a_rendered_move_goes_on_from_the_clips_beside_it(tmp_path):
    log = heard(tmp_path)
    sweep(os.path.join(log.folder, "tracks", "one.wav"), 60)
    at = 1.0
    log.add(0, 1, "play", at)
    for k in range(1, 401):
        t = k / 20
        at += (1.0 if t <= 10 or t > 11 else 1.5 * math.sin(2 * math.pi * 2 * (t - 10))) / 20
        if k == 200:        # the hand lands: a stop and a play, and the deck goes on
            log.add(t, 1, "stop", at)
            log.add(t + 0.02, 1, "play", at + 0.01)
            continue
        log.add(t, 1, "pos", round(at + (0.004 if k % 2 else -0.004), 6))      # the log's own few ms
    log.add(20.05, 1, "stop", at + 0.05)
    project = log.export()
    clips = sorted(project.on("one"), key=lambda c: c["beat"])
    n, = [n for n, c in enumerate(clips) if round(c["start"]) == 20]
    before, move, after = clips[n - 1:n + 2]
    assert move["beat"] == before["beat"] + before["beats"] and after["beat"] == move["beat"] + move["beats"]
    name, = os.listdir(os.path.join(log.folder, "scratches"))
    _, sound = turned.sound(os.path.join(log.folder, "scratches", name), 0)
    angle = lambda ms: 2 * math.pi * (400 * ms / 1000 + 10 * (ms / 1000) ** 2)
    for ms, line in ((move["start"], before["end"]), (move["end"], after["start"])):
        k = round(ms * 48)
        assert sound[k, 0] == pytest.approx(math.sin(angle(line)) * 16000 / 32768, abs=0.05)


def test_a_place_that_was_logged_late_is_no_move(tmp_path):
    log = heard(tmp_path)
    log.play(1, 0, 20, 1.0, 1.0)
    log.rows = [r for r in log.rows if r["event"] != "pos" or not 9.95 < r["t"] < 10.1]
    for t, at in ((10.0, 11.0), (10.012, 11.0), (10.024, 11.024)):
        log.add(t, 1, "pos", at)
    project = log.export()
    assert len(project.on("one")) == 1 and not any("by hand" in note for note in project.notes)


def test_two_projects_of_a_set_keep_their_own_moves(tmp_path):
    log = heard(tmp_path)
    moved(log, 1, 0.0013, 1.0, (10, 1.0), (0.3, -1.5), (10, 1.0))
    log.export()
    first = set(os.listdir(os.path.join(log.folder, "scratches")))
    setlog.Arranged(log.folder)
    assert len(first) == 1 and first < set(os.listdir(os.path.join(log.folder, "scratches")))


def test_a_jump_is_not_swept_through(tmp_path):
    log = heard(tmp_path)
    end = moved(log, 1, 0, 1.0, (10, 1.0), (0.2, -1.5))
    moved(log, 1, 10.2, end + 20, (0.2, -1.5), (10, 1.0))
    project = log.export()
    assert "2 moves of a platter by hand, made from the tracks" in project.notes


@pytest.mark.parametrize("recording", [True, False])
def test_a_scratch_of_a_track_that_is_missing_is_the_recording_with_all_decks(tmp_path, recording):
    log = heard(tmp_path, recording)
    os.remove(os.path.join(log.folder, "tracks", "one.wav"))
    moved(log, 1, 0, 1.0, (10, 1.0), *[(0.1, 1.8), (0.1, -1.8)] * 5, (10, 1.0))
    project = log.export()
    if recording:
        (piece,) = project.on("Effects on MASTER")
        assert piece["start"] == pytest.approx(10100, abs=60) and piece["end"] == pytest.approx(11000, abs=60)
        assert "a platter turned by hand, as recorded, with all decks in it: 0:10 to 0:11" in project.notes
    else:
        assert "not in the project: 1 move of a platter by hand, one: there is no copy of it" in project.notes


def test_a_deck_bent_or_braked_plays_at_the_speeds_it_had(tmp_path):
    log = heard(tmp_path)
    brake = [(0.05, 1 - k / 20) for k in range(20)]
    moved(log, 1, 0, 1.0, (10, 1.0), (0.4, 1.35), (10, 1.0), (0.3, 0.7), (10, 1.0), *brake)
    project = log.export()
    # Its end, too slow for a clip, is rendered with all of the brake.
    where = [(r["t"], r["value"]) for r in log.rows if r["event"] == "pos" and r["t"] < 30.65]
    assert project.on("one")[-1]["beats"] * 60 / project.bpm == pytest.approx(1.0, abs=0.3)
    beat = 60 / project.bpm
    first = project.on("one")[0]["beat"]
    for t, at in where:
        clip = [c for c in project.on("one") if (c["beat"] - first) * beat <= t + 1e-6][-1]
        part = (t - (clip["beat"] - first) * beat) / (clip["beats"] * beat)
        assert clip["start"] + (clip["end"] - clip["start"]) * part == pytest.approx(at * 1000, abs=9), t


def test_a_change_of_speed_is_where_the_clips_beside_it_meet(tmp_path):
    log = heard(tmp_path)
    moved(log, 1, 0, 1.0, (10, 1.0), (0.5, 1.12), (10, 1.0), (0.5, 0.88), (10, 1.0))
    for k, row in enumerate(r for r in log.rows if r["event"] == "pos"):
        row["value"] += 0.003 if k % 7 < 3 else -0.003      # the log's own few ms
    clips = sorted(log.export().on("one"), key=lambda c: c["beat"])
    assert len(clips) == 5
    for clip, after in zip(clips, clips[1:]):
        assert after["beat"] == pytest.approx(clip["beat"] + clip["beats"])
        assert after["start"] == pytest.approx(clip["end"], abs=0.02)


def test_a_clip_is_as_far_before_as_after_where_the_deck_was(tmp_path):
    """Its first, short part is 8 ms off the long one after it."""
    log = heard(tmp_path)
    moved(log, 1, 0, 1.0, (3, 1.0))
    log.rows.pop()
    log.add(3.0, 1, "jump", {"from": 4.0, "to": 4.008, "why": "?"})
    for k in range(1, 800):
        log.add(3 + k / 20, 1, "pos", 4.008 + k / 20)
    project = log.export()
    (clip,) = project.on("one")
    assert clip["start"] - 1000 == pytest.approx(7.4, abs=0.5)


@pytest.mark.parametrize("effects", ["recorded", "daw", "none"])
def test_a_filter_of_a_log_without_its_sound_is_the_daws(tmp_path, effects):
    log = heard(tmp_path)
    log.play(1, 0, 20, 1.0, 1.0)
    log.add(0, 1, "color_fx", "FILTER")
    log.add(0, 1, "color", 0.0)
    log.add(5, 1, "color", 0.6)
    log.add(8, 1, "color", 0.0)
    log.add(12, 1, "color_fx", "SPACE")
    log.add(12, 1, "color", 0.5)
    log.add(14, 1, "color", 0.0)
    project = log.export(effects=effects)
    made = [note for note in project.notes if "own effects" in note]
    if effects == "none":
        assert not made and any(note.startswith("not in the project (they are in the recording): color") for note in project.notes)
        return
    assert made == ["deck 1, made by the project's own effects%s: FILTER" % (
        ", as the log has no sound of them" if effects == "recorded" else "")]
    assert ("not in the project (it is in the recording), deck 1, 0:12 to 0:14, SPACE: the DAW has no effect that comes close"
            in project.notes)
    assert "Deck 1 FILTER hz" in [t.get("name") for t in project.tracks]


def test_a_roll_that_stays_as_recorded_leaves_the_track_under_it_whole(tmp_path):
    log = with_beat_fx(tmp_path, "ROLL", quantize=True)
    next(row for row in log.rows if row["event"] == "load")["value"]["beats"] = [[n % 4 + 1, n / 2] for n in range(120)]
    fx = {"name": "ROLL", "deck": 1, "time_ms": 500, "depth": 0.5}
    for t, on in ((30, True), (34, False)):         # a second one, of which the beat is not known
        log.add(t, 0, "beatfx", dict(fx, on=on))
    log.add(40, 1, "audio", {"file": "deck1-1.wav", "role": "effects", "start": 30.0, "begin": 30.0, "end": 35.0, "names": ["ROLL"]})
    project = log.export(effects="daw")
    assert any("0:30 to 0:35 as recorded" in note for note in project.notes)
    rolled, whole = project.on("t1"), project.on("Deck 1 without effects")
    assert sum(round(c["start"], -1) == 10000 for c in rolled) == 7
    assert [(round(c["beat"]), round(c["beats"])) for c in whole] == [(60, 10)]

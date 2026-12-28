# SPDX-License-Identifier: GPL-2.0-or-later
"""The FL Studio project of a set log, read back: clips, stretching, lanes, paths."""
import json
import math
import os
import random
import shutil
import struct
import wave

import pytest

import flp
import set2flp

RATE = 8000


def wav(path, seconds):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(4 * int(seconds * RATE)))


class Log:
    def __init__(self, folder):
        self.folder, self.rows = str(folder), []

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
        notes = set2flp.Export(self.folder, out, kw.get("full_paths", False)).run()
        return Project(out, notes)


class Project:
    def __init__(self, path, notes):
        (_, count, self.ppq), events = flp.read(path)
        self.notes, self.channels, self.clips, self.values, targets = notes, [], [], {}, {}
        self.tracks = []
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
                targets[struct.unpack_from("<I", data, 8)[0]] = struct.unpack_from("<H", data, 2)[0]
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
            elif eid == 225:
                for i in range(0, len(data), 12):
                    _, param, _, slot, value = struct.unpack_from("<IBBHi", data, i)
                    self.values[((slot - 0x2000) // 64, param)] = value
            elif channel is not None:
                channel[eid] = data
        assert count == len(self.channels)
        self.lanes = {target: self.points(self.channels[iid]) for target, iid in targets.items()}

    @staticmethod
    def points(channel):
        data, beat, out = channel[234], 0.0, []
        for i in range(struct.unpack_from("<I", data, 17)[0]):
            step, value = struct.unpack_from("<dd", data, 21 + 24 * i)
            beat += step
            out.append((beat, value))
        return out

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
    exact, = project.on("EXACT master")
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
    project = log.export()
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
    heights = {round((v - 0.5) * 36, 2) for _, v in first}
    assert heights == {0, -4.54, -10.84}
    for insert in (2, 6):
        assert project.values[(insert, flp.EQ_GAIN + 2)] == 0
        assert project.values[(insert, flp.EQ_FREQ + 2)] != flp.EQ_FREQ_DEFAULT[2]
    assert project.values[(1, flp.EQ_FREQ)] != project.values[(5, flp.EQ_FREQ)]
    assert flp.eq_target(2, 2) not in project.lanes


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
    clips = project.on("EXACT master")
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
    project = log.export()
    first, second = project.on("EXACT master")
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
    assert len(p.lanes[flp.TEMPO_TARGET]) == 2
    clip = p.on("Café Halb")[0]
    assert p.sample(clip).endswith("Café Halb.mp3")
    assert p.stretch(clip)[0] == pytest.approx(20 * 205 / 60, abs=0.05)


def test_a_track_without_a_bpm_plays_at_its_own_speed(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Grid.wav", 128.0, 30)
    log.load(2, "Jingle.wav", 0.0, 10)
    log.play(1, 0, 20, 0.0, 1.0)
    log.play(2, 5, 12, 1.0, 1.0)
    p = log.export()
    clip = p.on("Jingle")[0]
    beats, _ = p.stretch(clip)
    assert beats == pytest.approx(10 * 128 / 60, abs=0.05)
    assert clip["start"] == pytest.approx(1000, abs=10) and clip["end"] == pytest.approx(8000, abs=10)


def test_a_set_of_tracks_without_a_bpm_still_exports(tmp_path):
    log = Log(tmp_path)
    log.load(1, "Jingle.wav", 0.0, 10)
    log.play(1, 2, 8, 0.0, 1.0)
    p = log.export()
    assert p.bpm == 120.0
    assert p.stretch(p.on("Jingle")[0])[0] == pytest.approx(20, abs=0.05)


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

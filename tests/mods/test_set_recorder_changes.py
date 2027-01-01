# SPDX-License-Identifier: GPL-2.0-or-later
"""mods/set_recorder/recorder/changes.py: the lines of set.jsonl from the values a
player's library wrote down, its knob tables, the copies of the tracks, and the
players' record.json."""

import json
import os
import subprocess
import sys

import pytest

from helpers import path
from recorder import changes, players, setfolder

RATE = 44100
SPEC = {
    "position_rate": RATE, "decks": {"1": 0, "2": 1}, "sounds": [], "sound_unit": 0.5,
    "gains": {
        "fader": {"knob": "fader_knob", "tables": ["fader"], "points": 4, "bank": "fader_curve", "falling": True,
                  "scale": 0.1},
        "xfader_gain": {"knob": "xfader_knob", "tables": ["side"], "points": 4, "side": "xfader_side", "falling": [2],
                        "through": [0], "scale": 0.1}},
    "color_fx": {}, "eq_mode": {"0": "EQ", "1": "ISOLATOR"},
    "full_knob": 1000,
    "beatfx": {"off": 0, "names": {"5": "ECHO", "8": "PITCH"}, "in_percent": ["PITCH"],
               "decks": {"0": 1, "5": 0}}}


class Names:
    """What the log's first record says of its numbers; here a number is what it stands for."""
    player = "a player"

    @staticmethod
    def value(number, value):
        return (*number, value)

    @staticmethod
    def table(name, values):
        return name, values


class Player:
    """Gives a SetLog values by name, as they are in a log."""

    def __init__(self, track=lambda path, seconds: {"file": path, "duration": seconds}):
        self.lines = []
        self.log = changes.SetLog(SPEC, Names, self.lines.append, track, "")
        self.log.table("fader", [10, 6, 3, 0, 10, 9, 8, 0])
        self.log.table("side", [10, 10, 5, 0])
        self.log.begin(RATE)

    def set(self, frame, deck, **values):
        for name, value in values.items():
            self.log.value((deck, name), frame, value)

    def play(self, frame, deck, sample, blocks, speed=1.0):
        """Blocks of 64 frames from `sample`, the first ending at frame + 64."""
        for i in range(1, blocks + 1):
            self.set(frame + 64 * i, deck, position=int(sample + 64 * i * speed))
        return frame + 64 * blocks, int(sample + 64 * blocks * speed)

    def close(self, frame):
        self.log.advance(frame)
        self.log.close()
        return self.lines

    def events(self, *names):
        return [(round(e["t"] * RATE), e["deck"], e["event"], e["value"]) for e in self.lines if e["event"] in names]


def test_a_play_starts_and_stops_on_its_blocks():
    p = Player()
    p.set(0, 1, position=1000)
    end, sample = p.play(6400, 1, 1000, 300)
    lines = p.close(end + 5000)
    assert p.events("play", "stop") == [(6400, 1, "play", round(1000 / RATE, 6)), (end, 1, "stop", round(sample / RATE, 6))]
    assert [e["t"] for e in lines] == sorted(e["t"] for e in lines)
    assert [e["event"] for e in lines[:2]] == ["set", "audio"]
    told = [e["t"] for e in lines if e["event"] == "pos"]
    assert max(b - a for a, b in zip(told, told[1:])) < 0.1


def test_a_platter_in_the_hand_is_told_closely_and_a_deck_at_its_own_speed_is_not():
    p, true = Player(), []
    p.set(0, 1, position=RATE)
    frame, sample = p.play(0, 1, RATE, 700)
    for speed, blocks in ((1, 700), (-3, 150), (0, 300), (4, 150), (.5, 300), (1, 700)):    # each at once, as a hand can
        true.append((frame, sample))
        frame, sample = p.play(frame, 1, sample, blocks, speed)
    true.append((frame, sample))
    p.close(frame + 6500)
    assert not p.events("jump")
    told = [(at, value * RATE) for at, _, _, value in p.events("play", "pos", "stop")]
    for (a, x), (b, y) in zip(true, true[1:]):
        for at in range(a, b, 64):                  # between two lines the deck runs evenly
            (f0, s0), (f1, s1) = next(pair for pair in zip(told, told[1:]) if pair[0][0] <= at <= pair[1][0])
            assert abs(s0 + (s1 - s0) * (at - f0) / max(f1 - f0, 1) - (x + (y - x) * (at - a) / (b - a))) < .01 * RATE
    alone = [at for at, *_ in p.events("pos") if at < true[1][0]]
    assert min(b - a for a, b in zip(alone, alone[1:])) >= .05 * RATE


def test_a_deck_is_by_hand_until_it_runs_forward_again(tmp_path, monkeypatch):
    monkeypatch.setitem(SPEC, "by_hand", {"reverse": "reverse"})
    monkeypatch.setitem(SPEC, "sounds", [1])
    p, by_hand = Player(), []
    p.log = changes.SetLog(SPEC, Names, p.lines.append, None, str(tmp_path))
    p.log.begin(RATE)
    monkeypatch.setattr(p.log.wet[1], "works", lambda frame, names: by_hand.append((frame, bool(names))))
    p.set(0, 1, position=50000, reverse=0)
    end, sample = p.play(0, 1, 50000, 100)
    p.set(end, 1, reverse=1)
    end, sample = p.play(end, 1, sample, 50)            # not turned yet
    end, sample = p.play(end, 1, sample, 100, -1.0)
    p.set(end, 1, reverse=0)                            # let go, and still on its way back
    last, sample = p.play(end, 1, sample, 100, -1.0)
    p.play(last, 1, sample, 100)
    p.close(last + 6500)
    on = [frame for frame, names in by_hand if names]
    assert on[0] == 6400
    assert last <= min(frame for frame, names in by_hand if not names and frame > on[0]) <= last + 128


def test_a_loop_and_a_cue_are_jumps_with_their_reason():
    p = Player()
    p.set(0, 1, position=0, looping=0, loop_in_ms=1000, loop_out_ms=1500, cue_ms=200)
    at, sample = p.play(0, 1, RATE, 200)
    p.set(at + 64, 1, position=RATE + 900)      # back to the loop's start, a little late
    at, sample = p.play(at + 64, 1, RATE + 900, 10)
    p.set(at, 1, looping=1)
    at, sample = p.play(at, 1, sample, 100)
    p.set(at + 64, 1, position=RATE + 20)
    at, sample = p.play(at + 64, 1, RATE + 20, 100)
    p.set(at, 1, looping=0)
    p.set(at + 64, 1, position=8820)            # to the cue point
    at, sample = p.play(at + 64, 1, 8820, 100)
    p.set(at + 64, 1, position=20 * RATE)
    p.play(at + 64, 1, 20 * RATE, 100)
    p.close(at + 20000)
    assert [(e[3]["why"], round(e[3]["to"], 2)) for e in p.events("jump")] == [("loop", 1.02), ("loop", 1.0), ("cue", 0.2),
                                                                                  ("?", 20.0)]
    assert [e[3] for e in p.events("loop")] == [{"in": 1.0, "out": 1.5}, None]
    jumps = {e[0] for e in p.events("jump")}
    assert jumps <= {e[0] for e in p.events("pos")}


def test_a_recording_begun_mid_set_first_tells_how_the_decks_are():
    p = Player()
    for deck, position in ((1, 30 * RATE), (2, 5 * RATE)):
        p.set(64, deck, position=position, file="/a.wav", loaded=1, length_ms=60000, tempo=0.02, keylock=1,
              fader_knob=1.0, fader_curve=0, looping=2 - deck, loop_in_ms=29000, loop_out_ms=33000)
    at, sample = p.play(64, 1, 30 * RATE, 200, speed=1.02)
    lines = p.close(at + 64)
    first = [e for e in lines if e["t"] <= round(64 / RATE, 6)]
    for deck in (1, 2):
        told = {e["event"]: e["value"] for e in first if e["deck"] == deck}
        assert (told["load"]["duration"], told["rate"], told["keylock"], told["fader"]) == (60, 1.02, True, 1.0)
        assert told["pos"] == (30 if deck == 1 else 5)
    assert p.events("play") == [(64, 1, "play", 30.0)]
    assert [e[:2] + (e[3],) for e in p.events("loop")] == [(64, 1, {"in": 29.0, "out": 33.0})]
    assert p.events("jump") == []


def test_a_tempo_change_is_no_jump():
    p = Player()
    p.set(0, 1, position=0, tempo=0)
    at, sample = p.play(0, 1, 0, 100)
    p.set(at, 1, tempo=0.16)
    p.play(at, 1, sample, 200, speed=1.16)
    p.close(at + 20000)
    assert p.events("jump") == []
    assert [e[3] for e in p.events("rate")] == [1.0, 1.16]


def test_the_gains_come_from_the_players_tables():
    p = Player()
    p.set(0, 1, fader_knob=1.0, fader_curve=0, xfader_side=1)
    p.set(0, 2, fader_knob=0.334, fader_curve=1, xfader_side=0)
    p.set(0, 0, xfader_knob=0.667)
    p.set(1024, 1, xfader_side=2)
    p.close(9999)
    assert p.events("fader") == [(0, 1, "fader", 1.0), (0, 2, "fader", 0.8)]
    assert p.events("xfader_gain") == [(0, 1, "xfader_gain", 0.5), (0, 2, "xfader_gain", 1.0),
                                       (1024, 1, "xfader_gain", 1.0)]


def test_a_measured_curve_is_that_of_where_the_switch_stands_and_never_of_another_position():
    even, late = [[0, -90], [0.5, -20], [1, 0]], [[0, -90], [0.5, -40], [1, 0]]
    laws = {"fader": {"knob": "fader_knob", "bank": "fader_curve", "curves": {"0": even, "1": late}},
            "xfader_gain": {"knob": "xfader_knob", "side": "xfader_side", "falling": [1], "through": [0],
                            "curves": {"0": even}},
            "eq_low": {"knob": "eq_low_knob", "unit": "dB", "curves": {"0": [[0, -26], [0.5, 0], [1, 6]]}}}
    lines = []
    log = changes.SetLog({**SPEC, "gains": laws}, Names, lines.append, None, "")
    log.begin(RATE)

    def at(second, deck, **values):
        for name, value in values.items():
            log.value((deck, name), second * RATE, value)

    at(0, 1, fader_knob=0.5, eq_low_knob=0.75, xfader_side=1)       # nothing says yet where the switch stands
    at(0, 0, xfader_knob=0.75)
    at(1, 0, fader_curve=0)
    at(2, 0, fader_curve=1)
    at(3, 0, fader_curve=2)                                         # a position nobody measured
    at(4, 1, fader_knob=0.25, xfader_side=0)
    at(5, 0, fader_curve=0)
    at(6, 1, fader_knob=0)
    log.close()
    said = lambda event: [(round(e["t"]), e["value"]) for e in lines if e["event"] == event and e["deck"] == 1]
    assert said("fader") == [(1, 0.1), (2, 0.01), (5, pytest.approx(10 ** (-55 / 20), abs=1e-5)), (6, 0)]
    assert said("fader_position") == [(0, 0.5), (4, 0.25), (6, 0)]
    assert said("eq_low") == [(0, 3)] and said("eq_low_position") == [(0, 0.75)]
    assert said("xfader_gain") == [(0, pytest.approx(10 ** (-55 / 20), abs=1e-5)), (4, 1)]
    assert not [e for e in lines if e["event"] == "xfader_gain_position"]


def test_a_measured_band_that_is_shut_is_minus_96_as_in_every_log():
    curve = [[0, -96], [0.5, 0], [1, 6]]
    assert [changes.level(curve, travel, "dB") for travel in (0, 0.01, 0.25, 1)] == [-96, -96, -48, 6]
    assert changes.level(curve, 0, None) == 0


def test_the_log_says_what_the_eq_knobs_work_as():
    p = Player()
    p.set(0, 1, eq_mode=0, eq_low=-4.26)
    p.set(0, 2, eq_low=-4.26)                   # an older recording
    p.set(1024, 1, eq_mode=1, eq_low=-96.0)
    p.close(9999)
    assert p.events("eq_mode") == [(0, 1, "eq_mode", "EQ"), (1024, 1, "eq_mode", "ISOLATOR")]
    assert p.events("eq_low") == [(0, 1, "eq_low", -4.26), (0, 2, "eq_low", -4.26), (1024, 1, "eq_low", -96.0)]


def test_the_beat_effect_keeps_its_name_when_it_goes_off():
    p = Player()
    p.set(0, 0, beatfx_type=0, beatfx_channel=5, beatfx_ms=500, beatfx_depth=-1)
    p.set(1024, 0, beatfx_type=5, beatfx_channel=0, beatfx_depth=250)
    p.set(2048, 0, beatfx_type=0)
    p.set(3072, 0, beatfx_type=8, beatfx_channel=2, beatfx_ms=-50)
    p.close(9999)
    keys = ("name", "on", "deck", "time_ms", "depth")
    assert [tuple(e[3][k] for k in keys) for e in p.events("beatfx")] == [
        (None, False, 0, 500, None), ("ECHO", True, 1, 500, 0.25), ("ECHO", False, 1, 500, 0.25),
        ("PITCH", True, None, None, 0.25)]


@pytest.mark.parametrize("said, got", [(None, None), (True, True), (False, False)])
def test_a_beat_effect_says_whether_it_keeps_to_the_beat_where_the_log_does(said, got):
    p = Player()
    p.set(0, 0, beatfx_type=5, beatfx_channel=0, beatfx_ms=500, beatfx_depth=250,
          **({} if said is None else {"beatfx_quantize": said}))
    p.close(9999)
    assert [e[3].get("quantize") for e in p.events("beatfx")] == [got]


def test_an_effect_that_counts_in_percent_says_how_much():
    p = Player()
    p.set(0, 0, beatfx_type=8, beatfx_channel=0, beatfx_ms=500, beatfx_percent=50, beatfx_depth=250)
    p.set(1024, 0, beatfx_type=5)
    p.close(9999)
    assert [(e[3]["name"], e[3]["time_ms"], e[3].get("percent")) for e in p.events("beatfx")] == [
        ("PITCH", None, 50), ("ECHO", 500, None)]


def test_a_load_waits_for_its_length_and_holds_what_follows_it():
    p = Player()
    p.set(0, 1, file="/media/a.wav", loaded=0, length_ms=0x7FFFFFFF)
    p.set(1024, 1, loaded=1)
    p.set(2048, 1, length_ms=60000)
    p.set(9000, 1, loaded=0)
    p.close(99999)
    assert p.events("load", "unload") == [(2048, 1, "load", {"file": "/media/a.wav", "duration": 60.0}),
                                          (9000, 1, "unload", None)]


def test_a_track_off_the_stick_is_copied_once_and_its_name_kept_apart(tmp_path):
    for artist in ("a", "b"):
        os.makedirs(str(tmp_path / "stick" / "Contents" / artist))
        (tmp_path / "stick" / "Contents" / artist / "x.wav").write_bytes(artist.encode())

    class Stick:
        def track(self, name):
            return {"title": "X", "artist": "A", "analysis": ""} if "/a/" in name else None

        def grid(self, track):
            return [(1 + i % 4, 500 * i) for i in range(16)]

        def read(self, name):
            return (tmp_path / "stick" / name[1:]).read_bytes()

    (tmp_path / "set").mkdir()
    tracks = setfolder.Tracks(str(tmp_path / "set"), [("/media/usb1/sda1", "stick.img")])
    tracks.open["stick.img"] = Stick()
    got = tracks("/media/usb1/sda1/Contents/a/x.wav", 7.5)
    assert (got["file"], got["title"], got["bpm"], got["duration"]) == ("tracks/x.wav", "X", 120.0, 7.5)
    assert got["beats"][:2] == [[1, 0.0], [2, 0.5]]
    assert tracks("/media/usb1/sda1/Contents/b/x.wav", 1)["file"] == "tracks/x (2).wav"
    assert tracks("/media/usb1/sda1/Contents/a/x.wav", 7.5)["file"] == "tracks/x.wav"
    assert (tmp_path / "set" / "tracks" / "x (2).wav").read_bytes() == b"b"
    assert tracks("/elsewhere/y.wav", 1) == {"file": "/elsewhere/y.wav", "duration": 1}


def test_a_folder_with_a_recording_is_not_written_over(tmp_path):
    assert setfolder.folder_problem(str(tmp_path)) == setfolder.folder_problem(str(tmp_path / "new")) == ""
    (tmp_path / "set.jsonl").write_text("")
    assert "already holds a recording" in setfolder.folder_problem(str(tmp_path))
    assert setfolder.folder_problem(str(tmp_path / "no" / "new"))


@pytest.mark.parametrize("mid", [m for m in players.ids() if players.load(m).get("mixer")])
def test_a_players_file_has_a_table_for_every_knob(mid):
    spec = players.load(mid)
    tables = {table for law in spec["gains"].values() for table in law["tables"]}
    assert tables and {"position_rate", "decks", "sounds", "sound_unit", "full_knob", "color_fx", "beatfx"} <= set(spec)


def test_a_project_that_cannot_be_written_keeps_the_recording_and_says_how_to_retry(tmp_path, capsys):
    (tmp_path / "set.jsonl").write_text("", encoding="utf-8")
    setfolder.export(str(tmp_path))
    said = capsys.readouterr()
    assert "the set is there" in said.out + said.err
    assert "set2flp.py" in said.out + said.err
    assert (tmp_path / "set.jsonl").exists()


def test_the_xdj_xz_mixer_is_told_by_its_own_curves():
    with open(os.path.join(os.path.dirname(__file__), "..", "..", "mods", "set_recorder", "xdjxz", "record.json"), encoding="utf-8") as f:
        spec = json.load(f)
    for law in spec["gains"].values():
        for curve in law["curves"].values():
            assert curve[0][0] == 0 and curve[-1][0] == 1
            assert all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(curve, curve[1:]))
    lines = []
    log = changes.SetLog({**spec, "position_rate": RATE}, Names, lines.append, None, "")
    log.begin(RATE)

    def at(second, deck, **values):
        for name, value in values.items():
            log.value((deck, name), second * RATE, value)

    at(0, 0, fader_curve=0, xfader_curve=0, eq_curve=0, xfader_knob=1.0)
    at(0, 1, trim_knob=0.5, fader_knob=1.0, eq_low_knob=0.0, eq_mid_knob=0.5, xfader_side=1)
    at(1, 0, eq_curve=1)
    at(1, 1, fader_knob=0.0)
    log.close()
    told = [(x["deck"], x["event"], x["value"]) for x in lines]
    assert (1, "eq_mode", "EQ") in told and (1, "eq_mode", "ISOLATOR") in told
    assert (1, "fader", 1.0) in told and (1, "fader", 0.0) in told and (1, "xfader_gain", 0.0) in told
    low = [v for d, e, v in told if e == "eq_low"]
    assert -27 < low[0] < -20 and low[-1] < -50
    assert all(abs(v) < 0.1 for d, e, v in told if e == "eq_mid")
    assert all(0.98 < v < 1.02 for d, e, v in told if e == "trim")


@pytest.mark.skipif(os.name != "nt", reason="only Windows has drives")
@pytest.mark.parametrize("tool, ending", [("set2flp.py", ".flp"), ("set2dawproject.py", ".dawproject")])
def test_a_track_on_another_drive_is_named_by_its_full_path(tmp_path, tool, ending):
    here = os.path.splitdrive(str(tmp_path))[0].upper()
    there = "Q:" if here != "Q:" else "R:"
    folder = tmp_path / "set"
    folder.mkdir()
    lines = [{"t": 0.0, "deck": 1, "event": "load", "value": {"file": there + "/music/a.mp3", "duration": 60}},
             {"t": 0.0, "deck": 1, "event": "rate", "value": 1.0},
             {"t": 0.0, "deck": 1, "event": "play", "value": 0.0},
             {"t": 5.0, "deck": 1, "event": "pos", "value": 5.0},
             {"t": 5.0, "deck": 1, "event": "stop", "value": 5.0}]
    (folder / "set.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    ran = subprocess.run([sys.executable, path("mods", "set_recorder", "daw", tool), str(folder)],
                         capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert (folder / ("set" + ending)).exists()
    assert "missing: " + there in ran.stdout + ran.stderr


def test_a_project_is_written_whatever_letters_the_set_has(tmp_path, capsys, monkeypatch):
    """The writer named the project after it wrote it, and failed on the name."""
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")        # what a pipe has on Windows
    folder = tmp_path / "Привет 日本 & #1 100%"
    folder.mkdir()
    lines = [{"t": 0, "deck": 1, "event": "load", "value": {"file": "tracks/日本.wav", "duration": 60}},
             {"t": 0, "deck": 1, "event": "play", "value": 0}, {"t": 20, "deck": 1, "event": "stop", "value": 20}]
    (folder / "set.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    monkeypatch.setattr(setfolder, "say", print)
    setfolder.export(str(folder))
    said = capsys.readouterr().out
    assert "could be written" not in said and "missing: tracks/日本.wav" in said and folder.name + ".flp" in said

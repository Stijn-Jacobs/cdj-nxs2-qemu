# SPDX-License-Identifier: GPL-2.0-or-later
"""The recorder that asks a player's program (mods/set_recorder/recorder/program.py): the lines of set.jsonl from the values a
player sends, its knob tables, master.wav, the copies of the tracks, and the
players' record.json."""

import os
import struct
import wave

import pytest

from recorder import players, program, setfolder

RATE = 44100
SPEC = {
    "position_rate": RATE, "objects": {"dj": "get"},
    "tables": {"fader": ["Fader", "u16", 8], "side": ["Side", "u16", 4]},
    "decks": {"1": 0, "2": 1},
    "deck_reads": {
        "position": "block i32 pos @dj $deck", "file": "tick str file @dj $deck", "loaded": "tick u8 loaded @dj $deck",
        "length_ms": "tick i32 length @dj $deck", "tempo": "tick f32 tempo @dj $deck",
        "keylock": "tick u8 key @dj $deck", "looping": "tick u8 looping @dj $deck",
        "loop_in_ms": "tick out:0 loop @out @dj $deck", "loop_out_ms": "tick out:4 loop @out @dj $deck",
        "cue_ms": "slow out:0 cue @out @dj $deck", "fader_knob": "tick f32 fader @dj $deck",
        "fader_curve": "tick i32 curve @dj $deck", "xfader_side": "tick i32 side @dj $deck"},
    "mixer_reads": {
        "xfader_knob": "tick f32 xf @dj", "beatfx_type": "tick i32 fx @dj", "beatfx_channel": "tick i32 to @dj",
        "beatfx_ms": "tick i32 ms @dj", "beatfx_depth": "tick frame 0 1 2"},
    "gains": {
        "fader": {"knob": "fader_knob", "tables": ["fader"], "points": 4, "bank": "fader_curve", "falling": True,
                  "scale": 0.1},
        "xfader_gain": {"knob": "xfader_knob", "tables": ["side"], "points": 4, "side": "xfader_side", "falling": [2],
                        "through": [0], "scale": 0.1}},
    "color_fx": {},
    "full_knob": 1000,
    "beatfx": {"off": 0, "names": {"5": "ECHO", "8": "PITCH"}, "in_percent": ["PITCH"],
               "decks": {"0": 1, "5": 0}}}


class Player:
    """Sends a SetLog values by name, as a player would."""

    def __init__(self, track=lambda path, seconds: {"file": path, "duration": seconds}):
        self.lines = []
        self.log = program.SetLog(SPEC, "a player", self.lines.append, track)
        self.log.table(0, struct.pack("<8H", 10, 6, 3, 0, 10, 9, 8, 0))
        self.log.table(1, struct.pack("<4H", 10, 10, 5, 0))
        self.log.begin(RATE)

    def set(self, frame, deck, **values):
        for name, value in values.items():
            number = [r[:2] for r in self.log.asked.reads].index((deck, name))
            data = (value.encode() if isinstance(value, str) else
                    struct.pack("<f" if isinstance(value, float) else "<i", value))
            self.log.value(number, frame, data)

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


def test_a_deck_is_by_hand_until_it_runs_forward_again(tmp_path, monkeypatch):
    monkeypatch.setitem(SPEC, "by_hand", {"reverse": "reverse"})
    monkeypatch.setitem(SPEC, "sound_unit", 0.5)
    monkeypatch.setitem(SPEC, "sounds", {"1": "sound @dj 0 0"})
    monkeypatch.setitem(SPEC, "deck_reads", dict(SPEC["deck_reads"], reverse="tick u8 reverse @dj $deck"))
    p, wanted = Player(), []
    p.log = program.SetLog(SPEC, "a player", p.lines.append, None, folder=str(tmp_path),
                           keep=lambda deck, what: wanted.append((p.log.frame, deck, what)))
    p.log.begin(RATE)
    p.set(0, 1, position=50000, reverse=0)
    end, sample = p.play(0, 1, 50000, 100)
    p.set(end, 1, reverse=1)
    end, sample = p.play(end, 1, sample, 50)            # not turned yet
    end, sample = p.play(end, 1, sample, 100, -1.0)
    p.set(end, 1, reverse=0)                            # let go, and still on its way back
    last, sample = p.play(end, 1, sample, 100, -1.0)
    p.play(last, 1, sample, 100)
    p.close(last + 6500)
    starts, ends = ([frame for frame, deck, what in wanted if deck == 1 and (what == 1) == on] for on in (True, False))
    assert starts == [6400]
    assert last <= min(ends) <= last + 128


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


def test_a_load_waits_for_its_length_and_holds_what_follows_it():
    p = Player()
    p.set(0, 1, file="/media/a.wav", loaded=0, length_ms=0x7FFFFFFF)
    p.set(1024, 1, loaded=1)
    p.set(2048, 1, length_ms=60000)
    p.set(9000, 1, loaded=0)
    p.close(99999)
    assert p.events("load", "unload") == [(2048, 1, "load", {"file": "/media/a.wav", "duration": 60.0}),
                                          (9000, 1, "unload", None)]


@pytest.mark.parametrize("form, frames", [((4, 24, 0), struct.pack("<2i", 0x123456, -2)),
                                          ((4, 32, 0), struct.pack("<2i", 0x12345678, -512)),
                                          ((4, 32, 1), struct.pack("<2f", 0x123456 / (1 << 23), -2 / (1 << 23)))])
def test_the_master_is_24_bits_and_silent_where_frames_are_missing(tmp_path, form, frames):
    path = str(tmp_path / "master.wav")
    wav = program.Wav(path)
    wav.format(struct.pack("<4I", 48000, *form))
    wav.sound(0, frames)
    wav.sound(3, frames)
    wav.close()
    with wave.open(path) as f:
        assert (f.getframerate(), f.getsampwidth(), f.getnframes()) == (48000, 3, 4)
        data = f.readframes(4)
    first = (0x123456).to_bytes(3, "little") + (-2).to_bytes(3, "little", signed=True)
    assert data == first + bytes(12) + first and wav.lost == 2


def test_a_16_bit_master_keeps_its_level(tmp_path):
    wav = program.Wav(str(tmp_path / "master.wav"))
    wav.format(struct.pack("<4I", 44100, 2, 16, 0))
    assert wav._pcm24(struct.pack("<2h", 0x1234, -1)) == b"\0\x34\x12\0\xff\xff"
    wav.close()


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


@pytest.mark.parametrize("mid", [m for m in players.ids() if players.load(m)["from"] == "program"])
def test_a_player_that_can_be_recorded_says_what_to_ask_it(mid):
    spec = players.load(mid)
    asked = program.Asked(spec)
    names = {name for _deck, name, _type in asked.reads}
    assert len(asked.reads) <= 96 and all(len(line) < 512 for line in asked.lines)
    assert {"position", "file", "loaded", "length_ms"} <= set(spec["deck_reads"])
    for law in spec["gains"].values():
        assert set(law["tables"]) <= set(spec["tables"])
        assert {law[key] for key in ("knob", "bank", "side") if key in law} <= names
    for line in asked.lines:
        for word in line.split():
            assert not word.startswith("@") or word == "@out" or word[1:] in spec["objects"], line


def test_each_recording_gets_a_folder_of_its_own(tmp_path):
    first = setfolder.new_folder(str(tmp_path), 0)
    os.makedirs(first)
    second = setfolder.new_folder(str(tmp_path), 0)
    assert os.path.basename(first).startswith("set-19") and second == first + "-2"


def test_a_project_that_cannot_be_written_keeps_the_recording_and_says_how_to_retry(tmp_path, capsys):
    (tmp_path / "set.jsonl").write_text("", encoding="utf-8")
    setfolder.export(str(tmp_path))
    said = capsys.readouterr()
    assert "the recording is kept" in said.out + said.err
    assert "set2flp.py" in said.out + said.err
    assert (tmp_path / "set.jsonl").exists()

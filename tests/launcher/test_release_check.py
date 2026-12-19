# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/release_check.py and wavcheck.py without firmware: the per-player
check spec, how a probe run becomes table cells, and what the WAV judge hears."""
import json
import math
import os
import struct
import sys
import wave

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import chain, model, release_check, wavcheck  # noqa: E402

SPEC = release_check.DEFAULT_SPEC


def write_wav(path, parts, rate=8000):
    """parts: [(seconds, amplitude)] of a 440 Hz tone; amplitude 0 is silence."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = 0
        for seconds, amp in parts:
            frames = bytearray()
            for _ in range(int(seconds * rate)):
                v = int(amp * math.sin(2 * math.pi * 440 * n / rate))
                frames += struct.pack("<hh", v, v)
                n += 1
            w.writeframes(bytes(frames))


def test_the_release_check_is_a_launcher_script():
    assert "release_check" in chain.SCRIPTS
    assert os.path.isfile(os.path.join(EMU, "scripts", "dev", "test", "release_check.sh"))


def test_every_players_check_file_is_valid():
    for player in model.list_models():
        spec = release_check.check_spec(player)
        assert set(spec["checks"]) <= set(release_check.CHECKS)


def test_a_check_file_with_an_unknown_key_is_refused(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "check.json").write_text(json.dumps({"keys": ["play"]}))
    monkeypatch.setattr(release_check.screen, "PLAYERS", str(tmp_path))
    with pytest.raises(ValueError, match="unknown key keys"):
        release_check.check_spec("x")
    (tmp_path / "x" / "check.json").write_text(json.dumps({"checks": ["lamps"]}))
    with pytest.raises(ValueError, match="unknown check lamps"):
        release_check.check_spec("x")


def test_a_check_file_overrides_the_defaults_key_by_key(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "check.json").write_text(json.dumps({"checks": ["start"], "min_speed": 0.9}))
    monkeypatch.setattr(release_check.screen, "PLAYERS", str(tmp_path))
    spec = release_check.check_spec("x")
    assert spec["checks"] == ["start"] and spec["min_speed"] == 0.9 and spec["min_rms"] == SPEC["min_rms"]


def run(**kw):
    base = {"screen_up": True, "loaded": True, "played": True, "verdict": "MOTION", "load_s": 80.0,
            "sound": {"seconds": 30, "first_sound_s": 2.0, "rms": 4000.0, "speed": 0.97}, "errors": []}
    base.update(kw)
    return base


def test_a_good_run_passes_every_cell():
    cells = release_check.judge(run(), SPEC)
    assert {c: r for c, (r, _d) in cells.items()} == dict.fromkeys(("start", "load", "playhead", "sound"), "pass")


def test_a_static_playhead_or_a_slow_deck_fails_its_own_cell_only():
    cells = release_check.judge(run(played=False, verdict="STATIC",
                                    sound={"seconds": 30, "first_sound_s": 2, "rms": 4000.0, "speed": 0.4}), SPEC)
    assert cells["playhead"] == ("FAIL", "STATIC")
    assert cells["sound"][0] == "FAIL" and "speed 0.40" in cells["sound"][1]
    assert cells["load"][0] == "pass"


def test_no_load_fails_load_and_playhead_and_a_firmware_error_fails_load():
    cells = release_check.judge(run(loaded=False, played=None, note="no film frames"), SPEC)
    assert cells["load"] == ("FAIL", "no film frames") and cells["playhead"][0] == "FAIL"
    cells = release_check.judge(run(errors=["E-8302: CANNOT PLAY TRACK(000B)", "ErrEnd 5"]), SPEC)
    # only the codes reach the result, none of the firmware's text
    assert cells["load"] == ("FAIL", "the firmware logged E-8302, ErrEnd")


def test_no_wav_fails_sound():
    assert release_check.judge(run(sound=None), SPEC)["sound"][0] == "FAIL"
    assert release_check.judge(run(sound={"error": "not 16-bit"}), SPEC)["sound"] == ("FAIL", "not 16-bit")


def test_the_table_has_the_columns_and_a_row_per_player():
    rows = [{"player": "cdj2000nxs2", "result": "pass", "load_before": "0.4", "load_after": "0.9", "fault": "",
             "cells": {"start": ("pass", ""), "load": ("pass", ""), "playhead": ("pass", ""), "sound": ("pass", "")},
             "sound": {"rms": 4000.0, "speed": 0.97}},
            {"player": "xdjaz", "result": "skip", "load_before": "0.4", "cells": {}, "fault": "not set up: firmware"}]
    lines = release_check.table("abc1234", rows).splitlines()
    assert lines[0].split()[:9] == ["commit", "player", "start", "load", "playhead", "sound/speed", "app", "host", "load"]
    assert "pass 0.97" in lines[1] and "0.4>0.9" in lines[1]
    assert "skip" in lines[2] and "not set up: firmware" in lines[2]


def test_the_wav_judge_hears_level_and_speed(tmp_path):
    write_wav(tmp_path / "a.wav", [(1, 0), (4, 8000)])
    heard = wavcheck.judge(str(tmp_path / "a.wav"))
    assert heard["first_sound_s"] == 1.0 and heard["speed"] == 1.0 and 5000 < heard["rms"] < 6000
    write_wav(tmp_path / "b.wav", [(1, 0), (2, 8000), (2, 0), (3, 8000)])      # 2 of 7 s after the first sound are silent
    assert wavcheck.judge(str(tmp_path / "b.wav"))["speed"] == pytest.approx(5 / 7, abs=0.02)
    write_wav(tmp_path / "c.wav", [(3, 0)])
    assert wavcheck.judge(str(tmp_path / "c.wav"))["speed"] == 0.0


def test_the_wav_judge_names_a_file_it_cannot_read(tmp_path):
    (tmp_path / "d.wav").write_bytes(b"not a wav")
    assert "error" in wavcheck.judge(str(tmp_path / "d.wav"))

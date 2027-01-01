# SPDX-License-Identifier: GPL-2.0-or-later
"""recorder/late.py: how far a recording is behind the decks, from made-up sound."""
import wave

import pytest

import recset  # noqa: F401  (puts the mod on the path)
from recorder import late

np = pytest.importorskip("numpy")
RATE = 44100


def _wav(path, samples):
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", ""))
        f.writeframes((np.clip(samples, -1, 1) * 32000).astype("<i2").tobytes())


def _line(t, deck, event, value):
    return {"t": t, "deck": deck, "event": event, "value": value}


def _sound(seconds, seed=1):
    return np.random.default_rng(seed).normal(0, 0.2, int(seconds * RATE))


def _set(folder, delay, speed=1.0, more=(), heard=None):
    """One deck that plays its track from 1 s on, at t = 0.5 s, for 20 s; `delay` is
    a number of seconds or one for each second of the recording."""
    (folder / "tracks").mkdir()
    sound = _sound(30)
    _wav(folder / "tracks" / "a.wav", sound)
    t = np.arange(int(22 * RATE)) / RATE
    behind = np.interp(t, np.arange(len(delay)), delay) if isinstance(delay, list) else delay
    at = 1 + (t - behind - 0.5) * speed
    out = np.interp(at * RATE, np.arange(len(sound)), sound) * (t - behind > 0.5)
    _wav(folder / "master.wav", out if heard is None else heard)
    lines = [_line(0, 0, "audio", {"file": "master.wav", "role": "master", "start": 0}),
             _line(0, 1, "load", {"file": "tracks/a.wav", "duration": 30}), _line(0, 1, "rate", speed),
             _line(0.5, 1, "play", 1.0)]
    lines += [_line(0.5 + n / 4, 1, "pos", round(1 + n / 4 * speed, 6)) for n in range(1, 80)]
    lines += [_line(20.5, 1, "stop", 1 + 20 * speed), *more]
    return lines


def _start(lines):
    return [line["value"]["start"] for line in lines if line["event"] == "audio"]


@pytest.mark.parametrize("delay, speed", [(0.0637, 1.0), (0.05, 1.047), (0.0123, 0.92), (-0.03, 1.0)])
def test_a_late_recording_is_moved_by_what_it_is_late(tmp_path, delay, speed, capsys):
    lines = _set(tmp_path, delay, speed)
    before = [dict(line) for line in lines if line["event"] != "audio"]
    late.shift(lines, str(tmp_path))
    assert _start(lines) == [pytest.approx(-delay, abs=1e-4)]
    assert [line for line in lines if line["event"] != "audio"] == before
    assert "%.1f ms behind" % (1000 * delay) in capsys.readouterr().out


@pytest.mark.parametrize("delay", [0.0, 0.0029])
def test_a_recording_in_its_place_stays_there(tmp_path, delay, capsys):
    lines = _set(tmp_path, delay)
    late.shift(lines, str(tmp_path))
    assert _start(lines) == [0]
    assert capsys.readouterr().out == ""


def test_places_that_do_not_agree_move_nothing(tmp_path, capsys):
    lines = _set(tmp_path, [0.02 + 0.03 * (n // 4) for n in range(23)])
    late.shift(lines, str(tmp_path))
    assert _start(lines) == [0]
    assert "places agree" in capsys.readouterr().out


def test_another_sound_moves_nothing(tmp_path, capsys):
    lines = _set(tmp_path, 0, heard=_sound(22, seed=2))
    late.shift(lines, str(tmp_path))
    assert _start(lines) == [0]
    assert "not measured: a track was found in it at 0 of" in capsys.readouterr().out


def test_a_tone_that_is_alike_everywhere_moves_nothing(tmp_path):
    lines = _set(tmp_path, 0)
    tone = np.sin(np.arange(int(30 * RATE)) * 2 * np.pi * 441 / RATE) / 2
    _wav(tmp_path / "tracks" / "a.wav", tone)
    _wav(tmp_path / "master.wav", np.roll(tone, 4000)[:22 * RATE])
    assert late.measure(lines, str(tmp_path))[0] is None


@pytest.mark.parametrize("more, after", [
    ([_line(9, 2, "play", 0), _line(12, 2, "stop", 3)], True), ([_line(9, 2, "play", 0)], False),
    ([_line(9, 0, "beatfx", {"on": True}), _line(12, 0, "beatfx", {"on": False})], True),
    ([_line(9, 1, "color", 0.4), _line(9, 1, "color_fx", "FILTER")], False),
    ([_line(0, 0, "audio", {"file": "d.wav", "role": "effects", "start": 9, "begin": 9, "end": 12})], True)])
def test_only_what_one_deck_plays_alone_is_looked_for(tmp_path, more, after):
    places = [piece["t"] for piece in late.straight(_set(tmp_path, 0, more=more), str(tmp_path)) if piece["alone"]]
    assert any(t + late.PIECE_S <= 9 for t in places) and any(t >= 12 for t in places) == after
    assert not any(t + late.PIECE_S > 9 and t < 12 for t in places)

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

from launcher import chain, model, probe, release_check, wavcheck  # noqa: E402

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
    monkeypatch.setattr(release_check.units, "folder", lambda unit: str(tmp_path / unit))
    with pytest.raises(ValueError, match="unknown key keys"):
        release_check.check_spec("x")
    (tmp_path / "x" / "check.json").write_text(json.dumps({"checks": ["lamps"]}))
    with pytest.raises(ValueError, match="unknown check lamps"):
        release_check.check_spec("x")


def test_a_check_file_overrides_the_defaults_key_by_key(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "check.json").write_text(json.dumps({"checks": ["start"], "min_speed": 0.9}))
    monkeypatch.setattr(release_check.units, "folder", lambda unit: str(tmp_path / unit))
    spec = release_check.check_spec("x")
    assert spec["checks"] == ["start"] and spec["min_speed"] == 0.9 and spec["min_rms"] == SPEC["min_rms"]


def run(**kw):
    base = {"screen_up": True, "loaded": True, "played": True, "verdict": "MOTION", "load_s": 80.0,
            "sound": {"seconds": 30, "first_sound_s": 2.0, "rms": 4000.0, "speed": 0.97}, "errors": []}
    base.update(kw)
    return base


def test_a_good_run_passes_every_cell():
    cells = release_check.judge(run(), SPEC)
    assert {c: r for c, (r, _d) in cells.items()} == dict(dict.fromkeys(("start", "load", "playhead", "sound"), "pass"),
                                                          functions="n/a")


def test_an_mcu_that_stopped_fails_the_start():
    gone = "cdj.deck1 stopped with exit code 1: Property 'imxrt10xx-machine.high' not found"
    cells = release_check.judge(run(mcu_stopped=gone), SPEC)
    assert cells["start"] == ("FAIL", gone) and cells["load"][0] == "pass"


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


def test_a_load_step_that_did_not_get_there_fails_load_whatever_the_screen_shows():
    cells = release_check.judge(run(load_error="pixel 290,750 still not 2a7faa after 180 s of the load steps"), SPEC)
    assert cells["load"] == ("FAIL", "pixel 290,750 still not 2a7faa after 180 s of the load steps")
    assert cells["playhead"][0] == "pass"
    cells = release_check.judge(run(loaded=False, played=None, load_error="pixel 290,750 still not 2a7faa"),
                                dict(SPEC, steps=[{"name": "pause"}]))
    assert cells["load"][0] == "FAIL"
    assert cells["playhead"][0] == cells["functions"][0] == "not run"


def test_the_dsp_output_is_judged_on_level_and_gaps():
    heard = {"seconds": 30, "first_sound_s": 2.0, "rms": 4000.0, "speed": 0.97}
    good = {"rms": 4000.0, "speed": 1.0}
    for dsp, result in ((good, "pass"), (dict(good, rms=1.0), "FAIL"), (dict(good, speed=0.1), "FAIL")):
        cells = release_check.judge(run(sound=dict(heard, dsp=dsp)), SPEC)
        assert cells["sound"][0] == result


def test_no_wav_fails_sound():
    assert release_check.judge(run(sound=None), SPEC)["sound"][0] == "FAIL"
    assert release_check.judge(run(sound={"error": "not 16-bit"}), SPEC)["sound"] == ("FAIL", "not 16-bit")


def test_without_a_dsp_module_only_the_level_is_judged():
    slow = {"seconds": 30, "first_sound_s": 2.0, "rms": 3772.0, "speed": 0.35}
    assert release_check.judge(run(sound=slow), SPEC)["sound"][0] == "FAIL"
    assert release_check.judge(run(sound=slow, dsp_module=True), SPEC)["sound"][0] == "FAIL"
    assert release_check.judge(run(sound=slow, dsp_module=False), SPEC)["sound"][0] == "pass"
    quiet = dict(slow, rms=12.0)
    assert release_check.judge(run(sound=quiet, dsp_module=False), SPEC)["sound"][0] == "FAIL"


def test_the_table_has_the_columns_and_a_row_per_player():
    rows = [{"player": "cdj2000nxs2", "result": "pass", "load_before": "0.4", "load_after": "0.9", "fault": "",
             "cells": {"start": ("pass", ""), "load": ("pass", ""), "playhead": ("pass", ""), "sound": ("pass", "")},
             "sound": {"rms": 4000.0, "speed": 0.97}},
            {"player": "xdjaz", "result": "skip", "load_before": "0.4", "cells": {}, "fault": "not set up: firmware"}]
    lines = release_check.table("abc1234", rows).splitlines()
    assert lines[0].split()[:10] == ["commit", "player", "start", "load", "playhead", "sound/speed", "functions", "app",
                                     "host", "load"]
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


def test_a_running_wav_counts_from_its_first_sound(tmp_path):
    write_wav(tmp_path / "f.wav", [(3, 0), (2, 8000), (1, 0)])
    assert wavcheck.sounded_s(str(tmp_path / "f.wav")) == pytest.approx(3, abs=0.01)
    write_wav(tmp_path / "g.wav", [(3, 0)])
    assert wavcheck.sounded_s(str(tmp_path / "g.wav")) == 0
    assert wavcheck.sounded_s(str(tmp_path / "none.wav")) is None


def test_the_wav_judge_names_a_file_it_cannot_read(tmp_path):
    (tmp_path / "d.wav").write_bytes(b"not a wav")
    assert "error" in wavcheck.judge(str(tmp_path / "d.wav"))


def test_the_wav_judge_can_stop_where_the_functions_start(tmp_path):
    write_wav(tmp_path / "e.wav", [(1, 0), (4, 8000), (4, 0)])     # the deck paused on purpose after 5 s
    assert wavcheck.judge(str(tmp_path / "e.wav"))["speed"] < 0.6
    assert wavcheck.judge(str(tmp_path / "e.wav"), until_s=5)["speed"] == 1.0


# --- the functions check

STEPS = [
    {"name": "pause", "press": "play_pause", "expect": ["stops"], "mark": "cue"},
    {"name": "cue set", "press": "cue", "expect": ["returns:cue"]},
    {"name": "play", "press": "play_pause", "expect": ["moves"]},
    {"name": "cue return", "press": "cue", "expect": ["returns:cue"]},
    {"name": "tempo", "slide": 0.1, "expect": ["changes:tempo"]},
    {"name": "tempo centre", "slide": 0.5, "expect": ["restores:tempo@cue"]},
    {"name": "loop out", "press": "loop_out", "expect": ["back"]},
]
Q = dict(probe.STEP_DEFAULTS, window_s=2.0)


def look(t, x, tempo="t0"):
    return {"t": t, "x": x, "sigs": {"tempo": tempo}}


def test_moves_needs_move_px_past_where_the_playhead_was():
    before = look(0, 100)
    assert not probe.condition("moves", before, [look(1, 102), look(2, 103)], {}, Q)
    assert probe.condition("moves", before, [look(1, 102), look(2, 104)], {}, Q)
    # a playhead that is not drawn cannot move
    assert not probe.condition("moves", look(0, -1), [look(1, 104)], {}, Q)


def test_stops_and_returns_need_a_hold_of_window_s():
    seen = [look(0.5, 100), look(1.0, 102), look(1.5, 104), look(2.5, 104)]
    assert not probe.condition("stops", look(0, 100), seen, {}, Q)          # within 2 px of 104 for 1.5 s of 2
    seen.append(look(3.6, 104))
    assert probe.condition("stops", look(0, 100), seen, {}, Q)              # 1.0 .. 3.6
    assert not probe.condition("stops", look(0, 100), seen + [look(4, 110)], {}, Q)
    marks = {"cue": look(0, 50)}
    assert not probe.condition("returns:cue", look(0, 100), seen, marks, Q)
    back = [look(1, 100), look(1.5, 51), look(2.5, 50), look(3.6, 50)]
    assert probe.condition("returns:cue", look(0, 100), back, marks, Q)
    assert not probe.condition("returns:cue", look(0, 100), back[:3], marks, Q)


def test_back_is_a_jump_behind_the_furthest_point():
    assert not probe.condition("back", look(0, 100), [look(1, 101), look(2, 103), look(3, 102)], {}, Q)
    assert probe.condition("back", look(0, 100), [look(1, 104), look(2, 106), look(3, 101)], {}, Q)


def test_changes_and_restores_need_two_looks_that_agree():
    before = look(0, 100, tempo="centre")
    assert not probe.condition("changes:tempo", before, [look(1, 100, tempo="moving")], {}, Q)
    assert not probe.condition("changes:tempo", before, [look(1, 100, tempo="a"), look(2, 100, tempo="b")], {}, Q)
    assert probe.condition("changes:tempo", before, [look(1, 100, tempo="b"), look(2, 100, tempo="b")], {}, Q)
    marks = {"cue": before}
    assert probe.condition("restores:tempo@cue", look(0, 1, tempo="b"),
                           [look(1, 1, tempo="centre"), look(2, 1, tempo="centre")], marks, Q)
    assert not probe.condition("restores:tempo@cue", look(0, 1, tempo="b"),
                               [look(1, 1, tempo="b"), look(2, 1, tempo="b")], marks, Q)


class Deck:
    """A deck the steps can drive: it plays at `rate` px/s, and PLAY, CUE,
    the tempo slider and LOOP OUT do what a CDJ does with them; `broken`
    names a control it ignores."""

    def __init__(self, rate=3.0, broken=()):
        self.t, self.x, self.playing, self.rate = 0.0, 40.0, True, rate
        self.cue, self.tempo, self.broken, self.loop_from = None, "centre", broken, None

    def now(self):
        return self.t

    def nap(self, s):
        self.t += s
        if self.playing:
            self.x += self.rate * s

    def look(self):
        return look(self.t, int(self.x), self.tempo)

    def act(self, step):
        what = step.get("press") or ("slide" if "slide" in step else "")
        if what in self.broken:
            return
        if what == "play_pause":
            self.playing = not self.playing
        elif what == "cue":
            if self.playing:
                self.x, self.playing = self.cue, False
            else:
                self.cue = self.x
        elif what == "slide":
            self.tempo = "centre" if step["slide"] == 0.5 else "moved"
        elif what == "loop_out":
            self.x -= 6


def test_the_steps_pass_on_a_deck_that_does_what_its_controls_say():
    deck = Deck()
    out = probe.run_functions(STEPS, deck.look, deck.act, {}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass"] * len(STEPS)
    assert all(s["s"] < 5 for s in out)       # each step passes as soon as it is seen, not after a fixed wait


def test_a_slow_deck_holds_longer_before_stops_passes():
    fast, slow = Deck(rate=3.0), Deck(rate=0.5)
    t_fast = probe.run_functions(STEPS[:1], fast.look, fast.act, {}, fast.now, fast.nap)[0]["s"]
    t_slow = probe.run_functions(STEPS[:1], slow.look, slow.act, {}, slow.now, slow.nap)[0]["s"]
    assert t_slow > t_fast and t_slow >= (Q["tol_px"] + Q["move_px"]) / 0.5


def test_a_control_that_does_nothing_fails_its_step_and_the_rest_do_not_run():
    deck = Deck(broken=("cue",))
    out = probe.run_functions(STEPS, deck.look, deck.act, {"within_s": 8}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "pass", "pass", "FAIL", "not run", "not run", "not run"]
    cells = release_check.judge(run(functions=out), dict(SPEC, steps=STEPS))
    assert cells["functions"][0] == "FAIL" and cells["functions"][1].startswith("cue return after")


class ReloadingDeck(Deck):
    """Back to the track's start by a reload: the deck plays on by itself two
    seconds later, and a PLAY/PAUSE press before that is lost."""
    starts = None

    def nap(self, s):
        super().nap(s)
        if self.starts is not None and self.t >= self.starts:
            self.playing, self.starts = True, None

    def act(self, step):
        if step.get("press") == "track_rev":
            self.x, self.playing, self.starts = 40.0, False, self.t + 2
        elif self.starts is None:
            super().act(step)


TRACK_START = [{"name": "play on", "expect": ["moves"], "move_px": 8},
               {"name": "track start", "press": "track_rev", "expect": ["back"]},
               {"name": "pause", "press": "play_pause", "expect": ["stops"]}]


def test_a_pause_waits_until_the_deck_plays_after_a_reload():
    deck = ReloadingDeck()
    out = probe.run_functions(TRACK_START, deck.look, deck.act, {}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass"] * 3 and not deck.playing


def test_a_pause_that_does_nothing_still_fails_after_a_reload():
    deck = ReloadingDeck(broken=("play_pause",))
    out = probe.run_functions(TRACK_START, deck.look, deck.act, {"within_s": 8}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "pass", "FAIL"]


def test_a_pause_on_a_deck_that_already_stands_still_fails():
    deck = Deck()
    steps = [STEPS[0], dict(STEPS[0], name="pause again"), {"name": "after", "expect": ["moves"]}]
    out = probe.run_functions(steps, deck.look, deck.act, {"within_s": 8}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "FAIL", "not run"]
    assert "not playing" in out[1]["detail"] and not deck.playing      # the key was never pressed


def test_a_deck_that_never_plays_fails_before_the_first_step():
    deck = Deck(rate=0.0)
    out = probe.run_functions(STEPS, deck.look, deck.act, {"within_s": 5}, deck.now, deck.nap)
    assert out[0]["step"] == "playing" and out[0]["result"] == "FAIL"
    assert {s["result"] for s in out[1:]} == {"not run"}


def test_the_functions_cell():
    spec = dict(SPEC, steps=STEPS)
    ok = [{"step": s["name"], "result": "pass", "s": 2.0, "detail": ""} for s in STEPS]
    assert release_check.judge(run(functions=ok), spec)["functions"] == ("pass", "7 steps in 14 s")
    assert release_check.judge(run(), spec)["functions"][0] == "n/a"              # the probe could not run them
    assert release_check.judge(run(functions=ok), SPEC)["functions"][0] == "n/a"  # none listed
    assert release_check.judge(run(loaded=False, functions=None), spec)["functions"][0] == "FAIL"
    assert release_check.judge(run(functions=ok[:3]), spec)["functions"] == ("FAIL", "3 of 7 steps ran")


def test_a_step_list_that_cannot_run_is_refused(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    monkeypatch.setattr(release_check.units, "folder", lambda unit: str(tmp_path / unit))

    def given(steps, **kw):
        (tmp_path / "x" / "check.json").write_text(json.dumps(dict({"steps": steps, "regions": {"tempo": [0, 0, 1, 1]}},
                                                                   **kw)))
        return release_check.check_spec("x")
    assert len(given(STEPS)["steps"]) == len(STEPS)
    for bad, why in ((STEPS[1:], "no earlier step marks cue"),
                     ([{"name": "a", "press": "cue", "slide": 0.1, "expect": ["moves"]}], "at most one of press/slide/tap"),
                     ([{"name": "a", "press": "cue", "expect": ["spins"]}], "unknown condition spins"),
                     ([{"name": "a", "press": "cue", "expect": ["changes:bpm"]}], "no region bpm"),
                     ([{"name": "a", "press": "cue", "expect": ["moves"], "holding": 1}], "unknown key holding")):
        with pytest.raises(ValueError, match=why):
            given(bad)


def ppm(path, w, h, paint):
    px = bytearray(w * h * 3)
    for (x, y), rgb in paint.items():
        px[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes(rgb)
    path.write_bytes(b"P6\n%d %d\n255\n" % (w, h) + bytes(px))
    return str(path)


def test_a_look_finds_the_playhead_white_or_red_and_digests_the_regions(tmp_path):
    view = {"wave": (0, 0, 20, 10), "marker": 8, "regions": {"tempo": (0, 10, 20, 12)}}
    white = {(7, y): (255, 255, 255) for y in range(10)}
    a = probe.observe(ppm(tmp_path / "a.ppm", 20, 12, white), view, 1.0)
    assert a["x"] == 7
    red = {(12, y): (230, 20, 20) for y in range(10)}
    red[(3, 10)] = (9, 9, 9)
    b = probe.observe(ppm(tmp_path / "b.ppm", 20, 12, red), view, 2.0)
    assert b["x"] == 12 and b["sigs"]["tempo"] != a["sigs"]["tempo"]
    short = {(5, y): (255, 255, 255) for y in range(4)}
    assert probe.observe(ppm(tmp_path / "c.ppm", 20, 12, short), view, 3.0)["x"] == -1
    # a binary body that starts with a whitespace byte is still read whole
    assert probe.read_ppm(ppm(tmp_path / "d.ppm", 2, 1, {(0, 0): (10, 32, 32)}))[2][:3] == bytes((10, 32, 32))


def test_a_blinking_playhead_holds_across_the_looks_that_miss_it():
    blink = dict(Q, blink=True)
    seen = [look(0.5, 100), look(1.0, -1), look(1.5, 100), look(2.0, -1), look(2.6, 100)]
    assert not probe.condition("stops", look(0, 100), seen, {}, Q)
    assert probe.condition("stops", look(0, 100), seen, {}, blink)
    assert not probe.condition("stops", look(0, 100), seen + [look(3, -1), look(3.5, 110)], {}, blink)
    # the mark keeps where the playhead was last drawn
    assert probe.shown(seen + [look(3, -1)], blink)["x"] == 100
    assert probe.shown(seen + [look(3, -1)], Q)["x"] == -1


def test_a_list_crossing_the_playhead_row_is_not_the_player_view(tmp_path, monkeypatch):
    view = {"size": [20, 12], "wave": [0, 0, 20, 10], "head": [0, 10, 20, 12], "marker": 2, "lit": True,
            "dark": [0, 2, 20, 6]}
    monkeypatch.setattr(probe.screen, "load", lambda _m: view)
    dot = {(7, 10): (0, 0, 255), (7, 11): (0, 0, 255)}
    assert probe.player_view(ppm(tmp_path / "a.ppm", 20, 12, dot), "x")
    divider = {(7, y): (0, 0, 255) for y in range(12)}
    assert not probe.player_view(ppm(tmp_path / "b.ppm", 20, 12, divider), "x")


def test_the_table_lists_each_players_steps_under_it():
    steps = [{"step": "pause", "result": "pass", "s": 2.1, "detail": "x 1 -> 1"},
             {"step": "cue set", "result": "FAIL", "s": 30.0, "detail": "x 1 -> 9"},
             {"step": "play", "result": "not run", "s": 0, "detail": ""}]
    rows = [{"player": "cdj2000", "result": "FAIL", "load_before": "1", "load_after": "2", "fault": "functions: cue set",
             "cells": {"functions": ("FAIL", "cue set")}, "functions": steps}]
    lines = release_check.table("abc1234", rows).splitlines()
    assert "FAIL 1/3" in lines[1]
    assert lines[-1] == "cdj2000 functions: pause pass 2.1 s, cue set FAIL 30 s, play not run"


def test_only_names_a_player_that_is_not_listed(monkeypatch):
    hidden = model.list_models()[0]
    load = model.load

    def load_unlisted(i):
        m = load(i)
        if i == hidden:
            m.listed = False
        return m
    monkeypatch.setattr(release_check.cdj_model, "load", load_unlisted)
    assert release_check.players({hidden}) == [hidden]
    assert hidden not in release_check.players(set())
    with pytest.raises(SystemExit):
        release_check.players({"nosuchplayer"})


def test_a_check_files_key_bits_must_be_written_as_report_bits(tmp_path, monkeypatch):
    monkeypatch.setattr(release_check.units, "folder", lambda unit: str(tmp_path / unit))
    os.makedirs(tmp_path / "p")
    (tmp_path / "p" / "check.json").write_text(json.dumps({"key_bits": {"track_fwd": "0x12:0x04"}}))
    assert release_check.check_spec("p")["key_bits"] == {"track_fwd": "0x12:0x04"}
    (tmp_path / "p" / "check.json").write_text(json.dumps({"key_bits": {"track_fwd": "18"}}))
    with pytest.raises(ValueError):
        release_check.check_spec("p")


def test_a_player_held_back_from_the_hosted_check_says_so_in_its_check_file(monkeypatch, tmp_path):
    monkeypatch.setattr(release_check.units, "folder", lambda unit: str(tmp_path / unit))
    os.makedirs(tmp_path / "p")
    (tmp_path / "p" / "check.json").write_text(json.dumps({"ci": False}))
    assert release_check.check_spec("p")["ci"] is False
    monkeypatch.undo()
    assert release_check.check_spec("cdj2000nxs2")["ci"] is True
    assert release_check.check_spec("cdj2000nxs2")["ci"] is True


def test_the_markdown_table_has_a_row_per_player_and_folds_the_steps():
    good = {"player": "cdj2000nxs2", "result": "pass", "fault": "",
            "cells": {"start": ("pass", ""), "load": ("pass", ""), "playhead": ("pass", ""), "sound": ("pass", ""),
                      "functions": ("pass", "")},
            "sound": {"rms": 4000.0, "speed": 0.97},
            "functions": [{"step": "pause", "result": "pass", "s": 2.5}, {"step": "play", "result": "pass", "s": 3.0}]}
    bad = {"player": "xdj700", "result": "FAIL", "fault": "load: no film frames",
           "cells": {"start": ("pass", ""), "load": ("FAIL", "no film frames")}}
    skipped = {"player": "cdj900", "result": "skip", "fault": "not set up: firmware", "cells": {}}
    md = release_check.markdown([{"commit": "abc12345ff", "rows": [good]}, {"commit": "abc12345ff", "rows": [bad, skipped]}])
    lines = md.splitlines()
    assert lines[0] == "### Release check, commit `abc12345`"
    rows = [x for x in lines if x.startswith("| ") and "|---" not in x and not x.startswith("| player") and not x.startswith("| step")]
    assert len([x for x in rows if "pause" not in x and "| play |" not in x]) == 3
    assert "0.97×" in md and "2/2" in md and "load: no film frames" in md and "not set up: firmware" in md
    assert "<details><summary>" in md and "2 steps, 6 s" in md


def test_a_start_with_no_screen_carries_what_the_probe_found_out():
    cells = release_check.judge(run(screen_up=False, loaded=False, no_screen="the QEMU exited with code 1"), SPEC)
    assert cells["start"] == ("FAIL", "no screen: the QEMU exited with code 1")
    assert release_check.judge(run(screen_up=False, loaded=False), SPEC)["start"] == ("FAIL", "no screen")


def test_near_needs_a_look_close_to_the_mark_after_one_far_from_it():
    marks = {"cue": look(0, 100)}
    q = dict(Q, near_px=6)
    assert probe.condition("near:cue", look(0, 130), [look(1, 105)], marks, q)
    assert not probe.condition("near:cue", look(0, 130), [look(1, 120)], marks, q)
    # already there before the control: nothing was done
    assert not probe.condition("near:cue", look(0, 102), [look(1, 104)], marks, q)


def test_a_step_run_without_its_control_passes_only_when_nothing_happens():
    pause = {"name": "pause", "press": "play_pause", "expect": ["stops"]}
    play = {"name": "play", "press": "play_pause", "expect": ["moves"]}
    deck = Deck()
    out = probe.run_functions([pause, play], deck.look, deck.act, {"within_s": 8, "without": ["play"]}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "control"]
    # a deck that moves without the control does not pass the control
    deck = Deck()
    out = probe.run_functions([dict(play, press="cue")], deck.look, deck.act, {"within_s": 8, "without": ["play"]},
                              deck.now, deck.nap)
    assert [s["result"] for s in out] == ["FAIL"]
    cells = release_check.judge(run(functions=[{"step": "a", "result": "control", "s": 1.0, "detail": ""}]),
                                dict(SPEC, steps=[play]))
    assert cells["functions"] == ("pass", "1 steps in 1 s, 1 without their control")


def test_a_never_step_passes_when_its_control_does_not_do_that():
    never = {"name": "no cue return", "press": "cue", "expect": ["moves"], "never": True}
    pause = {"name": "pause", "press": "play_pause", "expect": ["stops"]}
    deck = Deck()
    out = probe.run_functions([pause, never], deck.look, deck.act, {"within_s": 8}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "pass"]
    deck = Deck()
    out = probe.run_functions([pause, dict(never, press="play_pause")], deck.look, deck.act, {"within_s": 8},
                              deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "FAIL"]


def test_a_mod_that_did_not_go_into_memory_fails_its_step_with_the_reason():
    deck = Deck()

    def act(step):
        return "the player runs MAIN 1.86" if "memory" in step else deck.act(step)
    steps = [{"name": "pause", "press": "play_pause", "expect": ["stops"]},
             {"name": "in", "memory": "install", "expect": ["stops"]}, {"name": "after", "expect": ["stops"]}]
    out = probe.run_functions(steps, deck.look, act, {"within_s": 8}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "FAIL", "not run"]
    assert out[1]["detail"] == "the player runs MAIN 1.86"


def test_a_watched_step_sets_the_rate_the_next_faster_is_judged_against():
    deck = Deck(rate=3.0)
    steps = [{"name": "plays", "expect": ["moves"], "move_px": 12},
             {"name": "bend", "jog": 2, "expect": ["faster"]}]

    def act(step):
        if "jog" in step:
            deck.rate = 6.0
    out = probe.run_functions(steps, deck.look, act, {"within_s": 20}, deck.now, deck.nap)
    assert [s["result"] for s in out] == ["pass", "pass"]


def test_a_failed_run_keeps_a_few_screens_and_tidies_the_rest(tmp_path):
    lay = type("L", (), {"tmp": str(tmp_path / "tmp")})
    shots = tmp_path / "out" / "d1" / "shots"
    shots.mkdir(parents=True)
    for i in range(20):
        path = shots / ("s%04d.ppm" % i)
        path.write_bytes(b"x")
        os.utime(path, (i, i))
    (tmp_path / "out" / "d1" / "audio.wav").write_bytes(b"x")
    release_check.tidy_run(lay, str(tmp_path / "out"), "d1", ["load", "functions"], False)
    kept = sorted(os.listdir(tmp_path / "out" / "d1" / "failed-screens"))
    assert len(kept) == release_check.FAILED_SCREENS and kept[0] == "s0000.ppm" and kept[-1] == "s0019.ppm"
    assert os.listdir(tmp_path / "out" / "d1") == ["failed-screens"]


def test_a_good_run_keeps_no_screens(tmp_path):
    lay = type("L", (), {"tmp": str(tmp_path / "tmp")})
    shots = tmp_path / "out" / "d1" / "shots"
    shots.mkdir(parents=True)
    (shots / "s0000.ppm").write_bytes(b"x")
    release_check.tidy_run(lay, str(tmp_path / "out"), "d1", ["sound"], False)
    assert os.listdir(tmp_path / "out" / "d1") == []


def test_a_failed_step_keeps_the_last_screen(tmp_path):
    lay = type("L", (), {"tmp": str(tmp_path / "tmp")})
    for deck, failed in (("d1", ["functions"]), ("d2", ["app"])):
        shots = tmp_path / "out" / deck / "shots"
        shots.mkdir(parents=True)
        for i in range(3):
            path = shots / ("s%04d.ppm" % i)
            path.write_bytes(b"x")
            os.utime(path, (i, i))
        release_check.tidy_run(lay, str(tmp_path / "out"), deck, failed, False)
        assert os.listdir(tmp_path / "out" / deck / "failed-screens") == ["s0002.ppm"]


class Sampler:
    """A player with a pattern counter and no playhead: PLAY starts and stops
    the pattern, a pad plays its sample for one second."""

    def __init__(self, broken=()):
        self.t, self.playing, self.heard_until, self.broken = 0.0, True, 0.0, broken

    def now(self):
        return self.t

    def nap(self, s):
        self.t += s

    def look(self):
        step = int(self.t * 8) if self.playing else 0
        sounding = self.playing or self.t < self.heard_until + 0.3
        return {"t": self.t, "x": -1, "sigs": {"counter": str(step)}, "peak": 9000 if sounding else 0}

    def act(self, step):
        what = step.get("press")
        if what in self.broken:
            return
        if what == "play_pause":
            self.playing = not self.playing
        elif what == "pad_1":
            self.heard_until = self.t + 1.0


SAMPLER_STEPS = [{"name": "pause", "press": "play_pause", "expect": ["holds:counter", "silent"]},
                 {"name": "pad", "press": "pad_1", "expect": ["sounds", "holds:counter"]},
                 {"name": "ends", "expect": ["silent"]},
                 {"name": "play", "press": "play_pause", "expect": ["runs:counter", "sounds"]},
                 {"name": "pause again", "press": "play_pause", "expect": ["holds:counter", "silent"]}]


def sampler_steps(player):
    out = probe.run_functions(SAMPLER_STEPS, player.look, player.act, {"counter": "counter", "within_s": 8},
                              player.now, player.nap)
    return [s["result"] for s in out]


def test_a_sampler_is_judged_on_its_counter_and_its_sound():
    assert sampler_steps(Sampler()) == ["pass"] * 5
    assert sampler_steps(Sampler(broken=("pad_1",))) == ["pass", "FAIL"] + ["not run"] * 3
    assert sampler_steps(Sampler(broken=("play_pause",)))[0] == "FAIL"


def test_a_sampler_whose_pattern_never_runs_fails_before_the_first_step():
    player = Sampler()
    player.playing = False
    out = probe.run_functions(SAMPLER_STEPS, player.look, player.act, {"counter": "counter", "within_s": 8},
                              player.now, player.nap)
    assert out[0]["step"] == "playing" and out[0]["detail"].startswith("the counter did not run")


def test_a_counter_needs_a_region():
    spec = dict(release_check.DEFAULT_SPEC, counter="counter")
    with pytest.raises(ValueError, match="no region counter"):
        release_check.check_steps("x", spec)

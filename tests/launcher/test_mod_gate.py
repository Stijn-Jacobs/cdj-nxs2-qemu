# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mod_gate.py's decisions, from made-up probe reports and run logs:
nothing here boots a player or needs firmware."""

import os

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import chain, mod_gate, mods  # noqa: E402
from launcher.layout import Layout  # noqa: E402

NXS2 = mods.Mod("usb_midi", "CDJ_MAIN_USBMIDI+CDJ_MAIN_USBMIDITICK", "1", "0", "off", "cdj2000nxs2", "")
ON_BY_DEFAULT = mods.Mod("high_fps", "CDJ_GUI_FRAME_MS", "6", "0", "on", "cdj2000nxs2,xdjaz", "")
EVERY = mods.Mod("anywhere", "CDJ_X", "1", "0", "off", "*", "")
OTHER = mods.Mod("track_filter", "CDJ_MAIN_TRACKFILTER", "1", "0", "off", "xdj700", "")


def report(loaded=True, played=True, agree=True, runs=2):
    return {"summary": {"loaded": loaded, "played": played, "agree": agree, "runs": runs,
                        "wave_present": True, "time_counted_down": True}}


GOOD = {"off": report(), "on": report()}
OFF_LOG = "[pbabc11] patch_image: wave fix at 0x1c0000, called from 0x1c4f2\n"
ON_LOG = OFF_LOG + "[pbxyz21] patch_image: USB MIDI clock at 0x811af80, hooked on 0x8034a10\n"
LOGS = {"off": [OFF_LOG, OFF_LOG], "on": [ON_LOG, ON_LOG]}


def test_the_gate_is_a_launcher_script():
    assert "mod_gate" in chain.SCRIPTS
    assert os.path.isfile(os.path.join(EMU, "scripts", "run", "mod_gate.sh"))


# -- which mods it takes ------------------------------------------------------

def test_a_mod_made_for_the_nxs2_is_taken():
    assert mod_gate.refusal(NXS2) is None
    assert mod_gate.refusal(ON_BY_DEFAULT) is None
    assert mod_gate.refusal(EVERY) is None


def test_a_mod_not_made_for_the_nxs2_is_refused_and_told_why():
    why = mod_gate.refusal(OTHER)
    assert "track_filter" in why and "xdj700" in why and "cdj2000nxs2" in why


def test_an_unknown_mod_names_the_known_ones():
    with pytest.raises(SystemExit, match="no mod 'nope'.*track_filter, usb_midi"):
        mod_gate.find([NXS2, OTHER], "nope")
    assert mod_gate.find([NXS2, OTHER], "usb_midi") is NXS2


def test_the_real_registry_has_mods_the_gate_takes_and_refuses():
    registry = mods.load(Layout())
    assert mod_gate.refusal(mod_gate.find(registry, "usb_midi")) is None
    assert mod_gate.refusal(mod_gate.find(registry, "track_filter"))


# -- the two arms' environments -----------------------------------------------

def test_each_arm_sets_every_knob_of_the_mod():
    env = {"CDJ_MAIN_OSC": "1", "CDJ_MAIN_USBMIDI": "1"}
    off = mod_gate.arm_env(env, NXS2, "off")
    on = mod_gate.arm_env(env, NXS2, "on")
    assert off["CDJ_MAIN_USBMIDI"] == off["CDJ_MAIN_USBMIDITICK"] == "0"
    assert on["CDJ_MAIN_USBMIDI"] == on["CDJ_MAIN_USBMIDITICK"] == "1"
    # another mod is the same in both arms, and the caller's env is untouched
    assert off["CDJ_MAIN_OSC"] == on["CDJ_MAIN_OSC"] == "1"
    assert env == {"CDJ_MAIN_OSC": "1", "CDJ_MAIN_USBMIDI": "1"}


def test_the_off_arm_sets_off_explicitly_so_a_default_on_mod_is_really_off():
    # The rig gives an unset (or empty) knob the registry default, on here.
    assert mod_gate.arm_env({}, ON_BY_DEFAULT, "off")["CDJ_GUI_FRAME_MS"] == "0"
    assert mod_gate.arm_env({}, ON_BY_DEFAULT, "on")["CDJ_GUI_FRAME_MS"] == "6"


# -- one arm's report ---------------------------------------------------------

def test_an_arm_that_loaded_and_played_in_agreeing_runs_passes():
    assert mod_gate.arm_failures(report(), 2) == []


@pytest.mark.parametrize("rep, words", [
    (report(loaded=False, played=None), "did not load"),
    (report(played=False), "did not play"),
    (report(loaded="disagree", played="disagree", agree=False), "disagree"),
    (report(played="disagree", agree=False), "run the gate again"),
    (report(runs=1), "1 of 2 runs"),
    (None, "no report.json"),
])
def test_an_arm_fails_on(rep, words):
    failures = mod_gate.arm_failures(rep, 2)
    assert failures and any(words in f for f in failures), failures


def test_the_readouts_that_can_be_driven_cosmetically_decide_nothing():
    rep = report()
    rep["summary"].update(wave_present=False, time_counted_down=False)
    assert mod_gate.arm_failures(rep, 2) == []
    rep = report(played=False)
    rep["summary"].update(time_counted_down=True)
    assert mod_gate.arm_failures(rep, 2)


# -- the verdict --------------------------------------------------------------

def test_both_arms_good_and_the_patch_shown_going_in_passes():
    assert mod_gate.decide(2, GOOD, LOGS, patches=True) == (True, [])


@pytest.mark.parametrize("arm", ["off", "on"])
def test_either_arm_failing_fails_the_gate(arm):
    reports = dict(GOOD, **{arm: report(played=False)})
    passed, reasons = mod_gate.decide(2, reports, LOGS, patches=True)
    assert not passed
    assert reasons == ["%s arm: the track did not play (the playhead did not move)" % arm]


def test_a_broken_control_fails_the_gate_even_when_the_mod_arm_plays():
    passed, reasons = mod_gate.decide(2, dict(GOOD, off=report(loaded=False, played=None)), LOGS, patches=True)
    assert not passed and reasons[0].startswith("off arm:")


def test_a_patch_left_out_fails_the_gate():
    left_out = OFF_LOG + "[pbxyz21] patch_image: USB MIDI clock not applied: signature found 0 times\n"
    logs = {"off": [OFF_LOG, OFF_LOG], "on": [left_out, ON_LOG]}
    passed, reasons = mod_gate.decide(2, GOOD, logs, patches=True)
    assert not passed
    assert reasons == ["on arm: on run 1: patch_image: USB MIDI clock not applied: signature found 0 times"]


def test_a_left_out_line_the_control_has_too_is_not_the_mods():
    both = OFF_LOG + "[pb] patch_image: some other fix not applied: table found 2 times\n"
    logs = {"off": [both, both], "on": [both + ON_LOG, both + ON_LOG]}
    assert mod_gate.decide(2, GOOD, logs, patches=True) == (True, [])


def test_an_on_arm_whose_patcher_did_nothing_new_fails():
    logs = {"off": [OFF_LOG, OFF_LOG], "on": [ON_LOG, OFF_LOG]}
    passed, reasons = mod_gate.decide(2, GOOD, logs, patches=True)
    assert not passed and len(reasons) == 1 and "on run 2" in reasons[0] and "may not have gone in" in reasons[0]


def test_a_knob_only_mod_needs_no_patcher_line():
    logs = {"off": [OFF_LOG, OFF_LOG], "on": [OFF_LOG, OFF_LOG]}
    assert mod_gate.decide(2, GOOD, logs, patches=False) == (True, [])


def test_patcher_lines_drop_the_per_run_deck_tag():
    assert mod_gate.patcher_lines("[pbabc11] patch_image: x\n  [pbq21] patch_image: y\nother\n[t] VERDICT LOADED") == {
        "patch_image: x", "patch_image: y"}


def test_a_single_run_per_arm_is_refused():
    with pytest.raises(SystemExit, match="at least 2 runs"):
        mod_gate.main(["usb_midi", "stick.img", "--runs", "1"])


def test_a_mod_for_another_player_is_refused_before_anything_boots(monkeypatch):
    monkeypatch.setattr(chain, "run_script", lambda *a, **k: pytest.fail("the gate started a run"))
    with pytest.raises(SystemExit, match="track_filter is made for xdj700"):
        mod_gate.main(["track_filter", "stick.img"])


def test_the_verdict_is_written_and_exits_by_it(tmp_path, monkeypatch):
    """main() end to end with probe.sh stood in for: it writes each arm's
    report.json, rig.log and the driver log where the real probe does."""
    import json
    calls = []

    def probe(name, args, env=None, stdout=None):
        calls.append((name, {k: env[k] for k in ("CDJ_MAIN_USBMIDI", "CDJ_MAIN_USBMIDITICK")}))
        out = args[args.index("--out") + 1]
        on = env["CDJ_MAIN_USBMIDI"] == "1"
        for run in ("pb1", "pb2"):
            os.makedirs(os.path.join(out, run))
            # As the real probe: the rig's own output in rig.log, the deck
            # driver's log, where the patcher reports, beside it.
            with open(os.path.join(out, run, "rig.log"), "w") as f:
                f.write("[%s] 1 real-DSP deck(s)\n" % run)
            with open(os.path.join(out, run, "run-%s1.txt" % run), "w") as f:
                f.write(ON_LOG if on else OFF_LOG)
        with open(os.path.join(out, "report.json"), "w") as f:
            json.dump(report(), f)
        return 0

    monkeypatch.setattr(chain, "run_script", probe)
    monkeypatch.setattr(mod_gate.mods, "firmware_knobs", lambda lay, model_id: [
        ("CDJ_MAIN_USBMIDI", "main", "usbmidi"), ("CDJ_MAIN_USBMIDITICK", "main", "usbmiditick")])
    monkeypatch.delenv("LAUNCHER_STOP_FILE", raising=False)
    assert mod_gate.main(["usb_midi", "stick.img", "--out", str(tmp_path)]) == 0
    assert calls == [("probe", {"CDJ_MAIN_USBMIDI": "0", "CDJ_MAIN_USBMIDITICK": "0"}),
                     ("probe", {"CDJ_MAIN_USBMIDI": "1", "CDJ_MAIN_USBMIDITICK": "1"})]
    verdict = json.loads((tmp_path / "gate.json").read_text())
    assert verdict["passed"] and verdict["model"] == "cdj2000nxs2" and verdict["patches_firmware"]
    assert verdict["arms"]["off"]["env"] == {"CDJ_MAIN_USBMIDI": "0", "CDJ_MAIN_USBMIDITICK": "0"}

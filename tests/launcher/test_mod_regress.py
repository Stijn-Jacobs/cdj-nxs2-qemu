# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mod_regress.py without firmware: which mods a push selects, how a
mod's check.json is read, and the spec a mod's run gets."""
import json
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import mod_regress, mods, release_check  # noqa: E402
from launcher.layout import Layout  # noqa: E402

KEYS = ["gate_cue", "key_shift", "track_filter"]
GATE = mods.Mod("gate_cue", "CDJ_MAIN_GATECUE+CDJ_MAIN_GATECUEPRESS", "1", "0", "off", "cdj2000nxs2", "")


def test_a_file_in_a_mods_folder_selects_that_mod():
    assert mod_regress.changed(["mods/gate_cue/cdj2000nxs2/patch.py"], KEYS) == ["gate_cue"]
    assert mod_regress.changed(["mods/gate_cue/check.json", "mods/key_shift/mod.conf"], KEYS) == ["gate_cue", "key_shift"]


def test_a_readme_or_an_unrelated_file_selects_nothing():
    assert mod_regress.changed(["mods/gate_cue/README.md", "docs/mods.md", "app/layout.py"], KEYS) == []


def test_a_folder_that_is_no_mod_is_ignored():
    assert mod_regress.changed(["mods/__pycache__/x.pyc", "mods/old_mod/mod.conf"], KEYS) == []


@pytest.mark.parametrize("path", ["modtools/patch_main.py", "modtools/memory/main_livepatch.bin", "launcher/mods.py",
                                  "launcher/release_check.py", "launcher/mod_regress.py",
                                  ".github/workflows/mod-check.yml", ".github/actions/setup-player/action.yml"])
def test_a_shared_patch_tool_selects_every_mod(path):
    assert mod_regress.changed([path], KEYS) == KEYS


def test_a_change_in_one_players_folder_checks_that_player_only():
    assert mod_regress.touched_players(["mods/key_shift/xdj700/patch.py"], "key_shift", {"cdj2000nxs2", "xdj700"}) == {"xdj700"}
    assert mod_regress.touched_players(["mods/key_shift/mod.conf"], "key_shift", {"cdj2000nxs2", "xdj700"}) == {"cdj2000nxs2", "xdj700"}
    assert mod_regress.touched_players(["mods/key_shift/xdj700/a", "mods/key_shift/check.json"], "key_shift",
                                       {"cdj2000nxs2", "xdj700"}) == {"cdj2000nxs2", "xdj700"}
    got = mod_regress.pairs(Layout(), ["key_shift"], paths=["mods/key_shift/xdj700/patch.py"])
    assert got == [{"mod": "key_shift", "player": "xdj700"}]


def test_no_base_selects_every_mod(tmp_path):
    lay = Layout()
    everything = sorted({p["mod"] for p in mod_regress.plan(lay, base="")})
    assert everything == sorted({p["mod"] for p in mod_regress.pairs(lay, [m.key for m in mods.load(lay)])})
    assert mod_regress.git_paths("0" * 40, "HEAD", str(tmp_path)) is None
    assert mod_regress.git_paths("", "HEAD", str(tmp_path)) is None


def test_a_base_git_cannot_find_selects_every_mod(tmp_path):
    assert mod_regress.git_paths("deadbeef" * 5, "HEAD", str(tmp_path)) is None


def test_naming_an_unknown_mod_is_refused():
    with pytest.raises(SystemExit, match="unknown mod"):
        mod_regress.plan(Layout(), named=["no_such_mod"])


def test_the_plan_for_a_named_mod_is_its_players():
    assert mod_regress.plan(Layout(), named=["gate_cue"]) == [{"mod": "gate_cue", "player": "cdj2000nxs2"}]


def test_the_plan_is_limited_to_the_players_given():
    lay = Layout()
    got = mod_regress.plan(lay, named=["key_shift"], ci_players={"xdj700"})
    assert got == [{"mod": "key_shift", "player": "xdj700"}]
    assert mod_regress.plan(lay, named=["key_shift"], ci_players=set()) == []


def parse(obj, mod=GATE):
    return mod_regress.parse_check("check.json", json.dumps(obj), mod)


def test_a_list_of_players_is_boot_only():
    assert parse({"players": ["cdj2000nxs2"]}) == {"players": {"cdj2000nxs2": {}}, "ci": True}


def test_a_players_entry_keeps_its_steps():
    steps = [{"name": "pause", "press": "play_pause", "expect": ["stops"]}]
    got = parse({"players": {"cdj2000nxs2": {"steps": steps, "hold_s": 2}}, "ci": False})
    assert got["players"]["cdj2000nxs2"]["steps"] == steps
    assert got["ci"] is False


@pytest.mark.parametrize("obj, why", [
    ({"players": ["xdj700"]}, "not among the players"),
    ({"players": []}, "names the players"),
    ({}, "names the players"),
    ({"players": ["cdj2000nxs2"], "when": 1}, "unknown key when"),
    ({"players": {"cdj2000nxs2": {"keys": 1}}}, "unknown key keys"),
    ({"players": {"cdj2000nxs2": []}}, "entry is an object"),
    ({"players": ["cdj2000nxs2"], "ci": "no"}, "true or false"),
    ([], "one JSON object"),
])
def test_a_wrong_check_file_is_refused_and_says_why(obj, why):
    with pytest.raises(ValueError, match=why):
        parse(obj)


def test_text_that_is_not_json_is_refused():
    with pytest.raises(ValueError, match="not JSON"):
        mod_regress.parse_check("check.json", "{", GATE)


def test_the_spec_of_a_run_has_the_mods_steps_and_no_app():
    base = release_check.check_spec("cdj2000nxs2")
    step = {"name": "pause", "press": "play_pause", "expect": ["stops"]}
    spec = mod_regress.spec_for(base, {"steps": [step], "regions": {"x": [0, 0, 1, 1]}, "frames": 5})
    assert spec["steps"] == [step] and spec["frames"] == 5
    assert spec["regions"]["x"] == [0, 0, 1, 1] and set(base["regions"]) <= set(spec["regions"])
    assert "app" not in spec["checks"] and "functions" in spec["checks"]
    assert spec["app"] == []


def test_a_mod_without_steps_runs_no_functions():
    spec = mod_regress.spec_for(release_check.check_spec("cdj2000nxs2"), {})
    assert spec["steps"] == [] and "functions" not in spec["checks"]
    assert {"start", "load", "playhead", "sound"} <= set(spec["checks"])


def test_the_arms_of_a_mod_in_memory_run_their_own_steps_with_its_knobs_off():
    base = release_check.check_spec("cdj2000nxs2")
    entry = {name: [{"name": name, "expect": ["stops"]}] for name in ("steps", "memory", "restarted")}
    for arm, name in (("on", "steps"), ("off", "steps"), ("memory", "memory"), ("restarted", "restarted")):
        spec = mod_regress.spec_for(base, entry, arm)
        assert [s["name"] for s in spec["steps"]] == [name] and "memory" not in spec
        assert mod_regress.knobs_on({}, GATE, arm)["CDJ_MAIN_GATECUE"] == ("1" if arm == "on" else "0")


def test_a_mod_that_goes_into_memory_shows_its_effect_and_that_it_is_gone():
    lay = Layout()
    for mod in mods.load(lay):
        for player in filter(None, mod.memory.split(",")):
            spec, why = release_check.mod_spec(lay, mod, player, "memory")
            assert spec, why
            work = [s.get("memory") for s in spec["steps"]]
            before, after = work.index("install"), work.index("remove")
            never = [n for n, s in enumerate(spec["steps"]) if s.get("never")]
            assert min(never) < before < after < max(never) and after - before > 1
            assert release_check.mod_spec(lay, mod, player, "restarted")[0]["steps"][-1]["never"]


def test_every_mods_check_is_valid_for_the_players_it_names():
    lay = Layout()
    for mod in mods.load(lay):
        check = mod_regress.mod_check(lay, mod)
        for player in check["players"]:
            spec, _why = release_check.mod_spec(lay, mod, player)
            assert spec is not None


def test_the_mods_knobs_are_set_on():
    assert mod_regress.knobs_on({"A": "1"}, GATE) == {"A": "1", "CDJ_MAIN_GATECUE": "1", "CDJ_MAIN_GATECUEPRESS": "1"}


def test_the_mod_a_mod_needs_is_on_in_both_arms():
    by_key = {mod.key: mod for mod in mods.load(Layout())}
    row = by_key["set_recorder_screen"]
    for arm, value in (("on", "1"), ("off", "0")):
        env = mod_regress.knobs_on({}, row, arm, by_key[row.needs])
        assert env["CDJ_GUI_RECSHOW"] == value and env["CDJ_MAIN_SETLOG"] == "1"


def test_a_patch_that_found_no_site_is_named(tmp_path):
    (tmp_path / "run-x.txt").write_text("[pb1] patch_main: gate cue at 0x1\n"
                                        "[pb1] patch_main: gate cue press not applied: no site\n")
    assert mod_regress.patch_failures(str(tmp_path)) == ["patch_main: gate cue press not applied: no site"]
    (tmp_path / "run-x.txt").write_text("[pb1] patch_main: gate cue at 0x1\n")
    assert mod_regress.patch_failures(str(tmp_path)) == []


# The mods whose effect no screen, network or USB step can tell from the stock
# player: high_fps and live_clock only draw more often,
# dsp_probe by design changes nothing, and set_recorder writes files beside the
# emulator when its keys are held.
UNOBSERVABLE = {"high_fps", "live_clock", "dsp_probe", "set_recorder"}


def test_every_published_mod_proves_its_effect():
    lay = Layout()
    for mod in mods.load(lay):
        if mod.key in UNOBSERVABLE:
            continue
        check = mod_regress.mod_check(lay, mod)
        assert any(entry.get("steps") for entry in check["players"].values()), mod.key

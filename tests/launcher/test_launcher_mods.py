# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mods.py against the real mods/<mod>/mod.conf files: parsing, the registry
default, the cdj.conf key a knob is saved under, apply()'s precedence (a
caller's own environment beats cdj.conf beats the registry default), a decision
for every player, the mods start leaves off, and the rows a mod adds to a Linux
player's stand-in table (linux/standin/kinds/patch.c built from
tests/launcher/standin_patch.c)."""

import collections
import glob
import os
import shutil
import subprocess

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import model, mods, setup  # noqa: E402
from launcher.layout import Layout  # noqa: E402
from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")


def test_loads_the_registry():
    m = mods.load(Layout())
    assert {"high_fps", "live_clock", "three_band", "phrase"} <= {x.key for x in m}
    assert all(x.env.startswith("CDJ_") for x in m)


def test_conf_key_prefixes_a_bare_env_name():
    assert mods.conf_key("CDJ_GUI_FRAME_MS") == "CDJ_GUI_FRAME_MS"
    assert mods.conf_key("SOMETHING") == "CDJ_SOMETHING"


def test_default_is_the_registrys_own_on_value():
    m = mods.load(Layout())
    assert mods.default(m, "CDJ_GUI_FRAME_MS") == "6"
    assert mods.default(m, "CDJ_GUI_CLOCK_DT") == "43"
    assert mods.default(m, "CDJ_NO_SUCH_KNOB") == ""


def test_apply_falls_back_to_the_registry_default_when_conf_has_nothing():
    m = mods.load(Layout())
    env = {}
    mods.apply(m, {}, env)
    assert env["CDJ_GUI_FRAME_MS"] == "6"
    assert env["CDJ_GUI_CLOCK_DT"] == "43"


def test_apply_takes_cdj_confs_saved_choice():
    m = mods.load(Layout())
    env = {}
    mods.apply(m, {"CDJ_GUI_FRAME_MS": "0"}, env)
    assert env["CDJ_GUI_FRAME_MS"] == "0"


@pytest.mark.parametrize("key, other", [("set_recorder", "CDJ_MAIN_SETLOG"), ("three_band", "CDJ_MAIN_WAVE3DATA")])
@pytest.mark.parametrize("here, saved, want", [
    ("on", None, "on"), ("off", "on", "off"),           # what the environment says of the first knob
    ("7", "on", "on"), ("7", "off", "off"), (None, "on", "on"), (None, "off", "off"),        # what cdj.conf says
    ("7", None, "default"), ("7", "7", "default"), (None, None, "default")])
def test_a_mods_first_knob_is_the_choice_for_all_of_them(key, other, here, saved, want):
    rows = mods.load(Layout(), "cdj2000nxs2")
    (row,) = [m for m in rows if m.key == key]
    first, values = mods.env_names(row.env)[0], {"on": row.on, "off": row.off}
    env = {first: values.get(here, here)} if here else {}
    mods.apply(rows, {mods.conf_key(row.env): values.get(saved, saved)} if saved else {}, env)
    assert env[other] == (mods.default(rows, row.env) if want == "default" else values[want])
    assert env[first] == (values.get(here, here) or env[other])


def test_a_knob_that_is_set_by_itself_leaves_the_others_as_they_were():
    env = {"CDJ_MAIN_SETKEYS": "1"}
    mods.apply(mods.load(Layout(), "cdj2000nxs2"), {}, env)
    assert (env["CDJ_SET_RECORDER"], env["CDJ_MAIN_SETLOG"], env["CDJ_MAIN_SETKEYS"]) == ("0", "0", "1")


def test_apply_leaves_a_callers_own_env_alone():
    m = mods.load(Layout())
    env = {"CDJ_GUI_FRAME_MS": "3"}
    mods.apply(m, {"CDJ_GUI_FRAME_MS": "0"}, env)
    assert env["CDJ_GUI_FRAME_MS"] == "3"


def test_the_xdjaz_is_offered_high_fps_and_no_firmware_patch():
    m = mods.load(Layout(), "xdjaz")
    assert [x.key for x in m] == ["high_fps"]
    assert m[0].on == "6" and m[0].off == "0"


@pytest.mark.parametrize("row", mods.load(Layout()), ids=lambda row: row.key)
def test_every_player_a_mod_is_offered_for_exists(row):
    assert row.models == "*" or set(row.models.split(",")) <= set(model.list_models())


def test_start_leaves_off_a_mod_another_players_cdj_conf_switched_on():
    c = {"CDJ_MAIN_GATECUE": "1", "CDJ_GUI_FRAME_MS": "6", "CDJ_GUI_CLOCK_DT": "0"}
    assert [m.key for m in mods.left_off(Layout(), "xdjaz", c, {})] == ["gate_cue"]
    assert mods.left_off(Layout(), "cdj2000nxs2", c, {}) == []


def test_the_callers_environment_decides_what_start_leaves_off():
    c = {"CDJ_MAIN_GATECUE": "1"}
    assert mods.left_off(Layout(), "xdjaz", c, {"CDJ_MAIN_GATECUE": "0"}) == []
    assert [m.key for m in mods.left_off(Layout(), "xdjaz", {}, {"CDJ_MAIN_OSCBEAT": "1"})] == ["osc"]


def linux_mod_tables():
    """(mod, player, path) of every mods/<mod>/<player>/standins.tbl."""
    paths = sorted(glob.glob(os.path.join(EMU, "mods", "*", "*", "standins.tbl")))
    return [(os.path.basename(os.path.dirname(os.path.dirname(p))), os.path.basename(os.path.dirname(p)), p)
            for p in paths]


@pytest.mark.parametrize("key,player,path", linux_mod_tables())
def test_a_mods_stand_in_rows_are_for_a_linux_player_it_lists_and_switch_with_its_knob(key, player, path):
    row = {m.key: m for m in mods.load(Layout())}[key]
    assert model.load(player).launch == "vm"
    assert player in row.models.split(",")
    rows = list(image._words(path))
    assert rows
    for words in rows:
        args = dict(w.split("=", 1) for w in words[3:])
        assert words[2] == "patch"
        assert args["knob"] in mods.env_names(row.env)
        assert {"sig", "off", "new"} <= set(args)


def test_a_linux_player_a_mod_lists_has_the_mods_rows():
    tables = {(key, player) for key, player, _ in linux_mod_tables()}
    for row in mods.load(Layout()):
        if row.key == "set_recorder":
            continue        # a library beside the program, not a patch of it
        for player in row.models.split(","):
            if model.load(player).launch == "vm":
                chip = glob.glob(os.path.join(EMU, "mods", row.key, player, "*.s"))     # a routine for one of its MCUs
                assert (row.key, player) in tables or chip


def test_the_mixers_changed_program_is_an_option_of_the_set_recorder_and_on_with_it():
    rows = mods.load(Layout(), "xdjxz")
    recorder, knobs = [m for m in rows if m.key in ("set_recorder", "mixer_knobs")]
    assert (recorder.key, knobs.part_of) == ("set_recorder", "set_recorder")

    def routines(saved):
        env = {}
        mods.apply(rows, saved, env)
        return env[recorder.env.split("+")[0]], mods.mcu_routines(Layout(), "xdjxz", "mixer", env)

    key = mods.conf_key(recorder.env)
    assert routines({}) == (recorder.off, [])
    assert routines({key: recorder.on}) == (recorder.on, ["knobs"])
    assert routines({key: recorder.on, knobs.env: knobs.off}) == (recorder.on, [])
    assert routines({knobs.env: knobs.on}) == (recorder.off, [])


def test_setup_leaves_an_option_open_until_its_mod_is_on():
    rows = mods.load(Layout(), "xdjxz")
    recorder, knobs = [mods.conf_key(m.env) for m in rows if m.key in ("set_recorder", "mixer_knobs")]
    asked = object.__new__(setup.Setup)
    asked.values = {}

    def saved(**c):
        asked.c = collections.defaultdict(str, c)
        values = asked._conf_values(rows)
        return values[recorder], values[knobs]

    assert saved() == ("0", "")
    assert saved(**{recorder: "1"}) == ("1", "1")
    assert saved(**{recorder: "1", knobs: "0"}) == ("1", "0")


def test_the_xdjaz_guest_table_carries_the_high_fps_row():
    assert "sig=1e700000,4b000020,7100041f,54?????d,f9402260 off=8 new=0x7100001f knob=CDJ_GUI_FRAME_MS" in \
        image.mod_table("xdjaz")
    assert image.mod_table("xdjxz") == ""


@pytest.fixture(scope="module")
def patch_row(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX mmap")
    out = str(tmp_path_factory.mktemp("standin") / "standin_patch")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "launcher", "standin_patch.c")], check=True)

    def run(prev, old, *args, knob=None, new="0xd65f03c0"):
        env = dict(os.environ)
        env.pop("CDJ_TEST_MOD", None)
        if knob is not None:
            env["CDJ_TEST_MOD"] = knob
        r = subprocess.run([out, prev, old, "new=" + new, *args], env=env, capture_output=True, text=True,
                           check=True)
        return r.stdout.strip(), r.stderr
    return run


def test_a_mods_patch_row_is_written_only_while_its_knob_is_on(patch_row):
    args = ("prev=0x17fffff1", "old=0xa9b37bfd", "knob=CDJ_TEST_MOD")
    assert patch_row("0x17fffff1", "0xa9b37bfd", *args)[0] == "0xa9b37bfd"
    assert patch_row("0x17fffff1", "0xa9b37bfd", *args, knob="0")[0] == "0xa9b37bfd"
    assert patch_row("0x17fffff1", "0xa9b37bfd", *args, knob="1")[0] == "0xd65f03c0"


def test_a_mods_patch_row_leaves_other_code_alone_and_says_so(patch_row):
    word, log = patch_row("0x17fffff2", "0xa9b37bfd", "prev=0x17fffff1", "old=0xa9b37bfd", "knob=CDJ_TEST_MOD",
                          knob="1")
    assert word == "0xa9b37bfd"
    assert "not the code the mod was made for" in log


def test_a_patch_row_without_a_knob_is_always_written(patch_row):
    assert patch_row("0x17fffff1", "0xa9b37bfd", "prev=0x17fffff1", "old=0xa9b37bfd")[0] == "0xd65f03c0"


def test_a_patch_row_writes_a_run_of_words(patch_row):
    assert patch_row("0x17fffff1", "0xa9b37bfd", "prev=0x17fffff1", "old=0xa9b37bfd",
                     new="0xd503201f,0xd65f03c0")[0] == "0xd503201f 0xd65f03c0"

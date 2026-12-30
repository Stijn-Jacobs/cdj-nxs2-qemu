# SPDX-License-Identifier: GPL-2.0-or-later
"""A mod works by itself, from a flashed update too: nothing in its folder
switches another mod on. One that is of no use alone says so (MOD_NEEDS), and
is then taken by nothing that lets a user choose mods without the other."""
import glob
import os
import re

import pytest

from helpers import path
from launcher import mods
from launcher.layout import Layout

ROWS = {m.key: set(mods.env_names(m.env)) for m in mods.load(Layout())}
TEXT = (".conf", ".json", ".py", ".sh", ".c", ".h", ".s", ".inc")


def named(text, key):
    """The knobs of other mods than `key` in a text."""
    others = {knob: other for other, knobs in ROWS.items() for knob in knobs - ROWS[key] if other != key}
    return sorted(knob for knob in set(re.findall(r"\bCDJ_\w+", text)) if knob in others)


@pytest.mark.parametrize("key", sorted(ROWS))
def test_a_mod_names_no_knob_of_another(key):
    found = {}
    for p in glob.glob(os.path.join(path("mods", key), "**", "*"), recursive=True):
        if p.endswith(TEXT):
            with open(p, encoding="utf-8", errors="replace") as f:
                knobs = named(f.read(), key)
            if knobs:
                found[os.path.relpath(p, path("mods"))] = knobs
    assert not found


def test_another_mods_knob_is_found():
    assert named('"knobs": ["CDJ_MAIN_TCNET", "CDJ_MAIN_SETLOG"]', "set_recorder") == ["CDJ_MAIN_TCNET"]


def test_only_the_screen_of_the_set_recorder_needs_another_mod():
    rows = {m.key: m for m in mods.load(Layout())}
    needing = {m.key: m.needs for m in rows.values() if m.needs}
    assert needing == {"set_recorder_screen": "set_recorder"}
    for key, needs in needing.items():
        assert not rows[needs].needs
        assert all(mods.supports(rows[needs], model) for model in rows[key].models.split(","))


def test_a_mod_is_refused_without_the_one_it_needs():
    rows = mods.load(Layout(), "cdj2000nxs2")
    why = mods.missing_need(rows, {"set_recorder_screen", "osc"})
    assert why == ("set_recorder_screen works only together with set_recorder: "
                   "choose that one too, or leave set_recorder_screen out")
    assert mods.missing_need(rows, {"set_recorder_screen", "set_recorder"}) is None
    assert mods.missing_need(rows, {"set_recorder"}) is None


def test_a_start_counts_what_the_environment_and_the_settings_switch_on():
    rows = mods.load(Layout(), "cdj2000nxs2")
    screen, recorder = (next(m for m in rows if m.key == key) for key in ("set_recorder_screen", "set_recorder"))
    saved = {mods.conf_key(screen.env): "1"}
    assert mods.missing_need(rows, mods.chosen(rows, saved, {}))
    assert not mods.missing_need(rows, mods.chosen(rows, saved, {mods.env_names(recorder.env)[0]: "1"}))
    assert not mods.missing_need(rows, mods.chosen(rows, {}, {}))
    assert rows.index(recorder) < rows.index(screen)            # setup asks for the recorder first

# SPDX-License-Identifier: GPL-2.0-or-later
"""A mod works by itself, from a flashed update too: nothing in its folder
switches another mod on."""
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

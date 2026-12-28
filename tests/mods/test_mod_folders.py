# SPDX-License-Identifier: GPL-2.0-or-later
"""Every mod folder has the same shape: mod.conf's keys in one order, and a
page whose table says what mod.conf says."""

import glob
import os
import re

import pytest

from launcher import model

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FOLDERS = sorted(os.path.dirname(p) for p in glob.glob(os.path.join(EMU, "mods", "*", "mod.conf")))
FOLDERS.append(os.path.join(EMU, "docs", "mod-template"))
ORDER = ["MOD_ENV", "MOD_ON", "MOD_OFF", "MOD_DEFAULT", "MOD_MODELS", "MOD_DATA", "MOD_MEMORY", "MOD_DESCRIPTION",
         "MOD_NAME", "MOD_BLURB", "MOD_GUIDE", "MOD_BESIDE", "MOD_OPTION", "MOD_OPTION_HELP", "MOD_SETTINGS", "MOD_BROWSER",
         "MOD_WITHHELD"]
OPTIONAL = {"MOD_MEMORY", "MOD_NAME", "MOD_BLURB", "MOD_GUIDE", "MOD_BESIDE", "MOD_OPTION", "MOD_OPTION_HELP", "MOD_SETTINGS",
            "MOD_BROWSER", "MOD_WITHHELD"}


def read(folder, name):
    with open(os.path.join(folder, name), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("folder", FOLDERS, ids=os.path.basename)
def test_mod_conf_has_its_keys_in_order(folder):
    keys = re.findall(r"^(MOD_\w+)=", read(folder, "mod.conf"), re.M)
    either = "MOD_MODELS" if "MOD_DATA" in keys else "MOD_DATA"
    assert keys == [k for k in ORDER if k in keys or k not in OPTIONAL | {either}]


@pytest.mark.parametrize("folder", FOLDERS, ids=os.path.basename)
def test_the_page_says_what_mod_conf_says(folder):
    conf, page = model.parse(read(folder, "mod.conf")), read(folder, "README.md")
    knobs = re.search(r"^\| knobs? \| (.*) \|$", page, re.M).group(1)
    assert re.findall(r"`(\w+)`", knobs) == conf["MOD_ENV"].split("+")
    assert "| on / off | `%s` / `%s` |" % (conf["MOD_ON"], conf["MOD_OFF"]) in page
    assert "| default | %s |" % conf["MOD_DEFAULT"] in page
    assert page.endswith("\nBack to the [mods](../../docs/mods.md).\n")


def test_docs_mods_lists_every_mod():
    page = read(os.path.join(EMU, "docs"), "mods.md")
    for folder in FOLDERS[:-1]:
        assert "](../mods/%s/README.md)" % os.path.basename(folder) in page

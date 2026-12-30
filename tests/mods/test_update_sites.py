# SPDX-License-Identifier: GPL-2.0-or-later
"""Every mod that can go into a player's update passes the update's validator.

The validator has to have the maker's firmware, which is not in the repository.
So what it passed is noted in update_sites.json: for every patch of every
listed, not withheld mod a fingerprint of where and what it writes over the
player's code. The first test needs no firmware: a patch that is new or that
moved since is not in the note, and fails. With the maker's update (or, for the
CDJ-2000NXS2, its unpacked images) the validator itself runs too, and

    python tests/mods/test_update_sites.py

writes the note anew, of the players whose firmware is there, if all pass."""
import hashlib
import json
import os
import sys

if __name__ == "__main__":
    HERE = os.path.dirname(os.path.abspath(__file__))
    EMU = os.path.dirname(os.path.dirname(HERE))
    sys.path[:0] = [EMU, os.path.join(EMU, "modtools"), os.path.join(EMU, "tests")]

import pytest

import check_image
import check_update
import modelfw
import patch_update
from firmware.formats import upd
from helpers import path
from patch_image import IMAGES

NOTE = path("tests", "mods", "update_sites.json")
UPDATES = {
    "cdj2000nxs2": path("..", "fw", "unzipped", "C2KNXS2.UPD"),
    "cdj2000nxs": path("..", "fw", "crossmodel", "CDJ2000NXS_v144", "C2KNXS.UPD"),
    "xdj700": path("..", "fw", "crossmodel", "XDJ700_v115", "XDJ700.UPD"),
    "cdj850": path("..", "fw", "crossmodel", "CDJ850_v113", "C850MAIN.UPD"),
}
UNPACKED = {("cdj2000nxs2", "main"): path("..", "extract", "main_unpacked.bin"),
            ("cdj2000nxs2", "gui"): path("..", "extract", "gui_unpacked.bin")}
MODELS = sorted(IMAGES["main"].sets)
NOT_WHERE = {"what", "imports", "args"}         # say nothing about what is written over the player's code


def plain(value):
    """A patch as what JSON has, a function by its name."""
    if hasattr(value, "_asdict"):
        return {k: plain(v) for k, v in value._asdict().items() if k not in NOT_WHERE}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, bytes):
        return value.hex()
    return value.__qualname__ if callable(value) else value


def fingerprints(model):
    """{patch: its fingerprint} for all that patch_update.py may write."""
    return {name: hashlib.sha256(json.dumps(plain(mod.mods_for(model)[name]), sort_keys=True).encode()).hexdigest()[:16]
            for name, (_, mod) in patch_update.registry(model).items()}


def stock(model, target):
    """The maker's image, or None when its firmware is not here."""
    if os.path.exists(UPDATES[model]):
        fw = modelfw.load(model)
        with open(UPDATES[model], "rb") as f:
            section = upd.Upd(f.read(), fw.bare).sections[fw.sections[target] - 1]
        container = modelfw.container(fw)
        return bytes(container.decode(section) if container else patch_update.TARGETS[target][0](section, fw)[3])
    file = UNPACKED.get((model, target), "")
    if os.path.exists(file):
        with open(file, "rb") as f:
            return f.read()
    return None


def validate(model, target):
    """The validator's report on the image with every mod of the update in it, or None without the firmware."""
    names = [name for name, (where, _) in patch_update.registry(model).items() if where == target]
    image = stock(model, target)
    if image is None:
        return None
    mod, report, spans = patch_update.TARGETS[target][2], {}, {}
    out = mod.patch(image, names, model, report, spans)
    assert {state for state, _ in report.values()} == {"applied"}, report
    assert out != image
    rep = check_update.Report()
    profile = mod.sets[model].profile
    if target == "gui":
        check_image.check_gui_image(image, out, profile, spans, rep)
    else:
        check_image.check_main_image(image, out, profile, spans, rep, dsp=modelfw.dsp_profile(model))
    return rep


def targets(model):
    return sorted({where for where, _ in patch_update.registry(model).values()})


def noted():
    with open(NOTE, encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.parametrize("model", MODELS)
def test_what_goes_into_an_update_is_what_the_validator_passed(model):
    now, then = fingerprints(model), noted().get(model, {})
    changed = sorted(name for name in now if now[name] != then.get(name))
    assert not changed, ("%s: the update's validator has not passed %s as it is now; with the maker's firmware here run "
                         "python tests/mods/test_update_sites.py" % (model, ", ".join(changed)))
    assert sorted(then) == sorted(now)


@pytest.mark.parametrize("model, target", [(model, target) for model in MODELS for target in targets(model)])
def test_the_validator_passes_every_mod_of_an_update_together(model, target):
    rep = validate(model, target)
    if rep is None:
        pytest.skip("the firmware of the %s is not here" % model)
    assert not [text for state, text in rep.lines if state == "FAIL"], rep.text()


def write_note():
    note = noted() if os.path.exists(NOTE) else {}
    for model in MODELS:
        reports = [validate(model, target) for target in targets(model)]
        failed = [text for rep in reports if rep for state, text in rep.lines if state == "FAIL"]
        if None in reports or failed:
            print("%s: left as it was: %s" % (model, "; ".join(failed) or "its firmware is not here"))
            continue
        note[model] = fingerprints(model)
        print("%s: %d patches pass" % (model, len(note[model])))
    with open(NOTE, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(note, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    write_note()

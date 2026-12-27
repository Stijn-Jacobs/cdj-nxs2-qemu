# SPDX-License-Identifier: GPL-2.0-or-later
"""Every profile's firmware install, step by step, as the pipeline plans it:
which tool runs each step and with which arguments. firmware_plan/<id>.json
holds the plan each profile had before the steps became data; a change to the
pipeline must leave it the same, so this guards the players whose updates
cannot be unpacked in CI (the encrypted ones) as well as the others.

  python tests/launcher/test_firmware_plan.py --write   regenerate the golden"""

import json
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from firmware import recipes  # noqa: E402
from launcher import firmware, model  # noqa: E402

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firmware_plan")


def plan(mid):
    m = model.load(mid)
    upd = ["/upd/" + name for name in m.upd]
    return [[name, how] + args for name, how, args in firmware.plan(m, upd, "/key/aes256.key")]


@pytest.mark.parametrize("mid", model.list_models())
def test_the_plan_is_the_one_before_the_steps_became_data(mid):
    with open(os.path.join(GOLDEN, mid + ".json"), encoding="utf-8") as f:
        assert plan(mid) == json.load(f)


def test_every_recipe_step_is_a_step_the_pipeline_runs():
    for recipe, steps in recipes.table().items():
        assert all(row[2] in ("sections", "linux") or row[2].endswith(".py") for row in steps), recipe


def test_every_install_row_names_a_step_of_some_recipe():
    steps = {row[0] for rows in recipes.table().values() for row in rows}
    assert set(recipes.installs()) <= steps


@pytest.mark.parametrize("recipe,parts,says", [
    ("srec", [], "MODEL_FW_RECIPE is 'srec'"),
    ("flat_update", ["gui"], "not a part of the flat_update recipe (it has none)"),
    ("srec_upd", ["mcu"], "names 'mcu', not a part of the srec_upd recipe")])
def test_a_recipe_or_part_the_table_lacks_is_refused(recipe, parts, says):
    with pytest.raises(ValueError, match=says.replace("(", r"\(").replace(")", r"\)")):
        recipes.steps(recipe, parts)


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    os.makedirs(GOLDEN, exist_ok=True)
    for mid in model.list_models():
        with open(os.path.join(GOLDEN, mid + ".json"), "w", encoding="utf-8", newline="\n") as f:
            f.write("[\n%s\n]\n" % ",\n".join(" " + json.dumps(step) for step in plan(mid)))

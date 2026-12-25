# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mixer_play.py: the play build_mixer_dsp_module.sh records a mixer
DSP's profile from."""

import os
import re
import sys
import types

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import console, mixer_play, model, setup, vm, vm_snapshot  # noqa: E402

PLAYERS = [m for m in model.list_models() if model.load(m).mixer_dsp_gen_args]


def steps(model_id):
    with open(os.path.join(EMU, "models", model_id + ".conf"), encoding="utf-8") as f:
        found = re.search(r'^MODEL_MIXER_PLAY_STEPS="([^"]*)"', f.read(), re.M)
    return vm_snapshot.parse_steps(found.group(1)) if found else []


@pytest.mark.parametrize("model_id", PLAYERS)
def test_a_mixer_with_a_module_has_a_play_that_reads(model_id):
    play = steps(model_id)
    assert any(s[0] == "ctl" for s in play) and any(s[0] == "lit" for s in play)
    held = {}
    for step in play:
        what = step[1].split()[-1].split(":") if step[0] == "ctl" else ()
        if what and what[-1] in ("hold", "rel"):
            held[tuple(what[:2])] = what[-1]
    assert set(held.values()) <= {"rel"}, "a key the play leaves held"


def test_a_player_with_no_play_says_so(monkeypatch, capsys):
    monkeypatch.setenv("CDJ_MODEL", "xdjxz")
    monkeypatch.delenv("MIXER_PLAY_STEPS", raising=False)
    assert mixer_play.main() == 1
    out = capsys.readouterr()
    assert "MODEL_MIXER_PLAY_STEPS" in out.out + out.err


def test_a_play_without_one_of_its_mcus_fails(tmp_path):
    lay = types.SimpleNamespace(logs=str(tmp_path))
    quits = [sys.executable, "-c", "raise SystemExit('no such property')"]
    mcus = vm._start_mcus(lay, types.SimpleNamespace(id="xdjaz", mcus=[]), [("cdj.deck1", quits)], dict(os.environ))
    mcus[0][1].wait()
    with pytest.raises(RuntimeError, match="cdj.deck1 stopped with exit code 1: no such property"):
        mixer_play.check_mcus(mcus)


@pytest.mark.parametrize("skip,build,why", [(True, "", "--skip-dsp"), (False, "0", "CDJ_BUILD_DSP=0"), (False, "", "")])
def test_setup_builds_the_mixers_module_unless_told_to_skip(skip, build, why, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CDJ_MIXER_DSP", "1")
    monkeypatch.setenv("CDJ_BUILD_DSP", build)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    s = setup.Setup(setup.parse_args(["--yes"] + (["--skip-dsp"] if skip else [])))
    s.model = model.load("xdjxz")
    built = []
    monkeypatch.setattr(s, "deck_ready", lambda: True)
    monkeypatch.setattr(setup.host, "is_windows", lambda: False)
    monkeypatch.setattr(console.Console, "run_phase", lambda self, *a, **kw: built.append(kw["env"]["CDJ_MODEL"]) or True)
    s.step_dsp()
    out = capsys.readouterr().out
    assert built == ([] if why else ["xdjxz"])
    assert ("skipped (%s)" % why if why else "installed ~/c14gen/curated-xdjxz-mixer/m.so") in out


def test_setup_builds_the_emulator_of_the_mixers_mcu_when_it_runs(monkeypatch):
    monkeypatch.setattr(setup.host, "is_windows", lambda: False)
    s = setup.Setup(setup.parse_args(["--yes"]))
    s.model = model.load("xdjxz")
    monkeypatch.delenv("CDJ_MIXER_DSP", raising=False)
    assert s.build_phases() == ["vm", "linux"]
    monkeypatch.setenv("CDJ_MIXER_DSP", "1")
    assert s.build_phases() == ["vm", "linux", "display"]

# SPDX-License-Identifier: GPL-2.0-or-later
"""What a user gets of a mixer's own DSP program: the packaged program finds its
runner, a start says why the simple mix plays, and a module names the
firmware it was built from."""

import os
import sys
import threading
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import dsp_build, dsp_module, firmware, host, mixer_dsp, mixer_play, model, setup, start, vm  # noqa: E402

PLAYERS = [m for m in model.list_models() if model.load(m).mixer_dsp_gen_args and not model.load(m).is_mixer]


@pytest.fixture
def lay(tmp_path, monkeypatch):
    """A layout with the c6747run of a package and nothing else installed."""
    for name in ("CDJ_MIXER_DSP", "CDJ_MIXER_DSP_RUNNER", "CDJ_MCU", "C66X_JIT_LIB", "C66X_JIT_LIBDIR"):
        monkeypatch.delenv(name, raising=False)
    runner = tmp_path / "runtime" / "qemu" / ("c6747run" + host.exe_suffix())
    runner.parent.mkdir(parents=True)
    runner.write_bytes(b"")
    (tmp_path / "cdj.conf").write_text("CDJ_AUDIO=0\n")
    return SimpleNamespace(packaged=True, emu=EMU, root=str(tmp_path), extract=str(tmp_path / "firmware"),
                           jit_cache=str(tmp_path / "dsp"), logs=str(tmp_path), tmp=str(tmp_path),
                           conf=str(tmp_path / "cdj.conf"), usb_image=str(tmp_path / "stick.img"),
                           runtime_env=lambda: {"C66X_JIT_LIB": str(runner.parent / "libc66x.so")})


def install(lay, m, program=b"program"):
    """The mixer's program, and a module built from it."""
    image = dsp_module.mixer_image(lay, m)
    os.makedirs(os.path.dirname(image), exist_ok=True)
    with open(image, "wb") as f:
        f.write(program)
    folder = os.path.join(lay.jit_cache, m.mixer_module_dir)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "m.so"), "wb"):
        pass
    dsp_module.write(folder, dsp_module.mixer_current(lay, m))
    return image


def started(lay, monkeypatch, model_id):
    """The environment `start` runs that player with."""
    ran = []
    monkeypatch.setattr(start, "Layout", lambda: lay)
    monkeypatch.setattr(setup, "gaps", lambda *a: {})
    monkeypatch.setattr(firmware, "differing_images", lambda *a: [])
    monkeypatch.setattr(start, "_rebuild_if_stale", lambda *a: True)
    monkeypatch.setattr(start, "_vm_bridge", lambda *a: None)
    monkeypatch.setattr(start, "_face_app", lambda *a: [])
    monkeypatch.setattr(vm, "start", lambda m, env, *a: ran.append(env) or 0)
    assert start.main(["--model", model_id]) == 0
    return ran[0]


@pytest.mark.parametrize("model_id", PLAYERS)
def test_the_packaged_program_starts_with_the_mixers_own_program(lay, monkeypatch, capsys, model_id):
    install(lay, model.load(model_id))
    env = started(lay, monkeypatch, model_id)
    assert env["CDJ_MIXER_DSP"] == "1" and mixer_dsp.runner_path(env)
    assert "simple mix" not in capsys.readouterr().out


@pytest.mark.parametrize("model_id", PLAYERS)
def test_without_its_module_it_starts_with_the_simple_mix_and_one_large_warning(lay, monkeypatch, capsys, model_id):
    m = model.load(model_id)
    image = install(lay, m)
    module = os.path.join(lay.jit_cache, m.mixer_module_dir, "m.so")
    with open(image, "ab") as f:
        f.write(b"of another update")
    for why in ("built from other code or firmware", "is not built", "is not installed"):
        env = started(lay, monkeypatch, model_id)
        assert env["CDJ_MIXER_DSP"] == "0"
        said = capsys.readouterr().out
        assert said.count("S I M P L E   M I X") == 1 and said.count("=" * 76) == 2
        assert why in said and "setup --model " + model_id in said
        assert mixer_dsp.who_mixes(lay, m, [], env) == ""
        os.remove(module if os.path.isfile(module) else image) if "not installed" not in why else None


@pytest.mark.parametrize("model_id", PLAYERS)
def test_the_packaged_program_finds_the_mixers_runner(lay, monkeypatch, model_id):
    monkeypatch.setenv("CDJ_MIXER_DSP", "1")
    env = started(lay, monkeypatch, model_id)
    assert mixer_dsp.runner_path(env).startswith(host.native(os.path.join(lay.root, "runtime")))


def test_a_module_whose_program_is_gone_is_not_loaded(lay):
    m = model.load(PLAYERS[0])
    image = install(lay, m)
    assert dsp_module.mixer_module(lay, m)
    os.remove(image)
    assert dsp_module.mixer_module(lay, m) == ""


def test_no_module_is_stamped_without_its_program(lay):
    m = model.load(PLAYERS[0])
    with pytest.raises(OSError):
        dsp_module.mixer_current(lay, m)
    build = dsp_build.MixerBuild(lay, m, {"JOBS": "2"})
    assert any(os.path.basename(dsp_module.mixer_image(lay, m)) in line for line in build.preflight())


def test_a_play_ends_when_its_build_is_stopped(tmp_path, monkeypatch):
    stop = tmp_path / "stop"
    ended = []
    monkeypatch.setenv("LAUNCHER_STOP_FILE", str(stop))
    monkeypatch.setattr(mixer_play._thread, "interrupt_main", lambda: ended.append(1))
    watch = threading.Thread(target=mixer_play.end_with, args=(None,), daemon=True)
    watch.start()
    assert not ended
    stop.write_bytes(b"")
    watch.join(10)
    assert ended == [1]


def said(lay, monkeypatch, capsys, model_id, env):
    """What a dry start of that player with `env` says of its mixer: its real
    MCUs and their programs, on a host whose QEMUs have every machine."""
    m = model.load(model_id)
    for row in m.mcus:
        path = os.path.join(model.extract_dir(lay, m), row.image.rsplit("/", 1)[-1])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            open(path, "wb").close()
    monkeypatch.setattr(vm, "Layout", lambda: lay)
    monkeypatch.setattr(vm, "has_mcu_machine", lambda *a: True)
    monkeypatch.setattr(vm, "mcu_qemu", lambda *a: "qemu")
    monkeypatch.setattr(vm, "command", lambda lay, m, env, *a: (["qemu"], dict(env, CDJ_VM_PANEL_PORT="1")))
    assert vm.start(m, dict(lay.runtime_env(), **env), True) == 0
    lines = capsys.readouterr().out.splitlines()
    return any(l.startswith("and mixer-dsp:") for l in lines), [l for l in lines if "own mixer program" in l]


@pytest.mark.parametrize("model_id", PLAYERS)
def test_a_start_says_who_mixes_and_how_to_have_the_players_own(lay, monkeypatch, capsys, model_id):
    m = model.load(model_id)
    install(lay, m)
    title = m.title
    # Turned off, or not asked for: the line goes by what runs.
    for env in ({}, {"CDJ_MIXER_DSP": "0"}, {"CDJ_MCU": "0"}):
        runs, (line,) = said(lay, monkeypatch, capsys, model_id, env)
        assert not runs
        assert line == ("the emulator's simple mix plays, not the %s's own mixer program; ./start.sh --model %s "
                        "with CDJ_MIXER_DSP=1 in the environment runs it" % (title, model_id))
    runs, (line,) = said(lay, monkeypatch, capsys, model_id, {"CDJ_MIXER_DSP": "1"})
    assert runs
    assert line == "the %s's own mixer program mixes the sound" % title


@pytest.mark.parametrize("model_id", PLAYERS)
def test_without_its_module_the_line_names_the_setup_that_builds_it(lay, monkeypatch, capsys, model_id):
    build = "setup --model %s with CDJ_MIXER_DSP=1 in the environment builds" % model_id
    _runs, (line,) = said(lay, monkeypatch, capsys, model_id, {})
    assert "simple mix plays" in line and build in line and "then ./start.sh" in line
    runs, (line,) = said(lay, monkeypatch, capsys, model_id, {"CDJ_MIXER_DSP": "1"})
    assert runs
    assert "simple mix" not in line and "the sound gaps" in line and build in line


def test_a_start_that_asks_for_the_mixer_and_cannot_have_it_says_the_simple_mix_plays(lay, monkeypatch, capsys):
    install(lay, model.load("xdjxz"))
    asked = {"CDJ_MIXER_DSP": "1", "CDJ_MIXER_DSP_RUNNER": os.path.join(lay.root, "gone")}
    runs, (line,) = said(lay, monkeypatch, capsys, "xdjxz", asked)
    assert not runs
    assert "simple mix plays" in line and "see above" in line and "runs it" not in line
    # Not asked for either, the runner comes first.
    _runs, (line,) = said(lay, monkeypatch, capsys, "xdjxz", dict(asked, CDJ_MIXER_DSP=""))
    assert "./build.sh runner" in line


def test_a_player_without_a_mixer_program_says_nothing_of_one(lay, monkeypatch, capsys):
    assert said(lay, monkeypatch, capsys, "xdjrx3", {}) == (False, [])

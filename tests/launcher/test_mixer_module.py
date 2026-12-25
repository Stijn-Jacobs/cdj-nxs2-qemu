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

PLAYERS = [m for m in model.list_models() if model.load(m).mixer_dsp_gen_args]


@pytest.fixture
def lay(tmp_path):
    """A layout with the c6747run of a package and nothing else installed."""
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
    for name in ("CDJ_MIXER_DSP", "CDJ_MIXER_DSP_RUNNER", "CDJ_MCU", "C66X_JIT_LIB", "C66X_JIT_LIBDIR"):
        monkeypatch.delenv(name, raising=False)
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
def test_without_its_module_it_starts_with_the_simple_mix_and_one_line(lay, monkeypatch, capsys, model_id):
    m = model.load(model_id)
    image = install(lay, m)
    module = os.path.join(lay.jit_cache, m.mixer_module_dir, "m.so")
    with open(image, "ab") as f:
        f.write(b"of another update")
    for why in ("built from other code or firmware", "is not built", "is not installed"):
        assert started(lay, monkeypatch, model_id)["CDJ_MIXER_DSP"] == "0"
        said = [line for line in capsys.readouterr().out.splitlines() if "simple mix" in line]
        assert len(said) == 1 and why in said[0] and "setup --model " + model_id in said[0]
        os.remove(module if os.path.isfile(module) else image) if "not installed" not in why else None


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

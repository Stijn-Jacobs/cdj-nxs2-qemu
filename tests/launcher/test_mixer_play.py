# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/mixer_play.py: the play build_mixer_dsp_module.sh records a mixer
DSP's profile from."""

import os
import re
import socket
import sys
import threading
import time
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


# COLOR of channel 1, the byte of the SOUND COLOR FX keys, BEAT FX ON, and the
# FX FREQUENCY keys of a player that has them.
KNOBS = {"xdjxz": ("x16", "x82", ("x81", 0x08), ("x81", (0x04, 0x02, 0x01))),
         "xdjaz": ("m0x3d", "m0x15", ("m0x16", 0x01), ("m0x16", (0x02, 0x04, 0x08))),
         "opusquad": ("m0x1c", "m0x0f", ("m0x0e", 0x40), None)}


def worked(model_id):
    """The play's presses and settings: (field, value, COLOR, BEAT FX is on)."""
    color, _keys, on, _freq = KNOBS[model_id]
    at, lit, seen = 0x80, False, []
    for field, value, op in (s[1].split()[-1].split(":") for s in steps(model_id) if s[0] == "ctl"):
        value = int(value, 0)
        if op == "rel":
            continue
        if field == color:
            at = value
        if (field, value) == on:
            lit = not lit
        seen.append((field, value, at, lit))
    return seen


@pytest.mark.parametrize("model_id", sorted(KNOBS))
def test_the_play_runs_every_color_fx_with_color_centred_left_and_right(model_id):
    """What the play leaves out is interpreted, and the sound stutters at that key."""
    seen = worked(model_id)
    for side in (0x80, 0x20, 0xe0):
        assert {v for f, v, at, _on in seen if f == KNOBS[model_id][1] and at == side} == {1 << n for n in range(6)}


@pytest.mark.parametrize("model_id", [m for m in sorted(KNOBS) if KNOBS[m][3]])
def test_the_play_turns_each_fx_frequency_off_and_on_again(model_id):
    field, keys = KNOBS[model_id][3]
    pressed = [v for f, v, _at, on in worked(model_id) if f == field and on and v in keys]
    assert sorted(pressed) == sorted(keys * 2)


def test_the_xdj_xzs_play_puts_a_beat_fx_on_every_channel():
    """The mixer takes eleven codes of the switch; which channel each one is, is open."""
    assert {v for f, v, _at, on in worked("xdjxz") if f == "x75" and on} == {2, 4, 5, 6, 7, *range(10, 16)}


def test_a_player_with_no_play_says_so(monkeypatch, capsys):
    monkeypatch.setenv("CDJ_MODEL", "xdjxz")
    monkeypatch.delenv("MIXER_PLAY_STEPS", raising=False)
    assert mixer_play.main() == 1
    out = capsys.readouterr()
    assert "MODEL_MIXER_PLAY_STEPS" in out.out + out.err


def test_the_play_gives_its_console_to_the_launcher(monkeypatch, tmp_path):
    """Not to a file of QEMU's own, whose writes hold the play up on a busy disk."""
    said = ("import socket, sys, time; kind, host, port = sys.argv[-1].split(':'); assert kind == 'tcp'; "
            "socket.create_connection((host, int(port))).sendall(b'booted'); time.sleep(30)")
    log = tmp_path / "xdjaz.log"

    def play(_self, _qmp):
        end = time.time() + 10
        while time.time() < end and (not log.exists() or log.read_bytes() != b"booted"):
            time.sleep(0.02)

    monkeypatch.setenv("CDJ_MODEL", "xdjaz")
    monkeypatch.setenv("MIXER_PLAY_STEPS", "wait 1")
    monkeypatch.setattr(mixer_play, "Layout", lambda: types.SimpleNamespace(
        conf=str(tmp_path / "none"), tmp=str(tmp_path), logs=str(tmp_path)))
    monkeypatch.setattr(vm, "command", lambda lay, m, env: (
        [sys.executable, "-c", said, "-serial", "file:"], dict(env, CDJ_VM_QMP_PORT="1", CDJ_VM_PANEL_PORT="2")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], [("mixer-dsp", [])]))
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "_start_mcus", lambda *a: [])
    monkeypatch.setattr(mixer_play, "connect", lambda port: types.SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(mixer_play.Play, "play", play)
    monkeypatch.setattr(mixer_play, "end_with", lambda parent: None)
    monkeypatch.setattr(mixer_play.host, "finish_wav", lambda audio: None)
    monkeypatch.setattr(mixer_play.wavcheck, "judge", lambda wav: {"rms": 1, "first_sound_s": 0, "seconds": 1})
    assert mixer_play.main() == 0
    assert log.read_bytes() == b"booted"


def test_a_play_that_fails_once_and_then_works_does_not_fail_the_build(monkeypatch, tmp_path):
    """Setup reads "FAILED " at the start of a log's line as the end of the whole build."""
    log = tmp_path / "build.log"
    monkeypatch.setenv("CDJ_MODEL", "xdjxz")
    monkeypatch.setenv("MIXER_PLAY_STEPS", "wait 1")
    monkeypatch.setattr(mixer_play, "Layout", lambda: types.SimpleNamespace(
        conf=str(tmp_path / "none"), tmp=str(tmp_path), logs=str(tmp_path)))
    monkeypatch.setattr(vm, "command", lambda lay, m, env: (["qemu"], dict(env, CDJ_VM_QMP_PORT="1", CDJ_VM_PANEL_PORT="2")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], [("mixer-dsp", [])]))
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "console_log", lambda *a: types.SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(vm, "_start_mcus", lambda *a: [])
    player = types.SimpleNamespace(terminate=lambda: None, wait=lambda timeout: 0)
    monkeypatch.setattr(mixer_play, "subprocess", types.SimpleNamespace(
        DEVNULL=None, Popen=lambda *a, **kw: player, TimeoutExpired=TimeoutError))
    monkeypatch.setattr(mixer_play, "end_with", lambda parent: None)
    monkeypatch.setattr(mixer_play.host, "finish_wav", lambda audio: None)
    monkeypatch.setattr(mixer_play.wavcheck, "judge", lambda wav: {"rms": 1, "first_sound_s": 0, "seconds": 1})

    def refuse(port):
        raise RuntimeError("pixel 125,50 still dark after 600 s")
    said = []
    monkeypatch.setattr(mixer_play, "connect", refuse)
    monkeypatch.setattr(mixer_play, "err", said.append)
    assert mixer_play.main() == 1
    assert "still dark after 600 s" in said[-1]
    log.write_text("\n".join(said) + "\ninstalled m.so\n")
    assert not console._has_failed_line(str(log))


def _qmp_server(greets):
    """The port of a QMP server like QEMU's, one client at a time: it greets the
    clients `greets` says yes to, by their number, and answers no command but
    the first."""
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        for n in range(20):
            try:
                client = server.accept()[0]
            except OSError:
                return
            with client, client.makefile("rw") as io:
                if greets(n):
                    io.write('{"QMP": {}}\n')
                    io.flush()
                    io.readline()
                    io.write('{"return": {}}\n')
                    io.flush()
                while client.recv(4096):
                    pass
    threading.Thread(target=serve, daemon=True).start()
    return server


def test_a_play_asks_again_when_the_player_does_not_greet_it(monkeypatch):
    monkeypatch.setattr(mixer_play, "GREETING_S", 0.2)
    with _qmp_server(lambda n: n == 2) as server:
        mixer_play.connect(server.getsockname()[1]).close()


def test_a_play_ends_when_the_player_never_greets_it(monkeypatch):
    monkeypatch.setattr(mixer_play, "GREETING_S", 0.2)
    monkeypatch.setattr(mixer_play, "START_S", 0.5)
    with _qmp_server(lambda n: False) as server, pytest.raises(OSError, match="no answer on the player's QMP port"):
        mixer_play.connect(server.getsockname()[1])


def test_a_play_ends_when_the_player_stops_answering(monkeypatch):
    monkeypatch.setattr(mixer_play, "ANSWER_S", 0.3)
    with _qmp_server(lambda n: True) as server:
        qmp = mixer_play.connect(server.getsockname()[1])
        with pytest.raises(OSError):
            qmp.call("screendump")
        qmp.close()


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
    monkeypatch.setattr(s, "_module_lacks", lambda: [])
    monkeypatch.setattr(s, "_players_stopped", lambda build: True)
    monkeypatch.setattr(console.Console, "run_phase", lambda self, *a, **kw: built.append(kw["env"]["CDJ_MODEL"]) or True)
    s.step_dsp()
    out = capsys.readouterr().out
    assert built == ([] if why else ["xdjxz"])
    assert ("skipped (%s)" % why if why else "installed ~/c14gen/curated-xdjxz-mixer/m.so") in out


def test_setup_builds_the_emulator_of_the_mixers_mcu_unless_it_is_turned_off(monkeypatch):
    s = setup.Setup(setup.parse_args(["--yes"]))
    s.model = model.load("xdjxz")
    monkeypatch.setenv("CDJ_MIXER_DSP", "0")
    assert s.build_phases() == ["vm", "linux"]
    monkeypatch.delenv("CDJ_MIXER_DSP")
    assert s.build_phases() == ["vm", "linux", "display"]


def test_the_xdj_azs_play_puts_a_beat_fx_on_every_channel():
    pressed = [v for f, v, _at, on in worked("xdjaz") if f == "m0x17" and on]
    assert sorted(pressed) == [1 << n for n in range(8)]
    assert pressed[-1] == 0x80, "the FX FREQUENCY keys work on channel 1's effect"

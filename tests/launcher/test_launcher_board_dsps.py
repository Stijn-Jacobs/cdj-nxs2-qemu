# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2 as the launcher starts it: the board's QEMU, one c6747run
for each of its two DSPs and the panel's frames, each link on a port of its
own; and the panel frames as the main CPU checks and reads them."""

import os
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import chain, deck, mcu_chips, mixer_dsp, mixer_panel, model, start  # noqa: E402

BASE = 41000


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(mixer_dsp, "pick_tcp_port", lambda p: p)    # whatever else runs on this host
    folder = tmp_path / "extract" / "djm900nxs2"
    folder.mkdir(parents=True)
    for name in ("sec1_DJMTOPNmain.bin", "sec4_DJMTOPNdsp.bin", "sec5_DJMTOPNsdsp.bin"):
        (folder / name).write_bytes(b"\0")
    runner = tmp_path / "c6747run"
    runner.write_bytes(b"")
    lay = SimpleNamespace(emu=EMU, root=str(tmp_path), extract=str(tmp_path / "extract"), logs=str(tmp_path / "logs"),
                          tmp=str(tmp_path), usb_image=str(tmp_path / "none.img"), jit_cache=str(tmp_path / "gen"),
                          packaged=False, run=str(tmp_path))
    env = {"MAIN_QEMU": "/q/qemu-system-aarch64", "CDJ_MIXER_DSP_RUNNER": str(runner), "CDJ_MCU_PORT": str(BASE - 20)}
    return lay, env, folder, str(runner)


def plan(tree):
    lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    dsp_args, runners = mixer_dsp.board_dsps(m, str(folder), lay.logs, env)
    argv, _env = deck.command(lay, m, env, extra=dsp_args)
    return m, argv, runners


def test_the_board_gets_its_images_as_machine_properties_and_no_window(tree):
    _lay, _env, folder, _runner = tree
    _m, argv, _runners = plan(tree)
    path = lambda name: str(folder / name).replace("\\", "/")
    machine = argv[argv.index("-M") + 1]
    assert machine == ("cdj-djm900nxs2,main=%s,dsp=%s,sdsp=%s,stats=on"
                       % (path("sec1_DJMTOPNmain.bin"), path("sec4_DJMTOPNdsp.bin"), path("sec5_DJMTOPNsdsp.bin")))
    assert "-kernel" not in argv and "-audio" not in argv and "usb-storage,drive=usbstk,port=1,id=stick" not in argv
    assert argv[argv.index("-display") + 1] == "none" and argv[argv.index("-monitor") + 1] == "none"
    assert [a for a in argv if a == "-serial"] == ["-serial"] * 2 and argv[argv.index("null") - 1] == "-serial"


def test_each_dsp_has_a_boot_wire_and_a_runner_on_the_same_port(tree):
    lay, _env, folder, runner = tree
    _m, argv, runners = plan(tree)
    wires = [a for a in argv if a.startswith("socket,id=")]
    client = "socket,id=%s,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on"
    server = "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on"
    assert wires == [client % ("dspais", BASE), client % ("hpi", BASE + 1), client % ("sdspais", BASE + 2),
                     server % ("faders", BASE + 3), server % ("panel", BASE + 4), server % ("request", BASE + 5)]
    log = lambda name: os.path.join(lay.logs, "djm900nxs2-%s.ais.log" % name).replace("\\", "/")
    image = lambda name: str(folder / name).replace("\\", "/")
    clock = ["-osc", "24000000", "-fs", "96000", "-horizon", "on"]
    assert runners[:2] == [
        ("dsp", [runner, "-c", "1000000000000000", "-pollskip", "-aisboot", str(BASE), "-aislog", log("dsp"),
                 "-aisimage", image("sec4_DJMTOPNdsp.bin"), "-hpilink", str(BASE + 1), "-spiwords", "131", "-aiscue", "85"] + clock),
        ("sdsp", [runner, "-c", "1000000000000000", "-pollskip", "-aisboot", str(BASE + 2), "-aislog", log("sdsp"),
                  "-aisimage", image("sec5_DJMTOPNsdsp.bin")] + clock)]
    name, panel = runners[2]
    assert name == "panel" and panel[1].endswith("mixer_panel.py")
    assert panel[2:] == ["djm900nxs2", "0", "faders=%d" % (BASE + 3), "panel=%d" % (BASE + 4), "request=%d" % (BASE + 5)]


def test_a_dry_run_lists_the_runners_before_the_board(tree, monkeypatch):
    lay, env, _folder, runner = tree
    said = []
    monkeypatch.setattr(deck, "say", said.append)
    monkeypatch.setattr(chain, "say", said.append)
    monkeypatch.setattr(deck, "Layout", lambda: lay)
    assert deck.start(model.load("djm900nxs2"), env, dry=True) == 0
    ran = [line for line in said if line.startswith("would run:")]
    assert len(ran) == 4
    assert runner in ran[0] and "-spiwords 131" in ran[0] and runner in ran[1] and "-spiwords" not in ran[1]
    assert "mixer_panel.py" in ran[2] and " djm900nxs2 0 " in ran[2] and "qemu-system-aarch64 -M cdj-djm900nxs2," in ran[3]


def test_without_a_runner_the_board_runs_with_its_panel_only(tree):
    lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    env = dict(env, CDJ_MIXER_DSP_RUNNER="", C66X_JIT_LIBDIR=lay.tmp + "/none")
    args, runners = mixer_dsp.board_dsps(m, str(folder), lay.logs, env)
    assert [name for name, _argv in runners] == ["panel"] and not [a for a in args if "id=dspais" in a or "id=hpi" in a]


@pytest.mark.parametrize("named", ("C66X_JIT_LIB", "C66X_JIT_LIBDIR"))
def test_the_runner_is_the_one_beside_the_dsp_core(tree, named):
    lay, env, folder, _runner = tree
    built = os.path.join(lay.tmp, "c6x", "c6747run" + mixer_dsp.host.exe_suffix())
    os.makedirs(os.path.dirname(built))
    open(built, "w").close()
    where = os.path.dirname(built)
    env = {"CDJ_MCU_PORT": env["CDJ_MCU_PORT"], named: where + ("/libc66x.so" if named == "C66X_JIT_LIB" else "")}
    _args, runners = mixer_dsp.board_dsps(model.load("djm900nxs2"), str(folder), lay.logs, env)
    assert [name for name, _argv in runners] == ["dsp", "sdsp", "panel"]
    assert os.path.normpath(runners[0][1][0]) == os.path.normpath(built)


def word(frame, at):
    return frame[at] | frame[at + 1] << 8


def test_the_panel_frames_are_the_ones_the_main_accepts():
    lay = mixer_panel.layout("djm900nxs2")
    controls = mixer_panel.build({"size": lay["controls"], "fill": lay["initial"]}, bytes(lay["controls"]))
    panel, faders = (mixer_panel.build(frame, controls) for frame in lay["frames"])
    assert panel[:2] == b"\x01\x55" and word(panel, 0x5E) == ~sum(panel[:0x5E]) & 0xFFFF
    total = sum(faders)
    while total > 0xFF:
        total = (total & 0xFF) + (total >> 8)
    assert len(faders) == 13 and total == 0xFF


def test_the_controls_start_as_a_mixer_left_neutral():
    lay = mixer_panel.layout("djm900nxs2")
    controls = mixer_panel.build({"size": lay["controls"], "fill": lay["initial"]}, bytes(lay["controls"]))
    fields = {f["name"]: f for f in lay["fields"]}
    assert len(fields) == len(lay["fields"])
    value = {n: controls[f["at"]] & f["mask"] if "mask" in f else word(controls, f["at"]) for n, f in fields.items()}
    for ch in "1234":
        assert value["ch%s_fader" % ch] == 1023 and value["ch%s_assign" % ch] == 0
        assert [value["ch%s_%s" % (ch, knob)] for knob in ("trim", "eq_hi", "eq_mid", "eq_low", "color")] == [512] * 5
        assert value["ch%s_input" % ch] == 4      # LINE, where a player's sound comes in
    assert value["crossfader"] == 512 and value["master_level"] == 512
    assert value["mic_switch"] == 8 and value["beat_fx_select"] == 0x10
    assert not any(value[n] for n, f in fields.items() if n.endswith("_cue") or n in ("beat_fx_on", "return_on", "beat_fx_time"))
    covered = bytearray(lay["controls"])
    for f in lay["fields"]:
        for at in (f["at"],) if "mask" in f else (f["at"], f["at"] + 1):
            covered[at] = 1
    assert not any(controls[at] for at in range(len(controls)) if not covered[at]), "a control with no name is set"


@pytest.mark.parametrize("row,says", [
    ("dsp a.bin c6748 ais=x", "no DSP chip 'c6748'"),
    ("dsp a.bin c6747", "needs ais="),
    ("dsp a.bin c6747 hpi=x", "the image is -, not 'a.bin'"),
    ("dsp - c6747 hpi=x hpiid=rev", "hpiid= wants a number"),
    ("dsp a.bin c6747 ais=x spiwords=many", "spiwords= wants a number"),
    ("dsp a.bin c6747 ais=x fs=96k", "fs= wants a number"),
    ("dsp a.bin c6747 ais=x speed=2", "bad mark 'speed=2'")])
def test_a_dsp_row_that_cannot_run_is_refused(row, says):
    with pytest.raises(mcu_chips.ChipError, match=says):
        mcu_chips.parse_dsp_rows(row)


def test_with_the_app_the_drawn_controls_reach_the_panel(tree):
    _lay, env, _folder, _runner = tree
    assert [name for name, _ in plan(tree)[2]] == ["dsp", "sdsp", "panel"]
    env["CDJ_MIXER_APP"] = "mx1:7220"
    _m, _argv, runners = plan(tree)
    argv = dict(runners)
    assert argv["controls"][1].endswith("mixer_relay.py")
    port = str(BASE + 6)                # the one after the links' ports
    assert argv["controls"][2:] == ["djm900nxs2", "mx1", "7220", port]
    assert argv["panel"][2:4] == ["djm900nxs2", port]


def test_the_app_is_started_on_the_mixers_own_line(tree, monkeypatch):
    lay, env, _folder, _runner = tree
    started = {}
    monkeypatch.setattr(start, "_app_python", lambda lay, c: ["python"])
    monkeypatch.setattr(start, "_rebuild_if_stale", lambda *a: True)
    monkeypatch.setattr(start, "_offer_faster_module", lambda *a: None)
    monkeypatch.setattr(start.mods, "load", lambda *a: [])
    monkeypatch.setattr(start.mods, "apply", lambda *a: None)
    monkeypatch.setattr(start.host, "pick_tcp_port", lambda p: p)
    monkeypatch.setattr(start.host, "pick_port_block", lambda p, n: p)
    monkeypatch.setattr(start.deck, "start", lambda m, env, dry, app, decks: started.update(env=env, app=app) or 0)
    c = {"QEMU_BUILD": "", "QEMU_EB_BUILD": "", "CDJ_DJLINK": "1", "CDJ_GROUP": "239.77.77.1:45000", "CDJ_AUDIO": "0",
         "CDJ_DECKS": "1", "CDJ_NAME": "show"}
    assert start._start_deck(lay, model.load("djm900nxs2"), c, True, app=True) == 0
    assert started["env"]["CDJ_MIXER_APP"] == "mx1:7220"
    assert started["app"][started["app"].index("--model") + 1] == "djm900nxs2"
    assert (started["env"]["DJLINK"], started["env"]["GROUP"]) == ("1", "239.77.77.1:45000")
    # Beside a player it keeps to its own screen ports and app log.
    assert started["env"]["GUI_DISPLAY"] == "vnc=127.0.0.1:%d" % (start.MIXER_VNC_BASE + 1 - 5900)
    assert os.path.basename(started["env"]["CDJ_APP_LOG"]) == "djm900nxs2-app.log"
    assert started["app"][-2:] == ["--relay", "127.0.0.1:7220"] and "--panel-port" not in started["app"]


def test_the_mixer_is_listed_but_mixes_no_booth():
    m = model.load("djm900nxs2")
    assert m.supports("app") and m.app_face == "djm900nxs2" and m.listed and not m.mixes_a_booth


@pytest.mark.parametrize("app, drawn", ((None, True), (True, True), (False, False)))
def test_a_mixer_without_a_screen_starts_with_its_window_and_says_it_is_silent(tmp_path, monkeypatch, capsys, app, drawn):
    got = []
    monkeypatch.setattr(start, "_start_deck", lambda lay, m, c, dry, app: got.append((m.id, app)) or 0)
    lay = start.Layout()
    lay.conf = str(tmp_path / "cdj.conf")
    open(lay.conf, "w").close()
    monkeypatch.setattr(start, "Layout", lambda: lay)
    monkeypatch.setattr(start.setup, "gaps", lambda *a: {})
    monkeypatch.setattr(start.firmware, "differing_images", lambda *a: [])
    monkeypatch.setattr(start.sites, "find", lambda *a: start.sites.Sites({}, True, True))
    flags = [] if app is None else ["--app" if app else "--no-app"]
    assert start.main(["--model", "djm900nxs2", "--dry-run"] + flags) == 0
    assert got == [("djm900nxs2", drawn)]
    assert "makes no sound here yet" in capsys.readouterr().out

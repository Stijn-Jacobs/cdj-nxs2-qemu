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

from launcher import chain, deck, dsp_module, mcu_chips, mixer_dsp, mixer_panel, model, start  # noqa: E402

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
    ("dsp a.bin c6747 ais=x speed=2", "bad mark 'speed=2'"),
    ("dsp a.bin c6747 ais=x pcmin=1.0 pcmout=1.5.0,1.5.1", "pcmin= wants pairs"),
    ("dsp a.bin c6747 ais=x pcmin=1.0.0 pcmout=1.5.0,1.5.1", "pcmin= wants pairs"),
    ("dsp a.bin c6747 ais=x pcmout=1.5.0,1.5.1", "go together")])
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


def test_the_mixer_is_listed_and_mixes_a_booth():
    m = model.load("djm900nxs2")
    assert m.supports("app") and m.app_face == "djm900nxs2" and m.listed and m.mixes_a_booth


@pytest.mark.parametrize("app, drawn", ((None, True), (True, True), (False, False)))
def test_a_mixer_without_a_screen_starts_with_its_window_and_says_that_it_needs_players(tmp_path, monkeypatch, capsys, app, drawn):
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
    assert "alone has nothing to play" in capsys.readouterr().out


LANES = ["-pcmin", "0.11.0,0.11.1,0.7.0,0.7.1,0.8.0,0.8.1,0.9.0,0.9.1", "-pcmout", "1.5.0,1.5.1", "-rxleft"]


def converter(runner):
    """The rate converter as it is built, beside the runner."""
    path = os.path.join(os.path.dirname(str(runner)), "pcm_rate" + mixer_dsp.host.exe_suffix())
    open(path, "wb").close()
    return path


def test_only_a_booth_gives_the_dsp_that_mixes_its_sound_link(tree):
    """The players' 44.1 kHz goes through the converter, at the port the hub
    knows, to the DSP, which runs at 96 kHz."""
    _lay, env, _folder, runner = tree
    program = converter(runner)
    silent = plan(tree)
    assert not [a for _name, argv in silent[2] for a in argv if a.startswith("-pcm")]
    env["CDJ_BOOTH_DSP"] = "41870"
    _m, argv, runners = plan(tree)
    assert argv == silent[1] and runners[1:-1] == silent[2][1:]     # the board, the second DSP and the panel as before
    name, link = runners[-1]
    port = link[-1]
    assert (name, link) == ("rate", [program, "-in", "44100", "-out", "96000", "-lanes", "8",
                                     "-listen", "41870", "-connect", port])
    assert port != "41870" and not [a for a in argv if "port=%s," % port in a]
    assert runners[0] == ("dsp", silent[2][0][1] + ["-pcmlink", port, "-pcmwait", "1000"] + LANES)


def test_the_board_plays_the_master_only_where_the_hub_brings_it(tree, monkeypatch):
    lay, env, _folder, runner = tree
    converter(runner)
    m = model.load("djm900nxs2")
    monkeypatch.setattr(deck.headphones, "devices", lambda qemu, env: [("Booth card", 2, "Booth card")])
    env.update(CDJ_BOOTH_DSP="41870", CDJ_BOOTH_MASTER="Booth card")
    assert not [a for a in plan(tree)[1] if "id=speakers," in a]
    assert "-audio" not in deck.command(lay, m, env, 1)[0]
    env["CDJ_BOOTH_SPEAKERS"] = "41860"
    assert [a for a in plan(tree)[1] if a.startswith("socket,id=speakers,") and "port=41860,server=on" in a]
    argv, got = deck.command(lay, m, env, 1)
    assert argv[argv.index("-audio") + 1].endswith(",out.name=Booth card") and got["CDJ_DSP_AUDIO"].startswith("1:")
    assert "-audiodev" not in argv
    phones = dict(env, CDJ_BOOTH_PHONES="41861", CDJ_BOOTH_HEADPHONES="Booth card")
    argv, _env = deck.command(lay, m, phones, 1)
    assert argv[argv.index("-audio") + 1].endswith(",out.name=Booth card")
    dev = argv[argv.index("-audiodev") + 1]
    assert ",id=headphones" in dev and dev.endswith(",out.name=Booth card") and not [a for a in argv if "virtio" in a]
    args, runners = mixer_dsp.board_dsps(m, _folder, lay.logs, phones)
    assert [a for a in args if a.startswith("socket,id=phones,") and "port=41861,server=on" in a]
    dsp = runners[0][1]
    assert dsp[dsp.index("-pcmout") + 1] == "1.5.0,1.5.1,1.2.0,1.2.1"
    argv, _env = deck.command(lay, m, dict(env, AUDIODEV="wav,path=x"), 1)
    assert argv[argv.index("-audio") + 1] == "wav,path=x"
    assert "-audio" not in deck.command(lay, m, dict(env, NOSOUND="1"), 1)[0]


def test_without_the_converter_the_dsp_gets_no_sound_at_the_wrong_rate(tree, monkeypatch):
    _lay, env, _folder, _runner = tree
    said = []
    monkeypatch.setattr(mixer_dsp, "say", said.append)
    env["CDJ_BOOTH_DSP"] = "41870"
    runners = plan(tree)[2]
    assert "rate" not in dict(runners) and "-pcmlink" not in runners[0][1]
    assert len(said) == 1 and "pcm_rate" in said[0]


def test_a_dsp_at_the_players_rate_takes_the_hub_itself(tree):
    _lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    m.dsps = [row._replace(fs="44100") if row.pcmin else row for row in m.dsps]
    runners = mixer_dsp.board_dsps(m, str(folder), _lay.logs, dict(env, CDJ_BOOTH_DSP="41870"))[1]
    assert "rate" not in dict(runners) and runners[0][1][-9:-5] == ["-pcmlink", "41870", "-pcmwait", "1000"]


@pytest.fixture
def modules(tree):
    lay, _env, _folder, _runner = tree
    m = model.load("djm900nxs2")
    paths = {}
    for row in m.dsps:
        folder = os.path.join(lay.jit_cache, "curated-djm900nxs2-" + row.name)
        os.makedirs(folder)
        paths[row.name] = os.path.join(folder, "m.so")
        open(paths[row.name], "wb").close()
        dsp_module.write(folder, dsp_module.board_current(lay, m, row))
    return paths


def test_each_dsp_of_a_booth_runs_its_own_module(tree, modules, monkeypatch):
    lay, env, _folder, runner = tree
    converter(runner)
    m = model.load("djm900nxs2")
    module = lambda name, env: mixer_dsp.board_env(lay, m, name, env).get("C66X_JIT")
    native = {name: mixer_dsp.host.native(path) for name, path in modules.items()}
    assert module("dsp", env) is None                               # no booth: as before
    booth = dict(env, CDJ_BOOTH_DSP="41870")
    assert {name: module(name, booth) for name in ("dsp", "sdsp", "panel")} == dict(native, panel=None)
    assert module("dsp", dict(booth, C66X_JIT="/mine.so")) == "/mine.so"
    said = []
    monkeypatch.setattr(deck, "say", said.append)
    monkeypatch.setattr(chain, "say", said.append)
    monkeypatch.setattr(deck, "Layout", lambda: lay)
    assert deck.start(m, booth, dry=True) == 0
    ran = [line for line in said if line.startswith("would run:")]
    assert "C66X_JIT=" + native["dsp"] in ran[0] and "-pcmlink " in ran[0] and [line for line in ran if "-listen 41870" in line]
    assert "C66X_JIT=" + native["sdsp"] in ran[1] and "-pcmlink" not in ran[1] and "C66X_JIT" not in ran[2] + ran[3]


def test_a_module_of_another_program_or_without_a_stamp_is_not_loaded(tree, modules, monkeypatch):
    lay, env, folder, _runner = tree
    m = model.load("djm900nxs2")
    said = []
    monkeypatch.setattr(mixer_dsp, "say", said.append)
    booth = dict(env, CDJ_BOOTH_DSP="41870")
    (folder / "sec4_DJMTOPNdsp.bin").write_bytes(b"another")
    os.remove(os.path.join(os.path.dirname(modules["sdsp"]), dsp_module.STAMP))
    for name in ("dsp", "sdsp"):
        assert "C66X_JIT" not in mixer_dsp.board_env(lay, m, name, booth)
    assert len(said) == 1 and "the DSP that mixes" in said[0]      # the second one computes nothing to speak of


def test_a_module_is_stamped_for_the_dsp_that_is_named(tree, modules, monkeypatch, capsys):
    lay, _env, _folder, _runner = tree
    m = model.load("djm900nxs2")
    monkeypatch.setattr(dsp_module, "Layout", lambda: lay)
    monkeypatch.setattr(dsp_module.model, "load", lambda *a: m)
    folder = os.path.dirname(modules["sdsp"])
    os.remove(os.path.join(folder, dsp_module.STAMP))
    assert dsp_module.main(["--dsp", "sdsp", folder]) == 0
    assert dsp_module.board_module(lay, m, m.dsps[1]) == modules["sdsp"]
    assert dsp_module.main(["--dsp", "third", folder]) == 2 and "dsp, sdsp" in capsys.readouterr().err

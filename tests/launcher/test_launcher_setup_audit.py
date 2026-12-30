# SPDX-License-Identifier: GPL-2.0-or-later
"""Answers setup accepts must reach cdj.conf and start: nothing lost when a
later step stops, nothing saved that start then ignores, nothing carried over
from the previous player."""

import io
import os
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from helpers import profile_path  # noqa: E402
from launcher import conf, console, host, model, start, units  # noqa: E402
from launcher.console import Console, dropped_path  # noqa: E402
from launcher.layout import Layout  # noqa: E402
from launcher.setup import Options, Setup, parse_args  # noqa: E402


def _setup(tmp_path, player, stored=None, **opts):
    """A Setup past choose_model, its cdj.conf holding `stored`."""
    o = Options()
    o.yes = True
    for k, v in opts.items():
        setattr(o, k, v)
    s = Setup(o)
    s.lay = Layout()
    s.lay.conf = str(tmp_path / "cdj.conf")
    s.lay.extract = str(tmp_path / "extract")
    s.lay.root = str(tmp_path)
    s.model = model.load(player)
    s.values = dict(stored or {})
    if stored is not None:
        conf.save(s.lay.conf, s.values)
    s.c = dict({k: "" for k in conf.KEYS}, **dict(s.values, CDJ_MODEL=player))
    s.configured = bool(s.c["CDJ_DECKS"]) and stored is not None
    s.py_midi = s.py_tools = ""
    s.jit_libdir = str(tmp_path / "c6x")
    s.cores = 4
    s.con = Console(dry=o.dry, interactive=False)
    return s


def test_a_setup_that_never_asked_for_sound_does_not_mute_start():
    c = conf.with_start_defaults(conf.parse(conf.render({"CDJ_MODEL": "xdj1000"})))
    assert (c["CDJ_AUDIO"], c["CDJ_RELAY_PORT"], c["CDJ_NAME"], c["CDJ_CONTROLLER"]) == ("1", "7202", "show", "none")


def test_an_older_players_start_has_sound_after_its_own_setup(tmp_path, monkeypatch):
    monkeypatch.delenv("NOSOUND", raising=False)
    seen = {}
    monkeypatch.setattr(start.deck, "start", lambda player, env, dry, app_cmd, decks, *none: seen.update(env))
    monkeypatch.setattr(start, "_rebuild_if_stale", lambda *a, **k: True)
    start._start_deck(Layout(), model.load("xdj1000"),
                      conf.with_start_defaults(conf.parse(conf.render({"CDJ_MODEL": "xdj1000"}))), True)
    assert seen.get("NOSOUND") != "1"


def test_an_older_players_stale_check_looks_at_the_recorded_build_trees(monkeypatch):
    seen = {}
    monkeypatch.setattr(start.deck, "start", lambda player, env, dry, app_cmd, decks, *none: 0)
    monkeypatch.setattr(start, "_stale_builds", lambda lay, env, phases: seen.update(env) or {})
    monkeypatch.delenv("MAIN_QEMU", raising=False)
    c = conf.with_start_defaults({"CDJ_MODEL": "cdj900", "QEMU_BUILD": "/x/build", "QEMU_EB_BUILD": "/x/build-eb"})
    start._start_deck(Layout(), model.load("cdj900"), c, True)
    assert (seen["QEMU_BUILD"], seen["QEMU_EB_BUILD"]) == ("/x/build", "/x/build-eb")


def test_a_new_build_dir_is_saved_when_the_setup_is_kept(tmp_path):
    stored = {"CDJ_DECKS": "1", "CDJ_MODEL": "cdj2000nxs2", "QEMU_BUILD": "/old", "QEMU_EB_BUILD": "/old-eb"}
    s = _setup(tmp_path, "cdj2000nxs2", stored)
    s.c["QEMU_BUILD"] = "/new"
    s.step_config()
    assert s.ask5


def test_an_older_players_new_build_dir_is_saved(tmp_path):
    stored = {"CDJ_MODEL": "xdj1000", "QEMU_BUILD": "/old"}
    s = _setup(tmp_path, "xdj1000", stored)
    s.c["QEMU_BUILD"] = "/new"
    s.step_config()
    assert s.ask5


def test_an_untouched_older_players_setup_is_not_rewritten(tmp_path):
    stored = {"CDJ_MODEL": "xdj1000", "CDJ_CONTROLLER": "none", "QEMU_BUILD": "/old"}
    s = _setup(tmp_path, "xdj1000", stored)
    s.configured = True
    s.step_config()
    assert not s.ask5


def test_reconfigure_keeps_the_stored_pro_dj_link_answer(tmp_path):
    stored = {"CDJ_DECKS": "1", "CDJ_DJLINK": "1", "CDJ_MODEL": "cdj2000nxs2"}
    s = _setup(tmp_path, "cdj2000nxs2", stored, reconfigure=True)
    s._questions()
    assert s.c["CDJ_DJLINK"] == "1"


def test_reconfigure_keeps_a_custom_pro_dj_link_group(tmp_path):
    stored = {"CDJ_DECKS": "1", "CDJ_GROUP": "239.1.2.3:45000", "CDJ_MODEL": "cdj2000nxs2"}
    s = _setup(tmp_path, "cdj2000nxs2", stored, reconfigure=True)
    s._questions()
    assert s.c["CDJ_GROUP"].startswith("239.1.2.3:")


def test_step_6_answers_are_saved_before_the_mods_are_asked(tmp_path):
    stored = {"CDJ_DECKS": "1", "CDJ_MODEL": "cdj2000nxs2"}
    s = _setup(tmp_path, "cdj2000nxs2", stored, reconfigure=True, decks="2")
    s.step_config()
    assert conf.load(s.lay.conf)["CDJ_DECKS"] == "2"


def test_a_dry_run_writes_no_conf_at_step_6(tmp_path):
    stored = {"CDJ_DECKS": "1", "CDJ_MODEL": "cdj2000nxs2"}
    s = _setup(tmp_path, "cdj2000nxs2", stored, reconfigure=True, decks="2", dry=True)
    s.step_config()
    assert conf.load(s.lay.conf)["CDJ_DECKS"] == "1"


def test_a_dry_run_makes_no_extract_folder(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    s = _setup(tmp_path, "cdj2000nxs2", dry=True, music=str(music))
    s.make_image = lambda folder, expect_pioneer=True: True
    s.step_usb()
    assert not os.path.exists(s.lay.extract)


def test_an_older_player_is_ready_without_the_nxs2_boards(tmp_path):
    m = model.load("xdj1000")
    s = _setup(tmp_path, "xdj1000")
    folder = tmp_path / m.extract
    folder.mkdir(parents=True, exist_ok=True)
    for name in m.images:
        (folder / name).write_bytes(b"")
    (tmp_path / "extract").mkdir(exist_ok=True)
    (tmp_path / "extract" / "usbmedia3.img").write_bytes(b"")
    build = tmp_path / "build"
    build.mkdir()
    (build / ("qemu-system-sh4" + host.exe_suffix())).write_bytes(b"")
    s.c["QEMU_BUILD"] = str(build)
    assert s.deck_ready()


def test_the_nxs2_is_not_ready_on_another_players_firmware(tmp_path):
    s = _setup(tmp_path, "cdj2000nxs2")
    s.model = model.load("cdj2000nxs2")
    assert not s.deck_ready()


def test_a_player_id_is_matched_without_regard_to_case(monkeypatch):
    monkeypatch.delenv("CDJ_MODEL", raising=False)
    m = model.load(" XDJ1000MK2 ")
    assert m.id == "xdj1000mk2"
    assert model.load("CDJ2000NXS2").module_dir == "curated"


def _con(monkeypatch, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    return Console(dry=False, interactive=True)


def test_an_answer_is_trimmed_and_case_does_not_matter(monkeypatch):
    con = _con(monkeypatch, " XDJ1000MK2 \r\n")
    assert con.choose("which player?", "cdj2000nxs2", "cdj2000nxs2", "xdj1000mk2") == "xdj1000mk2"
    con = _con(monkeypatch, "YES \r\n")
    assert con.ask_yn("go?", "n")
    con = _con(monkeypatch, "  \r\n")
    assert con.ask("name:", "show") == "show"


def test_a_typed_home_folder_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "C2KNXS2.UPD").write_bytes(b"")
    assert os.path.normpath(dropped_path("~/C2KNXS2.UPD ", False)) == str(tmp_path / "C2KNXS2.UPD")


def test_on_and_off_options_are_read_without_regard_to_case_and_checked(capsys):
    assert parse_args(["--djlink", "ON", "--audio", "Off"]).djlink == "ON"
    with pytest.raises(SystemExit) as e:
        parse_args(["--audio", "maybe"])
    assert e.value.code == 2 and "--audio" in capsys.readouterr().err


def test_onoff_reads_upper_case():
    from launcher.setup import _onoff

    assert _onoff("ON") == "1" and _onoff("Off") == "0"


def test_every_profile_launches_and_installs_consistently():
    for mid in model.list_models():
        m = model.load(mid)
        assert m.is_rig == (m.main_machine == "cdj2000nxs2"), mid
        assert m.images, mid


def test_a_profile_without_its_launch_line_is_refused(tmp_path, monkeypatch):
    text = open(units.profile("xdj1000"), encoding="utf-8").read()
    profile_path(tmp_path, "broken").write_text(text.replace("MODEL_LAUNCH=deck", ""))
    monkeypatch.setattr(model, "emu_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError):
        model.load("broken")
    profile_path(tmp_path, "broken").write_text(text.replace("MODEL_LAUNCH=deck", "MODEL_LAUNCH=decks"))
    with pytest.raises(model.ModelError):
        model.load("broken")


def test_a_snapshot_of_a_model_with_no_steps_is_refused(tmp_path, monkeypatch):
    from launcher import deck

    with open(units.profile("xdj1000"), encoding="utf-8") as f:
        kept = [line for line in f if not line.startswith("MODEL_LOAD_STEPS=")]
    profile_path(tmp_path, "stepless").write_text("".join(kept))
    monkeypatch.setattr(model, "emu_dir", lambda: str(tmp_path))
    m = model.load("stepless")
    assert m.idle_s and not m.load_steps
    with pytest.raises(SystemExit):
        deck.plan_snapshot(None, m, [], {"SNAPSHOT": "idle"})


def test_a_snapshot_of_the_cdj900_is_refused():
    from launcher import deck

    m = model.load("cdj900")
    assert m.idle_s and m.load_steps and not m.snapshot
    with pytest.raises(SystemExit):
        deck.plan_snapshot(None, m, [], {"SNAPSHOT": "idle"})


def test_a_player_title_typed_at_the_prompt_picks_that_player(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("CDJ-2000NXS\n"))
    con = Console(dry=False, interactive=True)
    known = model.list_models()
    aliases = {model.load(m).title.lower(): m for m in known}
    assert con.choose("which player?", "cdj2000nxs2", *known, aliases=aliases) == "cdj2000nxs"


def test_a_relay_port_that_is_not_a_number_is_refused(capsys):
    with pytest.raises(SystemExit) as e:
        parse_args(["--relay-port", "abc"])
    assert e.value.code == 2
    assert "--relay-port needs a number" in capsys.readouterr().err
    assert parse_args(["--relay-port", "7300"]).relay == "7300"


def test_an_unknown_model_in_the_environment_is_reported(monkeypatch, capsys):
    from launcher import warm_jit

    monkeypatch.setenv("CDJ_MODEL", "bogus")
    assert warm_jit.main([]) == 1
    err = capsys.readouterr().err
    assert "unknown model 'bogus'" in err and "cdj2000nxs2" in err


def test_a_stored_unknown_model_stops_setup_with_the_list(tmp_path):
    s = _setup(tmp_path, "cdj2000nxs2", stored={"CDJ_MODEL": "bogus"})
    s.c["CDJ_MODEL"] = "bogus"
    s.con = Console(dry=False, interactive=True)
    with pytest.raises(SystemExit):
        s.choose_model()


def test_a_snapshot_is_keyed_by_the_audio_device_and_the_dsp_module(tmp_path):
    from types import SimpleNamespace

    from launcher import deck

    m = model.load("xdj1000")
    lay = SimpleNamespace(tmp=str(tmp_path), run=str(tmp_path), usb_image=str(tmp_path / "usb.img"))
    for n in ("qemu", "kernel", "usb.img", "m1.so", "m2.so"):
        (tmp_path / n).write_bytes(n.encode())

    def point_dir(audio, module):
        argv = [str(tmp_path / "qemu"), "-kernel", str(tmp_path / "kernel")] + (["-audio", audio] if audio else [])
        env = {"SNAPSHOT": "idle", "MAIN_IMAGE": str(tmp_path / "kernel"),
               "C66X_JIT": str(tmp_path / module) if module else ""}
        return deck.plan_snapshot(lay, m, argv, dict(env))[-1]

    assert point_dir("a", "m1.so") == point_dir("a", "m1.so")
    assert point_dir("a", "m1.so") != point_dir("b", "m1.so")
    assert point_dir("a", "m1.so") != point_dir("a", "m2.so")
    assert point_dir("a", "m1.so") != point_dir("a", "")


def test_a_linux_player_is_asked_link_sound_and_a_controller_mapped_for_it(tmp_path):
    s = _setup(tmp_path, "xdjaz", {"CDJ_MODEL": "xdjaz"}, djlink="on", audio="off", controller="roland-dj-202")
    s.py_midi, s.midi_fix = sys.executable, ""
    s.step_config()
    saved = conf.load(s.lay.conf)
    assert (saved["CDJ_DJLINK"], saved["CDJ_AUDIO"], saved["CDJ_CONTROLLER"]) == ("1", "0", "roland-dj-202")
    assert saved["CDJ_DECKS"] == ""


@pytest.mark.parametrize("player, controller", [("cdj3000x", "learn"), ("xdjaz", "learn")])
def test_a_linux_player_gets_no_controller_it_has_no_mapping_for(tmp_path, player, controller):
    s = _setup(tmp_path, player, {"CDJ_MODEL": player}, controller=controller)
    s.step_config()
    assert conf.load(s.lay.conf)["CDJ_CONTROLLER"] == "none"


@pytest.mark.parametrize("player", ["cdj3000", "cdj3000x", "cdj1500x", "cdj2000nxs", "xdj1000mk2", "cdj400"])
def test_a_one_deck_player_takes_any_controller_with_a_mapping(tmp_path, player):
    s = _setup(tmp_path, player, {"CDJ_MODEL": player}, controller="roland-dj-202")
    s.py_midi, s.midi_fix = "", ""
    s.step_config()
    assert conf.load(s.lay.conf)["CDJ_CONTROLLER"] == "roland-dj-202"


def test_a_linux_players_bridge_drives_its_panel_with_its_own_mapping(tmp_path, monkeypatch, capsys):
    from launcher import vm

    c = conf.with_start_defaults({"CDJ_MODEL": "xdjaz", "CDJ_CONTROLLER": "roland-dj-202",
                                  "CDJ_MIDI_PYTHON": sys.executable})
    player = model.load("xdjaz")
    bridge = start._vm_bridge(Layout(), player, c)
    assert bridge[bridge.index("--mapping") + 1].endswith(os.path.join("mappings", "roland-dj-202-allinone.json"))
    assert bridge[bridge.index("--model") + 1] == "xdjaz"
    # The mapping's own tags are the ones the panel's lamp reports carry.
    assert "--prefix" not in bridge and "--relay" not in bridge

    monkeypatch.setattr(vm, "command", lambda lay, m, env, net=False, link="": (["qemu"], dict(env, CDJ_VM_PANEL_PORT="40150")))
    monkeypatch.setattr(vm.mixer_dsp, "who_mixes", lambda *a: "")
    monkeypatch.setattr(vm, "Layout", lambda: type("L", (), {"packaged": False, "usb_image": __file__})())
    assert vm.start(player, {}, True, bridge) == 0
    assert "--relay 127.0.0.1:40150 > logs/bridge.log" in capsys.readouterr().out


def test_a_linux_player_with_no_controller_is_told_how_to_attach_one(capsys):
    c = conf.with_start_defaults({"CDJ_MODEL": "xdjaz"})
    assert start._vm_bridge(Layout(), model.load("xdjaz"), c) is None
    assert "--controller <name> --model xdjaz" in capsys.readouterr().out
    assert start._vm_bridge(Layout(), model.load("cdj3000x"), c) is None
    assert "--controller <name> --booth 1:cdj3000x:x31:0 --relay" in capsys.readouterr().out
    bridge = start._vm_bridge(Layout(), model.load("cdj3000x"), dict(c, CDJ_CONTROLLER="roland-dj-202",
                                                                     CDJ_MIDI_PYTHON=sys.executable))
    assert bridge[-2:] == ["--booth", "1:cdj3000x:x31:0"]


def _bare_tree(tmp_path, monkeypatch, conf_text):
    """A checkout with a cdj.conf and nothing setup makes, for start.main."""
    from types import SimpleNamespace

    (tmp_path / "cdj.conf").write_text(conf_text)
    lay = SimpleNamespace(conf=str(tmp_path / "cdj.conf"), emu=EMU, root=str(tmp_path), packaged=False,
                          logs=str(tmp_path), tmp=str(tmp_path), extract=str(tmp_path / "extract"),
                          usb_image=str(tmp_path / "extract" / "usbmedia3.img"))
    monkeypatch.setattr(start, "Layout", lambda: lay)
    for knob in ("MAIN_QEMU", "GUI_QEMU", "VM_QEMU", "MEDIA_MODE", "MEDIA_IMG_SRC"):
        monkeypatch.delenv(knob, raising=False)
    return lay


def test_setup_gaps_names_each_part_a_linux_player_still_needs(tmp_path, monkeypatch):
    from launcher import setup, vm

    lay = _bare_tree(tmp_path, monkeypatch, "")
    m = model.load("xdjaz")
    monkeypatch.setattr(vm, "qemu_binary", lambda lay, arch, env: None)
    env = {"QEMU_BUILD": str(tmp_path / "build")}
    missing = setup.gaps(lay, m, env)
    assert sorted(missing) == ["build", "firmware", "stick"]
    assert vm.kernel(lay, "arm64") in missing["build"] and vm.standin(lay, "arm64") in missing["build"]
    assert missing["firmware"] == [m.extract + "/" + n for n in m.images]
    assert setup.describe(m, missing) == "the emulator build, your firmware and key and the USB stick"
    (tmp_path / "extract").mkdir()
    (tmp_path / "extract" / "usbmedia3.img").write_bytes(b"")
    assert "stick" not in setup.gaps(lay, m, env)


def test_a_player_with_no_stick_does_not_ask_for_one(tmp_path, monkeypatch):
    from launcher import setup

    lay = _bare_tree(tmp_path, monkeypatch, "")
    m = model.load("djm900nxs2")
    assert "stick" not in setup.gaps(lay, m, {"MAIN_QEMU": str(tmp_path / "qemu")})


@pytest.mark.parametrize("named", [False, True])
def test_start_says_once_what_setup_has_not_made_and_stops(tmp_path, monkeypatch, capsys, named):
    _bare_tree(tmp_path, monkeypatch, "CDJ_MODEL=xdjaz\n")
    monkeypatch.setattr(start, "stdin_is_tty", lambda: False)
    assert start.main(["--model", "xdjaz"] if named else []) == 1
    out = capsys.readouterr()
    assert out.err.count("not set up yet") == 1
    assert "the XDJ-AZ is not set up yet: it still needs the emulator build, your firmware and key" in out.err
    assert "Run ./setup.sh to finish it." in out.err
    assert ("./setup.sh --model <id>" in out.err) is not named


def test_a_linux_player_says_which_saved_answers_it_does_not_take(tmp_path, monkeypatch, capsys):
    from launcher import setup, vm

    _bare_tree(tmp_path, monkeypatch, "CDJ_MODEL=djs1000\nCDJ_DECKS=2\nCDJ_DJLINK=1\nCDJ_SERVICE=1\n"
                                      "CDJ_CONTROLLER=roland-dj-202\nCDJ_AUDIO=1\n")
    monkeypatch.setattr(setup, "gaps", lambda lay, m, env: {})
    monkeypatch.setattr(start, "_rebuild_if_stale", lambda *a, **k: True)
    started = []
    monkeypatch.setattr(vm, "start", lambda m, env, dry, bridge=None, app=(), net=False, record_to="": started.append((m.id, bridge)) or 0)
    assert start.main([]) == 0
    out = capsys.readouterr().out
    for said in ("two decks (CDJ_DECKS=2)", "Pro DJ Link (CDJ_DJLINK=1)", "SERVICE MODE (--service)",
                 "a MIDI controller (CDJ_CONTROLLER)"):
        assert out.count("%s is not supported on the DJS-1000" % said) == 1
    assert started == [("djs1000", None)]


def test_start_at_a_terminal_runs_setup_then_the_player(tmp_path, monkeypatch, capsys):
    from launcher import setup

    _bare_tree(tmp_path, monkeypatch, "CDJ_MODEL=xdj1000\n")
    monkeypatch.setattr(start, "stdin_is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    ran, started = [], []
    monkeypatch.setattr(setup, "main", lambda argv, start_after=True: ran.append((argv, start_after)) or 0)
    monkeypatch.setattr(setup, "gaps", lambda lay, m, env: {} if ran else {"stick": ["usb"]})
    monkeypatch.setattr(start, "_start_deck", lambda lay, player, c, dry, app=False: started.append(player.id) or 0)
    assert start.main([]) == 0
    assert ran == [(["--model", "xdj1000"], False)] and started == ["xdj1000"]


def test_setup_that_leaves_a_part_out_does_not_say_ready(tmp_path, capsys):
    s = _setup(tmp_path, "xdj1000", {"CDJ_MODEL": "xdj1000"})
    s.start_after = True
    assert s.summary() == 1
    out = capsys.readouterr().out
    assert "Ready." not in out and "Not ready:" in out and "the XDJ-1000 still needs" in out
    assert "./setup.sh --model xdj1000 --firmware <" in out
    assert "./setup.sh --model xdj1000 --music <your rekordbox USB folder>" in out


def test_setup_stopped_by_a_step_says_the_player_is_not_set_up(tmp_path, monkeypatch, capsys):
    s = _setup(tmp_path, "xdjaz", {"CDJ_MODEL": "xdjaz"})
    # run() exports its build trees; these restore them afterwards.
    for knob in ("QEMU_BUILD", "QEMU_EB_BUILD", "C66X_JIT_LIBDIR"):
        monkeypatch.setenv(knob, str(tmp_path / knob))
    monkeypatch.setattr(s, "choose_model", lambda: None)
    monkeypatch.setattr(s, "step_prerequisites", lambda: s.con.die("install the packages above"))
    monkeypatch.setattr(conf, "load", lambda path, warn=None: {"CDJ_MODEL": "xdjaz"})
    monkeypatch.setattr(s, "_package_manager", lambda: "")
    with pytest.raises(SystemExit):
        s.run()
    assert "the XDJ-AZ is not set up yet: ./setup.sh --model xdjaz again" in capsys.readouterr().out


def test_the_kernel_build_stops_early_when_its_disk_is_too_full(tmp_path, monkeypatch, capsys):
    from launcher import setup

    s = _setup(tmp_path, "xdjaz", {"CDJ_MODEL": "xdjaz"})
    monkeypatch.setattr(setup.shutil, "disk_usage", lambda path: type("U", (), {"free": 2 << 30})())
    with pytest.raises(SystemExit):
        s.check_kernel_space(str(tmp_path / "linux-build"))
    err = capsys.readouterr().err
    assert "needs about 5 GB more free in %s" % (tmp_path / "linux-build") in err and "--build-dir" in err
    monkeypatch.setattr(setup.shutil, "disk_usage", lambda path: type("U", (), {"free": 6 << 30})())
    s.check_kernel_space(str(tmp_path / "linux-build"))


@pytest.mark.parametrize("platform, arch, command", [
    (host.MACOS, "arm", "brew install bison flex lld llvm make"),
    (host.WINDOWS, "arm", "pacman -S --needed bc bison clang flex lld llvm"),
    (host.LINUX, "arm64", "sudo apt-get install -y bc bison flex gcc-aarch64-linux-gnu)"),
    (host.LINUX, "arm", "sudo apt-get install -y bc bison flex gcc-arm-linux-gnueabihf)"),
])
def test_the_kernel_build_hint_is_the_hosts_own(platform, arch, command):
    from launcher import prerequisites

    assert command in prerequisites.guest_tools_hint(platform, arch)


def test_a_linux_host_needs_the_cross_compiler_of_each_guest_arch(monkeypatch):
    from launcher import prerequisites

    monkeypatch.setattr(prerequisites.shutil, "which", lambda tool: None)
    assert prerequisites.missing_guest_tools(host.LINUX, ["arm"]) == ["arm-linux-gnueabihf-gcc", "bc"]
    missing = prerequisites.missing_guest_tools(host.LINUX, ["arm64", "arm"])
    assert prerequisites.packages_for(host.LINUX, missing) == ["bc", "gcc-aarch64-linux-gnu", "gcc-arm-linux-gnueabihf"]


@pytest.mark.parametrize("folder, lacks", [("/usr/bin", True), ("/mingw64/bin", False)])
def test_msys2s_own_gcc_is_no_mingw64_gcc(tmp_path, monkeypatch, folder, lacks):
    from launcher import prerequisites

    monkeypatch.setattr(host, "native", lambda path: str(tmp_path) + path)
    monkeypatch.setattr(prerequisites.shutil, "which", lambda tool: os.path.join(str(tmp_path) + folder, tool + ".exe"))
    monkeypatch.setattr(prerequisites.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    missing = prerequisites.missing_prerequisites(host.WINDOWS)
    assert ("gcc" in missing) == lacks
    # What is MSYS2's own anyway counts from either folder.
    assert not {"make", "bison", "git"} & set(missing)
    assert ("gcc" in prerequisites.mingw_for(host.WINDOWS, missing)) == lacks


@pytest.mark.parametrize("platform, ffmpeg, modules, can", [
    (host.LINUX, True, ["numpy"], True), (host.LINUX, False, ["numpy", "pygame"], True),
    (host.LINUX, False, ["numpy"], False), (host.LINUX, True, ["pygame"], False),
    (host.MACOS, False, ["numpy"], True), (host.MACOS, False, [], False)])
def test_setup_says_whether_a_missing_bpm_can_be_estimated(tmp_path, monkeypatch, capsys, platform, ffmpeg, modules, can):
    from launcher import prerequisites, pythons

    s = _setup(tmp_path, "xdj1000")
    s.platform, s.pkg = platform, "brew" if platform == host.MACOS else "apt-get"
    s.c["QEMU_BUILD"] = str(tmp_path / "build")
    found = SimpleNamespace(windows_pythons=[], first_with=lambda *mods: "python3", midi=lambda: "python3",
                            pip_fix=lambda what: "")
    monkeypatch.setattr(prerequisites, "missing_prerequisites", lambda *a: [])
    monkeypatch.setattr(pythons, "Pythons", lambda *a: found)
    monkeypatch.setattr(pythons, "has", lambda cand, *mods: True)
    monkeypatch.setattr(pythons, "finds", lambda cand, *mods: set(mods) <= set(modules))
    monkeypatch.setattr(shutil, "which", lambda tool: tool if ffmpeg or tool != "ffmpeg" else None)
    # Only a Mac has xcode-select: here it finds the Command Line Tools.
    run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: (
        SimpleNamespace(returncode=0) if argv[0] == "xcode-select" else run(argv, **k)))
    s.step_prerequisites()
    out = capsys.readouterr().out
    assert ("can estimate a missing BPM" in out) == can
    assert ("loads without a beat grid" in out) != can


def test_a_module_is_found_without_being_imported(tmp_path, monkeypatch):
    from launcher import pythons

    (tmp_path / "loud.py").write_text("raise SystemExit(1)")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    python = shlex.quote(sys.executable)
    assert pythons.finds(python, "loud") and not pythons.has(python, "loud")
    assert not pythons.finds(python, "loud", "no_such_module")


REFUSED = "qemu-system-aarch64: Unable to connect character device mixaudio: Connection refused\n"


@pytest.mark.parametrize("log, shown", [
    ("=== 1/4 the core library  (00:53:06)\nprebuilt\n\n=== 2/4 profiling a play (slow)  (00:53:07)\n+ play\n" + REFUSED,
     "2/4 profiling a play (slow)"),
    ("=== 2/4 building\n[1/8] cc a.c\n[2/8] cc b.c\n", "25% (2/8 steps)  cc b.c"),
    ("== fetching\n" + REFUSED, REFUSED.strip()),
])
def test_the_progress_of_a_build_with_stages_is_its_stage(tmp_path, log, shown):
    path = tmp_path / "build.log"
    path.write_text(log)
    assert console._progress(str(path)) == shown


def test_a_build_that_fails_in_a_stage_shows_its_last_lines(tmp_path, capsys):
    con = Console(dry=False, interactive=False)
    assert not con.run_phase("DSP module", str(tmp_path / "build.log"), "", [
        sys.executable, "-c", "print('=== 2/4 profiling  (00:53:07)\\nqemu: no such disk'); exit(1)"])
    assert "qemu: no such disk" in capsys.readouterr().out


def test_a_log_outside_the_program_is_named_in_full(tmp_path, capsys):
    con = Console(dry=True, interactive=False)
    emu = str(tmp_path / "app")
    for log in (os.path.join(emu, "logs", "a.log"), str(tmp_path / "data" / "logs" / "b.log")):
        con.run_phase("firmware", log, "", ["true"], rel=emu)
    shown = [line.split(" > ")[1] for line in capsys.readouterr().out.splitlines()]
    assert shown == [os.path.join("logs", "a.log"), str(tmp_path / "data" / "logs" / "b.log")]


def test_a_full_disk_is_named_instead_of_the_phase_hint(tmp_path, capsys):
    log = tmp_path / "build.log"
    con = Console(dry=False, interactive=False)
    assert not con.run_phase("kernel", str(log), "install a cross compiler",
                             [sys.executable, "-c", "print('tar: linux/Makefile: No space left on device'); exit(1)"])
    out = capsys.readouterr().out
    assert "the disk filled up" in out and "install a cross compiler" not in out


@pytest.mark.parametrize("log, says", [
    ("== building the arm64 guest kernel and stand-in\nbuild_kernel: gmake is not installed\n", "brew install"),
    ("== building the arm64 guest kernel and stand-in\n== fetching Linux 6.12.120\n"
     "rm: linux-6.12.120/drivers: Directory not empty\n", "did not download or unpack"),
    ("== fetching Linux 6.12.120\n== building Image\n== /x/extract/linux/arm64/Image\nbuild: no zig\n", "needs zig"),
])
def test_the_kernel_phase_hint_follows_how_far_its_log_got(tmp_path, capsys, log, says):
    from launcher import prerequisites

    path = tmp_path / "build.log"
    con = Console(dry=False, interactive=False)
    assert not con.run_phase("kernel", str(path), prerequisites.kernel_phase_hint(host.MACOS, "arm64"),
                             [sys.executable, "-c", "import sys; sys.stdout.write(%r); exit(1)" % log])
    out = capsys.readouterr().out
    assert says in out
    assert ("brew install" in out) == (says == "brew install")


def test_windows_gets_mingw64_packages_as_files_and_the_rest_from_pacman():
    from launcher import prerequisites

    missing = ["make", "ninja", "gtk+-3.0", "sdl2", "glib-2.0"]
    assert prerequisites.packages_for(host.WINDOWS, missing) == ["make"]
    assert prerequisites.mingw_for(host.WINDOWS, missing) == ["glib2", "gtk3", "ninja", "sdl2-compat"]
    assert prerequisites.msys2_commands(missing) == [
        "pacman -S --needed make", "bash scripts/build/msys2_packages.sh glib2 gtk3 ninja sdl2-compat"]
    assert prerequisites.msys2_commands(["ninja"]) == ["bash scripts/build/msys2_packages.sh ninja"]
    assert prerequisites.mingw_for(host.LINUX, missing) == []


def test_setup_unpacks_again_when_an_older_version_left_the_mixers_program_out(tmp_path, capsys):
    s = _setup(tmp_path, "xdjaz")
    s.model = model.load("xdjaz")
    os.makedirs(s.fw_dir)
    for name in s.model.images:
        open(os.path.join(s.fw_dir, name), "wb").close()
    assert s.missing_parts() == ["DECK_UCOM.mot.gz", "MIXER_CONT_UCOM.mot.gz"]
    s.con.interactive = False
    s.step_firmware()
    said = capsys.readouterr().out
    assert "MIXER_CONT_UCOM.mot.gz" in said and "--firmware <your XDJAZv200.UPD> --key <your key file>" in said
    for name in s.missing_parts():
        open(os.path.join(s.fw_dir, name), "wb").close()
    s.step_firmware()
    assert "checked when they were installed" in capsys.readouterr().out


@pytest.mark.parametrize("answer, left, builds", [("y\n", 0, True), ("y\n", 1, False), ("n\n", 0, False)])
def test_setup_offers_to_stop_a_running_player_before_the_module_is_built(tmp_path, monkeypatch, capsys, answer, left,
                                                                          builds):
    from launcher import chain
    s = _setup(tmp_path, "xdjaz")
    running, stopped = [4], []
    monkeypatch.setattr(chain, "running_qemus", lambda: dict.fromkeys(range(running[0]), "qemu-system-sh4"))

    def stop(lay):
        stopped.append(lay)
        running[0] = left
    monkeypatch.setattr(start, "stop", stop)
    monkeypatch.setattr("launcher.setup.STOP_WAIT_S", 0)
    s.con = _con(monkeypatch, answer)
    assert s._players_stopped("./setup.sh --model xdjaz") == builds
    assert bool(stopped) == answer.startswith("y")
    assert "still running" in capsys.readouterr().out

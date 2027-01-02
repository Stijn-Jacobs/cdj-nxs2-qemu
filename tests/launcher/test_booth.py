# SPDX-License-Identifier: GPL-2.0-or-later
"""A mixer and a booth from the terminal: setup's steps and questions for them
(launcher/setup.py, booth.py) and what starts one (booth_run.py). The machines
are made up, a handful of profiles in a folder of their own, and the processes
a start runs are small Python programs."""

import io
import json
import os
import socket
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from helpers import profile_path
from launcher import booth, booth_run, chain, conf, headphones, model, setup, start, units
from launcher.console import Console
from launcher.layout import Layout
from launcher.setup import Setup, parse_args

BASE = """MODEL_TITLE="%s"
MODEL_KIND=%s
MODEL_RELEASED=%s
MODEL_MAIN_MACHINE=made-up
MODEL_EXTRACT=extract/%s
MODEL_FW_VERSION=1.00
MODEL_UPD="X.UPD"
MODEL_UPD_SHA256="00"
MODEL_FW_RECIPE=xor_upd
MODEL_LAUNCH=deck
MODEL_MAIN_BOOT=images
MODEL_MAIN_IMAGES="main=main.bin"
MODEL_EXPECTED="
extract/main.bin 00
"
"""
MIXER = "MODEL_STICK=no\nMODEL_WINDOW=no\nMODEL_BUILD=main\n"
MACHINES = {
    "cdj2000nxs2": ("NXS2", "player", "2016.1", 'MODEL_SUPPORTS="two_decks djlink"\nMODEL_HOST_THREADS=2\n'),
    "deckb": ("DECK-B", "player", "2015.1", 'MODEL_SUPPORTS="two_decks djlink"\n'),
    "solo": ("SOLO", "player", "2010.1", ""),
    "allin": ("ALL-IN", "all-in-one", "2020.1", ""),
    "mix4": ("MIX-4", "mixer", "2016.2", MIXER + "MODEL_CHANNELS=4\nMODEL_HOST_THREADS=1.5\n"),
    "mix2": ("MIX-2", "mixer", "2014.1", MIXER + "MODEL_CHANNELS=2\n"),
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The made-up profiles, and the parts of each machine that is "set up"."""
    for mid, (title, kind, released, more) in MACHINES.items():
        text = BASE % (title, kind, released, mid) + more
        if kind == "mixer":     # the folder says so
            profile_path(tmp_path, mid, "mixers").write_text(text.replace("MODEL_KIND=mixer\n", ""))
        else:
            profile_path(tmp_path, mid).write_text(text)
    monkeypatch.setattr(model, "emu_dir", lambda: str(tmp_path))
    ready = {"cdj2000nxs2", "deckb", "solo", "allin", "mix4"}
    monkeypatch.setattr(setup, "gaps", lambda lay, m, env: {} if m.id in ready else {"firmware": ["main.bin"]})
    monkeypatch.setattr(headphones, "devices", lambda qemu, env: [("Speakers", 2, "Speakers"), ("Card", 2, "Card")])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(setup.pythons.Pythons, "midi", lambda self: "")     # no real controller is looked for

    def never(*a, **k):
        raise AssertionError("a test of a booth builds and starts nothing")
    monkeypatch.setattr(start, "stale_builds", lambda lay, m, env: {})
    monkeypatch.setattr(start, "subprocess", SimpleNamespace(run=never, Popen=never))
    monkeypatch.setattr(booth_run.Runner, "run", never)
    monkeypatch.setattr(Console, "run_phase", lambda con, *a, **k: con.dry or never())
    for k in ("CDJ_MODEL", "CDJ_MIXER_DSP", "CDJ_BOOTH_PLAYER", "LAUNCHER_STOP_FILE"):
        monkeypatch.delenv(k, raising=False)
    for k in ("QEMU_BUILD", "QEMU_EB_BUILD", "C66X_JIT_LIBDIR"):    # the build step exports them
        monkeypatch.setenv(k, "")
        monkeypatch.delenv(k)
    return ready


def unlist(mid):
    path = units.profile(mid, model.emu_dir())
    with open(path, "a") as f:
        f.write("MODEL_LISTED=no\n")


def _setup(tmp_path, *argv, answers=None, stored=None, monkeypatch=None):
    s = Setup(parse_args(list(argv) + ([] if answers is not None else ["--yes"])))
    s.lay = Layout()
    s.lay.conf = str(tmp_path / "cdj.conf")
    s.lay.tmp = s.lay.logs = str(tmp_path)
    if stored is not None:
        conf.save(s.lay.conf, stored)
    s.values = conf.load(s.lay.conf)
    s.c = dict({k: "" for k in conf.KEYS}, **s.values)
    s.cores, s.py_midi, s.midi_fix = 8, "", ""
    s.con = Console(dry=s.o.dry, interactive=answers is not None)
    if answers is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO("".join(a + "\n" for a in answers)))
    return s


def _booth(*ids, mixer="mix4", **outputs):
    return booth.Booth(model.load(mixer), [i and model.load(i) for i in ids], **outputs)


# The menu and the steps.

def test_the_menu_has_a_group_for_mixers_once_one_makes_sound(home, tmp_path, monkeypatch, capsys):
    s = _setup(tmp_path, answers=[""], monkeypatch=monkeypatch)
    s.choose_model()
    out = capsys.readouterr()
    assert out.out.index("Players") < out.out.index("All-in-ones") < out.out.index("Mixers") < out.out.index("MIX-4")
    assert "which player or mixer?" in out.err


@pytest.mark.parametrize("argv, shown", (((), False), (("--dry-run",), True)))
def test_a_mixer_without_sound_is_in_the_menu_of_a_dry_run_only(home, tmp_path, monkeypatch, capsys, argv, shown):
    unlist("mix4")
    unlist("mix2")
    s = _setup(tmp_path, *argv, answers=[""], monkeypatch=monkeypatch)
    s.choose_model()
    assert ("MIX-4" in capsys.readouterr().out) is shown


@pytest.mark.parametrize("argv", ((), ("--dry-run",)))
def test_a_listed_mixer_without_an_output_is_offered_but_gets_no_booth(home, argv, tmp_path, monkeypatch, capsys):
    with open(units.profile("mix4", model.emu_dir()), "a") as f:
        f.write("MODEL_AUDIO=no\n")
    s = _setup(tmp_path, *argv, answers=["mix4"], monkeypatch=monkeypatch)
    s.choose_model()
    s.step_booth()
    out = capsys.readouterr().out
    assert "Mixers" in out and "no music goes in" in out and "there is no booth" in out
    assert "CDJ_BOOTH_MIXER" not in conf.load(s.lay.conf)


def _titles(monkeypatch, s):
    """The step headers of a whole run with the work of the steps left out."""
    seen = []
    monkeypatch.setattr(Console, "step", lambda con, n, title: seen.append((n, con.steps, title)))
    for name in ("check_stick_python", "check_midi_python", "check_room", "repair_keymaps", "make_image"):
        monkeypatch.setattr(Setup, name, lambda self, *a: None)
    monkeypatch.setattr(setup.conf, "load", lambda path, warn=None: {})
    s.run()
    return seen


def test_a_mixers_steps_leave_out_the_stick_and_the_mods_and_count_right(home, tmp_path, monkeypatch):
    seen = _titles(monkeypatch, _setup(tmp_path, "--dry-run", "--model", "mix4"))
    assert [n for n, _all, _t in seen] == [1, 2, 3, 4] and {a for _n, a, _t in seen} == {4}
    assert seen[-1][2] == "Your booth"
    assert not any("USB" in t or "Mods" in t for _n, _a, t in seen)


def test_a_players_steps_are_seven_as_before(home, tmp_path, monkeypatch):
    seen = _titles(monkeypatch, _setup(tmp_path, "--dry-run", "--model", "deckb"))
    assert [(n, a) for n, a, _t in seen] == [(n, 7) for n in range(1, 8)]


def test_a_mixers_setup_leaves_the_player_start_starts(home, tmp_path):
    s = _setup(tmp_path, "--model", "mix4", stored={"CDJ_MODEL": "deckb"})
    s.choose_model()
    s.step_booth()
    assert conf.load(s.lay.conf)["CDJ_MODEL"] == "deckb"


def test_a_mixer_without_sound_is_set_up_but_makes_no_booth(home, tmp_path, capsys):
    unlist("mix4")
    s = _setup(tmp_path, "--model", "mix4")
    s.choose_model()
    s.step_booth()
    assert "makes no sound here yet" in capsys.readouterr().out
    assert "CDJ_BOOTH_MIXER" not in conf.load(s.lay.conf)


@pytest.mark.parametrize("argv, stored, want", (
    (("--djlink", "on"), {}, "1"), (("--djlink", "off"), {"CDJ_DJLINK": "1"}, "0"),
    ((), {"CDJ_DJLINK": "1"}, "1"), ((), {}, "")))
def test_a_mixer_with_pro_dj_link_takes_setups_answer_or_keeps_yours(home, tmp_path, capsys, argv, stored, want):
    with open(units.profile("mix4", model.emu_dir()), "a") as f:
        f.write('MODEL_SUPPORTS="djlink"\n')
    s = _setup(tmp_path, "--model", "mix4", *argv, stored=dict(stored, CDJ_MODEL="deckb"))
    s.choose_model()
    s.step_booth()
    assert conf.load(s.lay.conf).get("CDJ_DJLINK", "") == want
    s.mixer_summary()
    assert "Pro DJ Link  " + ("on" if want == "1" else "off") in capsys.readouterr().out


def test_a_mixer_without_pro_dj_link_is_not_asked_about_it(home, tmp_path, monkeypatch, capsys):
    s = _setup(tmp_path, "--model", "mix4", answers=["n"], monkeypatch=monkeypatch)
    s.choose_model()
    s.step_booth()
    assert "Pro DJ Link" not in "".join(capsys.readouterr())


def test_the_djm_900nxs2_is_a_mixer_on_the_arm_emulator():
    m = model.load("djm900nxs2")
    assert (m.is_mixer, m.channels, m.listed) == (True, 4, True)
    main, _gui, _dsp = setup.binaries(Layout(), m, {"QEMU_BUILD": "/x/build"})
    assert main.replace("\\", "/").rsplit("/", 2)[1:][0] == "build-vm"
    assert "qemu-system-aarch64" in main


def test_the_mixer_taken_unasked_is_one_that_mixes_then_a_listed_one_then_the_djm_900nxs2():
    mixers = [m for m in model.machines() if m.is_mixer]
    assert mixers[0].id != "djm900nxs2" and booth.default_mixer(mixers).id == "djm900nxs2"
    for m in mixers:
        m.listed = False
    assert booth.default_mixer(mixers).id == "djm900nxs2"
    mixers[-1].listed = mixers[-1].has_audio = True
    assert booth.default_mixer(mixers) is mixers[-1]
    assert booth.default_mixer([]) is None


def test_a_mixer_that_is_only_drawn_is_in_no_list(tmp_path, monkeypatch, capsys):
    drawn = {m.id for m in map(model.load, model.list_models()) if m.drawn_only}
    assert drawn and not drawn & {m.id for m in model.machines()}
    monkeypatch.setattr(setup, "gaps", lambda lay, m, env: {})
    monkeypatch.setattr(headphones, "devices", lambda qemu, env: [])
    for argv in ((), ("--dry-run",)):
        s = _setup(tmp_path, *argv, answers=[""], monkeypatch=monkeypatch)
        s.choose_model()
        s._say_left_out()
    s = _setup(tmp_path, "--booth", "--dry-run")
    s.booth_alone()
    words = set(capsys.readouterr().out.replace(":", " ").split())
    assert not words & (drawn | {model.load(i).title for i in drawn})


# The booth's questions.

def test_the_defaults_are_players_1_and_2_on_the_first_two_channels(home, tmp_path):
    s = _setup(tmp_path, "--booth", stored={"CDJ_MODEL": "deckb"})
    assert s.booth_alone() == 0
    saved = conf.load(s.lay.conf)
    assert [saved[k] for k in booth.CHANNEL_KEYS] == ["deckb", "deckb", "none", "none"]
    assert (saved["CDJ_BOOTH_MIXER"], saved["CDJ_MODEL"]) == ("mix4", "deckb")
    assert booth.saved(saved).values() == {k: saved[k] for k in booth.KEYS}


def test_the_list_holds_only_what_is_set_up_and_says_why_an_all_in_one_is_not_in_it(
        home, tmp_path, monkeypatch, capsys):
    home.discard("deckb")
    s = _setup(tmp_path, "--booth", answers=["2", "NXS2", "none", "", "0", "2", "none", "y"], monkeypatch=monkeypatch)
    assert s.booth_alone() == 0
    out = capsys.readouterr().out
    assert "ALL-IN: it has a mixer of its own" in out
    assert "DECK-B" not in out
    assert out.count("Set up on this computer") == 1
    b = booth.saved(conf.load(s.lay.conf))
    assert [m and m.id for m in b.channels] == ["solo", "cdj2000nxs2", None, None]
    assert (b.master, b.headphones) == ("default", "Card")


def test_a_player_that_cannot_run_twice_is_taken_once(home, tmp_path, monkeypatch, capsys):
    s = _setup(tmp_path, "--booth", answers=["solo", "solo", "", "", "", "", "", ""], monkeypatch=monkeypatch)
    assert s.booth_alone() == 0
    assert "the SOLO can be on one channel only" in capsys.readouterr().out
    assert [m and m.id for m in booth.saved(conf.load(s.lay.conf)).channels] == ["solo", "cdj2000nxs2", None, None]


def test_no_at_the_summary_asks_again_with_the_answers_as_defaults(home, tmp_path, monkeypatch):
    first = ["deckb", "none", "", "", "Speakers", "Card", "nosuch", "n"]
    s = _setup(tmp_path, "--booth", answers=first + ["", "", "solo", "", "", "", "", "y"], monkeypatch=monkeypatch)
    assert s.booth_alone() == 0
    b = booth.saved(conf.load(s.lay.conf))
    assert [m and m.id for m in b.channels] == ["deckb", None, "solo", None]
    assert (b.master, b.headphones, b.controller) == ("Speakers", "Card", "none")


def test_every_question_has_an_option(home, tmp_path):
    s = _setup(tmp_path, "--booth", "--booth-mixer", "mix4", "--ch1", "none", "--ch2", "deckb", "--ch3", "solo",
               "--ch4", "deckb", "--master", "Speakers", "--headphones", "Card", "--controller", "none")
    assert s.booth_alone() == 0
    assert booth.saved(conf.load(s.lay.conf)).values() == dict(zip(booth.KEYS, (
        "mix4", "none", "deckb", "solo", "deckb", "Speakers", "Card", "none")))


@pytest.mark.parametrize("argv, words", (
    (("--ch2", "allin"), "goes on no channel: it has a mixer of its own"),
    (("--ch1", "solo", "--ch2", "solo"), "can be on one channel only"),
    (("--ch1", "nosuch"), "unknown model"),
    (("--ch1", "none", "--ch2", "none"), "needs a player"),
    (("--booth-mixer", "solo"), "is not a mixer"),
    (("--booth-mixer", "mix2"), "./setup.sh --model mix2 sets it up"),
))
def test_an_option_that_cannot_be_is_named(home, tmp_path, capsys, argv, words):
    with pytest.raises(SystemExit):
        _setup(tmp_path, "--booth", *argv).booth_alone()
    assert words in capsys.readouterr().err
    assert not os.path.exists(tmp_path / "cdj.conf")


def test_a_player_that_is_not_set_up_is_named_with_the_command_for_it(home, tmp_path, capsys):
    home.discard("deckb")
    with pytest.raises(SystemExit):
        _setup(tmp_path, "--booth", "--ch1", "deckb").booth_alone()
    assert "./setup.sh --model deckb sets it up" in capsys.readouterr().err


def test_a_channel_the_mixer_has_not_is_refused(home, tmp_path, capsys):
    home.add("mix2")
    with pytest.raises(SystemExit):
        _setup(tmp_path, "--booth", "--booth-mixer", "mix2", "--ch3", "deckb").booth_alone()
    assert "the MIX-2 has 2 channels" in capsys.readouterr().err


def test_without_a_mixer_or_a_player_setup_says_which_command_makes_one(home, tmp_path, capsys):
    home.clear()
    with pytest.raises(SystemExit):
        _setup(tmp_path, "--booth").booth_alone()
    assert "./setup.sh --model mix4 sets one up" in capsys.readouterr().err
    home.add("mix4")
    s = _setup(tmp_path, "--booth")
    assert s.booth_alone() == 1
    assert "no player that goes on a channel" in capsys.readouterr().out


def test_a_dry_run_shows_the_booth_and_writes_nothing(home, tmp_path, capsys):
    home.clear()
    for mid in ("mix4", "mix2"):
        unlist(mid)
    assert _setup(tmp_path, "--booth", "--dry-run").booth_alone() == 0
    out = capsys.readouterr().out
    assert "shown as if the MIX-4" in out and "CDJ_BOOTH_CH2=cdj2000nxs2" in out
    assert not os.path.exists(tmp_path / "cdj.conf")
    with pytest.raises(SystemExit):
        _setup(tmp_path, "--booth").booth_alone()
    assert "no mixer makes sound here yet" in capsys.readouterr().err


# The summary and the load.

def test_the_summary_says_where_each_players_music_comes_from(home):
    assert booth.drawing(_booth("cdj2000nxs2", "deckb", "solo", master="Speakers", phones="Card")) == [
        "MIX-4",
        "  CH 1   NXS2, player 1     USB stick 1",
        "  CH 2   DECK-B, player 2   same stick, Pro DJ Link",
        "  CH 3   SOLO, player 3     own copy of the stick",
        "  CH 4   not connected",
        "  Master      Speakers",
        "  Headphones  Card",
        "  Controller  none"]
    assert booth.sticks(_booth("cdj2000nxs2", None, "solo")) == {1: "USB stick 1", 3: "own copy of the stick"}


def test_the_real_summary_fits_60_columns():
    nxs2, mk2 = model.load("cdj2000nxs2"), model.load("xdj1000mk2")
    lines = booth.drawing(booth.Booth(model.load("djm900nxs2"), [nxs2, nxs2, mk2, mk2]))
    assert max(map(len, lines)) <= 60


def test_the_load_is_said_only_from_measured_numbers(home):
    much, lines = booth.load(_booth("cdj2000nxs2", "cdj2000nxs2"), 8)
    assert not much and "about 5.5 of its 8 CPU threads" in " ".join(lines)
    much, lines = booth.load(_booth("cdj2000nxs2", "deckb"), 8)
    assert not much and "Not known" in lines[0] and "  DECK-B" in lines
    assert not any(ch.isdigit() for ch in " ".join(lines))


def test_too_much_says_what_to_leave_out_from_the_last_channel(home):
    much, lines = booth.load(_booth("cdj2000nxs2", "cdj2000nxs2", "cdj2000nxs2"), 4)
    text = " ".join(lines)
    assert much and "about 7.5 CPU threads, and there are 4" in text
    assert "Leave out CH 3 (NXS2) and CH 2 (NXS2)" in text and "about 3.5" in text
    much, lines = booth.load(_booth("cdj2000nxs2", "deckb"), 3)
    assert much and "at least 3.5" in " ".join(lines)


# Profiles.

@pytest.mark.parametrize("line, words", (("MODEL_KIND=mixre", "MODEL_KIND"), ("MODEL_CHANNELS=5", "MODEL_CHANNELS"),
                                         ("MODEL_HOST_THREADS=many", "MODEL_HOST_THREADS")))
def test_a_wrong_field_of_a_mixers_profile_is_refused(home, line, words):
    with open(units.profile("mix4", model.emu_dir()), "a") as f:
        f.write(line + "\n")
    with pytest.raises(model.ModelError, match=words):
        model.load("mix4")


# The start.

def test_the_parts_are_a_start_each_with_its_own_channel_number_and_address(home, tmp_path):
    lay = Layout()
    lay.logs = lay.tmp = str(tmp_path)
    mixer, hub, link, players = booth_run.parts(lay, _booth("deckb", None, "deckb", "solo"), (41900, 41870, 41860, 41861), "g:1",
                                                {0: 7220, 1: 7203, 3: 7206, 4: 7207})
    assert mixer.env["CDJ_BOOTH_SPEAKERS"] == hub.argv[hub.argv.index("--speakers") + 1] == "41860"
    assert mixer.env["CDJ_BOOTH_PHONES"] == "" and "--phones" not in hub.argv
    assert mixer.argv[-3:] == ["start", "--model", "mix4"] and link.argv[-1] == "g:1"
    assert sorted(players) == [1, 3, 4]
    assert [players[n].env["CDJ_BOOTH"] for n in (1, 3, 4)] == ["127.0.0.1:41900:%d" % n for n in (0, 2, 3)]
    assert [players[n].env.get("PLAYERNO") for n in (1, 3, 4)] == ["1", "3", None]
    assert players[1].env["CDJ_ETHER_MAC"] != players[3].env["CDJ_ETHER_MAC"]
    assert len({p.log for p in players.values()} | {mixer.log, hub.log}) == 5
    assert mixer.env["CDJ_BOOTH_PANEL"] == "7220" and [players[n].env["CDJ_BOOTH_RELAY"] for n in (1, 3, 4)] == [
        "7203", "7206", "7207"]
    c = conf.with_start_defaults({"CDJ_DECKS": "2", "CDJ_AUDIO": "1", "CDJ_CONTROLLER": "x"})
    assert booth_run.player_settings(players[3].env, c)["CDJ_RELAY_PORT"] == "7206"
    got = booth_run.player_settings(players[3].env, c)
    assert (got["CDJ_DECKS"], got["CDJ_AUDIO"], got["CDJ_CONTROLLER"], got["CDJ_DJLINK"]) == ("1", "0", "none", "1")


def test_one_window_draws_every_machine_and_each_gets_the_file_it_joins_by(tmp_path):
    lay = Layout()
    lay.logs = lay.tmp = str(tmp_path)
    b = booth.Booth(model.load("djm450"), [model.load("cdj2000nxs2"), model.load("cdj2000nxs")])
    mixer, _hub, _link, players = booth_run.parts(lay, b, (41900, 41870, 41860, 41861), "g:1", {0: 7220, 1: 7203, 2: 7204})
    win, drawn = booth_run.window(lay, b, mixer, players, ["py"], str(tmp_path / "b"), 7240)
    assert win.argv[-2:] == ["--booth-line", "7240"]
    assert win.argv[2:5] == ["app.virtual_deck", "--booth", str(tmp_path / "b-window")] and not os.listdir(tmp_path)
    assert [(u["channel"], u["model"]) for u in drawn["units"]] == [(0, "djm450"), (1, "cdj2000nxs2"), (2, "cdj2000nxs")]
    assert [p.env["CDJ_APP_ATTACH"] for p in (mixer, players[1], players[2])] == [u["attach"] for u in drawn["units"]]
    assert "CDJ_PANEL_KEYSOCK" not in players[1].env and "CDJ_PANEL_KEYSOCK" in players[2].env


def test_a_machines_app_goes_to_the_booths_window_when_one_is_named(tmp_path):
    attach = str(tmp_path / "app1")
    env = {"CDJ_APP_ATTACH": attach, "CDJ_APP_GUI_LOGS": "/logs"}
    app = chain.open_app(["py", "x", "app.virtual_deck", "--model", "xdj700"], env)
    assert json.load(open(attach)) == ["--model", "xdj700", "--gui-logs", "/logs"] and app.poll() is None
    app.terminate()
    assert os.listdir(tmp_path) == []


def test_the_window_is_told_how_each_machine_does_and_its_end_ends_the_booth(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch, "say('mixer connected'); play()",
                     {1: "sys.exit(1)", 2: "say('deck 1 connected'); play()"})
    state = tmp_path / "state"
    runner.told = booth_run.Told(str(state))
    runner.window = booth_run.Part("window", [sys.executable, "-c", "import json, time\n"
                                   "def words():\n"
                                   "    try: return json.load(open(%r))['units']\n"
                                   "    except (OSError, ValueError): return {}\n"
                                   "while words().get('2') != 'running': time.sleep(0.02)\n" % str(state)],
                                   {}, str(tmp_path / "window.log"), "")
    assert runner.run() == 0
    assert json.loads(state.read_text())["units"] == {"0": "running", "1": "did not come up", "2": "running"}
    assert (tmp_path / "ended CH 2").exists() and "ended by itself" not in capsys.readouterr().out


def test_the_booths_speed_comes_from_the_hubs_last_lines(tmp_path):
    log = tmp_path / "hub.log"
    assert booth_run.speed(str(log)) is None
    log.write_text("".join("booth hub: %.2f s, %d frames to the DSP, 0 back\n" % (1000 + s, s * 44100 * 0.9)
                           for s in range(30)))
    assert booth_run.speed(str(log)) == 0.9


def test_every_relay_has_a_free_port_of_its_own(home, monkeypatch):
    taken = {7203, 7205, 7220}

    def pick(want):
        return next(p for p in range(want, want + 50) if p not in taken)
    monkeypatch.setattr(booth_run.host, "pick_tcp_port", pick)
    assert booth_run.wires(_booth("deckb", "deckb", None, "solo"), 7202) == {0: 7221, 1: 7204, 2: 7206, 4: 7207}


def test_the_controller_is_a_part_that_knows_every_unit():
    lay, nxs2 = Layout(), model.load("cdj2000nxs2")
    b = booth.Booth(model.load("djm900nxs2"), [nxs2, None, nxs2], controller="roland-dj-202")
    part = booth_run.controller(lay, b, {0: 7220, 1: 7203, 3: 7205}, 7240, ["py"])
    assert [a for a in part.argv if a.count(":") == 3] == [
        "0:djm900nxs2:mx1:7220", "1:cdj2000nxs2:booth11:7203", "3:cdj2000nxs2:booth31:7205"]
    assert part.argv[-2:] == ["--booth-line", "7240"] and part.env["LAUNCHER_STOP_FILE"]
    b.channels[1] = model.load("cdj900")        # keys on a UDP port, no relay
    assert "2:cdj900:booth21:7204" in booth_run.controller(lay, b, {0: 7220, 1: 7203, 2: 7204, 3: 7205}, 7240, ["py"]).argv
    b.controller = booth.NONE
    assert booth_run.controller(lay, b, {}, 7240, ["py"]) is None


def test_a_booth_is_offered_every_controller_that_has_a_mapping(home, tmp_path, capsys):
    s = _setup(tmp_path, "--booth", "--controller", "roland-dj-202")
    assert s._ask_booth_controller(model.load("mix4"), None) == "roland-dj-202"
    assert _setup(tmp_path, "--booth")._ask_booth_controller(model.load("mix4"), None) == booth.NONE


def test_a_controller_that_ends_does_not_end_the_booth(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch, "say('mixer connected'); play()", {1: "say('deck 0 connected'); play()"})
    runner.controller = _part(tmp_path, "Controller", "print('no mapping'); sys.exit(1)")
    thread = _stop_when(tmp_path, runner, lambda: runner.controller is None)
    assert runner.run() == 0
    thread.join()
    out = capsys.readouterr()
    assert "the booth goes on: no mapping" in out.out + out.err


def _part(tmp_path, title, code, up="", alone="./start.sh --model x"):
    """A made-up machine: `code` runs with say() writing a line to the hub's
    log and stop() telling whether it was asked to stop. play() leaves a file
    of its own, as machines that stop together lose lines in a shared one."""
    head = ("import os, sys, time\n"
            "def say(s): open(%r, 'a').write('booth hub: ' + s + '\\n')\n"
            "def stop(): return os.path.exists(os.environ['LAUNCHER_STOP_FILE'])\n"
            "def play():\n"
            "    while not stop(): time.sleep(0.02)\n"
            "    open(%r, 'w').close()\n" % (str(tmp_path / "hub-says.log"), str(tmp_path / ("ended " + title))))
    name = title.replace(" ", "")
    return booth_run.Part(title, [sys.executable, "-c", head + code],
                          {"LAUNCHER_STOP_FILE": str(tmp_path / (name + ".stop"))},
                          str(tmp_path / (name + ".log")), up, alone)


def _runner(tmp_path, monkeypatch, mixer, players, up_s=20):
    hub = _part(tmp_path, "hub", "play()")
    (tmp_path / "hub-says.log").write_text("")
    says = str(tmp_path / "hub-says.log")
    runner = booth_run.Runner(Console(False, False), _part(tmp_path, "MIX", mixer, "mixer connected"), hub, None,
                              {n: _part(tmp_path, "CH %d" % n, code, "deck %d connected" % (n - 1))
                               for n, code in players.items()},
                              str(tmp_path / "stop"), str(tmp_path), up_s, 0.02)
    monkeypatch.setattr(runner, "is_up", lambda part: "booth hub: %s\n" % part.up in open(says).read())
    return runner


def _stop_when(tmp_path, runner, until):
    def wait():
        end = time.monotonic() + 20
        while not until() and time.monotonic() < end:
            time.sleep(0.02)
        open(runner.stop_file, "a").close()
    thread = threading.Thread(target=wait)
    thread.start()
    return thread


def test_a_player_that_does_not_come_up_is_named_and_the_rest_goes_on(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch, "say('mixer connected'); play()",
                     {1: "print('no USB image yet'); sys.exit(1)", 2: "say('deck 1 connected'); play()"})
    thread = _stop_when(tmp_path, runner, lambda: "deck 1" in (tmp_path / "hub-says.log").read_text())
    assert runner.run() == 0
    thread.join()
    out = capsys.readouterr().out
    assert "CH 1   did not come up" in out and "it said:  no USB image yet" in out
    assert "its log:  CH1.log" in out and "alone:    ./start.sh --model x" in out
    assert out.index("MIX    running") < out.index("goes on without CH 1") < out.index("CH 2   running")
    assert not any(p.running for p in [runner.mixer, runner.hub, *runner.players.values()])
    # Windows ends the hub, which has no stop file, without a word.
    told = {"MIX", "CH 2"} if os.name == "nt" else {"MIX", "CH 2", "hub"}
    assert {p.name[len("ended "):] for p in tmp_path.glob("ended *")} >= told


def test_without_the_mixer_no_player_is_started(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch, "sys.exit('no firmware')", {1: "play()"})
    assert runner.run() == 1
    out = capsys.readouterr().out
    assert "it said:  no firmware" in out and "No player was started" in out
    assert runner.players[1].process is None and not runner.hub.running


def test_the_end_of_the_mixer_ends_the_players(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch,
                     "say('mixer connected')\nwhile not os.path.exists(%r): time.sleep(0.02)" % str(tmp_path / "close"),
                     {1: "say('deck 0 connected'); open(%r, 'w').close(); play()" % str(tmp_path / "close")})
    assert runner.run() == 0
    assert (tmp_path / "ended CH 1").exists() and "stopped." in capsys.readouterr().out


def test_a_player_that_stays_silent_is_stopped_and_named(tmp_path, monkeypatch, capsys):
    runner = _runner(tmp_path, monkeypatch, "say('mixer connected'); play()", {1: "play()"}, up_s=5)
    thread = _stop_when(tmp_path, runner, lambda: (tmp_path / "ended CH 1").exists())
    assert runner.run() == 0
    thread.join()
    assert "it runs, but sent no sound" in capsys.readouterr().out


def test_a_player_no_longer_set_up_is_left_out(home, capsys):
    home.discard("solo")
    b = booth_run.leave_out(None, _booth("deckb", "solo"), {}, Console(False, False))
    assert [m and m.id for m in b.channels] == ["deckb", None, None, None]
    assert "./setup.sh --model solo sets it up again" in capsys.readouterr().out
    home.discard("mix4")
    assert booth_run.leave_out(None, _booth("deckb"), {}, Console(False, False)) is None


def _start(tmp_path, monkeypatch, values, *argv):
    lay = Layout()
    lay.conf = str(tmp_path / "cdj.conf")
    conf.save(lay.conf, values)
    monkeypatch.setattr(start, "Layout", lambda: lay)
    return start.main(["--booth"] + list(argv))


def test_start_booth_without_one_or_without_sound_says_so(home, tmp_path, monkeypatch, capsys):
    assert _start(tmp_path, monkeypatch, {}) == 1
    assert "./setup.sh --booth makes one" in capsys.readouterr().err
    unlist("mix4")
    values = _booth("deckb", "deckb").values()
    assert _start(tmp_path, monkeypatch, values) == 1
    assert "makes no sound here yet" in capsys.readouterr().err
    assert _start(tmp_path, monkeypatch, values, "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.index("--model mix4") < out.index("booth_hub") < out.index("--model deckb")
    assert _start(tmp_path, monkeypatch, values, "--model", "deckb") == 2


def test_a_players_sound_setting_does_not_silence_a_booth(home, tmp_path, monkeypatch, capsys):
    """"sound? off" was answered for one player; NOSOUND=1 is of this start, and is said."""
    monkeypatch.delenv("NOSOUND", raising=False)
    values = {**_booth("deckb").values(), "CDJ_AUDIO": "0"}
    assert _start(tmp_path, monkeypatch, values, "--dry-run") == 0
    assert "sound: only from the" in capsys.readouterr().out
    seen = []
    monkeypatch.setattr(start, "_start_deck", lambda lay, player, c, *a, **k: seen.append(c["CDJ_AUDIO"]) or 0)
    monkeypatch.setattr(start, "Layout", lambda: lay)
    lay = Layout()
    lay.conf = str(tmp_path / "cdj.conf")
    for env, want in (({}, "0"), ({"CDJ_BOOTH_SPEAKERS": "7001"}, "1")):
        with monkeypatch.context() as m:
            for k, v in env.items():
                m.setenv(k, v)
            start.main(["--model", "mix4"])
        assert seen.pop() == want
    monkeypatch.setenv("NOSOUND", "1")
    assert _start(tmp_path, monkeypatch, values, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "this booth is silent (NOSOUND=1)" in out and "only from the" not in out


def test_every_player_of_a_booth_has_a_rig_log_of_its_own():
    assert start._rig_log({}) == "rig.log"
    assert [start._rig_log({"CDJ_BOOTH_PLAYER": n}) for n in "12"] == ["booth-ch1-rig.log", "booth-ch2-rig.log"]


def test_the_hub_is_told_the_rate_and_lanes_of_the_mixers_dsp(home, monkeypatch):
    assert booth_run.hub_sound(model.load("mix4")) == []        # a profile that names none
    monkeypatch.undo()
    assert booth_run.hub_sound(model.load("djm900nxs2")) == [
        "--silence", "--rate", "44100", "--dsp-rate", "96000", "--pairs", "4", "--lanes", "2"]


def test_the_hub_turns_trim_only_for_a_mixer_that_does_it_before_its_converters(home, monkeypatch):
    assert booth_run.hub_trims(Layout(), model.load("mix4"), 7220) == []
    monkeypatch.undo()
    assert booth_run.hub_trims(Layout(), model.load("djm450"), 7220) == []        # its DSP does the whole travel
    option, value, *image = booth_run.hub_trims(Layout(), model.load("djm900nxs2"), 7220)
    path, _, port = value.rpartition(":")
    assert (option, port) == ("--trims", "7220") and os.path.isfile(path)
    assert image[0] == "--trim-image" and image[1].endswith("sec4_DJMTOPNdsp.bin")


def test_the_hub_says_who_is_connected_in_the_words_the_start_waits_for(tmp_path):
    dsp = socket.create_server(("127.0.0.1", 0))
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    hub = booth_run.Part("hub", [sys.executable, "-m", "launcher.booth_hub", "--listen", str(port), "--dsp",
                                 str(dsp.getsockname()[1])], {}, str(tmp_path / "hub.log"), "")
    mixer, deck = (booth_run.Part(up, [], {}, "", up) for up in ("mixer connected", "deck 2 connected"))
    runner = booth_run.Runner(Console(False, False), mixer, hub, None, {3: deck}, "")

    def wait(until):
        end = time.monotonic() + 20
        while not until() and time.monotonic() < end:
            time.sleep(0.02)
        return until()
    hub.start()
    try:
        assert wait(lambda: runner.is_up(mixer)) and not runner.is_up(deck)
        with socket.create_connection(("127.0.0.1", port)) as conn:
            conn.sendall(b"CBTH" + bytes((1, 2)) + (44100).to_bytes(2, "little"))
            assert wait(lambda: runner.is_up(deck))
    finally:
        hub.ask_stop()
        hub.process.wait()
        dsp.close()


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a process at once")
def test_the_hub_stops_while_it_still_waits_for_the_mixer(tmp_path):
    hub = booth_run.Part("hub", [sys.executable, "-m", "launcher.booth_hub", "--listen", "0", "--dsp", "1",
                                 "--wait", "300"], {}, str(tmp_path / "hub.log"), "")
    hub.start()
    time.sleep(1)       # its signal handler is in place
    hub.ask_stop()
    try:
        assert hub.process.wait(10) == 0
    finally:
        hub.process.kill()


@pytest.mark.parametrize("code, starts", [(0, True), (start.NO_TOOLS, True), (1, False)])
def test_a_booth_builds_what_is_old_once_before_it_starts(home, tmp_path, monkeypatch, code, starts):
    old, ran = {"mix4": "vm", "deckb": "main"}, []

    def build(argv, env):
        ran.append(argv[-1])
        if not code:
            old.clear() if argv[-1] == "main" else old.pop("mix4")
        return SimpleNamespace(returncode=code)
    monkeypatch.setattr(start, "stale_builds", lambda lay, m, env: {old[m.id]: ["/x"]} if m.id in old else {})
    monkeypatch.setattr(start.subprocess, "run", build)
    monkeypatch.setattr(start.host, "find_bash", lambda: "bash")
    goes_on = []
    monkeypatch.setattr(start, "_app_python", lambda *a: goes_on.append(1))      # None: no window, no start
    assert _start(tmp_path, monkeypatch, _booth("deckb", "deckb", "solo").values()) == 1
    assert bool(goes_on) == starts
    assert ran == (["vm", "main"] if starts else ["vm"])


def test_a_mixer_on_its_own_builds_what_is_old(home, monkeypatch):
    ran = []
    monkeypatch.setattr(start, "stale_builds", lambda lay, m, env: {"vm": ["/x"]})
    monkeypatch.setattr(start.subprocess, "run", lambda argv, env: ran.append(argv[-1]) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(start.host, "find_bash", lambda: "bash")
    mixer = model.load("mix4")
    assert start.rebuild_if_stale(Layout(), mixer, {}, True) and not ran
    assert start.rebuild_if_stale(Layout(), mixer, {"STALE_CHECK": "0"}, False) and not ran
    assert start.rebuild_if_stale(Layout(), mixer, {}, False) and ran == ["vm"]

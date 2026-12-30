# SPDX-License-Identifier: GPL-2.0-or-later
"""The stamp beside an installed DSP module, and what start-up does with it."""

import os
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launcher import deck, dsp_module, host, model, start  # noqa: E402
from launcher.layout import Layout  # noqa: E402


@pytest.fixture
def lay(tmp_path):
    return SimpleNamespace(emu=EMU, jit_cache=str(tmp_path / "c14gen"), packaged=False,
                           extract=str(tmp_path / "extract"), root=str(tmp_path))


def _install(lay, m, **changed):
    folder = os.path.join(lay.jit_cache, m.module_dir)
    os.makedirs(folder)
    with open(os.path.join(folder, "m.so"), "wb"):
        pass
    dsp_module.write(folder, dict(dsp_module.current(lay, m), **changed))
    return folder


def test_the_current_stamp_names_generator_core_firmware_and_player(lay):
    stamp = dsp_module.current(lay, model.load("xdj1000"))
    assert set(stamp) == {"generator", "revision", "abi", "firmware", "model"}
    assert stamp["generator"].isdigit() and stamp["revision"].isdigit() and stamp["abi"].isdigit()
    assert stamp["model"] == "xdj1000" and len(stamp["firmware"]) == 64


def test_a_module_built_from_the_current_code_loads_silently(lay):
    m = model.load("xdj1000")
    _install(lay, m)
    found = dsp_module.check(lay, m)
    assert found.path.endswith("curated-xdj1000" + os.sep + "m.so") and not found.notice


@pytest.mark.parametrize("key", ["generator", "abi", "firmware", "model"])
def test_a_module_built_from_something_else_is_not_loaded(lay, key):
    m = model.load("xdj1000")
    _install(lay, m, **{key: "other"})
    found = dsp_module.check(lay, m)
    assert found.path == "" and key in " ".join(found.notice)


def test_a_module_without_a_stamp_is_not_loaded(lay):
    m = model.load("xdj1000")
    folder = _install(lay, m)
    os.remove(os.path.join(folder, dsp_module.STAMP))
    found = dsp_module.check(lay, m)
    assert found.path == "" and "older generator" in " ".join(found.notice)
    assert not dsp_module.upgrade_due(lay, m)


def test_a_missing_module_says_how_to_build_it(lay):
    found = dsp_module.check(lay, model.load("cdj2000"))
    assert found.path == "" and "./setup.sh --model cdj2000" in " ".join(found.notice)


def test_the_packaged_program_does_not_send_the_user_to_its_own_setup(lay):
    lay.packaged = True
    m = model.load("xdj1000")
    missing = dsp_module.check(lay, m)
    _install(lay, m, generator="0")
    for found in (missing, dsp_module.check(lay, m)):
        assert "CDJ-Emulator setup --model xdj1000" in " ".join(found.notice)


def test_start_up_leaves_a_stale_module_out(lay, capsys):
    m = model.load("xdj1000")
    _install(lay, m, generator="0")
    assert "C66X_JIT" not in deck.dsp_env(lay, m, {})
    assert "not loaded" in capsys.readouterr().out
    assert "C66X_JIT" not in deck.dsp_env(lay, m, {"MODULE": "none"})
    assert capsys.readouterr().out == ""


def test_deck_loads_supplement_after_curated_and_rejects_both_if_stale(lay):
    m = model.load("cdj2000nxs")
    folder = _install(lay, m)
    extra = os.path.join(folder, "m.extra.so")
    open(extra, "wb").close()
    sep = ";" if host.is_windows() else ":"
    assert deck.dsp_env(lay, m, {})["C66X_JIT"] == sep.join(
        host.native(p) for p in [os.path.join(folder, "m.so"), extra])
    dsp_module.write(folder, dict(dsp_module.current(lay, m), generator="0"))
    assert "C66X_JIT" not in deck.dsp_env(lay, m, {})


def test_dsp_stamp_writes_the_stamp_the_check_reads(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_MODEL", "xdj1000")
    assert dsp_module.main([str(tmp_path)]) == 0
    assert dsp_module.differences(str(tmp_path), dsp_module.current(Layout(), model.load("xdj1000"))) == []
    assert dsp_module.differences(str(tmp_path / "nowhere"), {}) is None


def test_the_stamp_follows_the_installed_firmware_image(lay):
    m = model.load()
    official = dsp_module.current(lay, m)["firmware"]
    os.makedirs(lay.extract)
    with open(os.path.join(lay.extract, "main_unpacked.bin"), "wb") as f:
        f.write(b"a modded kernel")
    assert dsp_module.current(lay, m)["firmware"] != official


def _without_revision(folder):
    path = os.path.join(folder, dsp_module.STAMP)
    with open(path, encoding="utf-8") as f:
        lines = [line for line in f if not line.startswith("revision=")]
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def test_a_module_of_an_older_revision_loads_silently_and_is_due_an_upgrade(lay):
    m = model.load("xdj1000")
    assert not dsp_module.upgrade_due(lay, m)
    folder = _install(lay, m)
    assert not dsp_module.upgrade_due(lay, m)
    _without_revision(folder)
    found = dsp_module.check(lay, m)
    assert found.path and not found.notice
    assert dsp_module.upgrade_due(lay, m)


def test_no_upgrade_is_offered_for_a_module_that_is_not_loaded(lay):
    m = model.load("xdj1000")
    folder = _install(lay, m, generator="0")
    _without_revision(folder)
    assert not dsp_module.upgrade_due(lay, m)


def test_a_declined_upgrade_is_not_offered_again_until_the_next_revision(lay):
    m = model.load("xdj1000")
    _without_revision(_install(lay, m))
    dsp_module.decline_upgrade(lay, m)
    assert not dsp_module.upgrade_due(lay, m)
    with open(os.path.join(lay.jit_cache, m.module_dir, dsp_module.DECLINED), "w") as f:
        f.write("0\n")
    assert dsp_module.upgrade_due(lay, m)


@pytest.fixture
def old_module(lay, monkeypatch):
    m = model.load("xdj1000")
    _without_revision(_install(lay, m))
    ran = []
    # On macOS it asks sysctl, which would count as a program start-up ran.
    monkeypatch.setattr(host, "free_memory_mb", lambda: 16000)
    monkeypatch.setattr(start.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or SimpleNamespace(returncode=0))
    return lay, m, ran


def _ask(monkeypatch, answer, tty=True):
    monkeypatch.setattr(start, "stdin_is_tty", lambda: tty)
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)


def test_start_up_builds_the_faster_module_on_yes(old_module, monkeypatch):
    lay, m, ran = old_module
    _ask(monkeypatch, "y")
    start._offer_faster_module(lay, m, {}, False)
    assert len(ran) == 1 and ran[0][-2:] == ["run", "dsp_build"]


def test_start_up_remembers_a_no(old_module, monkeypatch):
    lay, m, ran = old_module
    _ask(monkeypatch, "")
    start._offer_faster_module(lay, m, {}, False)
    assert not ran and not dsp_module.upgrade_due(lay, m)


@pytest.mark.parametrize("env, tty, dry", [({}, False, False), ({}, True, True), ({"MODULE": "none"}, True, False),
                                           ({"C66X_JIT": "x"}, True, False)])
def test_start_up_never_asks_without_a_terminal_or_a_module_to_replace(old_module, monkeypatch, env, tty, dry):
    lay, m, ran = old_module
    _ask(monkeypatch, "y", tty)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    start._offer_faster_module(lay, m, env, dry)
    assert not ran and dsp_module.upgrade_due(lay, m)


def _mixer(lay, player="xdjaz", **changed):
    """An installed mixer module of an all-in-one player beside its mixer program."""
    from launcher import mixer_dsp
    m = model.load(player)
    image = dsp_module.mixer_image(lay, m)
    os.makedirs(os.path.dirname(image))
    with open(image, "wb") as f:
        f.write(b"mixer program")
    folder = os.path.join(lay.jit_cache, m.mixer_module_dir)
    os.makedirs(folder)
    with open(os.path.join(folder, "m.so"), "wb"):
        pass
    dsp_module.write(folder, dict(dsp_module.mixer_current(lay, m), **changed))
    return m, mixer_dsp


def test_the_mixer_recipe_is_the_models_data():
    m = model.load("xdjaz")
    args = m.mixer_dsp_gen_args.split()
    assert m.mixer_module_dir == "curated-xdjaz-mixer"
    for option, value in (("--loops", "400"), ("--roots", "0"), ("--kernels", "0")):
        assert args[args.index(option) + 1] == value
    assert not model.load("xdj1000").mixer_dsp_gen_args


def test_the_xz_mixer_has_the_az_recipe_and_its_own_module_folder():
    xz, az = model.load("xdjxz"), model.load("xdjaz")
    assert xz.mixer_module_dir == "curated-xdjxz-mixer"
    assert xz.mixer_dsp_gen_args + " --loop-ends" == az.mixer_dsp_gen_args


def test_the_mixer_stamp_names_the_mixer_program_not_main(lay):
    m, _ = _mixer(lay)
    stamp = dsp_module.mixer_current(lay, m)
    assert stamp["firmware"] == dsp_module.firmware.sha256(dsp_module.mixer_image(lay, m))
    assert stamp["model"] == "xdjaz"


@pytest.mark.parametrize("player", ["xdjaz", "xdjxz"])
def test_an_installed_mixer_module_is_found_and_runs_the_runner(lay, player):
    m, mixer_dsp = _mixer(lay, player)
    path = dsp_module.mixer_module(lay, m)
    assert path.endswith("curated-%s-mixer%sm.so" % (player, os.sep))
    assert mixer_dsp.runner_env(lay, m, {})["C66X_JIT"] == host.native(path)


@pytest.mark.parametrize("key", ["generator", "abi", "firmware"])
def test_a_mixer_module_of_another_build_is_not_loaded(lay, key):
    m, mixer_dsp = _mixer(lay, **{key: "other"})
    assert dsp_module.mixer_module(lay, m) == ""
    assert "C66X_JIT" not in mixer_dsp.runner_env(lay, m, {})


@pytest.mark.parametrize("player, stamped, outdated", [("xdjaz", None, True), ("xdjaz", "0", True), ("xdjaz", "1", False),
                                                       ("xdjxz", None, False), ("opusquad", None, True),
                                                       # made before their waiting loop ran natively: half the speed
                                                       ("djm450", "1", True), ("djm450", "2", False),
                                                       ("djm750mk2", "1", True), ("djm750mk2", "2", False)])
def test_a_mixer_module_of_an_older_recipe_loads_and_is_built_again(lay, monkeypatch, capsys, player, stamped, outdated):
    m, mixer_dsp = _mixer(lay, player)
    folder = os.path.join(lay.jit_cache, m.mixer_module_dir)
    stamp = {k: v for k, v in dsp_module.mixer_current(lay, m).items() if k != "recipe"}
    dsp_module.write(folder, dict(stamp, recipe=stamped) if stamped else stamp)
    monkeypatch.setattr(mixer_dsp, "runner_path", lambda env: "c6747run")
    env = {}
    mixer_dsp.settle(lay, m, env)
    assert env["CDJ_MIXER_DSP"] == "1" and dsp_module.mixer_module(lay, m)
    assert ("older recipe" in capsys.readouterr().out) == outdated
    dsp_module.write(folder, dsp_module.mixer_current(lay, m))
    mixer_dsp.settle(lay, m, {})
    assert not capsys.readouterr().out


def test_a_named_module_and_a_profile_run_override_the_installed_one(lay):
    m, mixer_dsp = _mixer(lay)
    assert mixer_dsp.runner_env(lay, m, {"C66X_JIT": "mine.so"})["C66X_JIT"] == "mine.so"
    profiling = mixer_dsp.runner_env(lay, m, {"CDJ_MIXER_DSP_PROFILE": "prof", "C66X_JIT": "mine.so"})
    assert "C66X_JIT" not in profiling and profiling["C66X_JIT_PROFILE"] == host.native("prof")


@pytest.mark.parametrize("player", ["djm450", "djm750mk2"])
def test_a_dsp_the_board_loads_from_its_flash_has_its_module_by_that_image(lay, player):
    """The one file setup unpacks for these mixers has the DSP's program too."""
    m, mixer_dsp = _mixer(lay, player)
    assert os.listdir(model.extract_dir(lay, m)) == [name.split("/")[-1] for name, _sha in m.expected] == ["flash.bin"]
    path = dsp_module.mixer_module(lay, m)
    assert path and mixer_dsp.board_env(lay, m, "dsp", {"CDJ_BOOTH_DSP": "41870"})["C66X_JIT"] == host.native(path)


@pytest.mark.parametrize("player", model.list_models())
def test_every_model_names_its_dsp_program_or_has_no_module(lay, player):
    """Each row of a DSP has a file of the board, and a module built for it has a name; never the - of the row itself."""
    m = model.load(player)
    images = dict(m.main_images).values()
    for row in m.dsps:
        assert os.path.basename(dsp_module._board_image(lay, m, row)) in images
    image = os.path.basename(dsp_module.mixer_image(lay, m))
    assert image != "-"
    if m.mixer_dsp_gen_args:
        assert image and m.mixer_module_dir.startswith("curated-%s-" % player)
    else:
        assert dsp_module.mixer_module(lay, m) == ""


def test_a_model_without_a_recipe_has_no_mixer_module(lay):
    m = model.load("xdj1000")
    assert dsp_module.mixer_image(lay, m) == "" and dsp_module.mixer_module(lay, m) == ""


@pytest.fixture
def simple_mix(lay, monkeypatch):
    """A start of the XDJ-AZ that settle() has put on the simple mix, on a PC
    that can build (`can`), with no player running."""
    from launcher import chain, mixer_dsp
    ran, can = [], [True]

    def run(cmd, **kw):
        ran.append(cmd)
        return SimpleNamespace(returncode=0 if can[0] else 1)

    def settle(lay, m, env):
        env["CDJ_MIXER_DSP"] = "1"

    monkeypatch.setattr(host, "free_memory_mb", lambda: 16000)
    monkeypatch.setattr(start.subprocess, "run", run)
    monkeypatch.setattr(chain, "running_qemus", dict)
    monkeypatch.setattr(mixer_dsp, "settle", settle)
    env = {"CDJ_MIXER_DSP": "0", mixer_dsp.TOLD: "1"}
    lay.conf = os.path.join(lay.root, "cdj.conf")
    return lay, model.load("xdjaz"), env, ran, can


def test_an_all_in_one_without_its_mixer_module_builds_it_on_yes_and_runs_it(simple_mix, monkeypatch):
    lay, m, env, ran, _can = simple_mix
    _ask(monkeypatch, "y")
    start._offer_mixer_module(lay, m, env, False)
    assert [c[-3:] for c in ran] == [["dsp_build", "--mixer", "--preflight"], ["run", "dsp_build", "--mixer"]]
    assert env == {"CDJ_MIXER_DSP": "1"}


@pytest.mark.parametrize("answer", ["", "n"])
def test_the_mixer_module_is_not_built_unless_the_user_says_yes(simple_mix, monkeypatch, answer):
    lay, m, env, ran, _can = simple_mix
    _ask(monkeypatch, answer)
    start._offer_mixer_module(lay, m, env, False)
    assert len(ran) == 1 and env["CDJ_MIXER_DSP"] == "0"


@pytest.mark.parametrize("tty, dry, can_build, told", [(False, False, True, True), (True, True, True, True),
                                                       (True, False, False, True), (True, False, True, False)])
def test_no_mixer_module_is_offered_where_nobody_can_answer_or_build(simple_mix, monkeypatch, tty, dry, can_build, told):
    from launcher import mixer_dsp
    lay, m, env, ran, can = simple_mix
    can[0] = can_build
    if not told:
        del env[mixer_dsp.TOLD]
    _ask(monkeypatch, "y", tty)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    start._offer_mixer_module(lay, m, env, dry)
    assert not any(c[-1] == "--mixer" for c in ran)


def test_never_is_remembered_for_that_player_alone(simple_mix, monkeypatch):
    from launcher import conf, mixer_dsp
    lay, m, env, ran, _can = simple_mix
    conf.save(lay.conf, {"CDJ_MODEL": "xdjaz", "CDJ_APP": "1"})
    asked = []
    monkeypatch.setattr(start, "stdin_is_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "Never")
    start._offer_mixer_module(lay, m, env, False)
    assert "[y/N/never]" in asked[0] and dsp_module.build_command(lay, m) in asked[0]
    assert not any(c[-1] == "--mixer" for c in ran) and env["CDJ_MIXER_DSP"] == "0"
    start._offer_mixer_module(lay, m, env, False)
    assert len(asked) == 1
    values = conf.load(lay.conf)
    assert values[start.NEVER_ASK_DSP] == "xdjaz" and values["CDJ_APP"] == "1" and values["CDJ_MODEL"] == "xdjaz"
    start._offer_mixer_module(lay, model.load("opusquad"), {"CDJ_MIXER_DSP": "0", mixer_dsp.TOLD: "1"}, False)
    assert len(asked) == 2
    assert conf.load(lay.conf)[start.NEVER_ASK_DSP] == "xdjaz opusquad"


def test_a_board_given_its_images_is_stamped_with_the_dsps_own(lay, tmp_path, monkeypatch):
    m = model.load("rmxignite")
    assert dsp_module.current(lay, m)["firmware"] == dict(m.expected)["extract/sec2_EK104dsp.bin"]
    folder = tmp_path / "images"
    folder.mkdir()
    (folder / "sec2_EK104dsp.bin").write_bytes(b"another")
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(folder))
    assert dsp_module.current(lay, m)["firmware"] != dict(m.expected)["extract/sec2_EK104dsp.bin"]

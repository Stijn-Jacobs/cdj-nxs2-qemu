# SPDX-License-Identifier: GPL-2.0-or-later
"""What each player supports (MODEL_SUPPORTS / MODEL_UNSUPPORTED over
model.FEATURES): every profile decides every feature, a supported feature has
what it needs, the README and the platforms page name every player, and start
says once, on every launch path, which option it leaves out."""

import os
import re
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)
sys.path.insert(0, os.path.join(EMU, "midi"))

from helpers import profile_path  # noqa: E402
from launcher import host, model, start, units, vm  # noqa: E402

MODELS = model.list_models()


def _read(rel):
    with open(os.path.join(EMU, rel), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("mid", MODELS)
def test_every_profile_decides_every_feature(mid):
    assert model.load(mid).undecided == []


@pytest.mark.parametrize("field", ["MODEL_SUPPORTS=\"app app\"", "MODEL_SUPPORTS=app\nMODEL_UNSUPPORTED=app",
                                   "MODEL_SUPPORTS=apps"])
def test_a_feature_decided_twice_or_misspelt_is_refused(tmp_path, monkeypatch, field):
    text = _read("players/xdj1000/model.conf")
    text = re.sub(r"^MODEL_(UN)?SUPPORTS=.*$", "", text, flags=re.M)
    profile_path(tmp_path, "twice").write_text(text + field + "\n", encoding="utf-8")
    monkeypatch.setattr(model, "emu_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError):
        model.load("twice")


def test_a_state_that_is_not_one_is_refused(tmp_path, monkeypatch):
    profile_path(tmp_path, "odd").write_text(_read("players/cdj3000/model.conf") + "MODEL_STATE=done\n", encoding="utf-8")
    monkeypatch.setattr(model, "emu_dir", lambda: str(tmp_path))
    with pytest.raises(model.ModelError, match="MODEL_STATE"):
        model.load("odd")


def test_a_linux_profile_overrides_its_familys_decision():
    assert model.load("xdjaz").supports("midi") and not model.load("djs1000").supports("midi")


@pytest.mark.parametrize("mid", MODELS)
def test_the_app_has_a_face_for_every_player_that_supports_it(mid):
    m = model.load(mid)
    if m.supports("app") and not m.is_rig:
        assert os.path.isfile(os.path.join(units.folder(m.app_face), "face.json")), mid


@pytest.mark.parametrize("mid", MODELS)
def test_a_controller_has_a_mapping_and_actions_for_every_player_that_supports_it(mid):
    import cdj_actions
    import profiles

    m = model.load(mid)
    if not m.supports("midi"):
        return
    if m.is_rig:
        assert os.path.isfile(os.path.join(EMU, "midi", "mappings", "roland-dj-202.json"))
    elif m.kind == "player":            # by the names of the actions, on its own or in a booth
        assert cdj_actions.actions_of(mid) is not cdj_actions.ACTIONS, mid
    else:
        assert profiles.mapping_for("roland-dj-202", mid), mid
        assert cdj_actions.player_actions(mid) is not None, mid


def _supported_players_rows():
    """The README's table of players: name, state, firmware, key file."""
    text = _read("README.md")
    table = text[text.index("## Supported players"):text.index("<!-- feature-matrix:start -->")]
    rows = [[c.strip() for c in line.split("|")[1:-1]] for line in table.splitlines() if line.startswith("| ")]
    return {cells[0].replace(" (the default)", ""): cells for cells in rows if cells[2] and cells[0] != "player"}


@pytest.mark.parametrize("mid", MODELS)
def test_the_readme_and_the_platforms_page_name_every_player(mid):
    m = model.load(mid)
    rows = _supported_players_rows()
    if not m.listed:
        assert m.title not in rows, mid
        return
    assert m.title in rows, mid
    name, state, firmware, key = rows[m.title]
    assert re.sub(r"<[^>]+>", "", state).strip().lower() == m.state, mid
    assert firmware == m.fw_version, mid
    assert (key == "needed") == (m.key != "none"), mid
    assert ("the default" in name) == (mid == model.DEFAULT), mid
    family_rows = [line for line in _read("docs/platforms.md").splitlines() if line.startswith("| [")]
    assert any(re.search(r"[|,;]\s*%s\s*[|,;]" % re.escape(m.title), row) for row in family_rows), mid


def test_the_readme_lists_no_player_twice_and_none_without_a_profile():
    titles = [model.load(mid).title for mid in MODELS]
    rows = _supported_players_rows()
    assert sorted(rows) == sorted(t for t, mid in zip(titles, MODELS) if model.load(mid).listed)


# How a start asks for each feature: start's flags, cdj.conf lines, environment.
ASK = {
    "two_decks": ([], "CDJ_DECKS=2\n", {}),
    "djlink": ([], "CDJ_DJLINK=1\n", {}),
    "app": (["--app"], "", {}),
    "web": (["--web"], "", {}),
    "service": (["--service"], "", {}),
    "net": (["--net"], "", {}),
    "midi": ([], "CDJ_CONTROLLER=roland-dj-202\n", {}),
    "headphones": (["--headphones", "DDJ-400"], "", {}),
    "snapshot": ([], "", {"SNAPSHOT": "idle"}),
    "stick_image": ([], "", {"MEDIA_IMG_SRC": "other.img"}),
    "stick_folder": ([], "", {"MEDIA_MODE": "rw"}),
    "prio": ([], "", {"PRIO": "High"}),
}


def test_every_feature_has_a_way_to_ask_for_it():
    assert set(ASK) == set(model.FEATURES)


def _start(tmp_path, monkeypatch, mid, feature):
    """start.main for `mid` asked for `feature`, every launch path stubbed:
    (its output, the path it took)."""
    from types import SimpleNamespace

    from launcher import setup

    flags, conf_text, env = ASK[feature]
    (tmp_path / "cdj.conf").write_text("CDJ_MODEL=%s\n%s" % (mid, conf_text))
    lay = SimpleNamespace(conf=str(tmp_path / "cdj.conf"), emu=EMU, root=str(tmp_path), packaged=False,
                          jit_cache=str(tmp_path), logs=str(tmp_path), tmp=str(tmp_path), extract=str(tmp_path / "extract"),
                          usb_image=str(tmp_path / "usb.img"), scripts=os.path.join(EMU, "scripts"))
    monkeypatch.setattr(start, "Layout", lambda: lay)
    for knob in ("SERVICE", "SNAPSHOT", "MEDIA_IMG_SRC", "MEDIA_MODE", "PRIO", "CDJ_MODEL"):
        monkeypatch.delenv(knob, raising=False)
    for knob, value in env.items():
        monkeypatch.setenv(knob, value)
    monkeypatch.setattr(setup, "gaps", lambda lay, m, env: {})
    monkeypatch.setattr(start, "_rebuild_if_stale", lambda *a, **k: True)
    monkeypatch.setattr(start, "_app_python", lambda *a, **k: [sys.executable])
    monkeypatch.setattr(start, "_midi_python", lambda *a: [sys.executable])
    taken = []
    monkeypatch.setattr(start.vm, "start",
                        lambda m, env, dry, bridge=None, app=(), net=False: taken.append(("vm", dict(env, net=net))) or 0)
    monkeypatch.setattr(start, "_start_deck",
                        lambda lay, player, c, dry, app=False: taken.append(("deck", dict(os.environ, **c))) or 0)
    assert start.main(["--model", mid, "--dry-run"] + flags) == 0
    return taken


@pytest.mark.parametrize("mid, feature", [(mid, f) for mid in MODELS for f in model.FEATURES])
def test_start_says_once_which_option_the_player_does_not_support(tmp_path, monkeypatch, capsys, mid, feature):
    m = model.load(mid)
    taken = _start(tmp_path, monkeypatch, mid, feature)
    line = "%s is not supported on the %s" % (model.FEATURES[feature], m.title)
    out = capsys.readouterr().out
    assert out.count(line) == (0 if m.supports(feature) else 1)
    if not m.supports(feature):
        for knob in ASK[feature][2]:
            assert knob not in os.environ
        if taken:
            _path, env = taken[0]
            assert env.get("CDJ_DECKS", "1") == "1" and env.get("CDJ_DJLINK", "0") != "1"


def test_net_gives_only_an_rk3399_player_its_network_card(tmp_path, monkeypatch):
    assert _start(tmp_path, monkeypatch, "xdjaz", "net")[0][1]["net"] is True
    assert _start(tmp_path, monkeypatch, "xdjxz", "net")[0][1]["net"] is False


def test_a_linux_player_boots_the_stick_media_img_src_names(monkeypatch, tmp_path):
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"),
                         "logs": str(tmp_path), "emu": EMU})()
    env = {"VM_QEMU": "qemu-system-aarch64", "NOSOUND": "1", "GUI_DISPLAY": "none"}
    argv, _env = vm.command(lay, model.load("xdjaz"), dict(env, MEDIA_IMG_SRC=str(tmp_path / "other.img")))
    assert any("other.img" in a and "snapshot=on" in a for a in argv)
    argv, _env = vm.command(lay, model.load("xdjaz"), env)
    assert any("usb.img" in a and "snapshot=on" in a for a in argv)
    second = dict(env, MEDIA_IMG_SRC2=str(tmp_path / "second.img"))
    argv, _env = vm.command(lay, model.load("xdjrx"), second)
    assert [a for a in argv if a.startswith("file=")][2].endswith("second.img,format=raw,if=virtio,id=stick2,snapshot=on")
    argv, _env = vm.command(lay, model.load("djs1000"), second)
    assert not any("second.img" in a for a in argv)


def test_the_32_bit_players_run_under_tcg_on_apple_silicon(monkeypatch):
    monkeypatch.setattr(host, "kind", lambda: host.MACOS)
    monkeypatch.setattr(vm.platform, "machine", lambda: "arm64")
    assert vm.accel("arm")[:2] == ["-accel", "tcg,thread=multi"]

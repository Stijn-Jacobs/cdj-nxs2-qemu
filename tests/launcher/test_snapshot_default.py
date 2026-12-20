"""The saved start every launch uses by default: when it is taken, what keys it
and when an old one is dropped (launcher/snapshot.py)."""
import os
import time
from types import SimpleNamespace

import pytest

from launcher import snapshot


def player(**kw):
    values = dict(id="xdj1000", title="XDJ-1000", launch="deck", idle_s="45", load_steps="wait 1", snapshot=True,
                  supports=lambda feature: True, snapshot_default=True)
    values.update(kw)
    return SimpleNamespace(**values)


def test_a_start_is_from_the_ready_screen_unless_it_is_asked_to_boot_cold():
    env = {}
    assert snapshot.default_point(env, player()) == "idle" and env["SNAPSHOT"] == "idle"
    env = {"SNAPSHOT": "loaded"}
    assert snapshot.default_point(env, player()) == "loaded"
    for cold in ({"CDJ_COLD": "1"}, {"SNAPSHOT": "none"}, {"SNAPSHOT": "off", "CDJ_COLD": "0"}):
        assert snapshot.default_point(cold, player()) == "" and cold["SNAPSHOT"] == ""


def test_a_start_that_taps_the_boot_is_not_restored_unless_it_asks_to_be():
    env = {"CDJ_FWTRACE": "0x08000000"}
    assert snapshot.default_point(env, player()) == "" and not env.get("SNAPSHOT")
    env["SNAPSHOT"] = "idle"
    assert snapshot.default_point(env, player()) == "idle"


@pytest.mark.parametrize("kw, env, reason", [
    ({"supports": lambda feature: False}, {}, "no saved start"),
    ({"snapshot": False}, {}, "no saved start"),
    ({"load_steps": ""}, {}, "MODEL_LOAD_STEPS"),
    ({"launch": "vm", "idle_s": ""}, {}, "MODEL_IDLE_S"),
    ({"launch": "rig"}, {}, "faster cold"),
    ({"snapshot_default": False}, {}, "unless asked"),
    ({}, {"MEDIA_MODE": "fat"}, "folder"),
])
def test_a_player_that_cannot_save_boots_as_it_did(kw, env, reason):
    assert reason in snapshot.cannot_save(player(**kw), env)
    assert snapshot.default_point(env, player(**kw)) == "" and not env.get("SNAPSHOT")


def test_a_vm_player_needs_no_load_steps_for_its_ready_screen():
    assert snapshot.cannot_save(player(launch="vm", load_steps=""), {}) == ""


def test_the_knobs_that_shape_the_guest_are_in_the_key_and_the_host_side_ones_are_not():
    base = {"CDJ_DSP_AUDIO": "1:3000:150:450", "C66X_JIT": "1", "HOME": "/x"}
    host_side = dict(base, CDJ_PANEL_KEYSOCK="40124", CDJ_MCU_PORT="1", CDJ_SERIAL_LOG="/a.log",
                     CDJ_APP_LOG="/b", CDJ_ETHER_MAC="02:00", CDJ_REPORT="1")
    assert snapshot.knobs(host_side) == snapshot.knobs(base) == "C66X_JIT=1 CDJ_DSP_AUDIO=1:3000:150:450"
    assert snapshot.knobs(dict(base, CDJ_C6747_IDLE="1")) != snapshot.knobs(base)


def test_the_wav_file_a_run_writes_is_not_part_of_its_sound_device():
    assert (snapshot.machine_audio("wav,id=a,path=/run1/audio.wav,model=x")
            == snapshot.machine_audio("wav,id=a,path=/run2/audio.wav,model=x") == "wav,model=x")


def test_a_point_is_stale_once_its_build_image_or_knobs_change(tmp_path):
    qemu, image = tmp_path / "qemu", tmp_path / "main.bin"
    qemu.write_bytes(b"build 1")
    image.write_bytes(b"firmware")
    files = [str(qemu), str(image)]
    there = snapshot.root(str(tmp_path), files, "knobs a")
    assert snapshot.root(str(tmp_path), files, "knobs a") == there
    assert snapshot.root(str(tmp_path), files, "knobs b") != there
    qemu.write_bytes(b"build 2")
    os.utime(qemu, (2, 2))  # same size: a fast rewrite can land in the same clock tick
    assert snapshot.root(str(tmp_path), files, "knobs a") != there
    qemu.write_bytes(b"build 1")
    os.utime(qemu, (1, 1))
    assert snapshot.root(str(tmp_path), files, "knobs a") == there


def test_an_unchanged_file_is_read_once(tmp_path, monkeypatch):
    stick = tmp_path / "stick.img"
    stick.write_bytes(b"x" * 4096)
    snapshot.root(str(tmp_path), [str(stick)])
    reads = []
    real = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: (reads.append(str(p)), real(p, *a, **k))[1])
    snapshot.root(str(tmp_path), [str(stick)])
    assert str(stick) not in reads


def make_root(cache, name, owner, age_s):
    folder = cache / name
    folder.mkdir(parents=True)
    mark = folder / "owner"
    mark.write_text(owner + "\n")
    t = time.time() - age_s
    os.utime(mark, (t, t))
    return folder


def test_claiming_a_start_drops_the_player_s_older_ones_and_nobody_else_s(tmp_path):
    cache = tmp_path / "cdj-snap"
    for n in range(5):
        make_root(cache, "m%d" % n, "xdj1000", 3600 * (n + 1))
    other = make_root(cache, "o", "cdj850", 99999)
    unowned = cache / "u"
    unowned.mkdir()
    new = cache / "new"
    assert snapshot.claim(str(new), "xdj1000") == 3
    assert new.exists() and other.exists() and unowned.exists()
    left = [p.name for p in cache.iterdir() if (p / "owner").exists() and (p / "owner").read_text().strip() == "xdj1000"]
    assert sorted(left) == ["m0", "m1", "new"]


def test_a_start_a_run_may_still_be_reading_is_not_dropped(tmp_path):
    cache = tmp_path / "cdj-snap"
    fresh = [make_root(cache, "f%d" % n, "xdj1000", n) for n in range(5)]
    assert snapshot.claim(str(cache / "new"), "xdj1000") == 0
    assert all(p.exists() for p in fresh)


def test_the_ready_screen_is_waited_for_only_where_the_player_draws_one():
    assert snapshot.ready_spec("xdj1000") == "xdj1000"
    assert snapshot.ready_spec("cdj2000nxs2") == ""

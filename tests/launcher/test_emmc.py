# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/emmc.py: a Linux player's own memory, raw or qcow2 by what the disk keeps."""
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from launcher import emmc, host, model, vm


@pytest.fixture
def player(tmp_path):
    lay, m = SimpleNamespace(extract=str(tmp_path), root=str(tmp_path)), model.load("xdjrx3")
    os.makedirs(model.extract_dir(lay, m), exist_ok=True)
    return lay, m


@pytest.mark.parametrize("sparse, form, cache", [(True, "raw", "unsafe"), (False, "qcow2", "writeback")])
def test_the_image_is_qcow2_only_where_the_disk_keeps_no_sparse_files(player, monkeypatch, sparse, form, cache):
    monkeypatch.setattr(host, "keeps_sparse", lambda folder: sparse)
    image = emmc.path(*player)
    told_before = emmc.form(image), emmc.cache(image)
    emmc.make(*player)
    assert told_before == (emmc.form(image), emmc.cache(image)) == (form, cache)
    assert host.disk_use(image) < 1 << 20 and os.listdir(os.path.dirname(image)) == ["emmc.img"]


def test_an_image_that_exists_is_used_as_what_it_is(player, monkeypatch):
    image = emmc.path(*player)
    for sparse, made, form in ((True, emmc.blank_qcow2(16 << 30), "qcow2"), (False, bytes(4096), "raw")):
        monkeypatch.setattr(host, "keeps_sparse", lambda folder, sparse=sparse: sparse)
        with open(image, "wb") as f:
            f.write(made)
        emmc.make(*player)
        assert emmc.form(image) == form and os.path.getsize(image) == len(made)


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="needs qemu-img")
@pytest.mark.parametrize("size", [1 << 20, 16 << 30, 100 << 30])
def test_qemu_finds_nothing_wrong_with_a_blank_image(tmp_path, size):
    image = tmp_path / "emmc.img"
    image.write_bytes(emmc.blank_qcow2(size))
    subprocess.run(["qemu-img", "check", "-f", "qcow2", str(image)], check=True, capture_output=True)
    subprocess.run(["qemu-img", "resize", "-f", "qcow2", str(image), "+1G"], check=True, capture_output=True)
    said = subprocess.run(["qemu-img", "info", "--output=json", str(image)], check=True, capture_output=True, text=True)
    assert json.loads(said.stdout)["virtual-size"] == size + (1 << 30)


def test_the_player_is_started_on_the_image_in_its_format(player, monkeypatch, tmp_path):
    lay, m = player
    monkeypatch.setattr(host, "keeps_sparse", lambda folder: False)
    monkeypatch.setattr(vm, "qemu_binary", lambda *a: "qemu")
    monkeypatch.setattr(vm, "kernel", lambda *a: "Image")
    lay.usb_image, lay.logs, lay.packaged = str(tmp_path / "stick.img"), str(tmp_path), True
    lay.emu = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    argv, _env = vm.command(lay, m, {"GUI_DISPLAY": "none", "NOSOUND": "1"})
    drive = argv[vm._drive_at(argv, "emmc")]
    assert "emmc.img,format=qcow2," in drive and drive.endswith(",cache=writeback")

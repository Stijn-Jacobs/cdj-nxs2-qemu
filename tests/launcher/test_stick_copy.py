# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/stick_copy.py: what a player writes to its sticks is kept in copies."""
import os
import shutil
import subprocess
import time
import types

import pytest

from launcher import blank_stick, host, model, mods, snapshot, stick_copy, stick_tracks, vm
from launcher.layout import Layout


@pytest.fixture
def lay(tmp_path):
    return types.SimpleNamespace(data=str(tmp_path / "data"), usb_image=str(tmp_path / "one.img"))


def written(path, data):
    time.sleep(0.05)        # longer than a tick of the file system's clock
    with open(path, "r+b") as f:
        f.write(data)


def test_only_a_copy_the_player_wrote_to_stays(lay, tmp_path, capsys):
    for name in ("one.img", "two.img"):
        (tmp_path / name).write_bytes(b"as it was")
    copies = stick_copy.Copies(lay, "show1")
    first, second = copies.add(str(tmp_path / "one.img")), copies.add(str(tmp_path / "two.img"))
    copies.make()
    written(second, b"recorded!")
    copies.close()
    assert not os.path.exists(first) and open(second, "rb").read() == b"recorded!"
    assert (tmp_path / "two.img").read_bytes() == b"as it was"
    assert os.path.basename(second) in capsys.readouterr().out


def test_a_folder_is_copied_whole(lay, tmp_path):
    (tmp_path / "stick" / "Contents").mkdir(parents=True)
    (tmp_path / "stick" / "Contents" / "a.wav").write_bytes(b"a")
    copies = stick_copy.Copies(lay, "show1")
    copy = copies.add(str(tmp_path / "stick"))
    copies.make()
    copies.close()
    assert open(os.path.join(copy, "Contents", "a.wav"), "rb").read() == b"a"


def test_a_disk_without_room_is_said_before_anything_is_copied(lay, tmp_path, monkeypatch):
    (tmp_path / "one.img").write_bytes(b"x")
    monkeypatch.setattr(stick_copy.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=0))
    copies = stick_copy.Copies(lay, "show1")
    copy = copies.add(str(tmp_path / "one.img"))
    with pytest.raises(SystemExit, match="MEDIA_COPY=0"):
        copies.make()
    assert not os.path.exists(copy)


def test_a_linux_player_gets_copies_of_both_sticks(lay, tmp_path):
    for name in ("one.img", "two.img"):
        (tmp_path / name).write_bytes(b"x")
    env = {"MEDIA_COPY": "keep", "MEDIA_IMG_SRC2": str(tmp_path / "two.img")}
    m = model.load("xdjrx3")
    argv = ["qemu", "-drive", vm._drive(lay.usb_image, "stick", "raw", ",snapshot=on")] + vm.second_stick(m, env)
    kept = vm.keep_sticks(lay, m, argv, env)
    drives = [a for a in argv if a.startswith("file=")]
    assert not any("snapshot=on" in a for a in drives)
    assert [",id=stick" in drives[0], ",id=stick2" in drives[1]] == [True, True]
    assert ["usb1" in drives[0], "usb2" in drives[1]] == [True, True] and len(kept.made) == 2
    assert vm.keep_sticks(lay, m, argv, {}) is None


def test_a_player_that_records_to_an_empty_port_gets_a_blank_stick_there(lay, tmp_path):
    (tmp_path / "one.img").write_bytes(b"x")
    m = model.load("xdjrx3")
    argv = ["-drive", vm._drive(lay.usb_image, "stick", "raw", ",snapshot=on"), "-audio", "none"]
    kept = vm.keep_sticks(lay, m, argv, {"MEDIA_COPY": "keep"})
    assert [a.split(",id=")[-1].split(",")[0] for a in argv if a.startswith("file=")] == ["stick", "stick2"]
    assert argv[-2:] == ["-audio", "none"] and all("werror=report" in argv[n] for n in (1, 3))
    blank = kept.made[1][0]
    assert os.path.getsize(blank) == blank_stick.SIZE and host.disk_use(blank) < 4 << 20
    kept.close()
    assert not os.path.exists(blank)


def test_a_blank_stick_holds_files(tmp_path):
    pytest.importorskip("pyfatfs")
    from pyfatfs.PyFatFS import PyFatFS
    path = str(tmp_path / "blank.img")
    blank_stick.make(path)
    assert stick_tracks.Files(path).names("/") == []
    data = os.urandom(200000)
    with PyFatFS(path, offset=blank_stick.START * blank_stick.SECTOR) as fs:
        fs.makedir("PIONEER REC")
        fs.writebytes("PIONEER REC/REC001.WAV", data)
    files = stick_tracks.Files(path)
    assert files.names("/PIONEER REC") == ["REC001.WAV"] and files.read("/PIONEER REC/REC001.WAV") == data
    assert host.disk_use(path) < 8 << 20


@pytest.mark.skipif(not shutil.which("fsck.fat"), reason="needs dosfstools")
def test_a_blank_stick_passes_the_file_system_check(tmp_path):
    path = str(tmp_path / "blank.img")
    blank_stick.make(path)
    with open(path, "r+b") as f:        # the partition alone, as fsck.fat wants it
        f.seek(blank_stick.START * blank_stick.SECTOR)
        head = f.read(16 << 20)
    host.create_sparse(path, blank_stick.SIZE - blank_stick.START * blank_stick.SECTOR)
    with open(path, "r+b") as f:
        f.write(head)
    done = subprocess.run(["fsck.fat", "-n", path], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout


def test_a_kept_stick_boots_cold():
    assert snapshot.cold({"MEDIA_COPY": "keep", "SNAPSHOT": "idle"}) and not snapshot.cold({"SNAPSHOT": "idle"})


@pytest.mark.parametrize("env, got", [({}, None), ({"CDJ_SET_RECORDER": "1"}, "keep"),
                                      ({"CDJ_SET_RECORDER": "1", "MEDIA_COPY": "0"}, "0")])
def test_a_mod_that_is_on_can_ask_for_it(env, got):
    row = next(m for m in mods.load(Layout()) if m.stick == "keep")
    env = dict(env)
    mods.apply([row], {}, env)
    assert env.get("MEDIA_COPY") == got


def plain_disk(monkeypatch, fat=False, free=64 << 30):
    """A disk that stores every zero, as exFAT and FAT32 do; sizes are only noted."""
    sizes = {}
    monkeypatch.setattr(host, "keeps_sparse", lambda folder: False)
    monkeypatch.setattr(host, "is_fat", lambda folder: fat)
    monkeypatch.setattr(host.shutil, "disk_usage", lambda path: types.SimpleNamespace(free=free))

    def create(path, size):
        sizes[os.path.basename(path)] = size
        open(path, "wb").close()
    monkeypatch.setattr(host, "create_sparse", create)
    return sizes


@pytest.mark.parametrize("fat, size", [(False, 8 << 30), (True, (4 << 30) - (1 << 20))])
def test_a_blank_stick_on_a_usb_drive_is_said_with_its_room(lay, monkeypatch, capsys, fat, size):
    sizes = plain_disk(monkeypatch, fat)
    copies = stick_copy.Copies(lay, "show1")
    copy = copies.add(None)
    copies.make()
    out = capsys.readouterr().out
    assert sizes == {os.path.basename(copy) + ".part": size} and os.listdir(copies.folder) == [os.path.basename(copy)]
    assert "takes %d MB on this kind of disk" % (size >> 20) in out and host.native(copy) in out
    assert "the disk has" not in out


def test_a_usb_drive_without_room_for_the_blank_stick_is_said(lay, monkeypatch):
    sizes = plain_disk(monkeypatch, free=8 << 30)
    copies = stick_copy.Copies(lay, "show1")
    copies.add(None)
    with pytest.raises(SystemExit, match=r"8192 MB, and .* has 8192 MB free; MEDIA_COPY=0"):
        copies.make()
    assert not sizes and os.listdir(copies.folder) == []


def test_a_disk_that_fills_up_leaves_no_half_copy(lay, tmp_path, monkeypatch):
    (tmp_path / "one.img").write_bytes(b"x")
    copies = stick_copy.Copies(lay, "show1")
    copies.add(str(tmp_path / "one.img"))
    copies.add(None)

    def full(path, size):
        open(path, "wb").close()
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(host, "keeps_sparse", lambda folder: True)
    monkeypatch.setattr(host, "create_sparse", full)
    with pytest.raises(SystemExit, match="No space left"):
        copies.make()
    assert os.listdir(copies.folder) == []
    copies.close()


def test_a_players_memory_that_a_fat32_disk_cannot_hold_is_said(tmp_path, monkeypatch):
    sizes = plain_disk(monkeypatch, fat=True)
    with pytest.raises(SystemExit, match="16 GB, and .* FAT32"):
        host.create_blank(str(tmp_path / "emmc.img"), 16 << 30, "the player's own memory", print)
    assert not sizes and os.listdir(tmp_path) == []


def test_the_file_system_of_a_folder_is_read_from_what_mount_prints():
    linux = "/dev/sda1 on / type ext4 (rw)\n/dev/sdb1 on /media/me/MY STICK type vfat (rw,nosuid)\n"
    mac = "/dev/disk3s1 on / (apfs, local)\n/dev/disk4s1 on /Volumes/MY STICK (msdos, local, nodev)\n"
    assert host._mounted_as("/media/me/MY STICK/data", linux) == "vfat"
    assert host._mounted_as("/media/me/MY STICKS", linux) == "ext4"
    assert host._mounted_as("/Volumes/MY STICK", mac) == "msdos" and host._mounted_as("/Users", mac) == "apfs"


def test_this_computers_disks_are_told_apart(tmp_path):
    assert host.is_fat(str(tmp_path)) in (True, False)
    host.create_blank(str(tmp_path / "a"), 8 << 20, "a file", print)
    assert host.keeps_sparse(str(tmp_path)) == (host.disk_use(tmp_path / "a") < 1 << 20)
    assert os.listdir(tmp_path) == ["a"]

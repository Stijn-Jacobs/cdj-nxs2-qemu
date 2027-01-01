# SPDX-License-Identifier: GPL-2.0-or-later
"""real_stick.py: a partition served as a disk, read only."""
import hashlib
import os
import shutil
import socket
import struct
import subprocess

import pytest

from launcher import real_stick as R

MB = 1 << 20


def partition(path, kind="fat32", at=411648, sectors=8192):
    """A made-up partition: a boot sector, then bytes that differ everywhere."""
    boot = bytearray(512)
    if kind == "exfat":
        boot[3:11] = b"EXFAT   "
        struct.pack_into("<QQ", boot, 0x40, at, sectors)
        boot[0x6C] = 9
    elif kind == "ntfs":
        boot[3:11] = b"NTFS    "
    else:
        struct.pack_into("<HB", boot, 0x0B, 512, 8)
        boot[0x10] = 2
        struct.pack_into("<H", boot, 0x16, 0 if kind == "fat32" else 32)
        struct.pack_into("<II", boot, 0x1C, at, sectors)
    boot[510:512] = b"\x55\xaa"
    body = b"".join(hashlib.sha512(struct.pack("<I", i)).digest() for i in range((sectors - 1) * 8))
    path.write_bytes(bytes(boot) + body)
    return path.read_bytes()


@pytest.mark.parametrize("kind, number", [("fat32", 0x0C), ("fat16", 0x0E), ("exfat", 0x07)])
def test_the_disk_is_a_table_and_the_partition_where_its_boot_sector_says(tmp_path, kind, number):
    raw = partition(tmp_path / "p", kind)
    disk = R.Disk(str(tmp_path / "p"))
    table = disk.read(0, 512)
    assert table[0x1C2] == number and struct.unpack_from("<II", table, 0x1C6) == (411648, 8192)
    assert table[510:] == b"\x55\xaa" and disk.size == (411648 + 8192) * 512
    base = 411648 * 512
    for at, count in ((0, 512), (5, 9000), (4095, 2), (len(raw) - 700, 700)):
        assert disk.read(base + at, count) == raw[at:at + count]
    assert disk.read(512, 4096) == bytes(4096)
    assert disk.read(base - 100, 200) == bytes(100) + raw[:100]
    disk.close()


def test_a_partition_that_names_no_place_gets_the_usual_one(tmp_path):
    partition(tmp_path / "p", at=0)
    disk = R.Disk(str(tmp_path / "p"))
    assert disk.start == R.START
    disk.close()


@pytest.mark.parametrize("make, why", [(lambda p: partition(p, "ntfs"), "NTFS"), (lambda p: p.write_bytes(bytes(8192)), "no file system"),
                                       (lambda p: None, "cannot be read")])
def test_what_is_no_stick_is_refused_with_the_reason(tmp_path, make, why):
    make(tmp_path / "p")
    with pytest.raises(R.NoStick, match=why):
        R.Disk(str(tmp_path / "p"))


@pytest.fixture
def server(tmp_path):
    partition(tmp_path / "p")
    made = R.Server(R.Disk(str(tmp_path / "p")))
    yield made
    made.close()


def connect(server):
    s = socket.create_connection(("127.0.0.1", server.port), 10)
    f = s.makefile("rb")
    assert f.read(16) == R.MAGIC + R.OPTION and f.read(2)
    s.sendall(struct.pack(">I", 3) + R.OPTION + struct.pack(">II", R.OPT_EXPORT_NAME, 5) + b"stick")
    size, flags = struct.unpack(">QH", f.read(10))
    assert size == server.disk.size and flags & R.READ_ONLY
    return s, f


def ask(s, f, command, at, length, data=b""):
    s.sendall(struct.pack(">IHHQQI", R.REQUEST, 0, command, 7, at, length) + data)
    magic, error, handle = struct.unpack(">IIQ", f.read(16))
    assert (magic, handle) == (R.SIMPLE, 7)
    return error


def test_a_write_is_refused_and_the_stick_stays_as_it_was(server, tmp_path):
    before = (tmp_path / "p").read_bytes()
    s, f = connect(server)
    with s, f:
        assert ask(s, f, 1, 411648 * 512, 1024, b"x" * 1024) == R.EPERM
        assert ask(s, f, R.CMD_READ, 411648 * 512, 512) == 0 and f.read(512) == before[:512]
        assert ask(s, f, R.CMD_READ, server.disk.size, 512) == R.EINVAL
    assert (tmp_path / "p").read_bytes() == before


def test_a_stick_that_is_pulled_gives_an_error_and_not_an_end(server):
    s, f = connect(server)
    with s, f:
        server.disk.close()
        assert ask(s, f, R.CMD_READ, 411648 * 512, 512) == R.EIO
        assert ask(s, f, R.CMD_READ, 411648 * 512, 512) == R.EIO


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="no qemu-img")
def test_qemu_reads_the_same_bytes(server, tmp_path):
    out = tmp_path / "out.img"
    subprocess.run(["qemu-img", "convert", "-f", "raw", "-O", "raw", server.url, str(out)], check=True, timeout=120)
    assert os.path.getsize(out) == server.disk.size
    with open(out, "rb") as f:
        assert f.read(512) == server.disk.read(0, 512)
        f.seek(411648 * 512)
        assert f.read() == (tmp_path / "p").read_bytes()


@pytest.fixture
def start_from(tmp_path, monkeypatch):
    """start._real_stick for a player, with an environment of its own; the servers it makes are closed."""
    from launcher import model, start
    made = []
    monkeypatch.setattr(R, "Server", lambda disk, real=R.Server: made.append(real(disk)) or made[-1])
    monkeypatch.setattr(os, "environ", {})
    yield lambda player, drive: start._real_stick(model.load(player), str(drive))
    for server in made:
        server.close()


@pytest.mark.parametrize("player", ["cdj2000nxs2", "cdj900nxs", "xdjrx3"])
def test_a_start_plays_from_the_stick_and_from_no_saved_start(start_from, tmp_path, player):
    partition(tmp_path / "p")
    assert start_from(player, tmp_path / "p")
    assert R.served(os.environ["MEDIA_IMG_SRC"]) and os.environ["CDJ_COLD"] == "1"


@pytest.mark.parametrize("player, warned", [("cdj2000nxs2", True), ("xdjrx3", False)])
def test_exfat_is_said_where_the_player_does_not_read_it(start_from, tmp_path, capfd, player, warned):
    partition(tmp_path / "p", "exfat")
    assert start_from(player, tmp_path / "p")
    assert ("not on rekordbox's list" in "".join(capfd.readouterr())) == warned


def test_no_stick_no_start(start_from, tmp_path, capfd):
    assert not start_from("cdj2000nxs2", tmp_path / "none")
    assert "cannot be read" in "".join(capfd.readouterr()) and "MEDIA_IMG_SRC" not in os.environ


def test_the_address_of_a_stick_is_no_path():
    from launcher import host
    assert host.native("nbd://127.0.0.1:5000/stick") == "nbd://127.0.0.1:5000/stick"


def test_a_kept_copy_leaves_the_real_stick_out(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from launcher import vm
    env = {"MEDIA_COPY": "keep", "MEDIA_IMG_SRC": "nbd://127.0.0.1:5000/stick"}
    argv = ["-drive", vm._drive(env["MEDIA_IMG_SRC"], "stick", "raw", ",snapshot=on")]
    before = list(argv)
    lay = SimpleNamespace(data=str(tmp_path), usb_image="")
    assert vm.keep_sticks(lay, SimpleNamespace(id="x", records_to=0), argv, env) is None and argv == before


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(R.sys, "platform", "darwin")
    monkeypatch.setattr(R.os, "name", "posix")
    return monkeypatch


def test_a_stick_on_macos_goes_by_its_place_in_volumes(mac, tmp_path):
    from types import SimpleNamespace
    about = {"MountPoint": str(tmp_path), "DeviceNode": "/dev/disk4s1"}
    mac.setattr(R.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=R.plistlib.dumps(about)))
    assert R.volume(str(tmp_path)) == R.volume("/dev/disk4s1") == "/dev/rdisk4s1"
    about["FilesystemType"] = "hfs"
    with pytest.raises(R.NoStick, match="for a Mac"):
        R.volume(str(tmp_path))
    (tmp_path / "PIONEER").mkdir()
    with pytest.raises(R.NoStick, match="a folder"):
        R.volume(str(tmp_path / "PIONEER"))


@pytest.mark.skipif(os.name == "nt", reason="hands over an open file as macOS does")
@pytest.mark.parametrize("given", [True, False])
def test_macos_hands_over_the_stick_or_says_no(mac, tmp_path, given):
    (tmp_path / "p").write_bytes(b"stick")

    def refuse(*a, **k):
        raise PermissionError(13, "Permission denied")

    def authopen(argv, stdout, stderr):
        if given:
            with open(argv[-1], "rb") as f:
                socket.send_fds(stdout, [b"x"], [f.fileno()])
        return type("Asked", (), {"wait": lambda self: 0})()

    mac.setattr(R.subprocess, "Popen", authopen)
    mac.setattr(R, "open", refuse, raising=False)
    if given:
        with R.open_volume(str(tmp_path / "p")) as f:
            assert f.read(5) == b"stick"
    else:
        with pytest.raises(R.NoStick, match="leave"):
            R.open_volume(str(tmp_path / "p"))

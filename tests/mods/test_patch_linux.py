# SPDX-License-Identifier: GPL-2.0-or-later
"""modtools/patch_update.py on a made-up Linux player (patch_linux.py): its
update is an AES-CBC sector
image with a made-up key, its program a small ELF file in a tar.gz beside
other files. No maker's bytes are involved."""

import gzip
import hashlib
import io
import os
import re
import struct
import sys
import tarfile
import types
import zlib

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for folder in (EMU, os.path.join(EMU, "modtools")):
    if folder not in sys.path:
        sys.path.insert(0, folder)

pytest.importorskip("cryptography")
import modelfw  # noqa: E402
import patch_linux  # noqa: E402
import patch_update  # noqa: E402
import validate  # noqa: E402
from helpers import iso_image, run_script  # noqa: E402
from launcher import model  # noqa: E402
from linux import sites  # noqa: E402
from linux.unpack import aescbc_sector_iso, iso9660, open_image  # noqa: E402

KEY = b"a key made up for this test\n"
CODE = (0xe5941024, 0xe0611281, 0xe583200c, 0xe12fff1e)
FIXED = (0xe5941024, 0xe0711281, 0x5583200c, 0xe12fff1e)
ROW = "no_master - patch sig=e5941024,e0611281,e583200c off=4 new=0xe0711281,0x5583200c\n"
OTHERS = {"images/uImage": b"kernel" * 700, "images/u-boot.bin.nand": b"boot" * 900, "images/EUP.mot": b"S0 mcu",
          "tools/update": b"\x7fELF updater"}


def program(code=CODE, tail=b"data"):
    body = struct.pack("<%dI" % len(code), *code)
    head = b"\x7fELF\1\1\1" + bytes(9) + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, 0x8054, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    size = 84 + len(body)
    return head + struct.pack("<8I", 1, 0, 0x8000, 0x8000, size, size, 5, 0x1000) + body + tail


def archive(code=program()):
    """The player's tar.gz: odd owners, modes and times, in an odd order."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as t:
        for name, data, mode, uid, when in (("pdj/start", b"#!/bin/sh\n", 0o775, 7, 11), ("pdj/rbp", code, 0o755, 0, 22),
                                            ("pdj/app.rev", b"Rev 1", 0o640, 1000, 33)):
            e = tarfile.TarInfo(name)
            e.size, e.mode, e.uid, e.mtime = len(data), mode, uid, when
            t.addfile(e, io.BytesIO(data))
    return gzip.compress(out.getvalue(), 1, mtime=44)


def seal(image, version=b"1.20", name=b"MADE-UP"):
    key = KEY.split(b"\n")[0].ljust(32, b"\0")
    body = aescbc_sector_iso.cbc_encrypt(key, image, 0)
    return body + name + version + b"\0" + struct.pack("<I", zlib.crc32(body))


def write(folder, changed, *version):
    """in.UPD of the made-up player, with the files `changed` in it."""
    (folder / "in.UPD").write_bytes(seal(iso_image({**OTHERS, "images/pdj.tar.gz": archive(), **changed}), *version))


@pytest.fixture
def player(tmp_path, monkeypatch):
    """The profile of the made-up player, its update and key in tmp_path."""
    family = tmp_path / "made-up"
    family.mkdir()
    (family / "standins.tbl").write_text(ROW)
    family_dir, mod_rows = patch_linux.guest.family_dir, patch_linux.guest.mod_rows
    monkeypatch.setattr(patch_linux.guest, "family_dir", lambda f: str(family) if f == "made-up" else family_dir(f))
    monkeypatch.setattr(patch_linux.guest, "mod_rows", lambda name: (
        {"set_recorder": [["sound", "/dev/snd", "alsa", "card=1"]]} if name == "madeup" else mod_rows(name)))
    m = types.SimpleNamespace(
        id="madeup", title="MADE-UP", container="aescbc_sector_iso", player="/root/pdj/rbp -r", fw_version="1.20",
        linux_family="made-up", linux_rootfs=["images/rootfs.cramfs:/", "images/pdj.tar.gz:/root"], is_linux=True,
        upd=["in.UPD"], upd_sha256=["0"], main_section="1", update_window_end=None, update_closed="",
        update_recovery="What the player does then.", update_room=0x10000, update_skips="never", update_keys="",
        update_force_keys="",
        update_fixes={"sync_fix": ("no_master", "A fix")}, update_sha256="")
    real = model.load
    monkeypatch.setattr(model, "load", lambda name: m if name == "madeup" else real(name))
    (tmp_path / "key").write_bytes(KEY)
    write(tmp_path, {})
    image = iso_image({**OTHERS, "images/pdj.tar.gz": archive()})
    m.update_sha256 = hashlib.sha256(iso9660.replace(image, "images/pdj.tar.gz", b"")
                                     + gzip.decompress(archive())).hexdigest()
    return m


def patch(folder, *names, source="in.UPD", target="out.UPD", key="key"):
    argv = ["patch_update.py", "--model", "madeup", "--key", str(folder / key), str(folder / source),
            str(folder / target)] + list(names)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "argv", argv)
        patch_update.main()
    return (folder / target).read_bytes()


def refused(folder, why, *names, **kw):
    with pytest.raises(SystemExit, match=why):
        patch(folder, *names, **kw)
    assert not (folder / "out.UPD").exists()


def unpacked(folder, name):
    with open(str(folder / name), "rb") as f:
        image = open_image("aescbc_sector_iso", f, str(folder / "key"))
        return {path: iso9660.member(image, path).read() for path, _, _ in iso9660.files(image)}


def entries(tar_gz):
    with tarfile.open(fileobj=io.BytesIO(tar_gz)) as t:
        return [(e.name, e.mode, e.uid, e.gid, e.mtime, e.size, t.extractfile(e).read()) for e in t]


def test_no_mod_gives_the_same_file(player, tmp_path):
    assert patch(tmp_path) == (tmp_path / "in.UPD").read_bytes()


def test_a_repack_without_a_mod_unpacks_to_the_same_files(player, tmp_path):
    update = patch_linux.LinuxUpdate(player, str(tmp_path / "key"))
    data = (tmp_path / "in.UPD").read_bytes()
    out = update.encode(data, update.decode(data))
    assert out != data and update.version(out) == "1.20"
    (tmp_path / "again.UPD").write_bytes(out)
    before, after = unpacked(tmp_path, "in.UPD"), unpacked(tmp_path, "again.UPD")
    assert gzip.decompress(before.pop("images/pdj.tar.gz")) == gzip.decompress(after.pop("images/pdj.tar.gz"))
    assert before == after


def test_a_fix_changes_its_own_words_and_nothing_else(player, tmp_path, capsys):
    out = patch(tmp_path, "sync_fix")
    before, after = unpacked(tmp_path, "in.UPD"), unpacked(tmp_path, "out.UPD")
    old, new = entries(before.pop("images/pdj.tar.gz")), entries(after.pop("images/pdj.tar.gz"))
    assert before == after
    assert [e[:6] for e in old] == [e[:6] for e in new]
    assert [e[6] for e in new] == [old[0][6], program(FIXED), old[2][6]]
    # Sectors that did not change keep even their encrypted bytes.
    source = (tmp_path / "in.UPD").read_bytes()
    image = open_image("aescbc_sector_iso", io.BytesIO(source), str(tmp_path / "key"))
    kernel, = [offset for path, offset, _ in iso9660.files(image) if path == "images/uImage"]
    assert out[kernel:kernel + 4096] == source[kernel:kernel + 4096]
    assert len(out) == len(source) and out[-16:-4] == source[-16:-4]
    said = capsys.readouterr().out
    assert "all 2 changed ranges are writes a mod declared" in said
    assert player.update_recovery in said and validate.NOT_TRIED in said and validate.AT_RISK in said


def test_a_fix_already_in_the_update_is_recognised(player, tmp_path, capsys):
    out = patch(tmp_path, "sync_fix")
    assert patch(tmp_path, "sync_fix", source="out.UPD", target="again.UPD") == out
    assert "sync_fix already applied" in capsys.readouterr().out


def test_the_emulator_leaves_a_row_out_that_came_with_the_update(capsys):
    assert "old=0xe0611281 " in sites.place(ROW, program())
    assert sites.place(ROW, program(FIXED)) == ""
    assert "no_master left out: the player has it already" in capsys.readouterr().out


def test_validate_names_the_fix_in_a_file_made_elsewhere(player, tmp_path):
    patch(tmp_path, "sync_fix")
    rep = validate.verify((tmp_path / "in.UPD").read_bytes(), (tmp_path / "out.UPD").read_bytes(), "madeup",
                          key=str(tmp_path / "key"))
    assert not rep.failed and "as our patcher does for: sync_fix" in rep.text()


def test_another_version_is_refused(player, tmp_path):
    write(tmp_path, {}, b"1.21")
    refused(tmp_path, "it is version 1.21; the mods for the MADE-UP were made for 1.20 only", "sync_fix")


def test_another_key_is_refused(player, tmp_path):
    (tmp_path / "wrong").write_bytes(b"another key\n")
    refused(tmp_path, "does not decrypt this update", "sync_fix", key="wrong")
    refused(tmp_path, "give the key of your own player", "sync_fix", key="missing")


def test_a_damaged_update_is_refused(player, tmp_path):
    data = bytearray((tmp_path / "in.UPD").read_bytes())
    data[40000] ^= 1
    (tmp_path / "in.UPD").write_bytes(data)
    refused(tmp_path, "the file is damaged or was changed", "sync_fix")


@pytest.mark.parametrize("change", [
    {"images/uImage": b"Kernel" + b"kernel" * 699},
    {"images/pdj.tar.gz": archive(program(tail=b"Data"))},
    {"images/pdj.tar.gz": archive(program(CODE[:3] + (0xe1a00000,)))},
])
def test_an_update_somebody_else_changed_is_refused(player, tmp_path, change):
    write(tmp_path, change)
    refused(tmp_path, "somebody else changed it", "sync_fix")


def test_a_mod_that_is_no_patch_of_the_program_is_refused(player, tmp_path):
    refused(tmp_path, "needs the library the emulator loads, which has never run on a real player", "set_recorder")
    refused(tmp_path, "unknown mod nothing", "nothing")


def test_an_archive_larger_than_the_player_reads_is_refused(player, tmp_path):
    player.update_room = 100
    refused(tmp_path, "does not fit", "sync_fix")


def test_replacing_a_file_of_an_image_sets_its_size_in_both_directory_trees():
    image = iso_image({"a/one": b"1" * 70, "a/two": b"2" * 5000})
    offset, = [offset for path, offset, _ in iso9660.files(io.BytesIO(image)) if path == "a/one"]
    record = struct.pack("<I", offset // 2048) + struct.pack(">I", offset // 2048)
    image += record + struct.pack("<I", 70) + struct.pack(">I", 70)       # as in a second tree
    out = iso9660.replace(image, "a/one", b"three")
    assert out.count(record + struct.pack("<I", 5) + struct.pack(">I", 5)) == 2 and len(out) == len(image)
    assert iso9660.member(io.BytesIO(out), "a/one").read() == b"three"
    assert iso9660.replace(out, "a/one", b"1" * 70) == image
    with pytest.raises(ValueError, match="3000 bytes for a place of 2048"):
        iso9660.replace(image, "a/one", bytes(3000))
    with pytest.raises(ValueError, match="somebody else"):
        iso9660.replace(image[:offset + 80] + b"x" + image[offset + 81:], "a/one", b"")


@pytest.mark.parametrize("m", [m for m in map(model.load, model.list_models()) if m.is_linux], ids=lambda m: m.id)
def test_every_linux_player_either_takes_a_patch_or_says_why_not(m):
    patches = patch_linux.mods_for(m.id)
    if m.update_room:
        assert m.update_recovery and m.key == "byok" and len(m.update_sha256) == 64
        assert patches and modelfw.no_update(m.id) is None
        assert not {"set_recorder", "cdj_set_recorder"} & set(patches)
    else:
        assert not patches and modelfw.no_update(m.id) == modelfw.NO_UPDATE[m.update_closed]


def test_the_command_lists_the_fix_and_says_why_a_signed_update_is_left_alone():
    def command(*args):
        return run_script("modtools/patch_update.py", "--model", *args)
    assert command("xdjrx3", "--list").stdout.startswith("sync_fix ")
    assert "for the CDJ-3000X: the maker signs it" in command("cdj3000x", "--list").stderr


@pytest.mark.parametrize("path", ["docs/mods.md", "web/patch/index.html"])
def test_the_risk_is_told_in_the_same_words_everywhere(path):
    with open(os.path.join(EMU, path), encoding="utf-8") as f:
        text = " ".join(re.sub(r"</?(strong|li)>", " ", f.read()).split())
    assert validate.NOT_TRIED in text and validate.AT_RISK in text

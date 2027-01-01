# SPDX-License-Identifier: GPL-2.0-or-later
"""modtools/patch_update.py on a made-up Linux player (patch_linux.py): its
update is an AES-CBC sector
image with a made-up key, its program a small ELF file in a tar.gz beside
other files. No maker's bytes are involved."""

import gzip
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import tarfile
import types
import zlib

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("cryptography")
from scripts.web import export_mods  # noqa: E402
import modelfw  # noqa: E402
import patch_linux  # noqa: E402
import patch_update  # noqa: E402
import validate  # noqa: E402
from helpers import iso_image, luks_volume, path, run_script  # noqa: E402
from launcher import model  # noqa: E402
from linux import sites  # noqa: E402
from linux.unpack import aescbc_sector_iso, iso9660, open_image  # noqa: E402
from webnode import NODE, needs_node  # noqa: E402

KEY = b"a key made up for this test\n"
CODE = (0xe5941024, 0xe0611281, 0xe583200c, 0xe12fff1e)
FIXED = (0xe5941024, 0xe0711281, 0x5583200c, 0xe12fff1e)
ROW = "no_master - patch sig=e5941024,e0611281,e583200c off=4 new=0xe0711281,0x5583200c\n"
OTHERS = {"images/uImage": b"kernel" * 700, "images/u-boot.bin.nand": b"boot" * 900, "images/EUP.mot": b"S0 mcu",
          "tools/update": b"\x7fELF updater"}
START = b'#!/bin/sh\nprogram="/root/pdj/rbp"\n[ -x $program ] && $program -r &\n'
GUARD = b"#!/bin/sh\nexec ${0%.start}\n"
LIBRARY = b"\x7fELF library" * 90


def program(code=CODE, tail=b"data"):
    body = struct.pack("<%dI" % len(code), *code)
    head = b"\x7fELF\1\1\1" + bytes(9) + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, 0x8054, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    size = 84 + len(body)
    return head + struct.pack("<8I", 1, 0, 0x8000, 0x8000, size, size, 5, 0x1000) + body + tail


def archive(code=program()):
    """The player's tar.gz: odd owners, modes and times, in an odd order."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as t:
        for name, data, mode, uid, when in (("pdj/start", START, 0o775, 7, 11), ("pdj/rbp", code, 0o755, 0, 22),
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
    (tmp_path / "program.start").write_bytes(GUARD)
    monkeypatch.setattr(patch_linux.guest, "PROGRAM_START", str(tmp_path / "program.start"))
    (tmp_path / "preload.so").write_bytes(LIBRARY)
    shipped = patch_linux.guest.shipped_libraries
    monkeypatch.setattr(patch_linux.guest, "shipped_libraries", lambda name: (
        [("set_recorder", "CDJ_SET_RECORDER", str(tmp_path / "preload.so"))] if name == "madeup" else shipped(name)))
    family_dir, mod_rows = patch_linux.guest.family_dir, patch_linux.guest.mod_rows
    monkeypatch.setattr(patch_linux.guest, "family_dir", lambda f: str(family) if f == "made-up" else family_dir(f))
    monkeypatch.setattr(patch_linux.guest, "mod_rows", lambda name: (
        {"set_recorder": [["sound", "/dev/snd", "alsa", "card=1"]]} if name == "madeup" else mod_rows(name)))
    m = types.SimpleNamespace(
        id="madeup", title="MADE-UP", container="aescbc_sector_iso", player="/root/pdj/rbp -r", fw_version="1.20",
        linux_family="made-up", linux_rootfs=["images/rootfs.cramfs:/", "images/pdj.tar.gz:/root"], is_linux=True,
        upd=["in.UPD"], upd_sha256=["0"], main_section="1", update_window_end=None, update_closed="",
        update_recovery="What the player does then.", update_room=0x10000, update_skips="never", update_raise=None,
        update_keys="", update_keys_source="", update_other_parts="", update_raise_run=False, update_start="pdj/start",
        update_force_keys="", update_force_boot=False,
        update_force_used=False,
        update_mixer="", update_start_as="", update_rev="",
        update_fixes={"sync_fix": ("no_master", "A fix")}, update_sha256="", fw_page="")
    real = model.load
    monkeypatch.setattr(model, "load", lambda name: m if name == "madeup" else real(name))
    (tmp_path / "key").write_bytes(KEY)
    write(tmp_path, {})
    image = iso_image({**OTHERS, "images/pdj.tar.gz": archive()})
    m.update_sha256 = hashlib.sha256(iso9660.without(image, "images/pdj.tar.gz")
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
    assert "section 1 (MADE-UP): changed" in rep.text()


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


@pytest.fixture
def held_back(monkeypatch):
    """set_recorder as a mod that is not ready for a player."""
    parse = patch_linux.cdj_model.parse
    monkeypatch.setattr(patch_linux.cdj_model, "parse", lambda text: {
        **parse(text), **({"MOD_WITHHELD": "Not yet."} if "CDJ_SET_RECORDER" in text else {})})


def test_a_mod_that_is_no_patch_of_the_program_is_refused(player, held_back, tmp_path):
    refused(tmp_path, "nothing to write into a madeup .UPD. Not yet.", "set_recorder")
    refused(tmp_path, "unknown mod nothing", "nothing")


@pytest.fixture
def with_library(player):
    """The made-up player, with the mod that has a library."""


def test_a_library_goes_in_beside_the_program_and_its_guard_is_started(with_library, tmp_path, capsys):
    patch(tmp_path, "sync_fix", "set_recorder")
    assert "pdj/start changed in nothing else" in capsys.readouterr().out
    before, after = unpacked(tmp_path, "in.UPD"), unpacked(tmp_path, "out.UPD")
    old, new = entries(before.pop("images/pdj.tar.gz")), entries(after.pop("images/pdj.tar.gz"))
    assert before == after
    assert [e[0] for e in new] == ["pdj/start", "pdj/rbp", "pdj/rbp.start", "pdj/rbp.CDJ_SET_RECORDER.so", "pdj/app.rev"]
    assert new[0] == old[0][:5] + (len(START) + 6, START.replace(b"/rbp", b"/rbp.start"))
    assert new[1] == old[1][:6] + (program(FIXED),) and new[4] == old[2]
    assert [e[1:5] for e in new[2:4]] == [old[1][1:5]] * 2 and [e[6] for e in new[2:4]] == [GUARD, LIBRARY]


@pytest.fixture
def with_mixer(with_library, player, tmp_path, monkeypatch):
    """The made-up player with a mixer chip whose program has a routine of ours to take, an option of the recorder."""
    import patch_image
    from test_mixer_knobs import image
    monkeypatch.setenv(patch_linux.WITHHELD_TOO, "1")
    flash, sets = image(), patch_image.PATCH_SETS["mixer"]
    monkeypatch.setitem(sets, "madeup", sets["xdjxz"]._replace(mods={
        name: mod._replace(fw_versions=("1.20",)) for name, mod in sets["xdjxz"].mods.items()}))
    blob = patch_image.routines.blob
    monkeypatch.setattr(patch_image.routines, "blob",
                        lambda part, name, model: blob(part, name, "xdjxz" if model == "madeup" else model))
    player.update_mixer = "images/MIXER.bin"
    write(tmp_path, {"images/MIXER.bin": flash})
    made = iso_image({**OTHERS, "images/pdj.tar.gz": archive(), "images/MIXER.bin": flash})
    player.update_sha256 = hashlib.sha256(iso9660.without(made, "images/pdj.tar.gz") + gzip.decompress(archive())).hexdigest()
    return flash


def test_an_option_of_a_mod_goes_in_with_it_and_can_be_left_out(with_mixer, tmp_path, capsys):
    import patch_image
    patch(tmp_path, "set_recorder")
    before, both = unpacked(tmp_path, "in.UPD"), unpacked(tmp_path, "out.UPD")
    said = capsys.readouterr().out
    assert "FAIL" not in said and "images/MIXER.bin but for our routines" in said
    assert both["images/MIXER.bin"] == patch_image.IMAGES["mixer"].patch(with_mixer, ["knobs"], "madeup") != with_mixer
    patch(tmp_path, "--without", "mixer_knobs", "set_recorder", target="alone.UPD")
    alone = unpacked(tmp_path, "alone.UPD")
    assert alone["images/MIXER.bin"] == with_mixer and alone["images/pdj.tar.gz"] == both["images/pdj.tar.gz"]
    assert {k: v for k, v in alone.items() if k != "images/pdj.tar.gz"} == {
        k: v for k, v in before.items() if k != "images/pdj.tar.gz"}


def test_a_withheld_option_stays_out_of_an_update(with_mixer, tmp_path, monkeypatch):
    monkeypatch.delenv(patch_linux.WITHHELD_TOO)
    monkeypatch.setattr(patch_linux, "withheld", lambda mod: "Not yet." if mod == "mixer_knobs" else None)
    patch(tmp_path, "set_recorder")
    assert unpacked(tmp_path, "out.UPD")["images/MIXER.bin"] == with_mixer
    (tmp_path / "out.UPD").unlink()
    refused(tmp_path, "nothing to write into a madeup .UPD. Not yet.", "mixer_knobs")


def test_a_file_with_the_mixers_routine_is_taken_again_and_one_changed_by_others_is_not(with_mixer, tmp_path, capsys):
    out = patch(tmp_path, "set_recorder")
    assert patch(tmp_path, "set_recorder", source="out.UPD", target="again.UPD") == out
    files = unpacked(tmp_path, "out.UPD")
    flash = bytearray(files["images/MIXER.bin"])
    flash[0x2F000] ^= 1
    (tmp_path / "other.UPD").write_bytes(seal(iso_image({**files, "images/MIXER.bin": bytes(flash)})))
    (tmp_path / "out.UPD").unlink()
    refused(tmp_path, "somebody else changed it", "set_recorder", source="other.UPD")


@pytest.mark.parametrize("args", [("--without", "mixer_knobs", "sync_fix"), ("--without", "sync_fix", "set_recorder"),
                                  ("--without", "mixer_knobs", "set_recorder", "mixer_knobs")])
def test_only_an_option_of_a_mod_asked_for_can_be_left_out(with_mixer, tmp_path, args):
    refused(tmp_path, "no option of a mod asked for", *args)


def test_a_library_and_a_fix_can_go_in_one_after_the_other(with_library, tmp_path, capsys):
    both = patch(tmp_path, "sync_fix", "set_recorder", target="both.UPD")
    patch(tmp_path, "sync_fix", target="fix.UPD")
    patch(tmp_path, "set_recorder", target="library.UPD")
    assert patch(tmp_path, "set_recorder", source="fix.UPD", target="a.UPD") == both
    assert patch(tmp_path, "sync_fix", source="library.UPD", target="b.UPD") == both
    capsys.readouterr()
    assert patch(tmp_path, "sync_fix", "set_recorder", source="both.UPD", target="c.UPD") == both
    assert "set_recorder already applied" in capsys.readouterr().out


def test_a_library_that_is_not_ours_is_somebody_elses(with_library, tmp_path):
    patch(tmp_path, "set_recorder", target="ours.UPD")
    (tmp_path / "preload.so").write_bytes(LIBRARY[:-1] + b"?")
    refused(tmp_path, "somebody else changed it", "sync_fix", source="ours.UPD")


@pytest.mark.parametrize("start", [START * 2, b"#!/bin/sh\n"])
def test_a_start_script_that_is_not_as_expected_gets_no_library(with_library, tmp_path, monkeypatch, start):
    m = model.load("madeup")
    changed = gzip.decompress(archive())
    changed = patch_linux.replaced(changed, patch_linux.members(changed)["pdj/start"], start)
    with pytest.raises(ValueError, match="does not start /root/pdj/rbp the way expected"):
        patch_linux.with_libraries(changed, [("pdj/rbp.x.so", b"")], m)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the script needs a Linux loader")
def test_the_guard_keeps_a_library_out_that_does_not_let_the_player_run(tmp_path):
    """program.start itself, with a library that is skipped (no ELF file) and a
    program that lives for no minute, or for one (made 0.2 s here)."""
    family = os.path.join(EMU, "linux", "program.start")
    settings, mounts = tmp_path / "settings", tmp_path / "mounts"
    settings.mkdir()
    mounts.write_text("ubi6:settings %s ubifs rw 0 0\n" % settings)
    with open(family, encoding="utf-8") as f:
        text = f.read()
    for old, new in (("/root/settings", str(settings)), ("/proc/mounts", str(mounts)), ("sleep 60", "sleep 0.2")):
        assert old in text
        text = text.replace(old, new)
    (tmp_path / "player.start").write_text(text)
    (tmp_path / "player").write_text('#!/bin/sh\n[ -n "$LD_PRELOAD" ] && echo with $1 || echo without $1\nsleep ${LIVES:-0}\n')
    for name in ("player", "player.start"):
        (tmp_path / name).chmod(0o755)

    def start(lives="0"):
        done = subprocess.run([str(tmp_path / "player.start"), "-r"], capture_output=True, text=True, timeout=20,
                              env={"PATH": os.environ["PATH"], "LIVES": lives})
        return done.stdout.splitlines()[-1]
    assert start() == "without -r" and not list(settings.iterdir())
    library = tmp_path / "player.CDJ_X.so"
    library.write_bytes(b"no library")
    assert [start(), start(), start("0.6"), start(), start(), start()] == ["with -r"] * 6
    assert [start(), start("0.6"), start()] == ["without -r"] * 3
    library.write_bytes(b"the next update's")
    assert start("0.6") == "with -r" and not list(settings.iterdir())
    mounts.write_text("")
    assert start() == "without -r"


def test_an_archive_larger_than_the_player_reads_is_refused(player, tmp_path):
    player.update_room = 100
    refused(tmp_path, "larger than the 100 bytes the MADE-UP reads", "sync_fix")


# -- a player whose program is in the initramfs built into its kernel ----------------

# The packed archive has room to spare: it is packed at level 1 here.
KERNEL_START = b"#!/bin/sh\nif [ -x /home/root/pdj/EP0 ] ; then\n  ./EP0Test\n  cd /home/root/pdj\n  ./EP0\nfi\n"
ROOT = [("home/root/scripts/start.sh", 0o755, KERNEL_START), ("home/root/pdj/EP0", 0o755, program()),
        ("home/root/pdj/EP0Test", 0o755, b"\x7fELF test"), ("etc/words", 0o644, b"".join(b"%d " % (i * i) for i in range(5000)))]
TABLE = b"kernel data" * 90


def initramfs(files=ROOT, digits="%08X"):
    out = b"070701" + b"".join((digits % v).encode() for v in (1, 0o40755, 0, 0, 2, 5, 0, 0, 0, 0, 0, 5, 0)) + b"home\0\0"
    for ino, (name, mode, data) in enumerate([*files, ("TRAILER!!!", 0, b"")], 2):
        fields = (ino, 0o100000 | mode if mode else 0, 7, 8, 1, 99, len(data), 0, 0, 0, 0, len(name) + 1, 0)
        head = b"070701" + b"".join((digits % v).encode() for v in fields) + name.encode() + b"\0"
        out += head + bytes(-len(head) % 4) + data + bytes(-len(data) % 4)
    return out + bytes(-len(out) % 512)


def kernel_file(archive=None, code=b"code" * 1000):
    """A kernel's file: its code, its configuration, the packed initramfs, the length of that, its data."""
    packed = gzip.compress(archive or initramfs(), 1, mtime=0)
    front = code + gzip.compress(b"#\n# Automatically", mtime=0)
    front += bytes(-len(front) % 8)
    return front + packed + bytes(-len(packed) % 8) + struct.pack("<Q", len(packed)) + bytes(80) + TABLE


def kernel_image(kernel, rev=b"05c40500f\n"):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        e = tarfile.TarInfo("Image")
        e.size = len(kernel)
        t.addfile(e, io.BytesIO(kernel))
    return iso_image({"images/images.tar.gz": gzip.compress(out.getvalue(), 1, mtime=0), "images/app.rev": rev,
                      "images/uboot.img": b"LOADER" * 90})


@pytest.fixture
def in_kernel(player, tmp_path, monkeypatch):
    """The made-up player with its program in its kernel, its update a LUKS volume, and leave to patch it."""
    def opened(section):
        with open(section, "rb") as f:
            return open_image("luks1_iso", f, str(tmp_path / "key")).read()

    def files(name):
        image = io.BytesIO(opened(tmp_path / name))
        found = {path: iso9660.member(image, path).read() for path, _, _ in iso9660.files(image)}
        with tarfile.open(fileobj=io.BytesIO(found.pop("images/images.tar.gz"))) as t:
            assert t.getnames() == ["Image"]
            return found, t.extractfile("Image").read()

    def write(kernel, archive=initramfs()):
        image = kernel_image(kernel)
        data = luks_volume(KEY, image + bytes(-len(image) % 512)) + b"MADE-UP1.20\0"
        (tmp_path / "in.UPD").write_bytes(data + struct.pack("<I", zlib.crc32(data[:len(data) // 512 * 512])))
        return hashlib.sha256(b"".join((iso9660.without(iso9660.without(image, "images/images.tar.gz"), "images/app.rev"),
                                        b"05c40500f\n", *around(image), archive))).hexdigest()

    def around(image):
        tar = gzip.decompress(iso9660.member(io.BytesIO(image), "images/images.tar.gz").read())
        at = patch_linux.members(tar)["Image"]
        start, end = patch_linux.kernel_payload.archive(tar[at.start:at.end])
        return tar[:at.start + start], tar[at.start + end:]
    player.__dict__.update(
        container="luks1_iso", player="/home/root/pdj/EP0", linux_rootfs=[], linux_kernel="images/images.tar.gz:Image",
        update_closed="kernel", update_room=None, update_start="home/root/scripts/start.sh", update_start_as="./EP0",
        update_rev="images/app.rev")
    player.update_sha256 = write(kernel_file())
    monkeypatch.setenv(modelfw.KERNEL_TOO, "1")
    monkeypatch.setenv(patch_linux.WITHHELD_TOO, "1")
    return types.SimpleNamespace(files=files, write=write)


def test_a_player_inside_its_kernel_stays_closed_without_leave(in_kernel, tmp_path, monkeypatch):
    monkeypatch.delenv(modelfw.KERNEL_TOO)
    refused(tmp_path, "the kernel is never changed here", "sync_fix")
    assert not patch_linux.mods_for("madeup")


def test_a_player_inside_its_kernel_is_changed_and_no_other_byte_of_the_kernel(in_kernel, tmp_path, capsys):
    patch(tmp_path, "sync_fix", "set_recorder")
    (others, old), (others_out, new) = in_kernel.files("in.UPD"), in_kernel.files("out.UPD")
    assert others.pop("images/app.rev") == b"05c40500f\n"
    assert re.fullmatch(rb"05c40500f-[0-9a-f]{8}\n", others_out.pop("images/app.rev")) and others == others_out
    start, end = patch_linux.kernel_payload.archive(old)
    assert patch_linux.kernel_payload.archive(new) == (start, end) and len(new) == len(old)
    assert new[:start] == old[:start] and new[end:] == old[end:]
    _, archive = patch_linux.gunzip(new[start:end], zeros=True)
    found = {name: archive[at.start:at.end] for name, at in patch_linux.members(archive).items()}
    assert found == {ROOT[0][0]: KERNEL_START.replace(b"  ./EP0\n", b"  /home/root/pdj/EP0.start\n"),
                     ROOT[1][0]: program(FIXED), "home/root/pdj/EP0.start": GUARD,
                     "home/root/pdj/EP0.CDJ_SET_RECORDER.so": LIBRARY, ROOT[2][0]: ROOT[2][2], ROOT[3][0]: ROOT[3][2]}
    assert "every byte of that file around it is the maker's" in capsys.readouterr().out


@pytest.mark.parametrize("digits", ["%08X", "%08x"])
def test_the_mods_of_a_player_inside_its_kernel_go_in_one_by_one(in_kernel, player, tmp_path, digits, capsys):
    player.update_sha256 = in_kernel.write(kernel_file(initramfs(digits=digits)), initramfs(digits=digits))
    both = patch(tmp_path, "sync_fix", "set_recorder", target="both.UPD")
    patch(tmp_path, "sync_fix", target="fix.UPD")
    assert patch(tmp_path, "set_recorder", source="fix.UPD", target="a.UPD") == both
    assert patch(tmp_path, "sync_fix", "set_recorder", source="both.UPD", target="c.UPD") == both
    assert "sync_fix already applied" in capsys.readouterr().out
    update = patch_linux.LinuxUpdate(player, str(tmp_path / "key"))
    back = update.encode(both, patch_linux.without_mods(update.decode(both), "madeup"))
    (tmp_path / "back.UPD").write_bytes(back)
    assert in_kernel.files("back.UPD")[0] == in_kernel.files("in.UPD")[0]


@pytest.mark.parametrize("kernel", [kernel_file(code=b"Code" * 1000), kernel_file(initramfs(ROOT[:3]))], ids=["code", "archive"])
def test_a_kernel_somebody_else_changed_is_refused(in_kernel, tmp_path, kernel):
    in_kernel.write(kernel)
    refused(tmp_path, "somebody else changed it", "sync_fix")


def test_a_kernel_that_tells_another_length_is_refused(in_kernel, tmp_path):
    kernel = kernel_file()
    _, end = patch_linux.kernel_payload.archive(kernel)
    at = -(-end // 8) * 8
    in_kernel.write(kernel)
    changed = kernel[:at] + struct.pack("<Q", 5) + kernel[at + 8:]
    with pytest.raises(ValueError, match="does not say the length"):
        patch_linux.kernel_payload.archive(changed)


def test_a_player_that_does_not_fit_in_its_kernel_is_refused(in_kernel, tmp_path):
    (tmp_path / "preload.so").write_bytes(os.urandom(5000))
    refused(tmp_path, "does not fit in the", "set_recorder")


def volume_size(image):
    little, big = struct.unpack("<I", image[16 * 2048 + 80:][:4])[0], struct.unpack(">I", image[16 * 2048 + 84:][:4])[0]
    assert little == big
    return little * 2048


def test_an_archive_that_does_not_fit_goes_to_the_end_of_the_image(player, tmp_path, monkeypatch):
    """One rule: where it was when it fits, else at the end. Either way the
    update holds the same files, is recognised again and passes validate."""
    in_place = patch(tmp_path, "sync_fix", target="place.UPD")
    monkeypatch.setattr(patch_linux.LinuxUpdate, "to_end", True)
    at_end = patch(tmp_path, "sync_fix", target="end.UPD")
    monkeypatch.setattr(patch_linux.LinuxUpdate, "to_end", False)
    assert len(in_place) == (tmp_path / "in.UPD").stat().st_size < len(at_end)
    assert unpacked(tmp_path, "place.UPD") == unpacked(tmp_path, "end.UPD")
    for name, data in (("place.UPD", in_place), ("end.UPD", at_end)):
        with open(str(tmp_path / name), "rb") as f:
            image = open_image("aescbc_sector_iso", f, str(tmp_path / "key")).read()
        assert volume_size(image) == len(image) == len(data) - 16
    rep = validate.verify((tmp_path / "in.UPD").read_bytes(), at_end, "madeup", key=str(tmp_path / "key"))
    assert not rep.failed and "larger than the maker's: images/pdj.tar.gz did not fit where it was" in rep.text()
    assert patch(tmp_path, source="end.UPD", target="same.UPD") == at_end


def test_a_larger_archive_leaves_its_place(player, tmp_path, monkeypatch):
    place = iso9660.room(len(archive()))
    monkeypatch.setattr(patch_linux, "gzip_into", lambda header, content, room: (
        None if room <= place else gzip.compress(content, 0)))
    out = patch(tmp_path, "sync_fix")
    size = len(unpacked(tmp_path, "out.UPD")["images/pdj.tar.gz"])
    assert size > place and len(out) == (tmp_path / "in.UPD").stat().st_size + iso9660.room(size)


def test_replacing_a_file_of_an_image_sets_its_size_in_both_directory_trees():
    image = iso_image({"a/one": b"1" * 70, "a/two": b"2" * 5000})
    offset, = [offset for path, offset, _ in iso9660.files(io.BytesIO(image)) if path == "a/one"]
    record = struct.pack("<I", offset // 2048) + struct.pack(">I", offset // 2048)
    image += record + struct.pack("<I", 70) + struct.pack(">I", 70)       # as in a second tree
    out = iso9660.replace(image, "a/one", b"three")
    assert out.count(record + struct.pack("<I", 5) + struct.pack(">I", 5)) == 2 and len(out) == len(image)
    assert iso9660.member(io.BytesIO(out), "a/one").read() == b"three"
    assert iso9660.replace(out, "a/one", b"1" * 70) == image
    moved = iso9660.replace(image, "a/one", b"3" * 3000)
    end = -(-len(image) // 2048)
    assert len(moved) == (end + 2) * 2048 and moved.count(struct.pack("<I", end) + struct.pack(">I", end)) == 2
    assert iso9660.member(io.BytesIO(moved), "a/one").read() == b"3" * 3000
    assert iso9660.member(io.BytesIO(moved), "a/two").read() == b"2" * 5000
    assert iso9660.without(moved, "a/one") == iso9660.without(image, "a/one") == iso9660.without(out, "a/one")
    with pytest.raises(ValueError, match="somebody else"):
        iso9660.replace(image[:offset + 80] + b"x" + image[offset + 81:], "a/one", b"")


@pytest.mark.parametrize("m", [m for m in map(model.load, model.list_models()) if m.is_linux], ids=lambda m: m.id)
def test_every_linux_player_either_takes_a_patch_or_says_why_not(m):
    patches = patch_linux.mods_for(m.id)
    if m.update_room:
        assert m.update_recovery and m.key == "byok" and len(m.update_sha256) == 64
        assert patches and modelfw.no_update(m.id) is None
    else:
        assert not patches and modelfw.no_update(m.id) == modelfw.NO_UPDATE[m.update_closed]


def test_the_command_lists_the_fix_and_says_why_a_signed_update_is_left_alone():
    def command(*args):
        return run_script("modtools/patch_update.py", "--model", *args)
    listed = command("xdjrx3", "--list").stdout
    assert "\nsync_fix " in listed and listed.startswith("set_recorder ")
    assert "for the CDJ-3000X: the maker signs it" in command("cdj3000x", "--list").stderr


@pytest.mark.parametrize("path", ["docs/mods.md", "web/patch/index.html"])
def test_the_risk_is_told_in_the_same_words_everywhere(path):
    with open(os.path.join(EMU, path), encoding="utf-8") as f:
        text = " ".join(re.sub(r"</?(strong|li)>", " ", f.read()).split())
    assert validate.NOT_TRIED in text and validate.AT_RISK in text


# -- the page (web/patch_linux.js), held to the same updates -------------------------


@pytest.fixture
def page(player, tmp_path):
    """Runs web/patch_update.js on updates of the made-up player: page(*jobs)
    with jobs of (source, target, mods), each looked into and patched."""
    manifest = {"players": {"madeup": export_mods.linux_json("madeup", set())}}
    (tmp_path / "mods.json").write_text(json.dumps(manifest), encoding="utf-8")

    def run(*jobs, key="key"):
        (tmp_path / "jobs.json").write_text(json.dumps([
            {"model": "madeup", "input": str(tmp_path / source), "output": str(tmp_path / target), "mods": mods,
             "key": key and str(tmp_path / key), "inspect": True} for source, target, mods in jobs]))
        done = subprocess.run([NODE, path("web", "test_update.mjs"), str(tmp_path / "jobs.json"),
                               str(tmp_path / "mods.json")], capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)
    return run


def on_page(row):
    return {key: row[key] for key in ("patches", "withheld", "listed")}


def test_the_page_offers_the_recorder_for_the_xdj_rx3(player):
    found = {row["id"]: row for row in export_mods.linux_rows("xdjrx3", set())}
    assert on_page(found["set_recorder"]) == {"patches": {"player": ["cdj_set_recorder"]}, "listed": True, "withheld": None}


def test_the_page_lists_a_withheld_mod_with_its_reason(player, held_back):
    found = {row["id"]: row for row in export_mods.linux_rows("xdjrx3", set())}
    assert on_page(found["set_recorder"]) == {"patches": {"player": []}, "listed": True,
                                              "withheld": "Not yet."}
    assert not found["sync_fix"]["withheld"]


@needs_node
def test_page_and_command_put_the_same_library_in(with_library, player, tmp_path, request):
    page = request.getfixturevalue("page")
    # The row comes from the mod's folder, which has nothing for a made-up player.
    manifest = json.loads((tmp_path / "mods.json").read_text())
    row = {**manifest["players"]["madeup"]["mods"][0], "id": "set_recorder", "patches": {"player": ["cdj_set_recorder"]}}
    manifest["players"]["madeup"]["mods"] = [manifest["players"]["madeup"]["mods"][0], row]
    (tmp_path / "mods.json").write_text(json.dumps(manifest))
    both = ["sync_fix", "set_recorder"]
    patch(tmp_path, *both, target="ours.UPD")
    patch(tmp_path, "sync_fix", target="fix.UPD")
    done = page(("in.UPD", "js.UPD", both), ("ours.UPD", "same.UPD", both), ("fix.UPD", "js2.UPD", ["set_recorder"]))
    assert all(not job.get("error") for job in done), done
    assert [r["fit"] for r in done[0]["inspect"]["rows"]] == ["fits", "fits"]
    assert [r["fit"] for r in done[1]["inspect"]["rows"]] == ["present", "present"]
    tars = [gzip.decompress(unpacked(tmp_path, name)["images/pdj.tar.gz"]) for name in ("ours.UPD", "js.UPD", "js2.UPD")]
    assert tars[0] == tars[1] == tars[2]
    assert (tmp_path / "same.UPD").read_bytes() == (tmp_path / "ours.UPD").read_bytes()
    assert patch(tmp_path, *both, source="js.UPD", target="again.UPD") == (tmp_path / "js.UPD").read_bytes()
    assert any("which guards pdj/rbp.CDJ_SET_RECORDER.so" in " ".join(line) for line in done[0]["checks"])


def test_the_page_has_the_mixers_routine_as_an_option_of_the_recorder(monkeypatch):
    monkeypatch.setenv(patch_linux.WITHHELD_TOO, "1")
    entry = export_mods.linux_json("xdjxz", set())
    found = {row["id"]: row for row in entry["mods"]}
    assert found["mixer_knobs"]["patches"] == {"mixer": ["knobs"]} and found["set_recorder"]["patches"] == {
        "player": ["cdj_set_recorder"]}
    assert (found["mixer_knobs"]["partOf"], found["set_recorder"]["partOf"]) == ("set_recorder", None)
    assert entry["linux"]["mixer"] == "images/MIXER.bin" and list(entry["mixer"]["routines"]) == ["knobs"]
    monkeypatch.delenv(patch_linux.WITHHELD_TOO)
    monkeypatch.setattr(patch_linux, "withheld", lambda mod: "Not yet." if mod == "mixer_knobs" else None)
    entry = export_mods.linux_json("xdjxz", set())
    assert "mixer" not in entry and {row["id"]: row["withheld"] for row in entry["mods"]}["mixer_knobs"] == "Not yet."


@pytest.fixture
def mixer_page(with_mixer, player, tmp_path, request):
    """The page of the made-up player with a mixer chip, whose rows come from the folders of another."""
    page = request.getfixturevalue("page")
    manifest = json.loads((tmp_path / "mods.json").read_text())
    entry = manifest["players"]["madeup"]
    entry["mixer"] = export_mods.image_json("mixer", "madeup", {"knobs"})
    entry["mods"] = [{**entry["mods"][0], "id": mod, "patches": patches} for mod, patches in (
        ("set_recorder", {"player": ["cdj_set_recorder"]}), ("mixer_knobs", {"mixer": ["knobs"]}))]
    (tmp_path / "mods.json").write_text(json.dumps(manifest))
    return page


@needs_node
def test_page_and_command_change_the_mixer_alike(mixer_page, player, tmp_path):
    both = ["set_recorder", "mixer_knobs"]
    patch(tmp_path, "set_recorder", target="ours.UPD")
    patch(tmp_path, "--without", "mixer_knobs", "set_recorder", target="alone.UPD")
    new, alone, later, again = mixer_page(
        ("in.UPD", "js.UPD", both), ("in.UPD", "js1.UPD", ["set_recorder"]), ("alone.UPD", "js2.UPD", both),
        ("ours.UPD", "same.UPD", both))
    for done, fits in ((new, ["fits", "fits"]), (alone, ["fits", "fits"]), (later, ["present", "fits"]),
                       (again, ["present", "present"])):
        assert not done.get("error"), done
        assert done["written"] and [row["fit"] for row in done["inspect"]["rows"]] == fits
    ours, first, second = (unpacked(tmp_path, name) for name in ("ours.UPD", "js.UPD", "js2.UPD"))
    assert ours["images/MIXER.bin"] == first["images/MIXER.bin"] == second["images/MIXER.bin"]
    assert gzip.decompress(ours["images/pdj.tar.gz"]) == gzip.decompress(first["images/pdj.tar.gz"])
    assert unpacked(tmp_path, "js1.UPD")["images/MIXER.bin"] == unpacked(tmp_path, "in.UPD")["images/MIXER.bin"]
    assert (tmp_path / "same.UPD").read_bytes() == (tmp_path / "ours.UPD").read_bytes()
    assert patch(tmp_path, "set_recorder", source="js.UPD", target="back.UPD") == (tmp_path / "js.UPD").read_bytes()
    said = [" ".join(line) for line in new["checks"]]
    assert any(line.startswith("PASS mixer: all") for line in said) and any("bytes of free space" in line for line in said)


@needs_node
def test_the_page_refuses_a_mixer_somebody_else_changed(mixer_page, tmp_path):
    patch(tmp_path, "set_recorder")
    files = unpacked(tmp_path, "out.UPD")
    flash = bytearray(files["images/MIXER.bin"])
    flash[0x2F000] ^= 1
    (tmp_path / "other.UPD").write_bytes(seal(iso_image({**files, "images/MIXER.bin": bytes(flash)})))
    (done,) = mixer_page(("other.UPD", "js.UPD", ["set_recorder"]))
    assert "somebody else changed it" in done["error"]


@needs_node
def test_the_page_knows_a_player_whose_name_does_not_fill_its_place(player, tmp_path, request):
    player.title = "MADEUP"
    (tmp_path / "in.UPD").write_bytes(seal(iso_image({**OTHERS, "images/pdj.tar.gz": archive()}), name=b"MADEUP\0"))
    (done,) = request.getfixturevalue("page")(("in.UPD", "js.UPD", ["sync_fix"]))
    assert not done.get("error") and done["identified"] == {"model": "madeup", "role": "firmware", "version": "1.20"}


def lines_of(rep):
    """A report without the sizes, which differ with the compressor."""
    return [re.sub(r"\d+ bytes", "n bytes", line) for line in rep]


@needs_node
def test_the_page_makes_the_update_the_command_makes(player, page, tmp_path):
    patch(tmp_path, "sync_fix")
    fixed, untouched = page(("in.UPD", "js.UPD", ["sync_fix"]), ("in.UPD", "none.UPD", []))
    assert fixed["identified"] == {"model": "madeup", "role": "firmware", "version": "1.20"}
    assert [row["fit"] for row in fixed["inspect"]["rows"]] == ["fits"] and fixed["report"]["sync_fix"][0] == "applied"
    ours, theirs = unpacked(tmp_path, "out.UPD"), unpacked(tmp_path, "js.UPD")
    assert entries(ours.pop("images/pdj.tar.gz")) == entries(theirs.pop("images/pdj.tar.gz")) and ours == theirs
    data = (tmp_path / "js.UPD").read_bytes()
    assert data[-16:-4] == (tmp_path / "in.UPD").read_bytes()[-16:-4]
    rep = validate.verify((tmp_path / "in.UPD").read_bytes(), data, "madeup", targets={"player"},
                          spans={"player": {"sync_fix": spans_of(player, tmp_path)}}, key=str(tmp_path / "key"))
    assert lines_of(" ".join(line) for line in fixed["checks"]) == lines_of(map(" ".join, rep.lines))
    assert fixed["notChecked"] == rep.not_checked
    assert (tmp_path / "none.UPD").read_bytes() == (tmp_path / "in.UPD").read_bytes()


def spans_of(player, folder):
    spans = {}
    update = patch_linux.LinuxUpdate(player, str(folder / "key"))
    patch_linux.patch(update.decode((folder / "in.UPD").read_bytes()), ["sync_fix"], "madeup", {}, spans)
    return spans["sync_fix"]


@needs_node
def test_page_and_command_know_each_others_updates(player, page, tmp_path, monkeypatch):
    """In place or at the end of the image, made there or here."""
    patch(tmp_path, "sync_fix", target="place.UPD")
    monkeypatch.setattr(patch_linux.LinuxUpdate, "to_end", True)
    patch(tmp_path, "sync_fix", target="end.UPD")
    monkeypatch.setattr(patch_linux.LinuxUpdate, "to_end", False)
    for got, name in zip(page(("place.UPD", "a.UPD", ["sync_fix"]), ("end.UPD", "b.UPD", ["sync_fix"])),
                         ("place.UPD", "end.UPD")):
        assert got["report"]["sync_fix"][0] == "present" and got["inspect"]["rows"][0]["fit"] == "present"
        assert (tmp_path / {"place.UPD": "a.UPD", "end.UPD": "b.UPD"}[name]).read_bytes() == (tmp_path / name).read_bytes()
    page(("in.UPD", "js.UPD", ["sync_fix"]))
    assert patch(tmp_path, "sync_fix", source="js.UPD", target="again.UPD") == (tmp_path / "js.UPD").read_bytes()


@needs_node
def test_the_page_moves_an_archive_that_does_not_fit(player, page, tmp_path):
    noise = b"".join(hashlib.sha256(b"%d" % i).digest() for i in range(400))
    small = iso_image({**OTHERS, "images/pdj.tar.gz": archive()})
    out = iso9660.replace(small, "images/pdj.tar.gz", noise)
    (tmp_path / "small.bin").write_bytes(small)
    (tmp_path / "noise.bin").write_bytes(noise)
    script = tmp_path / "place.mjs"
    script.write_text("import { readFileSync, writeFileSync } from 'node:fs';\n"
                      "import { pathToFileURL } from 'node:url';\n"
                      "const { replaceFile } = await import(pathToFileURL(process.argv[2]));\n"
                      "const read = (name) => new Uint8Array(readFileSync(name));\n"
                      "writeFileSync(process.argv[5], replaceFile(read(process.argv[3]), process.argv[6], read(process.argv[4])));\n")
    subprocess.run([NODE, str(script), path("web", "patch_linux.js"), str(tmp_path / "small.bin"),
                    str(tmp_path / "noise.bin"), str(tmp_path / "moved.bin"), "images/pdj.tar.gz"], check=True, timeout=60)
    assert (tmp_path / "moved.bin").read_bytes() == out and len(out) > len(small)


@needs_node
@pytest.mark.parametrize("change, why", [
    (lambda d: d[:5000] + bytes([d[5000] ^ 1]) + d[5001:], "its CRC-32 does not fit"),
    (lambda d: d[:-512], "no section|cut short|trailer|CRC-32"),
])
def test_the_page_refuses_a_damaged_update(player, page, tmp_path, change, why):
    (tmp_path / "bad.UPD").write_bytes(change((tmp_path / "in.UPD").read_bytes()))
    assert re.search(why, page(("bad.UPD", "out.UPD", ["sync_fix"]))[0]["error"])
    assert not (tmp_path / "out.UPD").exists()


@needs_node
def test_the_page_refuses_another_key_no_key_and_another_version(player, page, tmp_path):
    (tmp_path / "other").write_bytes(b"0" * 44 + b"\n")
    assert "does not open" in page(("in.UPD", "out.UPD", ["sync_fix"]), key="other")[0]["error"]
    assert "give the key" in page(("in.UPD", "out.UPD", ["sync_fix"]), key=None)[0]["error"]
    write(tmp_path, {}, b"1.19")
    assert "made for 1.20 only" in page(("in.UPD", "out.UPD", ["sync_fix"]))[0]["error"]


@needs_node
def test_the_page_refuses_an_update_somebody_else_changed(player, page, tmp_path):
    write(tmp_path, {"images/uImage": b"another kernel"})
    assert "somebody else changed it" in page(("in.UPD", "out.UPD", ["sync_fix"]))[0]["error"]


@pytest.mark.parametrize("error, said", [(OSError(28, "No space left on device"), "No space left"),
                                         (KeyboardInterrupt(), "")])
def test_a_full_disk_or_a_stopped_run_leaves_no_half_update(player, tmp_path, monkeypatch, error, said):
    """And leaves the good one there that was made before."""
    good = patch(tmp_path, "sync_fix")

    class Full(io.FileIO):
        def write(self, data):
            super().write(data[:len(data) // 2])
            raise error
    monkeypatch.setattr(patch_update, "open", lambda path, mode: Full(path, "w") if "w" in mode else open(path, mode),
                        raising=False)
    for target in ("new.UPD", "out.UPD"):
        with pytest.raises((SystemExit, KeyboardInterrupt), match=said):
            patch(tmp_path, "sync_fix", target=target)
    assert (tmp_path / "out.UPD").read_bytes() == good
    assert not (tmp_path / "new.UPD").exists() and not list(tmp_path.glob("*.part"))


def test_an_update_of_another_player_of_that_version_is_said_to_be_one(player, tmp_path):
    (tmp_path / "in.UPD").write_bytes(seal(iso_image({**OTHERS, "images/other.tar.gz": archive()}), name=b"OTHER"))
    refused(tmp_path, "not an update of the MADE-UP", "sync_fix")


def test_a_name_that_is_not_there_is_said_in_a_line(tmp_path):
    r = run_script("modtools/patch_update.py", str(tmp_path / "gone.UPD"), str(tmp_path / "out.UPD"))
    assert r.returncode == 1 and "gone.UPD" in r.stderr and "Traceback" not in r.stderr

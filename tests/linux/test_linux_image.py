# SPDX-License-Identifier: GPL-2.0-or-later
"""The guest image of a Linux player (linux/cpio.py, linux/image.py): the newc
overlay written from the family's manifest, the stand-in table picked by the
profile, and the guest initrd made of the firmware's initramfs and the overlay.
"""
import io
import os
import shutil
import stat
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import model  # noqa: E402
from linux import cpio, image  # noqa: E402
from helpers import cpio_entries  # noqa: E402


def test_writer_entries_read_back_aligned():
    buf = io.BytesIO()
    w = cpio.Writer(buf)
    w.dir("/etc/x", 0o755)
    w.file("/etc/x/a.conf", b"abc", 0o644)
    w.file("/etc/x/empty", b"", 0o600)
    w.symlink("/etc/x/off.service", "/dev/null")
    w.close()
    got = cpio_entries(buf.getvalue())
    assert got == {"etc/x": (stat.S_IFDIR | 0o755, b""),
                   "etc/x/a.conf": (stat.S_IFREG | 0o644, b"abc"),
                   "etc/x/empty": (stat.S_IFREG | 0o600, b""),
                   "etc/x/off.service": (stat.S_IFLNK | 0o777, b"/dev/null")}


@pytest.fixture
def xdjaz():
    return model.load("xdjaz")


@pytest.fixture
def standin_so(tmp_path):
    path = tmp_path / "standin.so"
    path.write_bytes(b"\x7fELF not really")
    return str(path)


def test_the_table_holds_the_picked_rows_with_their_frames(xdjaz):
    family = image.family_dir(xdjaz.linux_family)
    table = image.standin_table(family, xdjaz.standins)
    rows = [line.split() for line in table.splitlines()]
    assert sorted({r[0] for r in rows}) == sorted(xdjaz.standins)
    deck = next(r for r in rows if r[1] == "/dev/subucom_spi5.0")
    assert deck[2] == "framelink"
    assert "idle=0201000000000000000400" + "00ffff0000000200" + "02" in " ".join(deck)
    for r in rows:
        args = dict(a.split("=", 1) for a in r[3:])
        if r[2] == "framelink":
            # The idle bytes stop before the CRC, which must fit in the frame.
            assert len(args["idle"]) // 2 <= int(args["crc"], 0) <= int(args["size"], 0) - 2, r
        if r[2] == "patch":
            assert set(args) == {"sig", "off", "new"}, r
    with pytest.raises(ValueError, match="no row named nope"):
        image.standin_table(family, ["subucom", "nope"])


def test_the_overlay_is_the_family_manifest_filled_in_for_the_model(xdjaz, standin_so):
    got = cpio_entries(image.overlay(xdjaz, standin_so))
    assert got["usr/lib/cdj/standin.so"] == (stat.S_IFREG | 0o755, b"\x7fELF not really")
    assert got["etc/systemd/system/EP147.service.d/cdj-vm.conf"][0] == stat.S_IFREG | 0o644
    assert got["etc/systemd/system/fix-clock.service"] == (stat.S_IFLNK | 0o777, b"/dev/null")
    start = got["usr/lib/cdj/start-player.sh"]
    assert start[0] == stat.S_IFREG | 0o755
    assert b"exec /home/root/pdj/EP147" in start[1]
    assert b"set -- usb1 /media/usb/sda1 usb2 /media/usb/sdb1\n" in start[1] and b"mount $2 vfat" in start[1]
    # The settings outlast the run, on the eMMC image; X comes back if it fails.
    assert b"mount --bind /mnt/settings /home/root/settings" in start[1]
    assert b"Restart=on-failure" in got["etc/systemd/system/x11-only.service.d/cdj-vm.conf"][1]
    # The files the unit's Wi-Fi monitor leaves in /tmp, which the player waits for.
    assert b"/tmp/ccode      JP\n" in got["usr/lib/cdj/wifi-state.tbl"][1]
    assert b"/usr/lib/cdj/wifi-state.tbl" in start[1]
    for name, (_, data) in got.items():
        assert not any(p in name.encode() + data for p in (b"@PLAYER", b"@USB_", b"@BOARD")), name
    assert got["etc/cdj-standin.tbl"][1].decode() == image.sites.place(image.standin_table(
        image.family_dir(xdjaz.linux_family), xdjaz.standins) + image.mod_table("xdjaz"), None)
    assert got["etc/cdj-keys.tbl"][1].decode() == image.cdj_actions.key_table("xdjaz")
    # Same profile, same stand-in: the same bytes, on any host.
    assert image.overlay(xdjaz, standin_so) == image.overlay(xdjaz, standin_so)


def test_guest_initrd_is_the_initramfs_then_the_overlay(xdjaz, standin_so, tmp_path):
    initramfs = b"070701" + b"0" * 102 + b"\0\0"
    (tmp_path / "initramfs.cpio").write_bytes(initramfs)
    path = image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    with open(path, "rb") as f:
        data = f.read()
    assert data == initramfs + image.overlay(xdjaz, standin_so)
    assert (tmp_path / "overlay.cpio").read_bytes() == data[len(initramfs):]

    # Unchanged inputs leave it alone; a new stand-in rebuilds it.
    os.utime(path, (1, 1))
    os.utime(str(tmp_path / "initramfs.cpio"), (0, 0))
    image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    assert os.path.getmtime(path) == 1
    with open(standin_so, "ab") as f:
        f.write(b"v2")
    image.guest_initrd(xdjaz, str(tmp_path), standin_so)
    assert os.path.getmtime(path) != 1
    assert (tmp_path / "guest-initrd.cpio").read_bytes().endswith((tmp_path / "overlay.cpio").read_bytes())


@pytest.mark.parametrize("mid,path", [("djs1000", "/root/pdj/EP113_Main_R"), ("xdjrx3", "/root/pdj/rbp"), ("xdjrx", "/root/pioneer/rbp")])
def test_the_patch_rows_are_placed_in_the_player_whatever_arguments_it_starts_with(mid, path, standin_so, tmp_path, monkeypatch):
    with open(str(tmp_path / "initramfs.cpio"), "wb") as f:
        w = cpio.Writer(f)
        w.file(path, b"the player", 0o755)
        w.close()
    placed_in = []
    monkeypatch.setattr(image.sites, "place", lambda table, player: placed_in.append(player) or table)
    image.guest_initrd(model.load(mid), str(tmp_path), standin_so)
    assert placed_in == [b"the player"]


def test_the_cabinet_goes_where_the_start_script_copies_it_into_the_settings(standin_so, tmp_path):
    cdj3000x = model.load("cdj3000x")
    (tmp_path / "cabinet" / "encryption").mkdir(parents=True)
    (tmp_path / "cabinet" / "encryption" / "cacert.pem").write_bytes(b"pem")
    got = cpio_entries(image.overlay(cdj3000x, standin_so, cabinet=str(tmp_path / "cabinet")))
    assert got["usr/lib/cdj/cabinet/encryption/cacert.pem"] == (stat.S_IFREG | 0o644, b"pem")
    start = got["usr/lib/cdj/start-player.sh"][1]
    assert start.index(b"mount --bind /mnt/settings") < start.index(b"cp -a /usr/lib/cdj/cabinet /home/root/settings/")
    assert not any(name.startswith("usr/lib/cdj/cabinet") for name in cpio_entries(image.overlay(cdj3000x, standin_so)))


def test_the_xdjaz_paces_its_screen_by_the_high_fps_knob(xdjaz):
    rows = [line.split() for line in image.mod_table(xdjaz.id).splitlines()]
    frame = next(r for r in rows if r[0] == "xdjaz_frame")
    assert dict(a.split("=", 1) for a in frame[3:]) == {"sig": "1e700000,4b000020,7100041f,54?????d,f9402260",
                                                        "off": "8", "new": "0x7100001f", "knob": "CDJ_GUI_FRAME_MS"}


def test_the_vsync_patch_writes_its_branch_while_the_word_before_is_original(xdjaz):
    rows = [dict(a.split("=", 1) for a in line.split()[3:])
            for line in image.standin_table(image.family_dir(xdjaz.linux_family), xdjaz.standins).splitlines()
            if line.startswith("xdjaz_vsync ")]
    branch, movi = rows
    # The branch goes in first, on the word after the one the second row then overwrites.
    assert branch["sig"] == movi["sig"]
    assert int(branch["off"], 0) == int(movi["off"], 0) + 4


def test_the_cdj3000_vsync_patch_is_written_last_word_first():
    m = model.load("cdj3000")
    rows = [dict(a.split("=", 1) for a in line.split()[3:])
            for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()
            if line.startswith("c3000_vsync ")]
    assert [int(r["off"], 0) for r in rows] == [8, 4, 0, 8, 4, 0]
    # In each copy, a row's word before is the one the next row then overwrites, still original.
    assert len({r["sig"] for r in rows[:3]}) == len({r["sig"] for r in rows[3:]}) == 1
    assert rows[0]["sig"] != rows[3]["sig"]


def test_the_start_script_hands_the_kernel_command_lines_knobs_to_the_player(xdjaz, standin_so):
    start = cpio_entries(image.overlay(xdjaz, standin_so))["usr/lib/cdj/start-player.sh"][1].decode()
    assert "/proc/cmdline" in start and 'CDJ_*=*) export "$arg"' in start
    assert start.index("/proc/cmdline") < start.index("exec /home/root/pdj/EP147")


@pytest.fixture
def xdjxz():
    return model.load("xdjxz")


def test_the_xdjxz_links_are_sealed_over_swapped_words_one_period_apart(xdjxz):
    rows = [line.split() for line in image.standin_table(image.family_dir(xdjxz.linux_family),
                                                         xdjxz.standins).splitlines()]
    links = [dict(a.split("=", 1) for a in r[3:]) for r in rows if r[2] == "framelink"]
    assert [int(a["unit"]) for a in links] == [0, 1, 2, 3, 4]
    assert [int(a["size"], 0) for a in links] == [36, 20, 56, 148, 148]
    # The CRC sits in the upper half of the last 32-bit word, over the words before it;
    # a jog CPU's 24 bytes end so within the 148 the player clocks.
    assert [int(a["crc"], 0) for a in links] == [34, 18, 54, 22, 22]
    for a in links:
        assert int(a["crc_len"], 0) == int(a["crc"], 0) - 2
        assert a["crc_swap32"] == "1" and int(a["period"]) > 0
    # Both decks' tempo sliders sit on their centres.
    assert links[0]["idle"] == "0020000000000020" "0000000000200000" "00000020"
    auth = next(r for r in rows if r[2] == "i2creg")
    assert auth[1] == "/dev/i2c-1" and auth[3].startswith("regs=0501")


@pytest.mark.skipif(not shutil.which("sh"), reason="no sh")
@pytest.mark.parametrize("player, says", [
    ("kill -SEGV $$", "start-player: the player died of signal 11; start it again"),
    ("exit 3", "start-player: the player ended by itself (exit code 3); start it again")])
def test_the_console_says_that_the_player_is_gone(xdjxz, standin_so, player, says):
    start = cpio_entries(image.overlay(xdjxz, standin_so))["usr/lib/cdj/start-player.sh"][1].decode()
    end = start[start.index('\n"$@"\n'):]
    run = subprocess.run(["sh", "-c", end, "start-player", "sh", "-c", player], capture_output=True, text=True, timeout=20)
    assert run.stdout.splitlines()[-1] == says


def test_the_xdjxz_overlay_starts_the_player_from_busybox_init(xdjxz, standin_so):
    got = cpio_entries(image.overlay(xdjxz, standin_so))
    assert got["init"] == (stat.S_IFLNK | 0o777, b"/sbin/init")
    assert got["etc/inittab"][1] == b"::once:/usr/lib/cdj/start-player.sh\n"
    start = got["usr/lib/cdj/start-player.sh"][1]
    assert b"set -- /root/pdj/rbp -t -r\n" in start and b"Revision : 63712/" in start
    assert b"set -- usb1 /media/usb1/sda1 usb2 /media/usb2/sdb1\n" in start and b"\"/run/cdj/udev_$1\"" in start
    assert b"disable-module=gal" in got["usr/etc/directfbrc"][1]
    for name, (_, data) in got.items():
        assert not any(p in name.encode() + data for p in (b"@PLAYER", b"@USB_", b"@BOARD")), name


@pytest.mark.parametrize("family", sorted(os.listdir(image.FAMILIES)))
def test_every_family_has_its_loopback_up_without_pro_dj_link(family):
    """systemd brings the loopback up itself; a family whose overlay replaces
    the unit's rc scripts does it in its start script, whatever the run has."""
    folder = image.family_dir(family)
    with open(os.path.join(folder, "overlay.list"), encoding="utf-8") as f:
        paths = {line.split()[1] for line in f if line.strip() and not line.startswith("#")}
    if "/etc/inittab" not in paths:
        assert any(path.startswith("/etc/systemd/system/") for path in paths)
        return
    with open(os.path.join(folder, "overlay", "start-player.sh"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    # Not indented: in no "if", loop or function.
    assert lines.index("ifconfig lo 127.0.0.1 up") < lines.index('"$@"')


def test_the_boot_logo_is_drawn_top_left_on_a_black_screen_sized_frame(xdjxz, standin_so, tmp_path):
    ppm = tmp_path / "bootlogo.ppm"
    ppm.write_bytes(b"P6\n2 1\n255\n" + bytes([10, 20, 30, 40, 50, 60]))
    frame = image.boot_logo_frame(str(ppm), "3x2")
    assert frame == bytes([30, 20, 10, 0, 60, 50, 40, 0] + [0] * 16)

    (tmp_path / "initramfs.cpio").write_bytes(b"070701" + b"0" * 102 + b"\0\0")
    ppm.write_bytes(b"P6\n800 480\n255\n" + bytes(800 * 480 * 3))
    image.guest_initrd(xdjxz, str(tmp_path), standin_so)
    got = cpio_entries((tmp_path / "overlay.cpio").read_bytes())
    assert got["usr/lib/cdj/bootlogo.fb"] == (stat.S_IFREG | 0o644, bytes(800 * 480 * 4))
    # Without a logo, the player's loading screen takes its place.
    assert cpio_entries(image.overlay(xdjxz, standin_so))["usr/lib/cdj/bootlogo.fb"][1] == \
        image.title_frame("XDJ-XZ", "800x480")


@pytest.mark.parametrize("title,screen", [("XDJ-AZ", "1280x800"), ("CDJ-3000X", "1280x800"),
                                          ("CDJ-2000NXS2", "800x480"), ("XDJ-1000MK2", "800x480")])
def test_the_loading_screen_names_the_player_centred_on_a_dark_screen(title, screen):
    width, height = map(int, screen.split("x"))
    frame = image.title_frame(title, screen)
    assert len(frame) == width * height * 4
    pixels = [frame[i:i + 4] for i in range(0, len(frame), 4)]
    back = bytes(image.LOADING_BACK[::-1]) + b"\0"
    assert pixels[0] == pixels[-1] == back
    lit = [i for i, p in enumerate(pixels) if p == bytes(image.LOADING_TITLE[::-1]) + b"\0"]
    xs, ys = [i % width for i in lit], [i // width for i in lit]
    # The name spans most of the width, centred both ways; nothing else is drawn in its colour.
    assert abs((min(xs) + max(xs)) - width) <= 2 and max(xs) - min(xs) > width // 3
    assert min(ys) > height // 4 and max(ys) < height // 2 + height // 8
    assert set(pixels) == {back, bytes(image.LOADING_TITLE[::-1]) + b"\0", bytes(image.LOADING_LINE[::-1]) + b"\0"}


def test_the_xdjaz_shows_its_loading_screen_until_the_players_window(xdjaz, standin_so):
    got = cpio_entries(image.overlay(xdjaz, standin_so))
    assert got["usr/lib/cdj/bootlogo.fb"][1] == image.title_frame("XDJ-AZ", "1280x800")
    # On the framebuffer from early boot, then on X by the stand-in, from the frame.
    unit = got["etc/systemd/system/boot-logo.service"][1]
    assert b"cat /usr/lib/cdj/bootlogo.fb > /dev/fb0" in unit and b"DefaultDependencies=no" in unit
    assert got["etc/systemd/system/sysinit.target.wants/boot-logo.service"][1] ==         b"/etc/systemd/system/boot-logo.service"
    start = got["usr/lib/cdj/start-player.sh"][1].decode()
    assert "STANDIN_LOADING=/usr/lib/cdj/bootlogo.fb" in start
    # Set for the player alone, after the last command the script runs under the stand-in.
    assert start.index("STANDIN_LOADING") < start.index("exec /home/root/pdj/EP147")
    assert "$(" not in start[start.index("STANDIN_LOADING"):]


def test_every_players_name_has_glyphs():
    for mid in model.list_models():
        title = model.load(mid).title
        assert set(title) <= set(image.GLYPHS), title


@pytest.mark.parametrize("mid,sizes,crcs", [
    ("xdjrx3", [100, 104, 148, 148], [0x62, 0x1a, 0x16, 0x16]),
    ("xdjrx2", [100, 104], [0x62, 0x1a]),
    ("xdjrr", [100], [0x62]),
    ("xdjrx", [100], [0x62]),
])
def test_the_other_imx6_players_links_are_sealed_where_their_frames_put_the_crc(mid, sizes, crcs):
    m = model.load(mid)
    rows = [line.split() for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()]
    links = [dict(a.split("=", 1) for a in r[3:]) for r in rows if r[2] == "framelink"]
    assert [int(a["unit"]) for a in links] == list(range(len(sizes)))
    assert [int(a["size"], 0) for a in links] == sizes
    # The SUB MCU is read 104 bytes at a time; its 28-byte frame ends in the CRC word,
    # as a jog CPU's 24 bytes do within the 148 the player clocks.
    assert [int(a["crc"], 0) for a in links] == crcs
    assert [int(a["crc_len"], 0) for a in links] == [c - 2 for c in crcs]
    assert len([r for r in rows if r[2] == "alsa"]) == 1


def idle_frames(mid):
    m = model.load(mid)
    rows = [line.split() for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()]
    return {r[1]: bytes.fromhex(dict(a.split("=", 1) for a in r[3:])["idle"]) for r in rows
            if r[2] == "framelink" and any(a.startswith("idle=") for a in r[3:])}


def u10(frame, at):
    return frame[at] | frame[at + 1] << 8


@pytest.mark.parametrize("mid", ["xdjrx3", "xdjrx2"])
def test_the_rx_mixers_idle_with_the_decks_selected_and_the_faders_up(mid):
    frames = idle_frames(mid)
    eup, sub = frames["/dev/subucom_spi1.0"], frames["/dev/subucom_spi2.0"]
    assert (eup[0x24 + 0xf] >> 6, eup[0x34 + 0xf] >> 6) == (2, 2)
    assert [u10(eup, ch + knob) for ch in (0x24, 0x34) for knob in (0, 2, 4, 6, 0xa)] == [512] * 10
    assert (u10(eup, 0x4a), u10(sub, 0x0e), u10(sub, 0x12), u10(sub, 0x16)) == (1023, 1023, 1023, 512)


def test_the_xdjrx_mixer_idles_with_the_decks_selected_and_the_faders_up():
    eup = idle_frames("xdjrx")["/dev/subucom_spi1.0"]
    assert (eup[0x24 + 0xf], eup[0x34 + 0xf]) == (0x80, 0x80)
    assert [u10(eup, ch + knob) for ch in (0x24, 0x34) for knob in (0, 2, 4, 6, 0xa)] == [512] * 10
    assert (u10(eup, 0x2c), u10(eup, 0x3c), u10(eup, 0x4a), u10(eup, 0x4e)) == (1023, 1023, 1023, 512)


def test_the_rr_mixer_idles_with_the_faders_up():
    eup = idle_frames("xdjrr")["/dev/subucom_spi1.0"]
    assert [u10(eup, ch + knob) for ch in (0x24, 0x30) for knob in (0, 2, 4, 6, 0xa)] == [512] * 10
    assert (u10(eup, 0x2c), u10(eup, 0x38), u10(eup, 0x42), u10(eup, 0x52)) == (1023, 1023, 1023, 512)


def az_level(frame, top, low, shift):
    return frame[top] << 2 | frame[low] >> shift & 3


def test_the_xdjaz_mixer_idles_with_the_levels_up_and_the_knobs_centred():
    mixer = idle_frames("xdjaz")["/dev/subucom_spi3.0"]
    faders = [az_level(mixer, 0x0a + n, 0x0e, 6 - 2 * n) for n in range(4)]
    knobs = [az_level(mixer, 0x24 + 5 * ch + k, 0x28 + 5 * ch, 6 - 2 * k) for ch in range(4) for k in range(4)]
    assert faders == [1023] * 4
    assert knobs == [512] * 16
    assert (az_level(mixer, 0x0f, 0x10, 0), az_level(mixer, 0x38, 0x3c, 6)) == (512, 1023)
    assert [az_level(mixer, 0x39 + k, 0x3c, 4 - 2 * k) for k in range(3)] == [512] * 3


def test_the_xdjaz_tap_levels_read_its_mixer_link():
    m = model.load("xdjaz")
    rows = [line.split() for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()]
    alsa = dict(a.split("=", 1) for a in next(r for r in rows if r[2] == "alsa")[3:])
    links = {int(a["unit"]): a for a in (dict(x.split("=", 1) for x in r[3:]) for r in rows if r[2] == "framelink")}
    levels = alsa["fader"].split(",") + [alsa["master"]]
    assert len(levels) - 1 == len(alsa["mix"].split(","))
    for level in levels:
        unit, top, low, shift = (int(v, 0) for v in level.split(":"))
        assert max(top, low) < int(links[unit]["crc"], 0) and shift in (0, 2, 4, 6)


def test_a_mod_with_two_knobs_switches_its_library_on_by_the_first(tmp_path, monkeypatch):
    folder = tmp_path / "made_up" / "xdjrx3"
    folder.mkdir(parents=True)
    (tmp_path / "made_up" / "mod.conf").write_text("MOD_ENV=CDJ_FIRST+CDJ_SECOND\n")
    (folder / "preload.so").write_bytes(b"the library")
    (tmp_path / "initramfs.cpio").write_bytes(b"")
    monkeypatch.setattr(image, "MODS", str(tmp_path))
    monkeypatch.setattr(image.cpio, "member", lambda initramfs, name: None)
    m = model.load("xdjrx3")
    assert not image.with_libraries(m, set(), str(tmp_path / "initramfs.cpio"))
    # The mod's own switch, as setup and start set it: both knobs.
    got = image.with_libraries(m, {"CDJ_FIRST", "CDJ_SECOND"}, str(tmp_path / "initramfs.cpio"))
    assert [name for name, _data in got] == ["/root/pdj/rbp.start", "/root/pdj/rbp.CDJ_FIRST.so"]


def test_a_mods_library_goes_in_as_in_an_update_while_its_knob_is_on(standin_so, tmp_path):
    m, program = model.load("xdjrx3"), "/root/pdj/rbp"
    library, guard = program + ".CDJ_SET_RECORDER.so", program + ".start"
    (_mod, _knob, shipped), = image.shipped_libraries(m.id)

    def guest(on, *there):
        with open(tmp_path / "initramfs.cpio", "wb") as f:
            w = cpio.Writer(f)
            for path in there:
                w.file(path, b"the update's", 0o755)
            w.close()
        with open(image.guest_initrd(m, str(tmp_path), standin_so, on=on), "rb") as f:
            f.seek(os.path.getsize(tmp_path / "initramfs.cpio"))
            return {"/" + name: entry for name, entry in cpio_entries(f.read()).items()}

    assert not {library, guard} & set(guest(()))
    got = guest({"CDJ_SET_RECORDER"})
    with open(shipped, "rb") as f:
        assert got[library] == (stat.S_IFREG | 0o755, f.read())
    with open(os.path.join(image.family_dir(m.linux_family), "program.start"), "rb") as f:
        assert got[guard] == (stat.S_IFREG | 0o755, f.read())
    # The library that came with the update is the one that runs.
    assert not {library, guard} & set(guest({"CDJ_SET_RECORDER"}, library, guard))


@pytest.mark.skipif(not shutil.which("sh"), reason="no sh")
@pytest.mark.parametrize("guarded", [False, True])
def test_the_guard_of_the_libraries_is_started_when_there_is_one(standin_so, tmp_path, guarded):
    start = cpio_entries(image.overlay(model.load("xdjrx3"), standin_so))["usr/lib/cdj/start-player.sh"][1].decode()
    lines = start[start.index("set -- /root/pdj/rbp"):start.index('"$@"\ncode=$?')] + 'echo "$@"'
    (tmp_path / "rbp").write_text("")
    if guarded:
        (tmp_path / "rbp.start").write_text("")
    script = lines.replace("/root/pdj/rbp", "./rbp").replace("$(cat /proc/cmdline)", "quiet").replace("export HOME", "#")
    ran = subprocess.run(["sh", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert ran.stdout.strip() == ("./rbp.start -r" if guarded else "./rbp -r"), ran.stderr

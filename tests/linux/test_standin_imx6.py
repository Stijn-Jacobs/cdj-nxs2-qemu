# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX6 players' sub-CPU links (linux/standin/kinds/framelink.c) on the
XDJ-XZ's own stand-in rows: every frame is sealed with a CRC-16/X-25 over its
body read as byte-swapped 32-bit words, in the upper half of its last word,
both the idle frame and one a panel line has changed. Built on the host from
tests/linux/standin_panel.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

import cdj_actions  # noqa: E402
from launcher import model  # noqa: E402
from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    out = str(tmp_path_factory.mktemp("standin") / "standin_panel")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "linux", "standin_panel.c"), "-lpthread"],
                   check=True)
    return out


def crc_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


def swapped_words(body):
    return b"".join(body[i:i + 4][::-1] for i in range(0, len(body), 4))


def xz_links():
    m = model.load("xdjxz")
    rows = image.standin_table(image.family_dir(m.linux_family), ["subucom"]).splitlines()
    return rows, [dict(a.split("=", 1) for a in r.split()[3:]) for r in rows]


def read_frames(runner, steps):
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    return [bytes.fromhex(line) for line in out]


def test_each_link_reads_its_idle_frame_sealed_over_swapped_words(runner):
    rows, args = xz_links()
    steps = ["row " + r for r in rows]
    steps += ["open %d" % i for i in range(len(rows))] + ["read %d" % i for i in range(len(rows))]
    frames = read_frames(runner, steps)
    for frame, a in zip(frames, args):
        size, crc_at, crc_len = (int(a[k], 0) for k in ("size", "crc", "crc_len"))
        assert len(frame) == size
        assert int.from_bytes(frame[crc_at:crc_at + 2], "little") == crc_x25(swapped_words(frame[:crc_len]))
    # Before a jog CPU's first answer the player reads its version all the same:
    # below 0x400 it blinks the deck's DIRECTION for good.
    for frame, a in zip(frames, args):
        if "cdj.deck" in a.get("mcu", ""):
            assert int.from_bytes(frame[0x12:0x14], "little") == 0x408
    # The panel link starts from its idle frame: both tempo sliders centred.
    idle = bytes.fromhex(args[0]["idle"])
    assert frames[0][:len(idle)] == idle


def test_a_panel_line_changes_the_mixer_frame_and_its_seal(runner):
    rows, args = xz_links()
    mixer = next(i for i, a in enumerate(args) if a["unit"] == "2")
    steps = ["row " + r for r in rows] + ["open %d" % mixer, "read %d" % mixer,
                                          "line 2 19 6 1", "read %d" % mixer]
    idle, pressed = read_frames(runner, steps)
    crc_at, crc_len = int(args[mixer]["crc"], 0), int(args[mixer]["crc_len"], 0)
    assert pressed[19] == idle[19] | 0x40
    assert int.from_bytes(pressed[crc_at:crc_at + 2], "little") == crc_x25(swapped_words(pressed[:crc_len]))


def djs_touch_pixel(frame):
    """Where v1.22 puts a touch without a calibration file, None for counts it
    takes as no touch."""
    x, y = int.from_bytes(frame[0x5E:0x60], "little"), int.from_bytes(frame[0x60:0x62], "little")
    if not (50 <= x <= 959 and 53 <= y <= 895):
        return None
    return (940 - x) * 720 / 868 + 40, (y - 87) * 405 / 779 + 29


def test_the_djs1000_touch_map_is_where_the_player_moved_its_pointer():
    moved = {(928, 181): (50, 78), (119, 689): (721, 342), (788, 548): (166, 269),
             (189, 177): (663, 76), (904, 345): (70, 163)}
    for (x, y), pointer in moved.items():
        frame = bytes(0x5E) + x.to_bytes(2, "little") + y.to_bytes(2, "little")
        assert tuple(map(round, djs_touch_pixel(frame))) == pointer


def tablet(px, py):
    return (px * 2 + 1) * 32768 // 1600, (py * 2 + 1) * 32768 // 960


def test_a_tablet_press_is_a_touch_in_the_djs1000_panel_frame_until_it_is_let_go(runner):
    row, = image.standin_table(image.family_dir("imx6-pdj"), ["subucom_djs"]).splitlines()
    places = [(30, 12), (770, 12), (30, 445), (770, 445), (400, 240)]
    steps = ["row " + row, "open 0", "read 0"]
    for px, py in places:
        steps += ["touch 1 %d %d" % tablet(px, py), "read 0", "touch 0 %d %d" % tablet(px, py), "read 0"]
    idle, *frames = read_frames(runner, steps)
    assert djs_touch_pixel(idle) is None
    for (px, py), touched, released in zip(places, frames[::2], frames[1::2]):
        x, y = djs_touch_pixel(touched)
        assert abs(x - px) <= 2 and abs(y - py) <= 2
        assert int.from_bytes(touched[0x7C:0x7E], "little") == crc_x25(touched[:0x7C])
        assert touched[:0x5E] == idle[:0x5E] and touched[0x62:0x7C] == idle[0x62:0x7C]
        assert released == idle


def test_a_fast_drag_never_jumps_past_what_the_djs1000_takes_as_one_touch(runner):
    row, = image.standin_table(image.family_dir("imx6-pdj"), ["subucom_djs"]).splitlines()
    out = read_frames(runner, ["row " + row, "open 0", "touch 1 %d %d" % tablet(100, 100), "read 0",
                               "touch 1 %d %d" % tablet(700, 400), "touch 0 %d %d" % tablet(700, 400)] + ["read 0"] * 40)
    raw = [(int.from_bytes(f[0x5E:0x60], "little"), int.from_bytes(f[0x60:0x62], "little")) for f in out]
    down = raw[:raw.index((0, 0))]
    assert all(abs(a - b) <= 32 for p, q in zip(down, down[1:]) for a, b in zip(p, q))
    x, y = djs_touch_pixel(out[len(down) - 1])
    assert abs(x - 700) <= 2 and abs(y - 400) <= 2
    assert set(raw[len(down):]) == {(0, 0)}


@pytest.mark.parametrize("name", ["djs1000", "tsp16"])
def test_the_touch_strips_link_has_news_only_when_the_finger_moves_and_no_tap_is_lost(runner, name):
    m = model.load(name)
    rows = image.standin_table(image.family_dir(m.linux_family), ["strip_djs", "panel_djs"]).splitlines()
    assert {"strip_djs", "panel_djs"} <= set(m.standins)
    strip = cdj_actions.player_actions(name).resolve("touch_strip")
    lines = ["line t1 " + d for d in (strip.at(0.5), strip.hold_datagram())]
    steps = ["row " + r for r in rows] + ["open 0", "ready 0", *lines, "ready 0", "read 0", "ready 0",
                                          "line t1 " + strip.at(1), "line t1 " + strip.release_datagram(), "read 0",
                                          "ready 0", *lines, "line t1 " + strip.release_datagram(), "read 0", "ready 0",
                                          "read 0", "ready 0", *lines, "read 0", "gone", "ready 0", "read 0"]
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    # Each read as the player takes it: the height and whether a finger is there.
    news = [line == "1" if len(line) == 1 else (bytes.fromhex(line)[0], bytes.fromhex(line)[1] >> 7) for line in out]
    assert news == [False, True, (64, 1), False, (127, 0), False, (64, 1), True, (64, 0), False, (64, 1), True, (64, 0)]

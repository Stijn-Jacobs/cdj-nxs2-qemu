# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX6 players' sub-CPU links (linux/standin/kinds/framelink.c) on the
XDJ-XZ's own stand-in rows: every frame is sealed with a CRC-16/X-25 over its
body read as byte-swapped 32-bit words, in the upper half of its last word,
both the idle frame and one a panel line has changed. Built on the host from
tests/standin_panel.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import model  # noqa: E402
from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX sockets and threads")
    out = str(tmp_path_factory.mktemp("standin") / "standin_panel")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "standin_panel.c"), "-lpthread"],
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

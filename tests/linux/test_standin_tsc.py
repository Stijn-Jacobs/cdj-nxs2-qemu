# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX6 players' touch controller (linux/standin/kinds/tsc.c) on the
XDJ-XZ's own row: a tablet position becomes the ADC counts that the player's
calibration maps back to the same screen pixel. Built on the host from
tests/linux/standin_tsc.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")
TABLET = 32767


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX sockets and threads")
    out = str(tmp_path_factory.mktemp("standin") / "standin_tsc")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "linux", "standin_tsc.c"), "-lpthread"],
                   check=True)
    return out


def run(runner, steps):
    row = image.standin_table(image.family_dir("imx6-pdj"), ["tsc2007"]).strip()
    script = "\n".join(["row " + row, f"range 0 {TABLET} 0 {TABLET}"] + steps) + "\n"
    out = subprocess.run([runner], input=script, capture_output=True, text=True, check=True).stdout
    return [line.split() for line in out.splitlines()]


def player_pixel(sample):
    """TouchPanel::commRxDataProc's mapping with the TI table (rbp v1.26):
    pressed only past each axis's minimum, x counted from the right edge."""
    pressed, x, y = sample[0], int.from_bytes(sample[2:4], "little"), int.from_bytes(sample[4:6], "little")
    if not (pressed and x > 75 and y > 88):
        return None
    return 800 - (x - 75) * 800 // 3904, (y - 88) * 480 // 3868


@pytest.mark.parametrize("px, py", [(0, 0), (400, 240), (799, 479), (123, 456)])
def test_a_tablet_position_reaches_the_player_as_its_own_pixel(runner, px, py):
    x, y = (px * 2 + 1) * (TABLET + 1) // 1600, (py * 2 + 1) * (TABLET + 1) // 960
    ready, sample, _ = run(runner, [f"post 1 {x} {y}", "read"])[0]
    gx, gy = player_pixel(bytes.fromhex(sample))
    assert ready == "1" and abs(gx - px) <= 1 and gy == py


def test_a_release_reads_as_not_pressed_and_only_pressed_reads_count(runner):
    out = run(runner, ["post 1 100 100", "read", "read", "post 0 100 100", "read"])
    assert [o[2] for o in out] == ["1", "2", "2"]
    assert player_pixel(bytes.fromhex(out[2][1])) is None


def test_the_device_polls_readable_only_with_a_new_sample(runner):
    out = run(runner, ["post 1 100 100", "read", "read"])
    assert [o[0] for o in out] == ["1", "0"]

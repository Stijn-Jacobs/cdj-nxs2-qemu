# SPDX-License-Identifier: GPL-2.0-or-later
"""The framebuffer stand-in (linux/standin/kinds/fbdev.c) of the i.MX6 players:
the page the player shows reaches the real framebuffer whole, what changed of
it in one write. Built on the host from tests/linux/standin_fbdev.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CC = shutil.which("gcc") or shutil.which("cc")
# More compiler options, for a host whose C library lacks Linux's headers.
CFLAGS = os.environ.get("STANDIN_TEST_CFLAGS", "").split()


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not (sys.platform.startswith("linux") or CFLAGS):
        pytest.skip("no C compiler for Linux")
    out = str(tmp_path_factory.mktemp("standin") / "standin_fbdev")
    subprocess.run([CC, "-O1", "-Wall", *CFLAGS, "-o", out, os.path.join(EMU, "tests", "linux", "standin_fbdev.c"),
                    "-ldl"], check=True)
    return out


def run(runner, tmp_path, *steps):
    """What each copy wrote, as "<row>+<rows>", and each show's rows, as "<first pixel>:<last pixel>"."""
    screen = tmp_path / "fb0"
    screen.write_bytes(bytes(40 * 6))
    out = subprocess.run([runner, str(screen)], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout
    return [line.split() for line in out.splitlines()]


def row(pixel):
    return "%s:%s" % (pixel, pixel)


def test_a_picture_goes_out_in_one_write(runner, tmp_path):
    first, still, changed, shown = run(runner, tmp_path, "copy", "copy", "fill 1 2 11", "fill 4 1 22", "copy", "show")
    assert (first, still, changed) == (["0+6"], [], ["1+4"])
    assert shown == [row(p * 4) for p in ("00", "11", "11", "00", "22", "00")]


def test_a_16_bit_page_is_converted(runner, tmp_path):
    # 0x1f1f: red 3, green 0x38, blue 0x1f.
    _, _, shown = run(runner, tmp_path, "mode 16 0 8", "copy", "fill 2 1 1f", "copy", "show")
    assert shown[1:4] == [row("00000000"), row("0018e3ff"), row("00000000")]


def test_the_page_panned_to_is_shown(runner, tmp_path):
    copied, shown = run(runner, tmp_path, "fill 6 6 33", "mode 32 6 8", "copy", "show")
    assert copied == ["0+6"] and shown == [row("33333333")] * 6


def test_a_write_that_took_a_part_goes_on(runner, tmp_path):
    _, copied, shown = run(runner, tmp_path, "copy", "fill 1 4 44", "short 60", "copy", "show")
    assert copied == ["1+1.5", "2.5+2.5"]
    assert shown == [row("00000000")] + [row("44444444")] * 4 + [row("00000000")]


def test_a_picture_the_screen_did_not_take_comes_again(runner, tmp_path):
    _, lost, again, shown = run(runner, tmp_path, "copy", "fill 1 4 55", "fail", "copy", "copy", "show")
    assert (lost, again) == ([], ["0+6"])
    assert shown[1:5] == [row("55555555")] * 4


def test_nothing_of_the_last_mode_stays_beside_a_narrower_one(runner, tmp_path):
    _, _, shown = run(runner, tmp_path, "fill 0 6 ff", "copy", "mode 32 6 2", "copy", "show")
    assert shown == [row("00000000")] * 6

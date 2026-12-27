# SPDX-License-Identifier: GPL-2.0-or-later
"""The device at 0x70 on the DJM-900NXS2's I2C1 (hw/dj/boards/djm900nxs2/djm900nxs2.c), its frame code compiled on its
own: the reply passes the main's check and gives back the settings the main sent, which it reads for until they match."""
import os
import shutil
import subprocess

import pytest

BOARD = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "hw", "dj", "boards", "djm900nxs2", "djm900nxs2.c")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
MAIN = r"""
int main(void)
{
    DjmFrame f = {0};
    for (int i = 1; i < 33; i += i) {           /* a frame, then its answer */
        djm_frame_start(&f, true);
        for (int k = 0; k < 32; k++) {
            djm_frame_write(&f, k == 0 ? 0x80 | i : k >= 3 && k <= 10 ? i + k : 0);
        }
        djm_frame_start(&f, false);
        for (int k = 0; k < 32; k++) {
            printf("%d ", djm_frame_read(&f));
        }
        puts("");
    }
}
"""


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_the_reply_repeats_the_settings_and_passes_the_mains_check(tmp_path):
    with open(BOARD, encoding="utf-8") as f:
        src = f.read()
    code = src[src.index("#define FRAME_LEN"):src.index("#define FRAME_I2C")]
    c = tmp_path / "frame.c"
    c.write_text("#include <stdbool.h>\n#include <stdint.h>\n#include <stdio.h>\n#include <string.h>\n" + code + MAIN)
    subprocess.run([CC, "-Wall", "-Werror", "-o", str(tmp_path / "frame"), str(c)], check=True)
    out = subprocess.run([str(tmp_path / "frame")], check=True, capture_output=True, text=True).stdout
    replies = [[int(x) for x in line.split()] for line in out.splitlines()]
    assert len(replies) == 6
    for i, r in zip((1, 2, 4, 8, 16, 32), replies):
        assert r[0] == i and r[31] == sum(r[:31]) & 0x7F
        assert r[30] & 0x10 and not r[30] & 0x0F
        assert r[3:11] == [i + k for k in range(3, 11)]
        assert not any(r[1:3] + r[11:30])

# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's flash as the board makes it: the main takes its crossfader's calibration from it, and refuses an
erased one (its check is at 0x8007a604: the second reading below 0x400 and below the first)."""
import os
import shutil
import subprocess

import pytest

DJ = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hw", "dj")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
HEAD = """
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void stw_le_p(void *p, uint16_t v) { uint8_t b[2] = { v, v >> 8 }; memcpy(p, b, 2); }
"""
MAIN = """
int main(void)
{
    static uint8_t nor[NOR_SIZE];

    djm_flash_blank(nor);
    fwrite(nor, 1, sizeof(nor), stdout);
    return 0;
}
"""


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_the_flash_is_erased_but_for_the_crossfader(tmp_path):
    with open(os.path.join(DJ, "boards", "djm900nxs2", "djm900nxs2.c"), encoding="utf-8") as f:
        src = f.read()
    names = "\n".join(line for line in src.splitlines() if line.startswith("#define NOR_"))
    body = src[src.index("static void djm_flash_blank"):src.index("static void djm_load")]
    (tmp_path / "flash.c").write_text("#define MiB (1024 * 1024)\n" + HEAD + names + "\n" + body + MAIN)
    subprocess.run([CC, "-o", str(tmp_path / "flash"), str(tmp_path / "flash.c")], check=True)
    nor = subprocess.run([str(tmp_path / "flash")], check=True, capture_output=True, timeout=60).stdout
    high, low = (int.from_bytes(nor[at:at + 2], "little") for at in (0x7F2000, 0x7F2002))
    assert low < 0x400 and low < high
    # the panel's stand-in sends the crossfader over the whole range of the converter
    assert (low, high) == (0, 0x3FF)
    assert len(nor) == 0x800000 and set(nor[:0x7F2000] + nor[0x7F2004:]) == {0xFF}

# SPDX-License-Identifier: GPL-2.0-or-later
"""The wire time of the NXS2's MAIN <-> display SPI link.

Both boards end a link transfer after the time the display's RSPI, the clock
master, takes to shift its words, and each board is its own QEMU process on
its own clock: the two ends only agree because both compute that time with
cdj_rspi_word_ns() in hw/cdj/boards/nxs2/rspi_link.h. The header is compiled on
its own here, so no QEMU tree is needed; those tests skip without a C compiler.
The rest reads the two device models for what an emulator run cannot show
cheaply: that a transfer in flight survives a save and that MAIN, which cannot
see the display's registers, uses the values the display firmware programs."""
import os
import re
import shutil
import subprocess
import sys

import pytest

from helpers import path

P1_HZ = 66666666
# What the display firmware programs: SPBR, SPCMD0, SPCKD; SSLND and SPND stay
# at their reset value.
FIRMWARE = (0x02, 0x8200, 0x07, 0x00, 0x00)
CHUNK_LONGWORDS = 0x400

REGISTERS = [
    FIRMWARE,
    (0x02, 0x0200, 0x07, 0x00, 0x00),   # SCKDEN clear: SPCKD is ignored
    (0x02, 0xE200, 0x07, 0x03, 0x05),   # all three delays enabled
    (0x02, 0x8204, 0x07, 0x00, 0x00),   # BRDV 1 halves the bit rate
    (0x02, 0x820C, 0x07, 0x00, 0x00),   # BRDV 3
    (0x00, 0x8200, 0x00, 0x00, 0x00),   # the fastest clock, P1 / 2
    (0xFF, 0x8200, 0x07, 0x00, 0x00),   # the slowest SPBR
    (0x02, 0x8300, 0x07, 0x00, 0x00),   # SPB 0011 is 32 bits too
    (0x02, 0x8F00, 0x07, 0x00, 0x00),   # 16-bit words
    (0x02, 0x8700, 0x07, 0x00, 0x00),   # 8-bit words
    (0x02, 0x070D, 0x00, 0x00, 0x00),   # SPCMD0 out of reset
    (0x02, 0x8200, 0xFF, 0xFF, 0xFF),   # only three bits of a delay count
]


def word_p1_cycles(spbr, spcmd, spckd, sslnd, spnd):
    """One word in P1 cycles, written out from the RSPI's timing rules."""
    spb = (spcmd >> 8) & 0xF
    bits = 32 if spb in (2, 3) else 16 if spb == 15 else 8
    lead = (spckd & 7) + 1 if spcmd & 0x8000 else 1
    negate = (sslnd & 7) + 1 if spcmd & 0x4000 else 1
    next_access = (spnd & 7) + 1 if spcmd & 0x2000 else 1
    rspck = 2 * (spbr + 1) * 2 ** ((spcmd >> 2) & 3)
    return (lead + bits + negate + next_access) * rspck + 2


def word_ns(*regs):
    return word_p1_cycles(*regs) * 1000000000 // P1_HZ


def source(*parts):
    with open(path(*parts), encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture(scope="module")
def c_word_ns(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("rspi")
    prog = d / "wire.c"
    prog.write_text(
        "#include <stdint.h>\n#include <stdio.h>\n#include <stdlib.h>\n"
        '#include "rspi_link.h"\n'
        "int main(int argc, char **argv)\n{\n"
        "    if (argc == 1) {\n"
        '        printf("%d %d %d %d\\n", CDJ_GUI_RSPI_SPBR, CDJ_GUI_RSPI_SPCMD0,\n'
        "               CDJ_GUI_RSPI_SPCKD, SH7269_P1_HZ);\n"
        "        return 0;\n"
        "    }\n"
        "    for (int i = 1; i + 4 < argc; i += 5) {\n"
        '        printf("%lld\\n", (long long)cdj_rspi_word_ns(\n'
        "            strtoul(argv[i], NULL, 0), strtoul(argv[i + 1], NULL, 0),\n"
        "            strtoul(argv[i + 2], NULL, 0), strtoul(argv[i + 3], NULL, 0),\n"
        "            strtoul(argv[i + 4], NULL, 0)));\n"
        "    }\n"
        "    return 0;\n}\n", encoding="utf-8")
    exe = d / ("wire.exe" if os.name == "nt" else "wire")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    # A MinGW gcc found late on PATH loads the wrong runtime DLLs and fails silently.
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", "-Wall", "-Werror",
                        "-I", path("hw", "cdj", "boards", "nxs2"), str(prog), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        if sys.platform == "win32" and "rspi_link.h" not in r.stderr:
            pytest.skip("the C compiler did not run here: " + r.stderr[:200])
        pytest.fail("cannot compile rspi_link.h:\n" + r.stderr)

    def run(rows):
        args = [str(v) for row in rows for v in row]
        out = subprocess.run([str(exe)] + args, capture_output=True, text=True, check=True,
                             env=env).stdout
        return [int(x) for x in out.split()]
    return run


def test_firmware_word_is_254_p1_cycles():
    # 8 RSPCK lead + 32 bits + 1 negation + 1 next access, 6 P1 cycles each, + 2.
    assert word_p1_cycles(*FIRMWARE) == 42 * 6 + 2 == 254
    assert word_ns(*FIRMWARE) == 3810


def test_header_matches_the_timing_rules(c_word_ns):
    assert c_word_ns(REGISTERS) == [word_ns(*r) for r in REGISTERS]


def test_header_carries_the_firmware_values(c_word_ns):
    assert tuple(c_word_ns([])) == FIRMWARE[:3] + (P1_HZ,)


def test_chunk_time(c_word_ns):
    chunk_ns = CHUNK_LONGWORDS * c_word_ns([FIRMWARE])[0]
    assert chunk_ns == 3901440
    # Never shorter than the data bits alone at P1 / 6.
    assert chunk_ns > CHUNK_LONGWORDS * 32 * 6 * 1000000000 // P1_HZ == 2949120
    # The display sleeps three 1 ms ticks between chunks, so MAIN's link
    # watchdog (1000 ms without a transfer end) is far away even for the
    # 0x1000-longword transfers of the update mode.
    assert 4 * chunk_ns < 20 * 1000000


def test_main_uses_the_displays_registers():
    """MAIN cannot read the display's RSPI, so it must pass the values the
    display firmware programs, and the display its live registers at the
    offsets of SPBR, SPCMD0, SPCKD, SSLND and SPND."""
    main = source("hw", "cdj", "boards", "nxs2", "dma1_link.c")
    gui = source("hw", "cdj", "boards", "nxs2", "sh7269_dmalink.c")
    call = re.compile(r"cdj_rspi_word_ns\(([^;]*?)\);", re.S)
    assert [re.sub(r"\s+", " ", a) for a in call.findall(main)] == [
        "CDJ_GUI_RSPI_SPBR, CDJ_GUI_RSPI_SPCMD0, CDJ_GUI_RSPI_SPCKD, 0, 0"]
    assert [re.sub(r"\s+", " ", a) for a in call.findall(gui)] == [
        "r[0x0A], r[0x10] << 8 | r[0x11], r[0x0C], r[0x0D], r[0x0E]"]


def test_both_boards_read_the_same_knob():
    for name in ("dma1_link.c", "sh7269_dmalink.c"):
        assert 'getenv("CDJ_SPILINK_WIRE")' in source("hw", "cdj", "boards", "nxs2", name)


def test_transfer_in_flight_is_saved():
    """The end time, and the timer that fires at it, travel with a saved
    state, as fields older states do not have."""
    src = source("hw", "cdj", "boards", "nxs2", "dma1_link.c")
    for field in ("wire_end", "on_wire", "wire"):
        assert re.search(r"VMSTATE_\w+_V\(%s, CdjDma1State,(?: \w+,)? 2\)" % field, src), field
    desc = src[src.index("VMStateDescription vmstate_cdj_dma1 "):]
    assert re.search(r"\.version_id = 2,\s+\.minimum_version_id = 1,", desc[:300])


def test_the_displays_transfer_in_flight_is_saved():
    """The display's link device saves the end time of each channel and the
    timer that fires at it."""
    src = source("hw", "cdj", "boards", "nxs2", "sh7269_dmalink.c")
    desc = src[src.index("VMStateDescription vmstate_dmalink "):]
    desc = desc[:desc.index("VMSTATE_END_OF_LIST")]
    assert "VMSTATE_INT64_ARRAY(wire_end, GuiDmaLink," in desc
    assert "VMSTATE_TIMER_PTR(wire, GuiDmaLink)" in desc

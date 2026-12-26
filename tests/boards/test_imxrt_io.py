# SPDX-License-Identifier: GPL-2.0-or-later
"""A register access of the i.MX RT machine runs inside its translated block
(hw/dj/imxrt/imxrt.c, CF_IO_ANYWHERE): firmware that reads a register in a loop
is not unwound and run again at each read. Needs a qemu-system-aarch64 or -arm
with the imxrt10xx machine, named in IMXRT_QEMU."""
import os
import struct
import subprocess

import pytest

from test_imxrt_image import image

READS = 100
CCM = 0x400FC000
# From the reset handler, 0x2408 in the flash. The read is the first of the
# loop's four instructions, so never the last of its block.
CODE = struct.pack(
    "<12H2I",
    0x4805,             # ldr r0, =CCM
    0x2200 | READS,     # movs r2, #READS
    0x2300,             # movs r3, #0
    0x6801,             # loop: ldr r1, [r0]
    0x3301,             # adds r3, #1
    0x3A01,             # subs r2, #1
    0xD1FB,             # bne loop
    0x2018,             # movs r0, #0x18: semihosting's exit
    0x4902,             # ldr r1, =0x20026: without an error
    0xBEAB,             # bkpt #0xab
    0xE7FE, 0xBF00,     # b .; nop
    CCM, 0x20026)


@pytest.mark.parametrize("clock", [[], ["-icount", "shift=1"]], ids=["host", "icount"])
def test_a_register_read_does_not_unwind_its_block(tmp_path, clock):
    qemu = os.environ.get("IMXRT_QEMU")
    if not qemu:
        pytest.skip("IMXRT_QEMU names no QEMU with the imxrt10xx machine")
    flash, log = tmp_path / "flash.bin", tmp_path / "exec.log"
    flash.write_bytes(image().ljust(0x2408, b"\xff") + CODE)
    r = subprocess.run([qemu, "-M", "imxrt10xx,part=1050", "-kernel", str(flash), "-display", "none", "-semihosting",
                        "-d", "exec", "-D", str(log)] + clock, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    ran = log.read_text(errors="replace")
    assert "Trace" in ran
    assert ran.count("cpu_io_recompile: rewound") == 0

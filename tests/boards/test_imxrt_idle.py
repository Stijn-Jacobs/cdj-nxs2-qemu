# SPDX-License-Identifier: GPL-2.0-or-later
"""The WFI the i.MX RT machine puts in a firmware's idle loop (hw/dj/imxrt/
imxrt.c) is put there again after a restart, when the firmware has copied its
code to RAM anew. A small program does that copy, counts its starts and idles
in the loop. Needs a qemu-system-aarch64 or -arm with the imxrt10xx machine,
named in IMXRT_QEMU."""
import os
import re
import struct
import subprocess
import time

import pytest

from test_imxrt_image import BASE, image
from test_rr_pace import mov32, store

LOOP, STARTS, COUNT = 0x20200040, 0x20200100, 0x20200200    # the search reads 24 bytes before the loop too
IDLE = [0x6801, 0x3101, 0x6001, 0xE7FB]                 # ldr r1, [r0]; adds r1, #1; str r1, [r0]; b back
WFI = 0xBF30


def program():
    code = store(LOOP, IDLE[1] << 16 | IDLE[0]) + store(LOOP + 4, IDLE[3] << 16 | IDLE[2])
    code += mov32(0, STARTS) + IDLE[:3]
    code += mov32(0, COUNT) + mov32(2, LOOP | 1) + [0xF3BF, 0x8F4F, 0xF3BF, 0x8F6F, 0x4710]     # dsb; isb; bx r2
    return bytes(bytearray(image(pc=BASE + 0x2301)).ljust(0x2300, b"\xff")) + struct.pack("<%dH" % len(code), *code)


def test_a_restarted_mcu_sleeps_in_its_idle_loop_again(tmp_path):
    qemu = os.environ.get("IMXRT_QEMU")
    if not qemu:
        pytest.skip("IMXRT_QEMU names no QEMU with the imxrt10xx machine")
    flash = tmp_path / "flash.bin"
    flash.write_bytes(program())
    p = subprocess.Popen([qemu, "-M", "imxrt10xx,part=1050", "-kernel", str(flash), "-display", "none",
                          "-icount", "shift=1", "-monitor", "stdio"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def word(addr):
        p.stdin.write("xp /1wx 0x%x\n" % addr)
        while True:
            line = p.stdout.readline()
            assert line, "QEMU ended"
            got = re.match(r"0*%x: 0x(\w+)" % addr, line)
            if got:
                return int(got[1], 16)

    def sleeps(start):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if word(STARTS) == start and word(LOOP) & 0xFFFF == WFI:
                return True
            time.sleep(0.05)
        return False

    try:
        assert sleeps(1)
        p.stdin.write("system_reset\n")
        assert sleeps(2)
    finally:
        p.kill()
        p.wait()

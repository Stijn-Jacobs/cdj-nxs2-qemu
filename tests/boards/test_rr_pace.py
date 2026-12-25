# SPDX-License-Identifier: GPL-2.0-or-later
"""An MCU paced to real time (CDJ_RR_PACE_US, the hook in
accel/tcg/tcg-accel-ops-rr.c) takes every timer interrupt, though the host
wakes only once a period. A small program for the imxrt10xx machine counts a
25 us timer's interrupts and a 1 ms timer's of the same clock, and sleeps in
between. Needs a qemu-system-aarch64 or -arm with that machine, named in
IMXRT_QEMU."""
import os
import re
import struct
import subprocess
import time

import pytest

from test_imxrt_image import BASE, image

GPT, COUNTS = (0x401EC000, 0x401F0000), 0x20200000
IRQ_GPT1 = 100


def mov32(reg, value):
    """movw, movt."""
    code = []
    for op, imm in ((0xF240, value & 0xFFFF), (0xF2C0, value >> 16)):
        code += [op | (imm >> 11 & 1) << 10 | imm >> 12, (imm >> 8 & 7) << 12 | reg << 8 | imm & 0xFF]
    return code


def store(addr, value):
    return mov32(0, addr) + mov32(1, value) + [0x6001]              # str r1, [r0]


def program():
    main = []
    for gpt, compare in zip(GPT, (75, 3000)):                       # of 3 MHz: 25 us, 1 ms
        main += store(gpt + 0x10, compare) + store(gpt + 0x0C, 1) + store(gpt, 0x543)
    main += store(0xE000E10C, 3 << IRQ_GPT1 - 96)
    main += [0xBF30, 0xE7FD]                                        # wfi; b back to it
    code, entries = [], []
    for part in [main] + [store(gpt + 8, 1) + mov32(0, COUNTS + 4 * n)
                          + [0x6801, 0x3101, 0x6001, 0xF3BF, 0x8F4F, 0x4770]    # ldr, adds, str; dsb; bx lr
                          for n, gpt in enumerate(GPT)]:
        entries.append(BASE + 0x2300 + 2 * len(code) + 1)
        code += part
    flash = bytearray(image(pc=entries[0])).ljust(0x2300, b"\xff")
    struct.pack_into("<2I", flash, 0x2000 + 4 * (16 + IRQ_GPT1), *entries[1:])
    return bytes(flash) + struct.pack("<%dH" % len(code), *code)


@pytest.mark.parametrize("period", ["250", "1000"])
def test_a_paced_mcu_takes_every_tick_in_real_time(tmp_path, period):
    qemu = os.environ.get("IMXRT_QEMU")
    if not qemu:
        pytest.skip("IMXRT_QEMU names no QEMU with the imxrt10xx machine")
    flash = tmp_path / "flash.bin"
    flash.write_bytes(program())
    p = subprocess.Popen([qemu, "-M", "imxrt10xx,part=1050", "-kernel", str(flash), "-display", "none",
                          "-icount", "shift=1,sleep=off", "-monitor", "stdio"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
                         env=dict(os.environ, CDJ_RR_PACE_US=period))

    def counts():
        p.stdin.write("xp /2wx 0x%x\n" % COUNTS)
        while True:
            line = p.stdout.readline()
            assert line, "QEMU ended"
            got = re.match(r"0*%x: 0x(\w+) 0x(\w+)" % COUNTS, line)
            if got:
                return time.monotonic(), int(got[1], 16), int(got[2], 16)

    try:
        while counts()[2] < 100:
            time.sleep(0.05)
        t0, fast0, slow0 = counts()
        time.sleep(2)
        t1, fast1, slow1 = counts()
    finally:
        p.kill()
        p.wait()
    assert fast1 - fast0 == pytest.approx(40 * (slow1 - slow0), abs=41)
    assert slow1 - slow0 == pytest.approx(1000 * (t1 - t0), rel=0.05)

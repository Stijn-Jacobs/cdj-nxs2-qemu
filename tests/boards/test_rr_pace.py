# SPDX-License-Identifier: GPL-2.0-or-later
"""An MCU paced to real time (CDJ_RR_PACE_US, the hook in
accel/tcg/tcg-accel-ops-rr.c) takes every timer interrupt, though the host
wakes only once a period. A small program for the imxrt10xx machine counts a
25 us timer's interrupts and a 1 ms timer's of the same clock, and sleeps in
between. And the XDJ-XZ's jog CPUs, as its row has them run, wake on their
1 ms tick: the host's lateness in it would put the next tick into the panel
writes they do on waking. Needs a qemu-system-aarch64 or -arm with that
machine, named in IMXRT_QEMU."""
import os
import re
import struct
import subprocess
import time

import pytest

from launcher import mcu_chips, model, vm
from test_imxrt_image import BASE, image

GPT, COUNTS = (0x401EC000, 0x401F0000), 0x20200000
IRQ_GPT1 = 100
SYSTICK, TICK = 0xE000E010, 600000                             # 1 ms of the 600 MHz core


def mov32(reg, value):
    """movw, movt."""
    code = []
    for op, imm in ((0xF240, value & 0xFFFF), (0xF2C0, value >> 16)):
        code += [op | (imm >> 11 & 1) << 10 | imm >> 12, (imm >> 8 & 7) << 12 | reg << 8 | imm & 0xFF]
    return code


def store(addr, value):
    return mov32(0, addr) + mov32(1, value) + [0x6001]              # str r1, [r0]


def flash_with(parts, vectors):
    """The first part runs from reset, the others are the handlers of `vectors`."""
    code, entries = [], []
    for part in parts:
        entries.append(BASE + 0x2300 + 2 * len(code) + 1)
        code += part
    flash = bytearray(image(pc=entries[0])).ljust(0x2300, b"\xff")
    for vector, entry in zip(vectors, entries[1:]):
        struct.pack_into("<I", flash, 0x2000 + 4 * vector, entry)
    return bytes(flash) + struct.pack("<%dH" % len(code), *code)


def program():
    main = []
    for gpt, compare in zip(GPT, (75, 3000)):                       # of 3 MHz: 25 us, 1 ms
        main += store(gpt + 0x10, compare) + store(gpt + 0x0C, 1) + store(gpt, 0x543)
    main += store(0xE000E10C, 3 << IRQ_GPT1 - 96)
    main += [0xBF30, 0xE7FD]                                        # wfi; b back to it
    return flash_with([main] + [store(gpt + 8, 1) + mov32(0, COUNTS + 4 * n)
                                + [0x6801, 0x3101, 0x6001, 0xF3BF, 0x8F4F, 0x4770]  # ldr, adds, str; dsb; bx lr
                                for n, gpt in enumerate(GPT)], (16 + IRQ_GPT1, 16 + IRQ_GPT1 + 1))


def sleeper():
    """Sleeps from one SysTick, of 1 ms, to the next; leaves the number of
    them and the lowest count it found in the timer on waking."""
    main = store(SYSTICK + 4, TICK - 1) + store(SYSTICK, 7)
    main += mov32(2, SYSTICK) + mov32(3, COUNTS) + mov32(4, TICK) + [0x2500]    # movs r5, #0
    main += [0xBF30, 0x6890, 0x42A0, 0xBF38, 0x4604,            # wfi; ldr r0, [r2, #8]; cmp r0, r4; it lo; mov r4, r0
             0x3501, 0x601D, 0x605C, 0xE7F6]                    # adds r5, #1; str r5, [r3]; str r4, [r3, #4]; b to wfi
    return flash_with([main, [0x4770]], (15,))


class Mcu:
    """The machine running a flash image, and the two words at COUNTS."""

    def __init__(self, tmp_path, flash, icount, period):
        qemu = os.environ.get("IMXRT_QEMU")
        if not qemu:
            pytest.skip("IMXRT_QEMU names no QEMU with the imxrt10xx machine")
        (tmp_path / "flash.bin").write_bytes(flash)
        env = dict(os.environ)
        env.pop("CDJ_RR_PACE_US", None)
        self.p = subprocess.Popen([qemu, "-M", "imxrt10xx,part=1050", "-kernel", str(tmp_path / "flash.bin"),
                                   "-display", "none", "-icount", icount, "-monitor", "stdio"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                  bufsize=1, env=dict(env, CDJ_RR_PACE_US=period) if period else env)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.p.kill()
        self.p.wait()

    def counts(self):
        self.p.stdin.write("xp /2wx 0x%x\n" % COUNTS)
        while True:
            line = self.p.stdout.readline()
            assert line, "QEMU ended"
            got = re.match(r"0*%x: 0x(\w+) 0x(\w+)" % COUNTS, line)
            if got:
                return time.monotonic(), int(got[1], 16), int(got[2], 16)


@pytest.mark.parametrize("period", ["250", "1000"])
def test_a_paced_mcu_takes_every_tick_in_real_time(tmp_path, period):
    with Mcu(tmp_path, program(), "shift=1,sleep=off", period) as mcu:
        while mcu.counts()[2] < 100:
            time.sleep(0.05)
        t0, fast0, slow0 = mcu.counts()
        time.sleep(2)
        t1, fast1, slow1 = mcu.counts()
    assert fast1 - fast0 == pytest.approx(40 * (slow1 - slow0), abs=41)
    assert slow1 - slow0 == pytest.approx(1000 * (t1 - t0), rel=0.05)


def test_the_xdjxz_jog_cpus_wake_on_their_tick(tmp_path):
    for row in vm.wanted_mcus(model.load("xdjxz"), {}):
        if row.chip.name != "imxrt1050":
            continue
        period = mcu_chips.mark(row, "pace")
        with Mcu(tmp_path, sleeper(), "shift=" + row.icount + (",sleep=off" if period else ""), period) as mcu:
            end = time.monotonic() + 20
            while mcu.counts()[1] < 2000 and time.monotonic() < end:
                time.sleep(0.05)
            _t, ticks, left = mcu.counts()
        assert ticks >= 2000
        assert TICK - left < 6000                               # 10 us, some 600 instructions at shift 4

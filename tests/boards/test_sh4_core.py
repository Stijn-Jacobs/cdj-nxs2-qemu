# SPDX-License-Identifier: GPL-2.0-or-later
"""SH-4 core behaviour the players' boards share, on QEMU's own r2d board.

Three bare-metal guests, no firmware needed. Each listing below is little-endian
SH code, one word per line with its mnemonic (GNU as); it is entered at its
first word, 0xAC800000, with VBR set so that `isr` is the interrupt vector. A
guest answers with one byte on the SCIF: Y, or N where it can tell a failure.
Skipped when the emulator is not built.

- MOVUA: MOVUA.L from an address two bytes before a page end. QEMU aborted
  (cpu_pointer_wrap_notreached).
- PRIORITY: TMU1's IPRA field goes 3, then 6, then the timer underflows. The
  second write counted as a second enable and the interrupt never came.
- WAKE: 3000 times, the handler arms TMU1, programs a flash word and goes back
  to SLEEP. The flash model writes its file from the vCPU, and that write's
  nested aio_poll consumed the main loop's wake-up: the CPU slept for good.
  Nothing here may touch the monitor or the serial port while it runs, as that
  wakes the main loop too.
"""
import os
import subprocess
import time

import pytest

QEMU = os.path.join(os.environ.get("QEMU_BUILD") or os.path.expanduser("~/qemu-build"),
                    "qemu-system-sh4")
FLASH_SIZE = 16 << 20
DEADLINE_S = 30     # WAKE takes 4 s

MOVUA = """
    d107 start: mov.l 20 <page>,r1
    d008 mov.l 24 <lo>,r0
    2106 mov.l r0,@-r1
    d008 mov.l 28 <hi>,r0
    1101 mov.l r0,@(4,r1)
    7102 add #2,r1
    41a9 movua.l @r1,r0
    d207 mov.l 2c <want>,r2
    d307 mov.l 30 <scif>,r3
    3020 cmp/eq r2,r0
    e04e mov #78,r0
    8b00 bf 1a <start+0x1a>
    e059 mov #89,r0
    803c mov.b r0,@(12,r3)
    affe bra 1c <start+0x1c>
    0009 nop
    ac901000 page
    13121110 lo
    17161514 hi
    15141312 want
    ffe80000 scif
"""

PRIORITY = """
    d011 start: mov.l 48 <vbase>,r0
    402e ldc r0,vbr
    d811 mov.l 4c <tmu>,r8
    d912 mov.l 50 <scif>,r9
    ea4e mov #78,r10
    d112 mov.l 54 <ipra>,r1
    901a mov.w 44 <lvl3>,r0
    2101 mov.w r0,@r1
    9019 mov.w 46 <lvl6>,r0
    2101 mov.w r0,@r1
    e0ff mov #-1,r0
    1805 mov.l r0,@(20,r8)
    e000 mov #0,r0
    1806 mov.l r0,@(24,r8)
    e020 mov #32,r0
    818e mov.w r0,@(28,r8)
    e002 mov #2,r0
    8084 mov.b r0,@(4,r8)
    d00c mov.l 58 <sr0>,r0
    400e ldc r0,sr
    d20c mov.l 5c <spin>,r2
    4210 dt r2
    8bfd bf 2a <start+0x2a>
    60a3 mov r10,r0
    809c mov.b r0,@(12,r9)
    affe bra 32 <start+0x32>
    0009 nop
    e000 isr: mov #0,r0
    8084 mov.b r0,@(4,r8)
    818e mov.w r0,@(28,r8)
    858e mov.w @(28,r8),r0
    ea59 mov #89,r10
    002b rte
    0009 nop
    0300 lvl3
    0600 lvl6
    ac7ffa36 vbase
    ffd80000 tmu
    ffe80000 scif
    ffd00004 ipra
    40000000 sr0
    01312d00 spin
"""

WAKE = """
    d00b start: mov.l 30 <vbase>,r0
    402e ldc r0,vbr
    d80b mov.l 34 <tmu>,r8
    d90c mov.l 38 <unlock>,r9
    dd0c mov.l 3c <cell>,r13
    da0d mov.l 40 <n>,r10
    ec00 mov #0,r12
    d10d mov.l 44 <ipra>,r1
    900c mov.w 2c <lvl>,r0
    2101 mov.w r0,@r1
    e0ff mov #-1,r0
    1805 mov.l r0,@(20,r8)
    18c6 mov.l r12,@(24,r8)
    e020 mov #32,r0
    818e mov.w r0,@(28,r8)
    e002 mov #2,r0
    8084 mov.b r0,@(4,r8)
    d009 mov.l 48 <sr0>,r0
    400e ldc r0,sr
    001b idle: sleep
    affd bra 26 <idle>
    0009 nop
    0600 lvl
    0009 nop
    ac7ffa4c vbase
    ffd80000 tmu
    a0000aaa unlock
    a03f0000 cell
    00000bb8 n
    ffd00004 ipra
    40000000 sr0
    e000 isr: mov #0,r0
    8084 mov.b r0,@(4,r8)
    818e mov.w r0,@(28,r8)
    858e mov.w @(28,r8),r0
    4a10 dt r10
    8914 bt 82 <done>
    9018 mov.w 8c <step>,r0
    3c0c add r0,r12
    9017 mov.w 8e <mask>,r0
    20c9 and r12,r0
    1806 mov.l r0,@(24,r8)
    e020 mov #32,r0
    818e mov.w r0,@(28,r8)
    e002 mov #2,r0
    8084 mov.b r0,@(4,r8)
    d10a mov.l 94 <unlock2>,r1
    6293 mov r9,r2
    e0aa mov #-86,r0
    2201 mov.w r0,@r2
    e055 mov #85,r0
    2101 mov.w r0,@r1
    e0a0 mov #-96,r0
    2201 mov.w r0,@r2
    e0ff mov #-1,r0
    2d01 mov.w r0,@r13
    002b rte
    0009 nop
    d103 done: mov.l 90 <scif>,r1
    e059 mov #89,r0
    801c mov.b r0,@(12,r1)
    002b rte
    0009 nop
    2b67 step
    3fff mask
    ffe80000 scif
    a0000554 unlock2
"""


def image(listing):
    words = (line.split()[0] for line in listing.strip().splitlines())
    return b"".join(int(w, 16).to_bytes(len(w) // 2, "little") for w in words)


@pytest.mark.skipif(not os.path.exists(QEMU), reason="qemu-system-sh4 is not built")
@pytest.mark.parametrize("listing, cpu", [
    pytest.param(MOVUA, ["-cpu", "sh7785"], id="movua_across_a_page"),
    pytest.param(PRIORITY, [], id="priority_rewrite_keeps_the_source"),
    pytest.param(WAKE, [], id="flash_write_keeps_the_timer_wake"),
])
def test_guest(tmp_path, listing, cpu):
    guest, flash, out = (tmp_path / n for n in ("guest.bin", "flash.bin", "out"))
    guest.write_bytes(image(listing))
    flash.write_bytes(b"\xff" * FLASH_SIZE)
    with open(tmp_path / "log", "wb") as log:
        qemu = subprocess.Popen(
            [QEMU, "-M", "r2d", *cpu, "-display", "none", "-monitor", "none",
             "-kernel", str(guest), "-drive", f"if=pflash,format=raw,file={flash}",
             "-serial", "null", "-serial", f"file:{out}"], stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + DEADLINE_S
            while time.monotonic() < deadline and qemu.poll() is None:
                if out.exists() and out.stat().st_size:
                    break
                time.sleep(0.05)
        finally:
            qemu.kill()
            qemu.wait()
    answer = out.read_bytes() if out.exists() else b""
    assert answer == b"Y", (tmp_path / "log").read_text(errors="replace")[-500:]

# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify CDJ-400 MCF5249 (DMA0-3, UART0-1, I2C, IIS/Audio, AVR) and FPGA MMIO."""
import os
from pathlib import Path
import re
import struct
import subprocess
import time

import pytest


class _ColdFireAsm:
    """Minimal big-endian ColdFire assembler for bare-metal flash tests."""

    def __init__(self, base: int):
        self.base = base
        self.words: list[int] = []

    @property
    def pc(self) -> int:
        return self.base + len(self.words) * 2

    def emit(self, *w: int) -> None:
        for word in w:
            self.words.append(word & 0xFFFF)

    def movea_l_imm(self, reg: int, val: int) -> None:
        self.emit(0x207C | (reg << 9), (val >> 16) & 0xFFFF, val & 0xFFFF)

    def move_l_imm(self, reg: int, val: int) -> None:
        self.emit(0x203C | (reg << 9), (val >> 16) & 0xFFFF, val & 0xFFFF)

    def moveq(self, reg: int, val: int) -> None:
        self.emit(0x7000 | (reg << 9) | (val & 0xFF))

    def addq_l(self, reg: int, imm: int) -> None:
        self.emit(0x5080 | ((imm & 7) << 9) | reg)

    def write_b(self, addr: int, val: int) -> None:
        self.movea_l_imm(1, addr)
        self.move_l_imm(0, val)
        self.emit(0x1280)  # MOVE.B D0, (A1)

    def write_w(self, addr: int, val: int) -> None:
        self.movea_l_imm(1, addr)
        self.move_l_imm(0, val)
        self.emit(0x3280)  # MOVE.W D0, (A1)

    def write_l(self, addr: int, val: int) -> None:
        self.movea_l_imm(1, addr)
        self.move_l_imm(0, val)
        self.emit(0x2280)  # MOVE.L D0, (A1)

    def read_b(self, addr: int) -> None:
        self.moveq(0, 0)
        self.movea_l_imm(1, addr)
        self.emit(0x1011)  # MOVE.B (A1), D0

    def read_w(self, addr: int) -> None:
        self.moveq(0, 0)
        self.movea_l_imm(1, addr)
        self.emit(0x3011)  # MOVE.W (A1), D0

    def read_l(self, addr: int) -> None:
        self.movea_l_imm(1, addr)
        self.emit(0x2011)  # MOVE.L (A1), D0

    def log_b(self, addr: int) -> None:
        self.read_b(addr)
        self.emit(0x20C0)  # MOVE.L D0, (A0)+

    def log_w(self, addr: int) -> None:
        self.read_w(addr)
        self.emit(0x20C0)  # MOVE.L D0, (A0)+

    def log_l(self, addr: int) -> None:
        self.read_l(addr)
        self.emit(0x20C0)  # MOVE.L D0, (A0)+

    def store_l_mem(self, addr: int) -> None:
        self.movea_l_imm(1, addr)
        self.emit(0x2280)  # MOVE.L D0, (A1)

    def push_d0_a1(self) -> None:
        self.emit(0x2F00, 0x2F09)  # MOVE.L D0,-(SP); MOVE.L A1,-(SP)

    def pop_d0_a1(self) -> None:
        self.emit(0x225F, 0x201F)  # MOVEA.L (SP)+,A1; MOVE.L (SP)+,D0

    def bytes(self) -> bytes:
        return struct.pack(f">{len(self.words)}H", *self.words)


def _read_xp_words(log: bytes, base: int, count: int) -> list[int]:
    values: list[int] = []
    text = log.decode("latin1", errors="replace")
    for line in text.splitlines():
        m = re.match(r"^(?:0x)?([0-9a-fA-F]+):\s+(.*)$", line.strip())
        if not m:
            continue
        addr = int(m.group(1), 16)
        if base <= addr < base + count * 4:
            for w in re.findall(r"0x([0-9a-fA-F]{8})", m.group(2)):
                values.append(int(w, 16))
    return values[:count]


def test_mcf5249_and_fpga_registers(tmp_path):
    root = Path(__file__).resolve().parents[2]
    build = Path(os.environ.get("QEMU_M68K_BUILD", os.path.expanduser("~/qemu-build-m68k")))
    qemu = build / ("qemu-system-m68k.exe" if os.name == "nt" else "qemu-system-m68k")
    if not qemu.is_file():
        pytest.skip("qemu-system-m68k not built")

    RESULT_BASE = 0x10004000
    DMA_SRC = 0x10002000
    DMA2_DST = 0x10002100
    DMA0_DST = 0x10002200
    DMA3_DST = 0x10002300
    ISR_STATE = 0x10003000  # +0: count, +4: dsr, +8: ipr

    MBAR1 = 0x40000000
    MBAR2 = 0x80000000
    FPGA = 0xC0000000

    # Interrupt service routine at flash 0x2000 for DMA2 vector 0x83
    isr = _ColdFireAsm(0x2000)
    isr.push_d0_a1()
    isr.read_l(ISR_STATE)
    isr.addq_l(0, 1)
    isr.store_l_mem(ISR_STATE)
    isr.read_b(MBAR1 + 0x390)  # DMA2 DSR
    isr.store_l_mem(ISR_STATE + 4)
    isr.read_l(MBAR1 + 0x040)  # SIM IPR
    isr.store_l_mem(ISR_STATE + 8)
    isr.write_b(MBAR1 + 0x390, 0x01)  # W1C DSR DONE
    isr.pop_d0_a1()
    isr.emit(0x4E73)  # RTE

    # Main test program at flash 0x400
    main = _ColdFireAsm(0x400)
    main.movea_l_imm(0, RESULT_BASE)  # A0 = result cursor

    # Seed SRAM source buffer (4 dwords) and clear ISR state
    src_words = [0x11223344, 0x55667788, 0x99AABBCC, 0xDDEEFF00]
    for i, w in enumerate(src_words):
        main.write_l(DMA_SRC + i * 4, w)
    for off in (0, 4, 8):
        main.write_l(ISR_STATE + off, 0)

    # 1. SIM AVR (+0x4b): 8-bit R/W and 16-bit write at +0x4a
    main.write_b(MBAR1 + 0x04B, 0xA5)
    main.log_b(MBAR1 + 0x04B)  # [0] = 0xa5
    main.write_w(MBAR1 + 0x04A, 0x005A)
    main.log_b(MBAR1 + 0x04B)  # [1] = 0x5a

    # 2. DMA2 (0x380): mem-to-mem 32->32 + BCR 24-bit mask + SIM_IRQ_DMA2 (vec 0x83)
    main.write_l(MBAR1 + 0x044, 0xFFFEFFFF)  # unmask bit 16 (DMA2)
    main.write_b(MBAR1 + 0x054, 0x10)        # ICR8: ipl=4, non-autovec
    main.write_b(MBAR1 + 0x394, 0x83)        # DIVR2 = 0x83
    main.emit(0x46FC, 0x2000)                # MOVE.W #0x2000, SR (enable IRQs)
    main.write_l(MBAR1 + 0x380, DMA_SRC)     # SAR2
    main.write_l(MBAR1 + 0x384, DMA2_DST)    # DAR2
    main.write_l(MBAR1 + 0x38C, 0xFF000010)  # BCR2 (upper byte masked to 24 bits)
    main.log_l(MBAR1 + 0x38C)                # [2] = 0x00000010
    main.write_l(MBAR1 + 0x388, 0x80490000)  # DCR2: INT|SINC|DINC|START, 32->32
    main.emit(0x4E71, 0x4E71, 0x4E71, 0x4E71)
    for off in range(4):
        main.log_l(DMA2_DST + off * 4)       # [3..6] = src_words
    main.log_l(MBAR1 + 0x380)                # [7] = DMA_SRC + 0x10
    main.log_l(MBAR1 + 0x384)                # [8] = DMA2_DST + 0x10
    main.log_l(MBAR1 + 0x38C)                # [9] = 0
    main.log_b(MBAR1 + 0x390)                # [10] = 0 (cleared by ISR)
    main.log_l(MBAR1 + 0x040)                # [11] = 0 (IPR bit 16 cleared)
    main.log_l(ISR_STATE + 0)                # [12] = 1 (ISR count)
    main.log_l(ISR_STATE + 4)                # [13] = 0x01 (DSR_DONE inside ISR)
    main.log_l(ISR_STATE + 8)                # [14] = 0x10000 (IPR bit 16 inside ISR)

    # 3. DMA0 (0x300) 8-bit unaligned copy + DMA3 (0x3c0) 16-bit copy & CE error
    main.write_l(MBAR1 + 0x300, DMA_SRC + 1)
    main.write_l(MBAR1 + 0x304, DMA0_DST + 1)
    main.write_l(MBAR1 + 0x30C, 5)
    main.write_l(MBAR1 + 0x308, 0x005B0000)  # SINC|DINC|START, SSIZE=1, DSIZE=1
    main.log_b(MBAR1 + 0x310)                # [15] = 0x01 (DMA0 DSR DONE)
    main.write_b(MBAR1 + 0x310, 0x01)
    main.log_l(DMA0_DST + 0)                 # [16] = 0x00223344
    main.log_w(DMA0_DST + 4)                 # [17] = 0x5566

    main.write_l(MBAR1 + 0x3C0, DMA_SRC)
    main.write_l(MBAR1 + 0x3C4, DMA3_DST)
    main.write_l(MBAR1 + 0x3CC, 4)
    main.write_l(MBAR1 + 0x3C8, 0x006D0000)  # SINC|DINC|START, SSIZE=2, DSIZE=2
    main.log_b(MBAR1 + 0x3D0)                # [18] = 0x01 (DMA3 DSR DONE)
    main.log_l(DMA3_DST)                     # [19] = 0x11223344
    # DMA3 CE error: BCR=3 with 32-bit transfer
    main.write_l(MBAR1 + 0x3CC, 3)
    main.write_l(MBAR1 + 0x3C8, 0x00490000)  # SINC|DINC|START, 32->32
    main.log_b(MBAR1 + 0x3D0)                # [20] = 0x41 (DSR_DONE | DSR_CE)
    main.write_b(MBAR1 + 0x3D0, 0x01)
    main.log_b(MBAR1 + 0x3D0)                # [21] = 0x00

    # 4. FPGA regs +0x12..+0x1C + DMA1 (0x340) into FPGA audio FIFO +0x04
    main.write_w(FPGA + 0x0000, 0x0001)      # reset audio FIFO
    main.write_w(FPGA + 0x0000, 0x0000)
    main.write_w(FPGA + 0x0012, 0x01E0)
    main.write_w(FPGA + 0x0014, 0x02A5)      # write tag
    main.write_w(FPGA + 0x0016, 0x1234)
    main.write_w(FPGA + 0x0018, 0x0055)
    main.write_l(MBAR1 + 0x340, DMA_SRC)     # SAR1
    main.write_l(MBAR1 + 0x344, FPGA + 0x0004)  # DAR1 (fixed)
    main.write_l(MBAR1 + 0x34C, 16)          # BCR1 = 4 frames
    main.write_l(MBAR1 + 0x348, 0x00450000)  # SINC|START, SSIZE=4B, DSIZE=2B
    main.log_l(MBAR1 + 0x340)                # [22] = DMA_SRC + 0x10
    main.log_l(MBAR1 + 0x344)                # [23] = FPGA + 0x0004 (DINC=0)
    main.log_l(MBAR1 + 0x34C)                # [24] = 0
    main.log_b(MBAR1 + 0x350)                # [25] = 0x01 (DMA1 DSR DONE)
    main.write_b(MBAR1 + 0x350, 0x01)        # clear DMA1 DONE
    # Wait up to ~5M iterations for fpga_audio_tick to drain frames -> audio_play_tag
    main.move_l_imm(1, 0x500000)             # D1 = timeout counter
    loop_pc = main.pc
    main.read_w(FPGA + 0x0006)               # D0 = FIFO free space
    main.emit(0x0C40, 0x07FF)                # CMPI.W #0x07FF, D0
    beq_idx = len(main.words)
    main.emit(0x6700, 0x0000)                # BEQ.W done (patched)
    main.emit(0x5381)                        # SUBQ.L #1, D1
    bne_disp = loop_pc - (main.pc + 2)
    main.emit(0x6600, bne_disp & 0xFFFF)     # BNE.W loop
    main.words[beq_idx + 1] = (main.pc - (main.base + (beq_idx + 1) * 2)) & 0xFFFF
    main.log_w(FPGA + 0x0006)                # [26] = 0x07ff (FIFO drained)
    main.log_w(FPGA + 0x0012)                # [27] = 0x01e0
    main.log_w(FPGA + 0x0014)                # [28] = 0x02a5
    main.log_w(FPGA + 0x0016)                # [29] = 0x1234
    main.log_w(FPGA + 0x0018)                # [30] = 0x0055
    main.log_w(FPGA + 0x001A)                # [31] = 0x02a5 (play tag)
    main.log_w(FPGA + 0x001C)                # [32] = 0x02a5 (play tag)

    # 5. UART0 (0x1c0) and UART1 (0x200): UBG1, UBG2, UIVR, UIP (RO), UOP1/0
    for idx, base in enumerate((MBAR1 + 0x1C0, MBAR1 + 0x200)):
        main.write_b(base + 0x18, 0x12 + idx)
        main.write_b(base + 0x1C, 0x34 + idx)
        main.write_b(base + 0x30, 0x86 + idx)
        main.write_b(base + 0x34, 0xAA)      # UIP RO ignored
        main.write_b(base + 0x38, 0x03)      # UOP1 set
        main.write_b(base + 0x3C, 0x01)      # UOP0 clear
        main.log_b(base + 0x18)              # [29]/[33]
        main.log_b(base + 0x1C)              # [30]/[34]
        main.log_b(base + 0x30)              # [31]/[35]
        main.log_b(base + 0x34)              # [32]/[36] = 0

    # 6. I2C (0x280..0x290): ADR, FDR, CR (IEN|MSTA|MTX), DR -> IIF/RXAK/IPR, I2SR W0C
    main.write_b(MBAR1 + 0x280, 0xA7)        # bit 0 masked out -> 0xa6
    main.write_b(MBAR1 + 0x284, 0x15)
    main.write_b(MBAR1 + 0x288, 0xF0)        # IEN|IIEN|MSTA|MTX -> IBB|ICF
    main.log_b(MBAR1 + 0x280)                # [37] = 0xa6
    main.log_b(MBAR1 + 0x284)                # [38] = 0x15
    main.log_b(MBAR1 + 0x28C)                # [39] = 0xa0 (ICF|IBB)
    main.write_b(MBAR1 + 0x290, 0x42)        # transmit triggers IIF|RXAK
    main.log_b(MBAR1 + 0x28C)                # [40] = 0xa3 (ICF|IBB|IIF|RXAK)
    main.log_l(MBAR1 + 0x040)                # [41] = 0x800 (SIM_IRQ_I2C0 bit 11)
    main.write_b(MBAR1 + 0x28C, 0x00)        # W0C clears IIF
    main.log_b(MBAR1 + 0x28C)                # [42] = 0xa1 (ICF|IBB|RXAK)
    main.log_l(MBAR1 + 0x040)                # [43] = 0

    # 7. MBAR2 IIS/Audio block (0x10..0xd0)
    main.write_l(MBAR2 + 0x010, 0x00000800)  # IIS1CONFIG
    main.write_l(MBAR2 + 0x020, 0x00000800)  # EBU1CONFIG
    main.write_l(MBAR2 + 0x0D0, 0x00000800)
    main.write_w(MBAR2 + 0x0A6, 0x8000)
    main.write_b(MBAR2 + 0x0A3, 0x5A)
    main.write_l(MBAR2 + 0x098, 0xFFFFFFFF)  # AUDIO_INT_STAT W1C
    main.log_l(MBAR2 + 0x010)                # [44] = 0x800
    main.log_l(MBAR2 + 0x020)                # [45] = 0x800
    main.log_l(MBAR2 + 0x0D0)                # [46] = 0x800
    main.log_w(MBAR2 + 0x0A6)                # [47] = 0x8000
    main.log_b(MBAR2 + 0x0A3)                # [48] = 0x5a
    main.log_l(MBAR2 + 0x074)                # [49] = 0 (PDIR3)
    main.log_l(MBAR2 + 0x098)                # [50] = 0 (AUDIO_INT_STAT cleared)

    # Marker + halt
    main.move_l_imm(0, 0xCAFEBABE)           # [55]
    main.emit(0x20C0, 0x60FE)                # MOVE.L D0, (A0)+; BRA.S .

    flash = bytearray(b"\xFF") * 0x200000
    struct.pack_into(">II", flash, 0, 0x10018000, 0x400)
    struct.pack_into(">I", flash, 0x83 * 4, 0x2000)
    main_bytes = main.bytes()
    isr_bytes = isr.bytes()
    flash[0x400:0x400 + len(main_bytes)] = main_bytes
    flash[0x2000:0x2000 + len(isr_bytes)] = isr_bytes

    image = tmp_path / "flash.bin"
    image.write_bytes(flash)

    args = [
        str(qemu), "-M", "cdj400", "-display", "none", "-serial", "none",
        "-monitor", "stdio", "-d", "unimp,guest_errors",
        "-drive", f"if=pflash,format=raw,file={image},snapshot=on",
    ]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc:
        try:
            time.sleep(0.5)
            log = proc.communicate(
                f"xp /56xw {RESULT_BASE:#x}\nquit\n".encode(), timeout=10
            )[0]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()

    assert proc.returncode == 0, log.decode("latin1", errors="replace")
    text = log.decode("latin1", errors="replace")
    assert "unimplemented device" not in text.lower(), text
    assert "unimp_logs=0" in text, text
    assert "cdj400.fpga:" in text and "unimp_logs=0" in text, text

    got = _read_xp_words(log, RESULT_BASE, 56)
    expected = [
        # AVR [0..1]
        0xA5, 0x5A,
        # DMA2 [2..14]
        0x10, *src_words, DMA_SRC + 0x10, DMA2_DST + 0x10, 0, 0, 0, 1, 1, 0x10000,
        # DMA0 + DMA3 [15..21]
        0x01, 0x00223344, 0x5566, 0x01, 0x11223344, 0x41, 0x00,
        # FPGA + DMA1 [22..32]
        DMA_SRC + 0x10, FPGA + 0x0004, 0, 0x01,
        0x07FF, 0x01E0, 0x02A5, 0x1234, 0x0055, 0x02A5, 0x02A5,
        # UART0 [33..36] & UART1 [37..40]
        0x12, 0x34, 0x86, 0,
        0x13, 0x35, 0x87, 0,
        # I2C [41..47]
        0xA6, 0x15, 0xA0, 0xA3, 0x800, 0xA1, 0,
        # MBAR2 IIS/Audio [48..54]
        0x800, 0x800, 0x800, 0x8000, 0x5A, 0, 0,
        # Sentinel [55]
        0xCAFEBABE,
    ]
    assert got == expected, list(enumerate(zip(got, expected)))

# SPDX-License-Identifier: GPL-2.0-or-later
"""The machine cdj-k2g (hw/dj/k2g/k2g.c) over qtest: its flash holds the images where the layout says, and its DMA
controllers have 512 sets and shadow regions that see and interrupt for their own channels only (SPRUHY8I 10.6.1).
Needs a qemu-system-aarch64 or -arm with the machine, named in K2G_QEMU."""
import os
import socket
import subprocess

import pytest

EDMA1, QSPI, FLASH, RAM = 0x02728000, 0x02940000, 0x24000000, 0x80000000
DRAE1, REGION0, REGION1, PARAM = 0x348, 0x2000, 0x2200, 0x4000
ESR, IESR, IPR, ICR = 0x10, 0x60, 0x68, 0x70
GPIO0, SPI2, EVENT_SPI2_RX = 0x02603000, 0x21805C00, 5
ISPENDR7 = 0x02561000 + 0x200 + 4 * 7           # interrupts 224 to 255


@pytest.fixture
def board(tmp_path):
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image = tmp_path / "main.bin"
    # a boot image of 16 bytes for the reset to load, then the data
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(16) + bytes(range(64)))
    with socket.create_server(("127.0.0.1", 0)) as srv:
        p = subprocess.Popen([qemu, "-M", "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000+main:24:64:0x20fe,panel=2:0x80:0x7c:1:0.15:0.13" % image,
                              "-display", "none", "-accel", "qtest", "-qtest", "tcp:127.0.0.1:%d" % srv.getsockname()[1]])
        srv.settimeout(60)
        wire = srv.accept()[0].makefile("rw")

    def ask(line):
        wire.write(line + "\n")
        wire.flush()
        while True:
            got = wire.readline().split()
            assert got, "QEMU is gone"
            if got[0] == "OK":
                return int(got[1], 0) if len(got) > 1 else None

    def write(a, v):
        ask("writel 0x%x 0x%x" % (a, v))

    write.step = lambda ns: ask("clock_step %d" % ns)
    yield lambda a: ask("readl 0x%x" % a), write
    p.kill()
    p.wait()


def test_the_flash_holds_the_layout_and_the_dma_keeps_its_regions_apart(board):
    read, write = board
    assert read(FLASH + 0x20FC) == 0x0100FFFF               # across a page, after erased bytes
    assert read(FLASH + 0x2100) == 0x05040302

    write(QSPI + 0x68, 0x2100)                              # the same through the SRAM
    write(QSPI + 0x6C, 4)
    write(QSPI + 0x60, 1)
    assert read(FLASH) == 0x05040302
    assert read(QSPI + 0x60) & 0x20

    write(RAM, 0x12345678)
    for i, word in enumerate((1 << 20 | 9 << 12, RAM, 1 << 16 | 4, RAM + 0x100, 0, 0xFFFF, 0, 1)):
        write(EDMA1 + PARAM + 300 * 0x20 + 4 * i, word)     # one word, then code 9
    write(EDMA1 + 0x100 + 4 * 9, 300 << 5)                  # channel 9 takes set 300
    write(EDMA1 + REGION1 + ESR, 1 << 9)
    assert read(RAM + 0x100) == 0                           # region 1 does not have it yet
    write(EDMA1 + DRAE1, 1 << 9)
    write(EDMA1 + REGION1 + IESR, 1 << 9)
    write(EDMA1 + REGION1 + ESR, 1 << 9)
    assert read(RAM + 0x100) == 0x12345678
    assert read(EDMA1 + REGION1 + IPR) == 1 << 9
    assert read(EDMA1 + REGION0 + IPR) == 0
    assert read(ISPENDR7) == 1 << 241 - 224
    write(EDMA1 + REGION1 + ICR, 1 << 9)
    assert read(EDMA1 + REGION1 + IPR) == 0


def test_the_panel_asks_on_its_pin_and_the_dma_fetches_its_frame(board):
    """The registers are set as the DJM-V5's program sets them; the frame must come whole, its own sum right."""
    read, write = board
    write(0x02561000 + 0xC00 + 4 * 29, 2)                   # 464 is an edge: a bank's interrupt is a pulse
    write(GPIO0 + 0x08, 1)                                  # bank 0's interrupt on
    write(GPIO0 + 0x24, 1 << 15)                            # at a rise
    write(SPI2, 1)
    write(SPI2 + 0x04, 3)
    write(SPI2 + 0x14, 0xE01)
    write(SPI2 + 0x3C, 0x14020000)
    write(SPI2 + 0x4C, 1)
    write(SPI2 + 0x50, 0x25408)
    for i in range(32):
        write(RAM + 4 * i, 0)
    for channel, (opt, src, cnt, dst, bidx) in ((4, (0x114100, RAM, 0x800001, SPI2 + 0x3C, 1)),
                                                (5, (0x115100, SPI2 + 0x40, 0x800001, RAM + 0x100, 0x10000))):
        write(EDMA1 + 0x100 + 4 * channel, (0x10 + channel) << 5)
        for i, word in enumerate((opt, src, cnt, dst, bidx, 0xFFFF, 0, 1)):
            write(EDMA1 + PARAM + (0x10 + channel) * 0x20 + 4 * i, word)
    write(EDMA1 + DRAE1, 0x300030)
    write(EDMA1 + REGION1 + IESR, 0x300000)
    write(EDMA1 + REGION1 + 0x30, 0x30)                     # EESR
    # the DJM-V5's loader at power-on: its pin up and down, and the panel's must stay low or it does not start the mixer
    write(GPIO0 + 0x10, 0xFFFFFFFF & ~(1 << 13))
    for reg in (0x18, 0x1C):
        write.step(1000000000)
        write(GPIO0 + reg, 1 << 13)
        write.step(100000000)
        assert read(GPIO0 + 0x20) & 1 << 15 == 0
    write.step(400000000)
    assert read(GPIO0 + 0x20) & 1 << 15
    assert read(0x02561000 + 0x200 + 4 * 14) & 1 << 464 - 448
    write(SPI2 + 0x04, 0x01000003)
    write(SPI2 + 0x08, 0x10000)
    for _ in range(20):
        if read(EDMA1 + REGION1 + IPR) == 0x300000:
            break
        write.step(1000)
    assert read(EDMA1 + REGION1 + IPR) == 0x300000
    frame = b"".join(read(RAM + 0x100 + 4 * i).to_bytes(4, "little") for i in range(32))
    assert frame[:2] == b"\1\0" and frame[0x7C:0x7E] == b"\x34\x12"
    assert int.from_bytes(frame[0x7E:], "little") == ~sum(frame[:0x7E]) & 0xFFFF


def test_a_finished_channel_starts_the_one_it_names(board):
    """10.3.6.1.3: neither the manual start nor the chained one asks for the event to be enabled in EER."""
    read, write = board
    write(RAM, 0xA5A5A5A5)
    for channel, opt, src, dst in ((9, 1 << 22 | 12 << 12, RAM, RAM + 0x100), (12, 0, RAM + 0x100, RAM + 0x200)):
        write(EDMA1 + 0x100 + 4 * channel, channel << 5)
        for i, word in enumerate((opt, src, 1 << 16 | 4, dst, 0, 0xFFFF, 0, 1)):
            write(EDMA1 + PARAM + channel * 0x20 + 4 * i, word)
    write(EDMA1 + 0x1000 + ESR, 1 << 9)
    assert read(RAM + 0x200) == 0xA5A5A5A5
    assert read(EDMA1 + 0x1000 + 0x20) == 0                 # EER was never touched

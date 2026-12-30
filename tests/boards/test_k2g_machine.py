# SPDX-License-Identifier: GPL-2.0-or-later
"""The machine cdj-k2g (hw/dj/k2g/k2g.c) over qtest: its flash holds the images where the layout says, and its DMA
controllers have 512 sets and shadow regions that see and interrupt for their own channels only (SPRUHY8I 10.6.1).
Needs a qemu-system-aarch64 or -arm with the machine, named in K2G_QEMU."""
import os
import socket
import struct
import subprocess
import time

import pytest

MCASP0 = 0x02340000
EDMA1, QSPI, FLASH, RAM = 0x02728000, 0x02940000, 0x24000000, 0x80000000
DRAE1, REGION0, REGION1, PARAM = 0x348, 0x2000, 0x2200, 0x4000
ESR, IESR, IPR, ICR = 0x10, 0x60, 0x68, 0x70
GPIO0, SPI2, EVENT_SPI2_RX = 0x02603000, 0x21805C00, 5
ISPENDR7 = 0x02561000 + 0x200 + 4 * 7           # interrupts 224 to 255


def start(qemu, machine, accel, *more, **how):
    """QEMU and a function that puts a qtest line to it"""
    with socket.create_server(("127.0.0.1", 0)) as srv:
        p = subprocess.Popen([qemu, "-M", machine, "-display", "none", "-accel", accel, "-qtest", "tcp:127.0.0.1:%d" % srv.getsockname()[1], *more], **how)
        srv.settimeout(60)
        wire = srv.accept()[0].makefile("rw", newline="\n")

    def ask(line):
        wire.write(line + "\n")
        wire.flush()
        while True:
            got = wire.readline().split()
            assert got, "QEMU is gone"
            if got[0] == "OK":
                return int(got[1], 0) if len(got) > 1 else None

    return p, ask


@pytest.fixture
def board(tmp_path):
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image = tmp_path / "main.bin"
    # a boot image of 16 bytes for the reset to load, then the data
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(16) + bytes(range(64)))
    p, ask = start(qemu, "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000+main:24:64:0x20fe,panel=2:0x80:0x7c:1:0.15:0.13" % image, "qtest")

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


def test_non_secure_code_may_clear_the_fiq_mask(tmp_path):
    """The Cortex-A15 has the virtualization extension, so SCR.FW does not hold CPSR.F. NORTi looks at F to see whether
    an interrupt came while they were off: with F stuck its tick never woke a task."""
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    code = struct.pack("<11I", 0xEE110F11, 0xE3800001, 0xEE010F11, 0xF57FF06F,      # SCR.NS on
                       0xE10F1000, 0xE3C110C0, 0xE121F001,                          # CPSR.I and F off
                       0xE10F2000, 0xE3A03102, 0xE5832000, 0xEAFFFFFE)              # CPSR to RAM, stay
    image = tmp_path / "main.bin"
    image.write_bytes(struct.pack(">2I", len(code), 0x0C0B0000) + code)
    p, ask = start(qemu, "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:%d:0x1000" % (image, 8 + len(code)), "tcg")
    try:
        end = time.monotonic() + 20
        while not ask("readl 0x%x" % RAM) and time.monotonic() < end:
            time.sleep(0.05)
        assert ask("readl 0x%x" % RAM) & 0xDF == 0x13       # SVC, neither masked
    finally:
        p.kill()
        p.wait()




# C6000 words (SPRUFE8), side A unless named B; the pairs with TI's names stand in each test
def mvk(reg, v, high=False, b=False):
    return reg << 23 | (v >> 16 if high else v & 0xFFFF) << 7 | 0x28 | high << 6 | b << 1


def store(reg, at):
    return reg << 23 | at << 18 | 0x274                     # stw .D1T1 reg,*+at(0)


def load(reg, at):
    return reg << 23 | at << 18 | 0x264                     # ldw .D1T1 *+at(0),reg


def put(address, value):
    """value to address, by A4 and A5"""
    return [mvk(4, address), mvk(4, address, True), mvk(5, value), mvk(5, value, True), store(5, 4)]


NOP5, IDLE, B_IRP, MVC_B0_IER, MVC_B0_ISTP, MVC_B0_CSR = 0x8000, 0x1E000, 0x001800E2, 0x020003A2, 0x028003A2, 0x008003A2
MSMC, L2, MDCTL18, DSP_BOOT, IPCGR0, IPCGR8 = 0x0C000000, 0x10800000, 0x02350A48, 0x02620040, 0x02620240, 0x02620260


def test_the_dsp_starts_from_the_boot_register_shares_memory_and_both_cores_signal(board):
    """The ARM's side is the test: a program in MSMC RAM reads DDR, writes its own L2, signals the ARM and idles; an
    IPCGR0 write then takes it to INT8, event 8 (SPRUHY8I table 6-37, 5.1.4.28 and 5.3.5.1)."""
    read, write = board

    def until(address, value):
        for _ in range(2000):                               # its thread runs in host time, inside virtual time
            write.step(10000)
            if read(address) == value:
                return True
        return False

    write(RAM + 0x40, 0x600DF00D)
    main = [mvk(4, RAM + 0x40), mvk(4, RAM + 0x40, True), load(6, 4), NOP5,
            mvk(4, 0x00800020), mvk(4, 0x00800020, True), store(6, 4)]          # L2 by its local address
    main += put(0x01800108, 8)                              # INTMUX2: INT8 is event 8
    main += [mvk(0, MSMC + 0x800, b=True), mvk(0, MSMC + 0x800, True, True), MVC_B0_ISTP,
             mvk(0, 0x102, b=True), MVC_B0_IER, mvk(0, 1, b=True), MVC_B0_CSR]  # NMIE and INT8, GIE
    main += put(IPCGR8, 0x11) + [IDLE, NOP5, IDLE, NOP5, IDLE]
    handler = put(L2 + 0x24, 0x1234) + [B_IRP, NOP5]
    for i, word in enumerate(main):
        write(MSMC + 0x400 + 4 * i, word)
    for i, word in enumerate(handler):
        write(MSMC + 0x800 + 8 * 0x20 + 4 * i, word)

    write(0x02561C08, 1 << 3)                               # 33 is an edge, as the DJM-V5 sets it: the signal is a pulse
    write(DSP_BOOT, MSMC + 0x400)
    write.step(1000000)
    assert read(L2 + 0x20) == 0                             # it waits for the reset's edge
    write(MDCTL18, 0x003)
    write(MDCTL18, 0x103)
    assert until(L2 + 0x20, 0x600DF00D)
    assert until(IPCGR8, 0x10)                              # its source bit, for the ARM to take away
    assert read(0x02561200 + 4) & 2                         # and interrupt 33 waits at the GIC
    assert read(L2 + 0x24) == 0
    write(IPCGR0, 0x11)
    assert until(L2 + 0x24, 0x1234)

    write(L2 + 0x20, 0)                                     # let go again, it starts again; held, it does not
    write(MDCTL18, 0x003)
    write.step(1000000)
    assert read(L2 + 0x20) == 0
    write(MDCTL18, 0x103)
    assert until(L2 + 0x20, 0x600DF00D)


def test_the_dsp_reaches_the_shared_ram_through_a_window(board):
    """SPRUGW0C 7.3: 1 MB at 0x40000000 on the MSMC RAM, as the RMX-IGNITE's DSP sets its segment 0; the 2 GB above it
    stay on the DDR."""
    read, write = board
    write(MSMC + 0xFE000, 0xAAAA0001)
    code = put(0x08000000, 0x00C0003F) + put(0x08000004, 0x40000013)
    code += [mvk(4, 0x400FE000), mvk(4, 0x400FE000, True), load(6, 4), NOP5,
             mvk(4, RAM + 0x40), mvk(4, RAM + 0x40, True), store(6, 4)]
    code += put(0x400FF000, 0x5555) + [IDLE, NOP5]
    for i, word in enumerate(code):
        write(MSMC + 0x400 + 4 * i, word)
    write(DSP_BOOT, MSMC + 0x400)
    write(MDCTL18, 0x003)                                   # it waits for the reset's edge
    write(MDCTL18, 0x103)
    for _ in range(2000):
        write.step(10000)
        if read(MSMC + 0xFF000):
            break
    assert read(MSMC + 0xFF000) == 0x5555
    assert read(RAM + 0x40) == 0xAAAA0001


@pytest.mark.parametrize("link", [0xC180, 0x4180, 0x0180])
def test_a_link_may_be_a_whole_address(board, link):
    """10.3.5.2.12: the upper two bits of the field do not count. EDMA1's set 12 is at 0x0272c180."""
    read, write = board
    write(EDMA1 + 0x100 + 4 * 9, 9 << 5)
    for at, src in ((9, RAM), (12, RAM + 0x80)):
        for i, word in enumerate((0, src, 1 << 16 | 4, RAM + 0x100, 0, link, 0, 1)):
            write(EDMA1 + PARAM + at * 0x20 + 4 * i, word)
    write(EDMA1 + 0x1000 + ESR, 1 << 9)
    assert read(EDMA1 + PARAM + 9 * 0x20 + 4) == RAM + 0x80
    assert read(EDMA1 + PARAM + 9 * 0x20 + 0x1C) == 1


@pytest.mark.parametrize("apart, step", [(0x40, 4), (4, 4), (0x40, 8)])
def test_a_frame_of_words_moves_array_after_array(board, apart, step):
    """10.3.3.2.2: 8 arrays of 4 bytes in one event. An array may read what the one before it wrote."""
    read, write = board
    want = {RAM + 4 * i: 0xA0 + i for i in range(48)}
    for at, value in want.items():
        write(at, value)
    for i in range(8):
        want[RAM + apart + step * i] = want[RAM + step * i]
    write(EDMA1 + 0x100 + 4 * 9, 9 << 5)
    for i, word in enumerate((4, RAM, 8 << 16 | 4, RAM + apart, step << 16 | step, 0xFFFF, 0, 1)):
        write(EDMA1 + PARAM + 9 * 0x20 + 4 * i, word)
    write(EDMA1 + 0x1000 + ESR, 1 << 9)
    assert {at: read(at) for at in want} == want


def test_the_dsp_starts_a_transfer_and_clears_its_completion_bit(board):
    """10.3.4.1.3: QDMA channel 0 waits for the last word of set 9; the DSP writes it, sees bit 9 of IPR and clears it."""
    read, write = board
    write(EDMA1 + 0x200, 9 << 5 | 7 << 2)
    write(EDMA1 + 0x1000 + 0x8C, 1)                         # QEESR
    for i in range(8):
        write(RAM + 4 * i, 0xB0 + i)
    for i, word in enumerate((1 << 20 | 9 << 12 | 1 << 3 | 4, RAM, 8 << 16 | 4, RAM + 0x40, 4 << 16 | 4, 0xFFFF, 0)):
        write(EDMA1 + PARAM + 9 * 0x20 + 4 * i, word)
    ipr = EDMA1 + 0x1000 + 0x68

    def look(to):
        return [mvk(4, ipr), mvk(4, ipr, True), load(6, 4), NOP5, mvk(4, to), mvk(4, to, True), store(6, 4)]

    code = put(EDMA1 + PARAM + 9 * 0x20 + 0x1C, 1) + look(RAM + 0x80) + put(ipr + 8, 1 << 9) + look(RAM + 0x84)
    code += put(RAM + 0x88, 0x5555) + [IDLE, NOP5]
    for i, word in enumerate(code):
        write(MSMC + 0x400 + 4 * i, word)
    write(DSP_BOOT, MSMC + 0x400)
    write(MDCTL18, 0x003)
    write(MDCTL18, 0x103)
    for _ in range(2000):
        write.step(10000)
        if read(RAM + 0x88):
            break
    assert [read(RAM + a) for a in (0x80, 0x84, 0x88)] == [1 << 9, 0, 0x5555]
    assert [read(RAM + 0x40 + 4 * i) for i in range(8)] == [0xB0 + i for i in range(8)]


@pytest.mark.parametrize("apart", [False, True])
def test_an_audio_port_does_not_run_ahead_of_its_dsp(tmp_path, apart):
    """The port plays on the DSP's time: a buffer goes out no sooner than the program had its time to fill it, however
    slow the host. The slowest DSP is one that stands still. With audio-apart=on, the older way, the port goes on."""
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image, sound = tmp_path / "main.bin", tmp_path / "sound"
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(80))
    machine = "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000,audio=96000%s" % (image, ",audio-apart=on" * apart)
    p, ask = start(qemu, machine, "qtest", "-chardev", "file,id=audio0,path=%s" % sound)

    def write(a, v):
        ask("writel 0x%x 0x%x" % (a, v))

    def play(until):
        """Whether that much sound comes out within 100 ms of virtual time"""
        for _ in range(100):
            ask("clock_step 1000000")
            if sound.stat().st_size >= until:
                return True
            time.sleep(0.002)                               # the DSP's thread runs in host time
        return False

    try:
        write(MCASP0 + 0x180 + 4 * 7, 1)                    # serializer 7 sends
        write(MCASP0 + 0xAC, 0x110)                         # two slots, both used
        write(MCASP0 + 0xB8, 3)
        write(MCASP0 + 0xA0, 0x1F00)                        # out of reset
        assert play(4000) == apart
        write(MSMC + 0x400, IDLE)
        write(MSMC + 0x404, NOP5)
        write(DSP_BOOT, MSMC + 0x400)
        write(MDCTL18, 0x003)
        write(MDCTL18, 0x103)
        assert play(sound.stat().st_size + 8000)            # and with the DSP running it plays either way
    finally:
        p.kill()
        p.wait()


@pytest.mark.parametrize("speakers, why", [("0.16", "bad speakers"), ("3.0", "bad speakers"), ("1.0", "bad speakers"), ("7", "bad speakers")])
def test_what_is_played_has_to_be_there(tmp_path, speakers, why):
    """A serializer of a port the board clocks: port 1 has no clock here."""
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image = tmp_path / "main.bin"
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(80))
    machine = "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000,audio=96000,speakers=%s" % (image, speakers)
    r = subprocess.run([qemu, "-M", machine, "-display", "none", "-accel", "qtest"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and why in r.stderr


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a process with nothing written")
@pytest.mark.parametrize("serializer, loudest", [(7, 0x4000), (6, 0)])
def test_the_loudest_sample_of_what_is_played_is_reported(tmp_path, serializer, loudest):
    """The upper half of a word of the serializer that is played, and of no other."""
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image, log = tmp_path / "main.bin", tmp_path / "log"
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(80))
    machine = "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000,audio=96000,audio-apart=on,speakers=0.%d" % (image, serializer)
    env = dict(os.environ, CDJ_REPORT="1")
    env.pop("CDJ_DSP_AUDIO", None)
    p, ask = start(qemu, machine, "qtest", env=env, stderr=open(log, "w"))
    try:
        for at, value in ((0x180 + 4 * 7, 1), (0xAC, 0x110), (0xB8, 3), (0xA0, 0x700)):
            ask("writel 0x%x 0x%x" % (MCASP0 + at, value))
        ask("writel 0x21804000 0xC0000000")
        ask("writel 0x%x 0x1F00" % (MCASP0 + 0xA0))
        for _ in range(10):
            ask("clock_step 1000000")
            time.sleep(0.01)
        p.terminate()
        p.wait(30)
    finally:
        p.kill()
        p.wait()
    assert "cycles, loudest sample %d\n" % loudest in log.read_text()


def test_the_fader_board_sends_whole_frames(tmp_path):
    """Its frames reach the UART whole, and its line falls after each. What it sent before the firmware takes the
    line's interrupt, or without room in the UART, is lost and shifts nothing."""
    qemu = os.environ.get("K2G_QEMU")
    if not qemu:
        pytest.skip("K2G_QEMU names no QEMU with the cdj-k2g machine")
    image = tmp_path / "main.bin"
    image.write_bytes(bytes.fromhex("00000010 0c0b0000") + bytes(80))
    uart, gpio = 0x02531400, 0x02603000
    with socket.create_server(("127.0.0.1", 0)) as srv:
        srv.settimeout(30)
        p, ask = start(qemu, "cdj-k2g,main=%s,image-at=0x1000,layout=main:0:24:0x1000,faders=2:16:0.20" % image, "qtest",
                       "-chardev", "socket,id=faders,host=127.0.0.1,port=%d" % srv.getsockname()[1])
        try:
            wire = srv.accept()[0]

            def reg(addr):
                return ask("readl 0x%x" % addr)

            def heard():
                got = []
                while reg(uart + 0x14) & 1:
                    got.append(reg(uart) & 0xff)
                return got

            def fell():
                if not reg(gpio + 0x34) & 1 << 20:
                    return False
                ask("writel 0x%x 0x%x" % (gpio + 0x34, 1 << 20))
                return True

            ask("writel 0x%x 1" % (uart + 8))
            wire.sendall(bytes(range(5)) + bytes(11))
            time.sleep(0.3)
            assert not heard()
            ask("writel 0x%x 0x%x" % (gpio + 0x2C, 1 << 20))
            ask("writel 0x%x 2" % (gpio + 8))
            for first in (0x20, 0x40):
                wire.sendall(bytes(range(first, first + 16)))
                time.sleep(0.3)
                assert fell()
                wire.sendall(bytes(16))                     # not read in time: no room for it
                time.sleep(0.3)
                assert heard() == list(range(first, first + 16))
                ask("clock_step 2000000")
                fell()
        finally:
            p.kill()
            p.wait()

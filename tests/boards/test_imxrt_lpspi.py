# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX RT LPSPI as the slave on a player's link (hw/dj/imxrt/
imxrt_lpspi.c), its registers and the eDMA's driven over qtest as the players'
MCU firmware drives them: a frame sent before the firmware has set up its
transfer waits for it, and a whole transfer comes back in one piece; the start
line some firmware waits for rises with each frame while its ready line is up,
and gap= keeps a frame back until the MCU's clock has passed that long.
Needs a
qemu-system-aarch64 or -arm with the imxrt10xx machine, named in IMXRT_QEMU."""
import os
import select
import socket
import struct
import subprocess

import pytest

from test_imxrt_image import image

LPSPI1, DMA, DMAMUX, RAM = 0x40394000, 0x400E8000, 0x400EC000, 0x20200000
CR, SR, DER, CFGR1, FCR, TCR, TDR, RDR = 0x10, 0x14, 0x1C, 0x24, 0x58, 0x60, 0x64, 0x74
TEF, REF = 1 << 11, 1 << 12
RX_SOURCE, TX_SOURCE = 13, 14
WORDS = 76
GPIO1, ISPR2 = 0x401B8000, 0xE000E208
DR, GDIR, ICR2, IMR, ISR = 0x00, 0x04, 0x10, 0x14, 0x18
READY, START = 1 << 19, 1 << 20
GPIO1_UPPER = 1 << 81 - 64          # the interrupt of GPIO1's pins 16 to 31
TX_AT, RX_AT = RAM, RAM + 0x1000


class Slave:
    def __init__(self, tmp_path, options=""):
        qemu = os.environ.get("IMXRT_QEMU")
        if not qemu:
            pytest.skip("IMXRT_QEMU names no QEMU with the imxrt10xx machine")
        flash = tmp_path / "flash.bin"
        flash.write_bytes(image())
        with socket.create_server(("127.0.0.1", 0)) as far, socket.create_server(("127.0.0.1", 0)) as qtest:
            self.p = subprocess.Popen(
                [qemu, "-M", "imxrt10xx,part=1050" + options, "-kernel", str(flash), "-display", "none", "-accel", "qtest",
                 "-qtest", "tcp:127.0.0.1:%d" % qtest.getsockname()[1],
                 "-chardev", "socket,id=lpspi1,host=127.0.0.1,port=%d,nodelay=on" % far.getsockname()[1]],
                stderr=subprocess.DEVNULL)
            far.settimeout(60)
            qtest.settimeout(60)
            self.link = far.accept()[0]
            self.qtest = qtest.accept()[0].makefile("rw")
        self.write(LPSPI1 + CR, 1)
        self.write(LPSPI1 + FCR, 15)
        self.write(LPSPI1 + TCR, 15)

    def ask(self, line):
        self.qtest.write(line + "\n")
        self.qtest.flush()
        while True:
            got = self.qtest.readline().split()
            if got[0] == "OK":
                return got[1:]

    def write(self, addr, value, size="l"):
        self.ask("write%s 0x%x 0x%x" % (size, addr, value))

    def read(self, addr):
        return int(self.ask("readl 0x%x" % addr)[0], 0)

    def arm(self, words):
        """A transfer of these words set up as the firmware's driver does:
        both FIFOs flushed, then an eDMA channel each way."""
        self.write(LPSPI1 + DER, 0)
        self.write(LPSPI1 + CR, 0x301)
        self.ask("write 0x%x 0x%x 0x%s" % (TX_AT, 2 * len(words), struct.pack("<%dH" % len(words), *words).hex()))
        for ch, source, src, soff, dst, doff in (
                (0, RX_SOURCE, LPSPI1 + 0x74, 0, RX_AT, 2), (1, TX_SOURCE, TX_AT, 2, LPSPI1 + TDR, 0)):
            self.write(DMAMUX + 4 * ch, 1 << 31 | source)
            tcd = struct.pack("<IhHIiIhHiHH", src, soff, 0x0101, 2, 0, dst, doff, len(words), 0, 1 << 3, len(words))
            self.ask("write 0x%x 0x20 0x%s" % (DMA + 0x1000 + 32 * ch, tcd.hex()))
        self.write(DMA + 0x0C, 3)
        self.write(LPSPI1 + DER, 3)

    def taken(self, n):
        return struct.unpack("<%dH" % n, bytes.fromhex(self.ask("read 0x%x 0x%x" % (RX_AT, 2 * n))[0][2:]))

    def answer(self, n):
        got = b""
        for _ in range(200):
            self.ask("clock_step 2000000")
            while len(got) < n and select.select([self.link], [], [], 0.02)[0]:
                got += self.link.recv(n - len(got))
            if len(got) == n:
                break
        return got


@pytest.fixture
def slave(tmp_path):
    s = Slave(tmp_path)
    yield s
    s.p.kill()
    s.p.wait()


def frame(first, n=WORDS):
    words = [first + i for i in range(n)]
    return words, struct.pack(">%dH" % n, *words)


@pytest.fixture
def started_slave(tmp_path):
    s = Slave(tmp_path, ",start=lpspi1:gpio1.19:gpio1.20")
    s.write(GPIO1 + GDIR, READY)
    s.write(GPIO1 + ICR2, 2 << 8)                   # pin 20 interrupts as it rises
    s.write(GPIO1 + ISR, 0xFFFFFFFF)
    s.write(GPIO1 + IMR, START)
    yield s
    s.p.kill()
    s.p.wait()


def rose(slave):
    """Whether the start line has risen in the next 0.2 ms, the edge then cleared."""
    slave.ask("clock_step 200000")
    edge = bool(slave.read(GPIO1 + ISR) & START)
    slave.write(GPIO1 + ISR, START)
    return edge


def test_the_start_line_rises_for_a_waiting_frame_while_the_firmware_is_ready(started_slave):
    slave = started_slave
    slave.write(GPIO1 + DR, READY)
    assert not rose(slave)                              # no frame
    slave.write(GPIO1 + DR, 0)
    sent, wire = frame(0x1000)
    slave.link.sendall(wire)
    assert slave.answer(2) == b"" and not rose(slave)   # a frame, the firmware not ready
    slave.write(GPIO1 + DR, READY)
    assert rose(slave)
    assert slave.read(ISPR2) & GPIO1_UPPER
    slave.ask("clock_step 1000000")
    assert rose(slave)                                  # and again: the firmware may have missed it
    answer, answer_wire = frame(0x4000)
    slave.arm(answer)
    assert slave.answer(len(answer_wire)) == answer_wire
    assert list(slave.taken(WORDS)) == sent
    slave.write(GPIO1 + ISR, START)
    slave.ask("clock_step 3000000")
    assert not rose(slave)                              # the frame is taken


def test_a_frame_waits_for_the_firmware_to_set_up_its_transfer(slave):
    sent, wire = frame(0x1000)
    slave.link.sendall(wire)
    assert slave.answer(2) == b""
    answer, answer_wire = frame(0x4000)
    slave.arm(answer)
    assert slave.answer(len(answer_wire)) == answer_wire
    assert list(slave.taken(WORDS)) == sent


def test_frames_sent_back_to_back_meet_one_transfer_each(slave):
    frames = [frame(0x1000 * n) for n in range(1, 5)]
    slave.link.sendall(b"".join(wire for _, wire in frames))
    for n, (sent, _) in enumerate(frames):
        answer, answer_wire = frame(0x5000 + 0x100 * n)
        slave.arm(answer)
        assert slave.answer(len(answer_wire)) == answer_wire
        assert list(slave.taken(WORDS)) == sent
    assert not slave.read(LPSPI1 + SR) & (TEF | REF)


@pytest.fixture
def spaced_slave(tmp_path):
    s = Slave(tmp_path, ",gap=lpspi1:3000")
    yield s
    s.p.kill()
    s.p.wait()


def test_a_frame_too_soon_after_the_last_waits_for_the_mcus_clock(spaced_slave):
    slave = spaced_slave
    slave.arm(frame(0x4000)[0])
    slave.link.sendall(frame(0x1000)[1])
    while slave.read(DMA + 0x0C):                       # the first is taken as it comes
        pass
    slave.arm(frame(0x5000)[0])
    sent, wire = frame(0x2000)
    slave.link.sendall(wire)
    select.select([], [], [], 0.2)                      # the computer's clock does not count
    slave.ask("clock_step 2900000")
    assert slave.read(DMA + 0x0C) == 3
    slave.ask("clock_step 200000")
    assert not slave.read(DMA + 0x0C)
    assert list(slave.taken(WORDS)) == sent


def test_an_answer_comes_back_in_one_piece(slave):
    answer, answer_wire = frame(0x4000)
    slave.arm(answer)
    slave.link.sendall(frame(0x1000)[1])
    while slave.read(DMA + 0x0C):
        pass
    slave.ask("clock_step 2000000")
    assert slave.link.recv(4096) == answer_wire


def test_a_frame_shorter_than_the_transfer_is_answered_as_far_as_it_goes(slave):
    slave.arm(frame(0x4000)[0])
    slave.link.sendall(frame(0x1000, 20)[1])
    assert slave.answer(40) == frame(0x4000, 20)[1]
    slave.link.sendall(frame(0x1014, WORDS - 20)[1])
    assert slave.answer(2 * WORDS - 40) == frame(0x4014, WORDS - 20)[1]


def test_a_master_sends_the_words_of_a_frame_in_one_piece(slave):
    sent, wire = frame(0x1000, 24)
    answer, answer_wire = frame(0x4000, 24)
    slave.link.sendall(answer_wire)
    slave.write(LPSPI1 + CR, 0)
    slave.write(LPSPI1 + CFGR1, 1)
    slave.write(LPSPI1 + CR, 1)
    slave.ask("clock_step 1000000")
    taken = []
    for word in sent:
        slave.write(LPSPI1 + TDR, word)
        taken.append(slave.read(LPSPI1 + RDR))
    assert not select.select([slave.link], [], [], 0.05)[0]
    slave.ask("clock_step 20000")
    assert slave.link.recv(4096) == wire
    assert taken == answer

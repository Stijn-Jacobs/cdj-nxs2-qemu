# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's Ethernet in QEMU itself, between its registers and a netdev, without the firmware: the machine runs
under qtest and the test is its CPU. Needs a built qemu-system-aarch64 (QEMU_VM_BUILD)."""
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest

BUILD = Path(os.environ.get("QEMU_VM_BUILD", os.path.expanduser("~/qemu-build-vm")))
QEMU = BUILD / ("qemu-system-aarch64.exe" if os.name == "nt" else "qemu-system-aarch64")
CPSW, RAM = 0x4A100000, 0x80000000
RX, TX = CPSW + 0x2100, CPSW + 0x2000
MAC = bytes.fromhex("020000000021")
DECK = bytes.fromhex("020000000001")


class Machine:
    """The machine under qtest: reads and writes of its bus."""

    def __init__(self, *args):
        self.proc = subprocess.Popen(
            [str(QEMU), "-M", "cdj-djm900nxs2", "-accel", "qtest", "-qtest", "stdio", "-display", "none", "-monitor",
             "none", "-serial", "none", *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def ask(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        while True:
            answer = self.proc.stdout.readline()
            assert answer, "the machine ended"
            if answer.startswith("OK"):
                return answer.split()[1:]

    def rd(self, addr):
        return int(self.ask("readl 0x%x" % addr)[0], 16)

    def wr(self, addr, *values):
        for i, value in enumerate(values):
            self.ask("writel 0x%x 0x%x" % (addr + 4 * i, value))

    def end(self):
        self.proc.kill()
        self.proc.communicate()


@pytest.fixture
def ends():
    """Two UDP sockets' ports for a dgram netdev: (the machine, this side's socket)."""
    ours = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ours.bind(("127.0.0.1", 0))
    ours.settimeout(10)
    theirs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    theirs.bind(("127.0.0.1", 0))
    port = theirs.getsockname()[1]
    theirs.close()
    machine = Machine("-netdev", "dgram,id=djlink,local.type=inet,local.host=127.0.0.1,local.port=%d,remote.type=inet,"
                                 "remote.host=127.0.0.1,remote.port=%d" % (port, ours.getsockname()[1]))
    yield machine, ours, port
    machine.end()
    ours.close()


@pytest.mark.skipif(not QEMU.is_file(), reason="qemu-system-aarch64 not built")
def test_frames_pass_both_ways_over_a_netdev(ends):
    m, ours, port = ends
    assert m.ask("read 0x87f0000 6")[0] == "0x" + MAC.hex()     # where the main reads its address
    m.wr(CPSW + 0x324, int.from_bytes(MAC[:4], "little"))
    m.wr(CPSW + 0x320, int.from_bytes(MAC[4:], "little"))
    m.wr(CPSW + 0xD40, 3)
    m.wr(CPSW + 0xD48, 3)
    m.wr(CPSW + 0xD08, 0x80000000)
    m.wr(CPSW + 0x1080, 0x80000000 | 1 << 21)
    assert m.rd(CPSW + 0x1080) & 4                              # the PHY's link
    m.wr(CPSW + 0xDC4, 0x8021)
    m.wr(RX, 0, RAM, 0x640, 0x20000000)
    m.wr(CPSW + 0x804, 1)
    m.wr(CPSW + 0x814, 1)
    m.wr(CPSW + 0xA20, RX)

    out = b"\xff" * 6 + MAC + b"\x08\x00" + bytes(range(50))
    m.ask("write 0x%x %d 0x%s" % (RAM + 0x1000, len(out), out.hex()))
    m.wr(TX, 0, RAM + 0x1000, len(out), 0xE0000000 | len(out))
    m.wr(CPSW + 0xA00, TX)
    assert ours.recv(2000) == out
    assert m.rd(CPSW + 0xA00) == 0 and m.rd(CPSW + 0xA40) == TX

    back = MAC + DECK + b"\x08\x00" + bytes(range(100, 160))
    ours.sendto(back, ("127.0.0.1", port))
    end = time.time() + 10
    while m.rd(RX + 12) & 0x20000000 and time.time() < end:
        time.sleep(0.02)
    assert m.rd(RX + 12) == 0xD4020000 | len(back) + 4
    assert m.ask("read 0x%x %d" % (RAM, len(back)))[0] == "0x" + back.hex()


@pytest.mark.skipif(not QEMU.is_file(), reason="qemu-system-aarch64 not built")
def test_without_a_netdev_the_main_finds_no_link_and_an_erased_address():
    m = Machine()
    try:
        assert m.ask("read 0x87f0000 6")[0] == "0x" + "ff" * 6
        m.wr(CPSW + 0x1080, 0x80000000 | 1 << 21)
        assert not m.rd(CPSW + 0x1080) & 4
    finally:
        m.end()

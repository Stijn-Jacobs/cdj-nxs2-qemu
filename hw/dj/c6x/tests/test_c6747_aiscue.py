#!/usr/bin/env python3
"""c6747run's -aiscue: a DSP that turns a pin over for each frame it wants of its boot master. The core never waits for the
master; the master sees the DSP's own levels until its first frame, and then one edge for each frame it has clocked, whatever
the DSP did meanwhile. An edge it lost is given again. The program turns GP5[5] over for ever. Needs no assembler."""
import contextlib
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_aisboot import Master, ais_image
from test_c6747_hpilink import connect, free_port

CUE, UNTOLD, WORDS = 85, 33, 131
FRAME = bytes([ord("F"), WORDS]) + bytes(2 * WORDS)
A0, A1, A4, A5 = 0, 1, 4, 5


def mvk(reg, value):
    """MVK and MVKH .S1: the register's two halves."""
    return [reg << 23 | (value & 0xFFFF) << 7 | 0x28, reg << 23 | (value >> 16) << 7 | 0x68]


def stw(reg, base, word):
    return reg << 23 | base << 18 | word << 13 | 1 << 9 | 0x74                  # STW .D1T1 reg,*+base[word]


def add(value, reg):
    return reg << 23 | reg << 18 | (value & 31) << 13 | 0x02 << 5 | 0x18        # ADD .L1 value,reg,reg


def xor(a, b, dst):
    return dst << 23 | b << 18 | a << 13 | 0x6F << 5 | 0x18                     # XOR .L1 a,b,dst


def branch(packets, when=0):
    return when << 29 | (packets * 8 & 0x1FFFFF) << 7 | 0x10                    # B .S1, from its own fetch packet


NOP, NOP5, IF_A1 = 0, 0x8000, 4


def turning(pin):
    """The program that turns a GPIO pin over for ever."""
    bit = 1 << pin % 32
    return (mvk(A4, 0x01E26010 + 0x28 * (pin // 32)) + mvk(A5, bit) + mvk(A0, 0) + [NOP, NOP]
            + mvk(A1, ~bit & 0xFFFFFFFF) + [stw(A1, A4, 0)] + [NOP] * 5         # the pin is an output
            + [xor(A0, A5, A0), stw(A0, A4, 1)] + mvk(A1, 2000) + [NOP] * 4     # turn it over, and wait 0.6 ms
            + [add(-1, A1), NOP, branch(0, IF_A1), NOP5, NOP, NOP, NOP, NOP]
            + [branch(-2), NOP5, NOP, NOP, NOP, NOP, NOP, NOP])


class Asked:
    """What the runner sends once the program runs: the frames it asks for."""

    def __init__(self, sock):
        self.s, self.data = sock, b""

    def within(self, seconds, most=1 << 30):
        """The levels of the ready line that came with a frame in that time, up to so many."""
        levels, end = [], time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and len(levels) < most:
            self.s.settimeout(left)
            try:
                self.data += self.s.recv(4096)
            except TimeoutError:
                break
            while len(self.data) >= 3 and len(levels) < most:
                if self.data[:1] == b"P":
                    self.data = self.data[3:]
                    continue
                size = 2 + 2 * WORDS + 3
                if len(self.data) < size:
                    break
                record, self.data = self.data[:size], self.data[size:]
                assert record[:2] == bytes([ord("F"), WORDS]) and record[-3:-1] == bytes([ord("P"), 16 + CUE]), record.hex()
                levels.append(record[-1])
        return levels


@contextlib.contextmanager
def program(runner, horizon, pin=CUE, cue=("-aiscue", str(CUE))):
    """The program running: the master's end of the wire and what comes over it."""
    words = turning(pin)
    with tempfile.TemporaryDirectory(prefix="cdj-aiscue-") as d:
        port = free_port()
        p = subprocess.Popen([runner, "-c", "1000000000000000", "-horizon", horizon, "-spiwords", str(WORDS), *cue,
                              "-aisboot", str(port), "-aislog", str(Path(d) / "ais.log")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            link = connect(port)
            Master(link).boot(ais_image(struct.pack("<%dI" % len(words), *words))[0])
            yield link, Asked(link)
        finally:
            p.kill()
            p.wait()


def pins(link, seconds):
    """The levels of the DSP's GPIO pins that come over the wire in that time, without the boot ROM's ready line."""
    data, end = b"", time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        link.settimeout(left)
        try:
            data += link.recv(4096)
        except TimeoutError:
            break
    return [(data[i + 1], data[i + 2]) for i in range(0, len(data) - 2, 3) if data[i:i + 1] == b"P" and data[i + 1] >= 16]


def edges(levels):
    return all(a != b for a, b in zip(levels, levels[1:]))


def session(runner, horizon):
    with program(runner, horizon) as (link, asked):
        before = asked.within(1)
        yield "it asks without an answer, each time by the other level", len(before) > 200 and edges(before)
        link.sendall(FRAME)
        answered = asked.within(1)
        # some that were under way when the frame came, and from then on one in 64 cues
        yield "a lost edge comes again, always as an edge", 1 <= len(answered) < len(before) / 10 and edges(before[-1:] + answered)
        answered, start = answered[-1:], time.monotonic()
        for _ in range(200):
            link.sendall(FRAME)
            answered += asked.within(1, 1)
        yield "each frame brings the next edge at once", len(answered) == 201 and time.monotonic() - start < 0.5 and edges(answered)
    # the first frame may come between a cue and its turn: a few starts, each at another moment
    joined = []
    for _ in range(8):
        with program(runner, horizon) as (link, asked):
            levels = asked.within(0.1)
            link.sendall(FRAME)
            joined.append(edges(levels + asked.within(0.1)))
    yield "the first frame loses no edge, whenever it comes", all(joined)
    with program(runner, horizon, UNTOLD, ()) as (link, _asked):
        yield "without -aiscue GP2[1] stays with the DSP", not pins(link, 0.5)
    with program(runner, horizon, CUE, ()) as (link, _asked):
        told = pins(link, 0.5)
        yield "and another pin's levels are passed on", len(told) > 100 and {p for p, _level in told} == {16 + CUE}


def main():
    bad = 0
    for horizon in ("off", "on"):
        for what, good in session(str(Path(sys.argv[1]) / "c6747run"), horizon):
            bad += not good
            print("%s -horizon %s: %s" % ("PASS" if good else "FAIL", horizon, what))
    return bad


if __name__ == "__main__":
    sys.exit(main())

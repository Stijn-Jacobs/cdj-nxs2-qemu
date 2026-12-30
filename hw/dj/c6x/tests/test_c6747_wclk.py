#!/usr/bin/env python3
"""c6747run's -wclk: a program that waits for its word clock's edges, as one does before it starts its frame syncs. It
counts EDGES rising edges of GP4[1] and the turns of its two waiting loops, from which the time they took is known; it
must be that many frames of -fs. Without -wclk it never gets past the first edge. Needs no assembler."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_aisboot import Master, ais_image
from test_c6747_hpilink import HPID_INC, HWOB, RESULTS, Host, connect, free_port

EDGES, FS, PIN = 200, 96000, 16 * 4 + 1
LOOP, NEXT = 13, 7                      # cycles of a turn of a waiting loop, and between two edges' loops
A0, A1 = 6 << 29, 4 << 29               # "if A0", "if A1"
NOT = 1 << 28


def mvk(value, dst):
    """mvkl and mvkh .S1"""
    return [dst << 23 | (value & 0xFFFF) << 7 | 0x28, dst << 23 | (value >> 16) << 7 | 0x68]


def add(value, reg):
    return reg << 23 | reg << 18 | (value & 31) << 13 | 0x02 << 5 | 0x18


def ldw(base, dst):
    return dst << 23 | base << 18 | 1 << 9 | 6 << 4 | 4


def stw(src, base):
    return src << 23 | base << 18 | 1 << 9 | 7 << 4 | 4


def nop(n):
    return (n - 1) << 13


def branch(at, target, cond=0):
    """A branch at word `at` counts from the start of its fetch packet of eight."""
    return cond | (target - (at & ~7) & 0x1FFFFF) << 7 | 0x10


def program():
    code = mvk(0x01E26070, 4) + mvk(RESULTS, 6) + mvk(EDGES, 1) + mvk(0, 7)
    first = len(code)
    for cond in (A0, A0 | NOT):         # while it is high, then while it is low
        top = len(code)
        code += [ldw(4, 5), nop(4), 5 << 18 | 2 << 13 | 0x7A << 5 | 0x18, add(1, 7)]    # and 2, a5, a0
        code += [branch(len(code), top, cond), nop(5)]
    code += [add(-1, 1), branch(len(code) + 1, first, A1), nop(5), stw(7, 6)]
    code += [branch(len(code), len(code)), nop(5)]
    return b"".join(w.to_bytes(4, "little") for w in code)


def run(runner, options):
    """(turns of the loops or None, the core's clock)"""
    with tempfile.TemporaryDirectory(prefix="cdj-wclk-") as d:
        aport, hport = free_port(), free_port()
        p = subprocess.Popen([runner, "-c", "1000000000000000", "-horizon", "on", "-osc", "24000000", "-fs", str(FS), *options,
                              "-aisboot", str(aport), "-hpilink", str(hport), "-aislog", str(Path(d) / "ais.log")],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            boot, port = connect(aport), connect(hport)
            master, host = Master(boot), Host(port)
            master.boot(ais_image(program())[0])
            host.hpic_write(HWOB)
            for _ in range(2000):
                host.hpia_write(RESULTS)
                turns = host.read_word(HPID_INC)
                if turns != 0xFFFFFFFF:
                    break
            boot.close()
            port.close()
            clock = re.search(r"dsp clock (\d+) Hz", p.communicate(timeout=10)[0])
            return None if turns == 0xFFFFFFFF else turns, int(clock[1]) if clock else 0
        finally:
            p.kill()


def main():
    runner, bad = str(Path(sys.argv[1]) / "c6747run"), 0
    turns, _clock = run(runner, [])
    bad += turns is not None
    print("%s without -wclk the program waits for ever" % ("FAIL" if turns is not None else "PASS"))
    turns, clock = run(runner, ["-wclk", str(PIN)])
    frames = (turns * LOOP + EDGES * NEXT) * FS / clock if turns and clock else 0
    good = EDGES - 1.5 < frames < EDGES + 0.5
    print("%s -wclk %d: %d edges in %.2f frames" % ("PASS" if good else "FAIL", PIN, EDGES, frames))
    return bad + (not good)


if __name__ == "__main__":
    sys.exit(main())

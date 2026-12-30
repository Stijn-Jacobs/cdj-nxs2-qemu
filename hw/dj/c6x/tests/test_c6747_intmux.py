#!/usr/bin/env python3
"""INTMUX1-3 out of reset give CPU interrupt n the event n, as the C674x megamodule
guide (SPRUFK5, 7.5.3.1) has it: an EDMA completion, event 8 in region 1, reaches CPU
interrupt 8 of a program that never writes them. Once it gives that interrupt another
event, the completion no longer does.

The program is encoded here, so the test needs no C6x assembler."""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

CODE, RESULT, L2 = 0x11820000, 0x11810000, 0x11800000
VECTORS = 0x400
EDMA, INTMUX2 = 0x01C00000, 0x01800108
IDLE, TAKEN = 1, 2
CSR, IER, ISTP = 1, 4, 5            # control registers


def mvk(value, dst, b_side=0):
    return [dst << 23 | (value & 0xFFFF) << 7 | 0x28 | b_side << 1,
            dst << 23 | (value >> 16) << 7 | 0x68 | b_side << 1]


def store(value, address):
    """STW through A6 and A5."""
    return mvk(address, 5) + mvk(value, 6) + [6 << 23 | 5 << 18 | 1 << 9 | 0x74]


def set_control(value, register):
    return mvk(value, 0, 1) + [register << 23 | 0x3A2]


def nop(n):
    return [(n - 1) << 13]


def stay(at):
    """A branch to itself, at word `at`; the offset is from the fetch packet."""
    return [(at & 7) << 7 | 0x10] + nop(5)


def program(selector):
    code = store(IDLE, RESULT)
    if selector is not None:
        code += store(selector, INTMUX2)
    # Channel 0 moves one word when asked and tells region 1.
    for at, value in ((0x4000, 1 << 20), (0x4004, RESULT), (0x4008, 1 << 16 | 4),
                      (0x400C, RESULT + 16), (0x4010, 0), (0x4014, 0xFFFF), (0x4018, 0),
                      (0x401C, 1), (0x0348, 1), (0x2260, 1)):
        code += store(value, EDMA + at)
    code += set_control(CODE + VECTORS, ISTP) + set_control(1 << 8 | 2, IER)
    code += set_control(1, CSR) + store(1, EDMA + 0x1010)
    code += stay(len(code))
    handler = VECTORS // 4 + 8 * 8
    assert len(code) < VECTORS // 4
    code += nop(1) * (handler - len(code)) + store(TAKEN, RESULT)
    code += stay(len(code))
    return struct.pack('<%dI' % len(code), *code)


def result(runner, folder, selector):
    code = program(selector)
    image, dump = folder / 'prog.ais', folder / 'dump'
    image.write_bytes(struct.pack('<4I', 0x41504954, 0x58535901, CODE, len(code)) + code +
                      struct.pack('<2I', 0x58535906, CODE))
    done = subprocess.run([*map(str, (runner, '-c', '50000', '-dump', dump, image))],
                          capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise SystemExit('c6747run failed: ' + done.stderr[-400:])
    return struct.unpack_from('<I', dump.read_bytes(), RESULT - L2)[0]


def main():
    runner = Path(sys.argv[1]) / 'c6747run'
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for name, selector, want in (('INTMUX2 as it comes', None, TAKEN),
                                     ('the same value written', 0x0B0A0908, TAKEN),
                                     ('interrupt 8 on event 61', 0x0B0A093D, IDLE)):
            got = result(runner, Path(tmp), selector)
            if got != want:
                failed = 1
                print('%s: got %d, want %d' % (name, got, want))
    print('c6747 intmux: %s' % ('FAILED' if failed else 'ok'))
    return failed


if __name__ == '__main__':
    sys.exit(main())

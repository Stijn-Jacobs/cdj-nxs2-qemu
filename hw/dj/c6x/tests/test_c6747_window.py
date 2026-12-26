#!/usr/bin/env python3
"""c6747run -spiflash and -window: a program that is SPI0's master reads eight
bytes from the serial flash, then answers the word another chip left in the
FPGA's shared registers, as a DJM-850's DSP does at its start.

The program is encoded here, so the test needs no C6x assembler."""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

CODE, RESULTS, L2 = 0x11820000, 0x11810000, 0x11800000
SPI0, WINDOW = 0x01C41000, 0x62000000
GCR1, DAT0, BUF, FMT0 = 0x04, 0x38, 0x40, 0x50
ASKED, ANSWER = 0xC08, 0xC0A
WINDOW_SIZE, GONE = 0x2000, 0xFFFFFFFFFFFFFFFF
FLASH_AT, COUNT = 0x123, 8

# Registers are A0-A15; only A1 is used as a condition.
IF_A1, IF_NOT_A1 = 4 << 29, 9 << 28


def mvk(value, dst):
    return [dst << 23 | (value & 0xFFFF) << 7 | 0x28,
            dst << 23 | (value >> 16) << 7 | 0x68]


def mem(op, reg, base, index):
    return [reg << 23 | base << 18 | index << 13 | 1 << 9 | op << 4 | 4]


def ldw(reg, base, index):
    return mem(6, reg, base, index) + nop(4)


def ldhu(reg, base, index):
    return mem(0, reg, base, index) + nop(4)


def stw(reg, base, index):
    return mem(7, reg, base, index)


def sth(reg, base, index):
    return mem(5, reg, base, index)


def nop(n):
    return [(n - 1) << 13]


def compare(op, src1, src2, dst):
    return [dst << 23 | src2 << 18 | src1 << 13 | op << 5 | 0x18]


def branch(at, target, cond=0):
    """at and target count words; the offset is from the fetch packet."""
    return [cond | ((target - (at & ~7)) & 0x1FFFFF) << 7 | 0x10] + nop(5)


def program(with_flash):
    code = mvk(SPI0, 3) + mvk(SPI0 + BUF, 5) + mvk(RESULTS, 6) + mvk(0, 7)
    if with_flash:
        code += mvk(0x0C08, 4) + stw(4, 5, (FMT0 - BUF) // 4)
        code += mvk(0x01000003, 4) + stw(4, 3, GCR1 // 4)
        sent = [0x03, *FLASH_AT.to_bytes(3, 'big')] + [0] * COUNT
        for i, byte in enumerate(sent):
            code += mvk(byte, 4) + stw(4, 3, DAT0 // 4)
            again = len(code)
            code += ldw(8, 5, 0)
            code += compare(0x47, 7, 8, 1)              # RXEMPTY: 0 > SPIBUF
            code += branch(len(code), again, IF_A1)
            if i >= 4:
                code += stw(8, 6, i - 4)
    code += mvk(WINDOW + ASKED, 9) + mvk(0xAA, 10)
    again = len(code)
    code += ldhu(8, 9, 0) + compare(0x53, 10, 8, 1)     # equal
    code += branch(len(code), again, IF_NOT_A1)
    code += mvk(0x55, 4) + sth(4, 9, (ANSWER - ASKED) // 2)
    code += branch(len(code), len(code))
    return struct.pack('<%dI' % len(code), *code)


def ais(code):
    return (struct.pack('<4I', 0x41504954, 0x58535901, CODE, len(code)) + code
            + struct.pack('<2I', 0x58535906, CODE))


def run(runner, folder, asked, flash=None):
    """What the program stored and what it answered in the window."""
    image, window, dump = folder / 'prog.ais', folder / 'window', folder / 'dump'
    image.write_bytes(ais(program(flash is not None)))
    words = bytearray(WINDOW_SIZE)
    struct.pack_into('<H', words, ASKED, asked)
    window.write_bytes(bytes(words) + struct.pack('<3Q', GONE, GONE, GONE))
    args = [runner, '-c', '200000', '-window', window, '-dump', dump]
    if flash is not None:
        (folder / 'flash').write_bytes(flash)
        args += ['-spiflash', folder / 'flash']
    done = subprocess.run([*map(str, args), str(image)], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise SystemExit('c6747run failed: ' + done.stderr[-400:])
    stored = struct.unpack_from('<%dI' % COUNT, dump.read_bytes(), RESULTS - L2)
    return stored, struct.unpack_from('<H', window.read_bytes(), ANSWER)[0]


def main():
    runner = Path(sys.argv[1]) / 'c6747run'
    failed = 0
    flash = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(0x400))
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stored, answer = run(runner, folder, 0xAA, flash)
        want = tuple(flash[FLASH_AT:FLASH_AT + COUNT])
        cases = [('bytes from the flash', stored, want), ('answer to AA', answer, 0x55),
                 ('answer to nothing', run(runner, folder, 0)[1], 0)]
    for name, got, expected in cases:
        if got != expected:
            failed = 1
            print('%s: got %s, want %s' % (name, got, expected))
    print('c6747 window: %s' % ('FAILED' if failed else 'ok'))
    return failed


if __name__ == '__main__':
    sys.exit(main())

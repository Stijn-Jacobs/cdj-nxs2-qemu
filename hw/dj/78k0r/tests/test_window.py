#!/usr/bin/env python3
"""k0rrun -W: a small program resets the FPGA, says AA in a shared register and
answers 1 to the 55 another chip gives, as the DJM-850's main program does. The
other chip is this script, through the window's file; k0rrun may not run ahead
of the time it gives."""
import mmap
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WINDOW_SIZE, LAG = 0x2000, 50_000
MAIN, DSP, NET = 0, 1, 2
GONE = 0xFFFFFFFFFFFFFFFF
SEEN_RESET, ASKED, ANSWER, RESET = 0x010, 0xC08, 0xC0A, 0x1000
ENTRY = 0x100
CODE = bytes.fromhex(
    'cff10001'          # mov   PER1,#1: clocks the external bus
    'ceff87'            # mov   MEM,#87: the external bus on, all its address pins
    '4106'              # mov   es,#6
    '300300 11bf0010'   # movw  es:1000,#3
    '11af0010'          # movw  ax,es:1000
    '11bf1000'          # movw  es:0010,ax
    '30aa00 11bf080c'   # movw  es:0c08,#aa
    '11af0a0c 445500'   # again: ax = es:0c0a, 55?
    'dff7'              # bnz   again
    '300100 11bf080c'   # movw  es:0c08,#1
    'effe')             # br    $


class Window:
    def __init__(self, path):
        path.write_bytes(bytes(WINDOW_SIZE + 32))
        with path.open('r+b') as f:
            self.map = mmap.mmap(f.fileno(), 0)

    def word(self, at, value=None):
        if value is not None:
            struct.pack_into('<H', self.map, at, value)
        return struct.unpack_from('<H', self.map, at)[0]

    def ns(self, side, value=None):
        if value is not None:
            struct.pack_into('<Q', self.map, WINDOW_SIZE + 8 * side, value)
        return struct.unpack_from('<Q', self.map, WINDOW_SIZE + 8 * side)[0]


def main():
    checks = []
    with tempfile.TemporaryDirectory() as tmp:
        image = bytearray(b'\xff' * 0x10000)
        image[0:2] = struct.pack('<H', ENTRY)
        image[ENTRY:ENTRY + len(CODE)] = CODE
        (Path(tmp) / 'image').write_bytes(image)
        window = Window(Path(tmp) / 'window')
        window.word(SEEN_RESET, 0xFFFF)
        window.ns(DSP, 1_000_000)
        run = subprocess.Popen([Path(sys.argv[1]) / 'k0rrun', '-n', '5', '-W', Path(tmp) / 'window',
                                Path(tmp) / 'image'], stdout=subprocess.DEVNULL)
        try:
            time.sleep(0.5)
            ahead = window.ns(MAIN) - 1_000_000
            checks += [('the reset clears itself', window.word(SEEN_RESET), 0),
                       ('it asks', window.word(ASKED), 0xAA),
                       # and one step of the runner, 997 clocks at 4 MHz after reset
                       ('waits for the other chip (%d ns ahead)' % ahead,
                        0 < ahead <= LAG + 250_000, True)]
            window.word(ANSWER, 0x55)
            window.ns(DSP, GONE)
            run.wait(timeout=20)
        finally:
            run.kill()
            run.wait()
        checks += [('it takes the answer', window.word(ASKED), 1),
                   ('it says it is gone', window.ns(MAIN), GONE)]
        window.map.close()      # Windows deletes no mapped file
    failed = [c for c in checks if c[1] != c[2]]
    for name, got, want in failed:
        print('%s: got %s, want %s' % (name, got, want))
    print('window_test: %d checks, %d wrong' % (len(checks), len(failed)))
    return bool(failed)


if __name__ == '__main__':
    sys.exit(main())

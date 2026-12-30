#!/usr/bin/env python3
"""The wire a player's sound comes in on is I2S, a word's first bit one bit clock after the frame sync's edge.
tests/c6747_pcmlanes.s passes McASP0's words through a ring in L2: with a receive delay of one bit the ring holds the
words as they were sent, with none each word a place lower, its top bit clear, so that a program may drop that bit. With
-rxleft the wire is left-justified and a program without a delay takes whole words. A program that asks its port for
right-justified samples (rotated right by 8 bits, a 24-bit mask, the rest filled from bit 23) gets them with their sign.
A word the program transmits comes out as it is, all 32 bits of it."""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from test_c6747_pcmlanes import ais, run

LANES = [(0, 0, 0), (0, 1, 0), (0, 4, 0)]
OUT_LANES = [(0, 3, 0), (0, 6, 0), (0, 7, 0)]
RING, RING_WORDS = 0x1000, 12
LEVELS_DB = [-9, -6, -3, 0]


def spec(lanes):
    return ','.join('%d.%d.%d' % lane for lane in lanes)


def words(db):
    """A level of both signs and silence, as the 24-bit samples the wire carries. The runner's full scale is 8388607."""
    full = round(10 ** (db / 20) * 8388607)
    return [full << 8, -full << 8, 0]


def fractions(sent):
    """What run() is given for the runner to put those words on the wire."""
    return [w / 256 / 8388607 * (1 - 2 ** -30) for w in sent]


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    source = Path(__file__).with_name('c6747_pcmlanes.s')
    failures = []
    with tempfile.TemporaryDirectory(prefix='cdj-datdly-') as directory:
        d = Path(directory)
        for delay, right, wire in ((0, 0, []), (1, 0, []), (1, 1, []), (0, 0, ['-rxleft']), (0, 1, ['-rxleft'])):
            subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', '--defsym', 'DATDLY=%d' % delay,
                            *(['--defsym', 'RXFORM=0xD7F2', '--defsym', 'RXMASK=0x00FFFFFF'] if right else []),
                            str(source), '-o', str(d / 'p.o')], check=True)
            subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                           check=True)
            (d / 'p.ais').write_bytes(ais((d / 'p.bin').read_bytes()))
            for db in LEVELS_DB:
                sent = words(db)
                frames = run(out_dir, d / 'p.ais', fractions(sent), len(OUT_LANES),
                             ['-pcmin', spec(LANES), '-pcmout', spec(OUT_LANES), '-dump', str(d / 'ram')] + wire)
                name = ' '.join(['data delay %d%s, %d dBFS' % (delay, ', right-justified' * right, db)] + wire)
                want = [(w >> 8 if right else (w & 0xFFFFFFFF) >> (0 if wire else 1 - delay)) & 0xFFFFFFFF
                        for w in sent]
                ring = struct.unpack_from('<%dI' % RING_WORDS, (d / 'ram').read_bytes(), RING)
                if set(ring) != set(want):
                    failures.append('%s: the program received %s, want %s'
                                    % (name, sorted(map(hex, set(ring))), sorted(map(hex, want))))
                came = {tuple(w & 0xFFFFFFFF for w in f) for f in frames[100:]}
                if len(frames) < 200 or came != {tuple(want)}:
                    failures.append('%s: the program sent %s, %d frames came back, the last %s'
                                    % (name, want, len(frames), frames[-1:]))
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: words of both signs at %s dBFS, received with data delay 0 and 1, left-justified and into a '
          'right-justified sample, and sent as they are'
          % ', '.join(map(str, LEVELS_DB)))
    return 0


if __name__ == '__main__':
    sys.exit(main())

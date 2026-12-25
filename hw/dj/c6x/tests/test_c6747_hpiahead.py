#!/usr/bin/env python3
"""c6747run -hpilink's read-ahead (hpi1 version 2, soc_uhpi.h), played from the
host's side with the core held: a host that does not ask gets no extra records,
a host that does is offered the rest of the 256-byte block after a read of an
autoincrementing HPID, in the order its next reads would return the words
(HWOB applied), and the model's HPIA follows the words the host served itself."""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_hpilink import HPID, HPID_INC, HWOB, KICK0, Host, connect, free_port

BLOCK = 0x11800900
PIN = 1
PIN_VERSION, PIN_SETTLE = 1, 2


class AheadHost(Host):
    def __init__(self, sock):
        self.offers = []        # (tag, [half-words]) in arrival order
        self.version = None
        super().__init__(sock)

    def handle(self, rec):
        if rec[0:1] == b'N':
            self.offers.append((rec[1], rec[2] | rec[3] << 8, []))
        elif rec[0:1] == b'A':
            self.offers[-1][2].append(rec[2] | rec[3] << 8)
        elif rec[0:1] == b'V':
            self.version = rec[2] | rec[3] << 8
        else:
            super().handle(rec)

    def pin(self, pin, level, extra=0):
        self.s.sendall(bytes([PIN, pin, level, extra]))


def words(n):
    return [0x01010101 * (i + 1) ^ (i << 20) for i in range(n)]


def main():
    out_dir = Path(sys.argv[1])
    failures = []

    def check(what, got, want):
        if got != want:
            failures.append('%s: got %s, want %s' % (what, got, want))

    def halves(ws, hwob):
        return [h for w in ws for h in ((w & 0xFFFF, w >> 16) if hwob else (w >> 16, w & 0xFFFF))]

    with tempfile.TemporaryDirectory(prefix='cdj-hpiahead-') as d:
        port = free_port()
        runner = subprocess.Popen([str(out_dir / 'c6747run'), '-hpilink', str(port), '-hpiboot',
                                   '-hpilog', str(Path(d) / 'hpi.log')],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        host = AheadHost(connect(port))
        block = words(64)

        # Version 1: reads answer with the word and nothing else.
        host.write_words(BLOCK, block)
        host.hpia_write(BLOCK)
        check('v1 word 0', host.read_word(HPID_INC), block[0])
        host.sync()
        check('v1 offers', host.offers, [])

        # Version 2 is answered, then a first read is followed by the block's other 63 words.
        host.pin(PIN_VERSION, 2)
        host.sync()
        check('version answered', host.version, 2)
        host.hpia_write(BLOCK)
        check('v2 word 0', host.read_word(HPID_INC), block[0])
        host.sync()
        tag, count, got = host.offers[-1]
        check('offer count', (count, len(got)), (126, 126))
        check('offer halves', got, halves(block[1:], False))
        # Serving five of them ourselves, the model's HPIA is told, and a read goes on from word 6.
        host.pin(PIN_SETTLE, tag, 5)
        check('word after five served', host.read_word(HPID_INC), block[6])
        host.sync()
        # An offer is a snapshot of the read it follows: after a write, the next one shows it.
        host.write_words(BLOCK + 4 * 20, [0xDEADBEEF], HPID)
        block[20] = 0xDEADBEEF
        host.hpia_write(BLOCK + 4 * 19)
        host.read_word(HPID_INC)
        host.sync()
        check('offer after a write', host.offers[-1][2][0:2], halves([0xDEADBEEF], False))

        # The last word of a block has nothing after it in the block.
        host.hpia_write(BLOCK + 4 * 63)
        host.read_word(HPID_INC)
        host.sync()
        check('end of block', host.offers[-1][1], 0)

        # A register is not offered, nor is a read without autoincrement.
        host.hpia_write(KICK0)
        host.read_word(HPID_INC)
        host.sync()
        check('register', host.offers[-1][1], 0)
        before = len(host.offers)
        host.hpia_write(BLOCK)
        host.read_word(HPID)
        host.sync()
        check('no autoincrement', len(host.offers), before)

        # HWOB puts each word's low half first.
        host.hpic_write(HWOB)
        host.hpia_write(BLOCK)
        check('hwob word 0', host.read_word(HPID_INC), block[0])
        host.sync()
        tag, count, got = host.offers[-1]
        check('hwob halves', got, halves(block[1:], True))
        host.s.close()
        out = runner.communicate(timeout=60)[0]
        log = (Path(d) / 'hpi.log').read_text()
    for want in ('readahead %08x 63' % (BLOCK + 4), 'readahead served 5'):
        if want not in log:
            failures.append('transcript lacks "%s"' % want)
    if 'the HPI host hung up' not in out:
        failures.append('runner did not end on the hang-up:\n' + out)
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: read-ahead offered after an autoincrementing read, HWOB order, settled HPIA, '
          'nothing for version 1, registers, non-autoincrement reads or a block\'s last word')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Boot tests/c6747_hpilink.s in c6747run -hpiboot, be its UHPI host the way a
board's MCU is: push a three-section program, the SYSCFG unlock and the entry
word over hpi1, raise DSPINT, and read the program's results back through HPID.
-hpiverify compares the pushed words with the same program as an AIS, and
-hpilog's transcript is checked for what the host did."""
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODE, OPERANDS, RESULTS, BOOT_WORD = 0x11820000, 0x11801000, 0x11800100, 0x11800000
KICK0, KICK0_VALUE = 0x01C14038, 0x83E70B13
A, B = 0x00012345, 0x0FEDCBA0
HPIC, HPIA, HPID_INC, HPID = 0, 1, 2, 3
HWOB, DSPINT, HINT = 1, 2, 4
AIS_MAGIC, SECTION_LOAD, SET, JUMP_CLOSE = 0x41504954, 0x58535901, 0x58535907, 0x58535906


def ais(code):
    def load(addr, data):
        return struct.pack('<III', SECTION_LOAD, addr, len(data)) + data + bytes(-len(data) % 4)
    return (struct.pack('<I', AIS_MAGIC) + load(CODE, code)
            + load(OPERANDS, struct.pack('<2I', A, B))
            + load(RESULTS, struct.pack('<2I', 0xFFFFFFFF, 0xFFFFFFFF))
            + struct.pack('<5I', SET, 2, KICK0, KICK0_VALUE, 0)
            + struct.pack('<II', JUMP_CLOSE, CODE))


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def connect(port):
    for _ in range(100):
        try:
            return socket.create_connection(('127.0.0.1', port))
        except ConnectionRefusedError:
            time.sleep(0.1)
    raise SystemExit('c6747run never listened on %d' % port)


class Host:
    """The host end of hpi1. hwob is the host's idea of HPIC.HWOB."""

    def __init__(self, sock):
        self.s = sock
        self.s.settimeout(30)
        self.hwob = 0
        self.hpic = None
        self.hint_pin = []
        self.replies = {}
        self.tag = 0
        self.s.sendall(b'HPI1')
        if self.record() != b'HPI1':
            raise SystemExit('no hello')
        self.take()

    def record(self):
        data = b''
        while len(data) < 4:
            part = self.s.recv(4 - len(data))
            if not part:
                raise SystemExit('c6747run hung up')
            data += part
        return data

    def take(self):
        """One record from the runner: HPIC and the HINT pin are kept, replies set aside."""
        self.handle(self.record())

    def handle(self, rec):
        if rec[0:1] == b'C':
            self.hpic = rec[2] | rec[3] << 8
        elif rec[0:1] == b'P':
            self.hint_pin.append((rec[1], rec[2]))
        elif rec[0:1] in (b'R', b'S'):
            self.replies[(rec[0:1], rec[1])] = rec[2] | rec[3] << 8

    def pump(self, until):
        while until not in self.replies:
            self.take()
        return self.replies.pop(until)

    def word(self, hcntl, first, second):
        """Both cycles of a word in one send, as the board's link has them."""
        self.s.sendall(b''.join(struct.pack('<BHB', hcntl << 5 | half << 4, data, 0)
                                for half, data in enumerate((first, second))))

    def cycle(self, hcntl, hhwil, data=None, read=False):
        self.tag = (self.tag + 1) & 0xFF
        self.s.sendall(bytes([read << 7 | hcntl << 5 | hhwil << 4, data & 0xFF if data else 0,
                              data >> 8 if data else 0, self.tag]))
        return self.pump((b'R', self.tag)) if read else None

    def sync(self):
        self.tag = (self.tag + 1) & 0xFF
        self.s.sendall(bytes([3, 0, 0, self.tag]))
        self.pump((b'S', self.tag))

    def halves(self, word):
        first, second = (word & 0xFFFF, word >> 16) if self.hwob else (word >> 16, word & 0xFFFF)
        return first, second

    def hpic_write(self, val):
        self.hwob = val & HWOB
        self.word(HPIC, val, val)

    def hpia_write(self, addr):
        self.word(HPIA, *self.halves(addr))

    def write_words(self, addr, words, hcntl=HPID_INC):
        """A burst of HPID writes, the way a board coalesces them."""
        self.hpia_write(addr)
        data = b''.join(struct.pack('<2H', *self.halves(w)) for w in words)
        self.s.sendall(bytes([2 << 0 | hcntl << 5, len(data) // 2 & 0xFF, len(data) // 2 >> 8, 0]) + data)

    def read_word(self, hcntl=HPID):
        first = self.cycle(hcntl, 0, read=True)
        second = self.cycle(hcntl, 1, read=True)
        return (second << 16 | first) if self.hwob else (first << 16 | second)


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='cdj-hpilink-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_hpilink.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        code = (d / 'p.bin').read_bytes()
        (d / 'p.ais').write_bytes(ais(code))
        port = free_port()
        runner = subprocess.Popen([str(out_dir / 'c6747run'), '-c', '4000000000', '-hpilink', str(port),
                                   '-hpiboot', '-hpiverify', str(d / 'p.ais'), '-hpilog', str(d / 'hpi.log')],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        host = Host(connect(port))
        failures = []

        def check(what, got, want):
            if got != want:
                failures.append('%s: got %s, want %s' % (what, hex(got) if isinstance(got, int) else got,
                                                         hex(want) if isinstance(want, int) else want))

        # The boot ROM's HINT, which the host clears before it loads anything.
        while not host.hint_pin:
            host.take()
        check('HPIC at hello', host.hpic, 0x4C)
        check('HINT pin at hello', host.hint_pin, [(0, 0)])
        host.hpic_write(HINT)
        host.sync()
        check('HINT pin acknowledged', host.hint_pin, [(0, 0), (0, 1)])
        host.hint_pin.clear()
        # The program, most significant half-word first.
        host.write_words(CODE, struct.unpack('<%dI' % (len(code) // 4), code))
        host.write_words(OPERANDS, [A, B])
        host.write_words(RESULTS, [0xFFFFFFFF, 0xFFFFFFFF])
        # The SYSCFG unlock reaches the register the program reads, not RAM.
        host.write_words(KICK0, [KICK0_VALUE], HPID)
        # HWOB puts the least significant half-word first from here on.
        host.hpic_write(HWOB)
        host.sync()
        check('HPIC after HWOB', host.hpic, 0x149)
        host.write_words(BOOT_WORD, [CODE], HPID)
        host.hpic_write(HWOB | DSPINT)
        host.sync()
        # The boot ROM clears DSPINT before it jumps; the core then writes its
        # HPIC, and HINT rises.
        while not host.hint_pin or host.hint_pin[-1] != (0, 0):
            host.take()
        check('HPIC with HINT', host.hpic, 0x14D)
        host.hpia_write(RESULTS)
        check('sum', host.read_word(HPID_INC), (A + B) & 0xFFFFFFFF)
        check('KICK0 as the core read it', host.read_word(HPID_INC), KICK0_VALUE)
        host.hpia_write(RESULTS)
        check('sum again, HPIA fixed', host.read_word(HPID), (A + B) & 0xFFFFFFFF)
        check('sum once more', host.read_word(HPID), (A + B) & 0xFFFFFFFF)
        host.hpic_write(HWOB | HINT)
        host.sync()
        check('HPIC after HINT cleared', host.hpic, 0x149)
        check('HINT pin', host.hint_pin[-1], (0, 1))
        host.s.close()
        out = runner.communicate(timeout=60)[0]
        log = (d / 'hpi.log').read_text()
    for want in ('dspint 1', 'start %08x' % CODE, 'hpid+ w %08x %08x' % (OPERANDS, A),
                 'hpid w %08x %08x' % (KICK0, KICK0_VALUE), 'hpid+ r %08x %08x' % (RESULTS, A + B),
                 'dspint 0', 'hint 1', 'hint 0'):
        if want not in log:
            failures.append('transcript lacks "%s"' % want)
    if 'the HPI host hung up' not in out:
        failures.append('runner did not end on the hang-up:\n' + out)
    if 'hpi verify: %d words written as the script has them, 0 differ, 0 script words never written' \
            % (len(code) // 4 + 5) not in out:
        failures.append('verify report:\n' + out)
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: 3 sections and a register pushed over hpi1, core started by DSPINT, results read back')
    return 0


if __name__ == '__main__':
    sys.exit(main())

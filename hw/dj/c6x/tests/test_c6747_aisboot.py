#!/usr/bin/env python3
"""Boot tests/c6747_hpilink.s through c6747run -aisboot: be the SPI master MCU
of a DSP that boots as an SPI slave, clock a TI AIS into the boot ROM with its
handshake, and read the program's results back over -hpilink once the jump
started the core. With C6747_AISBOOT_IMAGE naming a file that holds a real AIS
(a firmware image the script finds by its magic), that script is clocked in
as well, and the test reports whether the handshake completes and the core
starts at its entry."""
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_hpilink import (A, AIS_MAGIC, B, CODE, HPID, HPID_INC, HWOB, JUMP_CLOSE, KICK0, KICK0_VALUE,
                                OPERANDS, RESULTS, SECTION_LOAD, SET, Host, connect, free_port)

ENABLE_CRC, REQUEST_CRC, EXEC = 0x58535903, 0x58535902, 0x5853590D


def wire(v):
    """A 32-bit value as the bytes a master clocks: two 16-bit words, low half first."""
    return bytes([v >> 8 & 255, v & 255, v >> 24 & 255, v >> 16 & 255])


def unwire(b):
    return b[2] << 24 | b[3] << 16 | b[0] << 8 | b[1]


def ais_image(code):
    def load(addr, data):
        return struct.pack('<III', SECTION_LOAD, addr, len(data)) + data + bytes(-len(data) % 4)
    body = (struct.pack('<I', ENABLE_CRC) + load(CODE, code)
            + load(OPERANDS, struct.pack('<2I', A, B)) + load(RESULTS, struct.pack('<2I', 0xFFFFFFFF, 0xFFFFFFFF)))
    crc = zlib.crc32(body[4:])
    return (struct.pack('<I', AIS_MAGIC) + struct.pack('<3I', EXEC, 1 << 16, 0)
            + body + struct.pack('<IIi', REQUEST_CRC, crc, -len(body) - 12)
            + struct.pack('<5I', SET, 2, KICK0, KICK0_VALUE, 0) + struct.pack('<II', JUMP_CLOSE, CODE)), crc


class Master:
    """The MCU's end of the boot wire: every byte clocked is answered by one."""

    def __init__(self, sock):
        self.s = sock
        self.s.settimeout(30)
        self.ready = None
        self.s.sendall(b'AIS1')
        if self.take(4) != b'AIS1':
            raise SystemExit('no hello')
        self.pins()

    def take(self, n):
        data = b''
        while len(data) < n:
            part = self.s.recv(n - len(data))
            if not part:
                raise SystemExit('c6747run hung up')
            data += part
        return data

    def pins(self):
        """Reads the ready pin record that follows hello."""
        rec = self.take(3)
        assert rec[0:1] == b'P', rec
        self.ready = rec[2]

    def clock(self, out):
        """Clocks out the bytes, 255 to a record; returns what came back."""
        back = b''
        for i in range(0, len(out), 255):
            part = out[i:i + 255]
            self.s.sendall(b'D' + bytes([len(part)]) + part)
            head = self.take(2)
            assert head[0:1] == b'D' and head[1] == len(part), head
            back += self.take(len(part))
        return back

    def reset(self, level):
        self.s.sendall(b'P\0' + bytes([level]))

    def word(self, v, want_reply=True):
        """Sends a 32-bit word, then clocks its answer out."""
        self.clock(wire(v))
        return unwire(self.clock(bytes(4))) if want_reply else None

    def handshake(self):
        self.clock(b'\x58\x53')
        sync = self.clock(b'\0\0')
        ping = self.word(0x5853590B)
        count = self.word(2)
        echoes = [self.word(1), self.word(2)]
        return sync, ping, count, echoes

    def command(self, ais, at):
        """Sends the command at ais[at:], returns (next offset, acknowledged opcode, crc or None)."""
        op = struct.unpack_from('<I', ais, at)[0]
        ack = self.word(op)
        at += 4
        crc = None
        if op == REQUEST_CRC:
            crc = unwire(self.clock(bytes(4)))
            return at + 8, ack, crc
        if op == 0x58535901:
            addr, size = struct.unpack_from('<II', ais, at)
            self.clock(wire(addr) + wire(size))
            at += 8
            words = struct.unpack_from('<%dI' % ((size + 3) // 4), ais, at)
            self.clock(b''.join(wire(w) for w in words))
            return at + 4 * len(words), ack, None
        if op == 0x5853590D:
            head = struct.unpack_from('<I', ais, at)[0]
            n = 1 + (head >> 16)
        elif op in (0x58535905, 0x58535906):
            n = 1
        elif op in (0x58535907, 0x5853590A):
            n = 4
        else:
            n = 0
        words = struct.unpack_from('<%dI' % n, ais, at)
        self.clock(b''.join(wire(w) for w in words))
        return at + 4 * n, ack, None

    def boot(self, ais):
        """The whole script; returns the handshake answers, the acks and the CRCs given."""
        shake = self.handshake()
        at, acks, crcs = 4, [], []
        while at < len(ais):
            op = struct.unpack_from('<I', ais, at)[0]
            at, ack, crc = self.command(ais, at)
            acks.append((op, ack))
            if crc is not None:
                crcs.append(crc)
            if op in (0x58535905, 0x58535906):
                break
        return shake, acks, crcs


def run_runner(out_dir, args, d, log):
    return subprocess.Popen([str(out_dir / 'c6747run'), '-c', '4000000000'] + args + ['-aislog', str(log)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    failures = []

    def check(what, got, want):
        if got != want:
            failures.append('%s: got %s, want %s' % (what, hex(got) if isinstance(got, int) else got,
                                                     hex(want) if isinstance(want, int) else want))

    with tempfile.TemporaryDirectory(prefix='cdj-aisboot-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_hpilink.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        script, crc = ais_image((d / 'p.bin').read_bytes())
        aport, hport = free_port(), free_port()
        runner = run_runner(out_dir, ['-aisboot', str(aport), '-hpilink', str(hport)], d, d / 'ais.log')
        aconn, hconn = connect(aport), connect(hport)
        master = Master(aconn)
        host = Host(hconn)
        check('ready before the boot', master.ready, 0)
        shake, acks, crcs = master.boot(script)
        check('sync answer', shake[0], b'\x52\x53')
        check('ping answer', shake[1], 0x5253590B)
        check('count answer', shake[2], 2)
        check('echoes', shake[3], [1, 2])
        for op, ack in acks:
            check('ack of 0x%08x' % op, ack, op & 0xFFFFFF | 0x52000000)
        check('CRCs given', crcs, [crc])
        # The ready pin rises when the core starts.
        rec = master.take(3)
        check('ready pin', rec, b'P\0\1')
        # The core runs the program: results over the UHPI, as the hpilink test does.
        host.hpic_write(HWOB)
        while not host.hint_pin or host.hint_pin[-1] != (0, 0):
            host.take()
        host.hpia_write(RESULTS)
        check('sum', host.read_word(HPID_INC), (A + B) & 0xFFFFFFFF)
        check('KICK0 as the core read it', host.read_word(HPID_INC), KICK0_VALUE)
        # A reset stops the handshake over: the ready pin falls.
        master.reset(0)
        check('ready falls', master.take(3), b'P\0\0')
        master.reset(1)
        master.s.close()
        host.s.close()
        out = runner.communicate(timeout=60)[0]
        log = (d / 'ais.log').read_text()
        for want in ('load 0x%08x' % CODE, 'set 0x%08x = 0x%x' % (KICK0, KICK0_VALUE), 'jumpclose 0x%08x' % CODE,
                     'request crc 0: 0x%08x' % crc, 'reset 0'):
            if want not in log:
                failures.append('transcript lacks "%s":\n%s' % (want, log))
        if 'hung up' not in out:
            failures.append('runner did not end on the hang-up:\n' + out)

        image = os.environ.get('C6747_AISBOOT_IMAGE')
        if image:
            real = Path(image).read_bytes()
            at = next(i for i in range(0, len(real), 4) if real[i:i + 4] == struct.pack('<I', AIS_MAGIC))
            real = real[at:]
            aport = free_port()
            runner = run_runner(out_dir, ['-aisboot', str(aport), '-aisimage', image], d, d / 'real.log')
            m = Master(connect(aport))
            shake, acks, crcs = m.boot(real)
            ok = shake[1] == 0x5253590B and all(a == (o & 0xFFFFFF | 0x52000000) for o, a in acks)
            rec = m.take(3)
            m.s.close()
            out = runner.communicate(timeout=300)[0]
            print('real AIS: handshake %s, %d commands acknowledged, %d CRCs given, ready %s'
                  % ('ok' if ok else 'FAILED', len(acks), len(crcs), 'high' if rec == b'P\0\1' else 'low'))
            print('real AIS runner: ' + ' | '.join(l for l in out.splitlines() if l.startswith(('stop', 'dsp clock'))))
            if not ok or rec != b'P\0\1':
                failures.append('the real AIS did not boot')
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: AIS clocked in over the boot link, core started by the jump, results read back over hpi1')
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Boot tests/c6747_spilink.s in c6747run with -spilink and -spiready, be its
SPI master the way MIXER_CONT is (a 130-word frame per ready edge: 0x5853,
0x0000, then a 128-word block), and check the ready edges and every reply:
once with the core sending them, once with -spithread. A run ends when its
master hangs up, and with -spithread on SIGINT with the link open too."""
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODE, PARAMS, BUF = 0x11820000, 0x11801000, 0x11800800
AIS_MAGIC, SECTION_LOAD, JUMP_CLOSE = 0x41504954, 0x58535901, 0x58535906
PARAM_SETS = [0x0010E100, 0x01C41040, 0x00800002, BUF, 0x00020000, 0x00004580, 0, 1,
              0x0010F100, BUF, 0x00400002, 0x01C4103C, 0x00000002, 0x00004580, 0, 1]
FIRST_REPLY = [0xA500 + i for i in range(64)]
FRAMES = 4


def ais(code):
    def load(addr, data):
        return struct.pack('<III', SECTION_LOAD, addr, len(data)) + data + bytes(-len(data) % 4)
    return (struct.pack('<I', AIS_MAGIC) + load(CODE, code)
            + load(PARAMS, struct.pack('<16I', *PARAM_SETS))
            + load(BUF, struct.pack('<64H', *FIRST_REPLY))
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


def recv_exact(s, n):
    data = b''
    while len(data) < n:
        part = s.recv(n - len(data))
        if not part:
            raise SystemExit('c6747run hung up after %d of %d bytes' % (len(data), n))
        data += part
    return data


def main():
    return play([]) or play(['-spithread']) or (os.name != 'nt' and play(['-spithread'], interrupt=True))


def play(options, interrupt=False):
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='cdj-spilink-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_spilink.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        (d / 'p.ais').write_bytes(ais((d / 'p.bin').read_bytes()))
        link_port, ready_port = free_port(), free_port()
        runner = subprocess.Popen([str(out_dir / 'c6747run'), '-c', '4000000000', '-spilink', str(link_port),
                                   '-spiready', str(ready_port), *options, str(d / 'p.ais')],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        link, ready = connect(link_port), connect(ready_port)
        failures, sent = [], []
        for k in range(FRAMES + 1):
            edge = recv_exact(ready, 1)
            if edge != b'10'[k % 2:k % 2 + 1]:
                failures.append('frame %d: ready edge %r' % (k, edge))
            reply = list(struct.unpack('>64H', recv_exact(link, 128)))
            # The DSP's receive takes the first 128 wire words, header included.
            want = FIRST_REPLY if k == 0 else sent[k - 1][:64]
            if reply != want:
                failures.append('frame %d: reply %04x %04x ... want %04x %04x ...'
                                % (k, reply[0], reply[1], want[0], want[1]))
            if k < FRAMES:
                frame = [0x5853, 0x0000] + [(k << 8 | i) & 0xFFFF for i in range(128)]
                link.sendall(struct.pack('>130H', *frame))
                sent.append(frame)
        if interrupt:
            runner.send_signal(signal.SIGINT)
            out = runner.communicate(timeout=10)[0]
        link.close()
        ready.close()
        if not interrupt:
            out = runner.communicate(timeout=60)[0]
    if runner.returncode or 'stop: ' not in out or ('the SPI master hung up' in out) == interrupt:
        failures.append('runner did not end as asked, exit code %s:\n%s' % (runner.returncode, out))
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: %d frames of 130 words, replies and ready edges as sent%s'
          % (FRAMES, (' with ' + ' '.join(options) if options else '')
             + (', ended by SIGINT' if interrupt else '')))
    return 0


if __name__ == '__main__':
    sys.exit(main())

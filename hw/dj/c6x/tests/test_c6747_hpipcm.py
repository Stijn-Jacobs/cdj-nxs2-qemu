#!/usr/bin/env python3
"""A UHPI host is answered while c6747run waits for the -pcmlink sender: on the
chip its reads do not wait for the sound. Runs tests/c6747_pcmlanes.s, started
by the host's DSPINT; the sender gives some frames and then nothing for longer
than the reads may take. Once it goes on, its frames come through in order."""
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import test_c6747_hpilink as link
from test_c6747_pcmlanes import CODE, ais

PAUSE_S = 3
READS = 200


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    failures = []
    with tempfile.TemporaryDirectory(prefix='cdj-hpipcm-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_pcmlanes.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')], check=True)
        code = (d / 'p.bin').read_bytes()
        (d / 'p.ais').write_bytes(ais(code))
        ports = link.free_port(), link.free_port()
        runner = subprocess.Popen([str(out_dir / 'c6747run'), '-hpipreload', '-hpilink', str(ports[0]), '-pcmlink', str(ports[1]),
                                   '-pcmwait', str(PAUSE_S * 2000), '-pcmin', '0.0.0', '-pcmout', '0.3.0', str(d / 'p.ais')],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        socks = {}

        def dial(which):
            socks[which] = link.connect(ports[which])
        dials = [threading.Thread(target=dial, args=(n,)) for n in (0, 1)]
        for t in dials:
            t.start()
        for t in dials:
            t.join()
        host, pcm = link.Host(socks[0]), socks[1]
        came = bytearray()

        def listen():
            try:
                while part := pcm.recv(65536):
                    came.extend(part)
            except OSError:
                pass
        threading.Thread(target=listen, daemon=True).start()
        host.hpic_write(link.DSPINT)
        host.sync()
        first = b''.join((n << 8).to_bytes(4, 'little') for n in range(1, 4001))
        pcm.sendall(first)
        time.sleep(1)                   # the core has taken them all and waits
        host.hpia_write(CODE)
        want = int.from_bytes(code[:4], 'little')
        start = time.monotonic()
        got = {host.read_word(link.HPID) for _ in range(READS)}
        took = time.monotonic() - start
        if got != {want}:
            failures.append('read %s, want %#x' % (sorted(map(hex, got)), want))
        if took > 1:
            failures.append('%d reads took %.2f s while the sender paused' % (READS, took))
        pcm.sendall(b''.join((n << 8).to_bytes(4, 'little') for n in range(4001, 8001)))
        time.sleep(1)
        host.s.close()
        pcm.shutdown(socket.SHUT_RDWR)
        runner.communicate(timeout=60)
        heard = [w for w in (int.from_bytes(came[n:n + 4], 'little') >> 8 for n in range(0, len(came) - 3, 4)) if w]
        # at the start some are dropped and one is sent over and over; the last block out is not whole
        if heard != sorted(heard) or not set(range(4001, 7001)) <= set(heard):
            failures.append('%d frames came through, not one after the other' % len(heard))
    for f in failures:
        print('FAIL ' + f)
    print('hpi host while the core waits for sound: %s, %d reads in %.3f s' % ('FAIL' if failures else 'PASS', READS, took))
    return bool(failures)


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""A -pcmlink sender that has connected but sends nothing (a player before its
audio starts) must not hold the core to one frame per -pcmwait: the core waits
for it once, then runs on silence. The sender starts when that silence has come
out, so its frames are taken again however fast the host runs the core. Runs
tests/c6747_pcmlanes.s, which passes McASP0 AXR0[0] slot 0 through to AXR0[3]
slot 0."""
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from test_c6747_pcmlanes import ais, connect, free_port

# Frames of silence out before the sender starts; a wait on every one of them
# (20 ms each) would take longer than DEADLINE_S.
QUIET_FRAMES = 2000
DEADLINE_S = 30
# No budget: the test ends the run once the sender's frames have come through.
RUN_CYCLES = 1 << 62
VALUE = 0.25


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='cdj-pcmquiet-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_pcmlanes.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        (d / 'p.ais').write_bytes(ais((d / 'p.bin').read_bytes()))

        port = free_port()
        start = time.monotonic()
        runner = subprocess.Popen([str(out_dir / 'c6747run'), '-c', str(RUN_CYCLES), '-pcmlink', str(port),
                                   '-pcmin', '0.0.0', '-pcmout', '0.3.0', str(d / 'p.ais')],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        link = connect(port)
        frame = int(VALUE * 2 ** 31).to_bytes(4, 'little', signed=True)

        def feed():
            try:
                while runner.poll() is None:
                    link.sendall(frame * 441)
                    time.sleep(0.005)
            except OSError:
                pass
        feeder = threading.Thread(target=feed, daemon=True)
        data = b''
        came_through = False
        while True:
            if runner.poll() is None and (came_through or time.monotonic() - start > DEADLINE_S):
                runner.terminate()
            if not select.select([link], [], [], 1)[0]:
                continue
            try:
                part = link.recv(65536)
            except ConnectionResetError:
                break
            if not part:
                break
            data += part
            if feeder.ident is None and len(data) >= 4 * QUIET_FRAMES:
                feeder.start()
            last = data[len(data) // 4 * 4 - 4:len(data) // 4 * 4]
            came_through = came_through or (len(last) == 4 and
                                            round(int.from_bytes(last, 'little', signed=True) / 2 ** 31, 3) == VALUE)
        out = runner.communicate(timeout=120)[0]
        took = time.monotonic() - start

    failures = []
    vain = re.search(r'pcm: (\d+) frames in waited for in vain', out)
    silent = re.search(r'(\d+) frames on silence from a quiet sender', out)
    if not vain or not silent:
        failures.append('no pcm/host report: %r' % out[-400:])
    else:
        if int(silent.group(1)) == 0:
            failures.append('no frame ran on silence while the sender was quiet')
        if int(vain.group(1)) > 5:
            failures.append('%s waits ran out: the core kept waiting for a quiet sender' % vain.group(1))
    samples = [int.from_bytes(data[i:i + 4], 'little', signed=True) for i in range(0, len(data) - 3, 4)]
    if not samples or samples[0] != 0 or not came_through:
        failures.append('output %d frames, first %s last %s after %.1f s: want silence first, then the input'
                        % (len(samples), samples[:1], samples[-1:], took))
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS: %s frames on silence, %s wait run out, then the input came through (%d frames out, %.1f s)'
          % (silent.group(1), vain.group(1), len(samples), took))
    return 0


if __name__ == '__main__':
    sys.exit(main())

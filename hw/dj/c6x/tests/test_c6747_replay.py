#!/usr/bin/env python3
"""c6747run's -record and -replay: tests/c6747_hpilink.s preloaded with zero
operands, a UHPI host that writes the real ones and starts the core, and the
recording of it run again without a host. The replay's RAM has to hold the sum
of the operands the host sent, and two replays have to end alike."""
import subprocess
import sys
import tempfile
from pathlib import Path

import test_c6747_hpilink as link

L2 = 0x11800000


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    failures = []
    with tempfile.TemporaryDirectory(prefix='cdj-replay-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_hpilink.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        operands = link.A, link.B
        link.A = link.B = 0
        (d / 'p.ais').write_bytes(link.ais((d / 'p.bin').read_bytes()))
        port = link.free_port()
        run = [str(out_dir / 'c6747run'), '-hpipreload', '-c']
        live = subprocess.Popen(run + ['4000000000', '-hpilink', str(port), '-record', str(d / 'rec'), str(d / 'p.ais')],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        host = link.Host(link.connect(port))
        host.write_words(link.OPERANDS, operands)
        host.hpic_write(link.HWOB | link.DSPINT)
        host.sync()
        while not host.hint_pin or host.hint_pin[-1] != (0, 0):
            host.take()
        host.hpia_write(link.RESULTS)
        want = sum(operands) & 0xFFFFFFFF
        if host.read_word() != want:
            failures.append('the recorded run did not add the operands')
        host.s.close()
        live.communicate(timeout=60)

        dumps = []
        for name in 'ab':
            replay = subprocess.run(run + ['2000000', '-replay', str(d / 'rec'), '-dump', str(d / name), str(d / 'p.ais')],
                                    capture_output=True, text=True, timeout=120)
            if replay.returncode:
                failures.append('replay exit %d:\n%s%s' % (replay.returncode, replay.stdout, replay.stderr))
                break
            dumps.append((d / name).read_bytes())
        for dump in dumps:
            got = int.from_bytes(dump[link.RESULTS - L2:][:4], 'little')
            if got != want:
                failures.append('replayed sum 0x%x, want 0x%x' % (got, want))
        if len(dumps) == 2 and dumps[0] != dumps[1]:
            failures.append('two replays left different RAM')
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print("PASS: a recorded UHPI host's writes and DSPINT replayed without it, twice alike")
    return 0


if __name__ == '__main__':
    sys.exit(main())

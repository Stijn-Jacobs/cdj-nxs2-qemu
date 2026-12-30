#!/usr/bin/env python3
"""A UHPI host with the words of L2 it works with as shared memory, over
tests/c6747_hpishare.s: every answer whole behind its flag, two pairs at once,
no memory left behind by an end or by a killed runner, and a runner that is to
write down each access keeps its host on the stream."""
import glob
import subprocess
import sys
import tempfile
from pathlib import Path

import test_c6747_hpilink as link
from test_c6747_pcmlanes import ais

ROUNDS = 20000


def main():
    out_dir, tic6x = Path(sys.argv[1]).resolve(), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    host = str(out_dir / 'hpishare_host')
    failures = []
    left = lambda: set(glob.glob('/dev/shm/cdj-hpi-*'))
    before = left()
    with tempfile.TemporaryDirectory(prefix='cdj-hpishare-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_hpishare.s'), '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')], check=True)
        (d / 'p.ais').write_bytes(ais((d / 'p.bin').read_bytes()))

        def pair(*options, last=()):
            port = str(link.free_port())
            runner = subprocess.Popen([str(out_dir / 'c6747run'), '-hpipreload', '-hpilink', port, *options, str(d / 'p.ais')],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            return runner, subprocess.Popen([host, port, str(ROUNDS), *last], stdout=subprocess.PIPE, text=True)

        pairs = [pair(), pair()]
        for runner, h in pairs:
            said, ended = h.communicate(timeout=120)[0].strip(), runner.communicate(timeout=60)[0]
            print('  ' + said)
            if h.returncode or 'L2 shared, ' not in ended or 'L2 shared, 0 ' in ended:
                failures.append('%s; the runner: %s' % (said, ended.strip()))
        runner, h = pair('-record', str(d / 'rec'))
        said = h.communicate(timeout=60)[0].strip()
        runner.communicate(timeout=60)
        if said != 'not shared':
            failures.append('with -record: ' + said)
        runner, h = pair(last=('hold',))
        h.communicate(timeout=60)
        runner.kill()
        runner.communicate()
        if left() - before:
            failures.append('left behind: %s' % sorted(left() - before))
    for f in failures:
        print('FAIL ' + f)
    print('hpi host with the L2 shared: %s' % ('FAIL' if failures else 'PASS'))
    return bool(failures)


if __name__ == '__main__':
    sys.exit(main())

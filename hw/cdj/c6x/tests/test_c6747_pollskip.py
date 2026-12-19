#!/usr/bin/env python3
"""Check that c6747run -pollskip finds the main loop of each mixer program it
is given, and no other: C6747_POLLSKIP_IMAGES lists images as
path[@offset]:0xloop, space separated, where the offset is where the AIS script
starts in the file and loop is the address of the loop's first word. Without
it the test has nothing to run and passes."""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

RUN_CYCLES = 3000000


def main():
    out_dir = Path(sys.argv[1])
    entries = os.environ.get('C6747_POLLSKIP_IMAGES', '').split()
    if not entries:
        print('SKIP: C6747_POLLSKIP_IMAGES names no mixer image')
        return 0
    failures = []
    with tempfile.TemporaryDirectory(prefix='cdj-pollskip-') as directory:
        for entry in entries:
            where, loop = entry.rsplit(':', 1)
            path, _, offset = where.partition('@')
            if not Path(path).is_file():
                print('SKIP %s: not there' % path)
                continue
            image = Path(path)
            if offset:
                image = Path(directory) / 'image.bin'
                image.write_bytes(Path(path).read_bytes()[int(offset, 0):])
            run = subprocess.run([str(out_dir / 'c6747run'), '-c', str(RUN_CYCLES), '-pollskip', str(image)],
                                 capture_output=True, text=True, errors='replace', timeout=120)
            found = re.search(r'main loop 0x([0-9a-f]+)', run.stdout)
            if 'no single main loop' in run.stderr or not found:
                failures.append('%s: no loop found' % entry)
            elif int(found.group(1), 16) != int(loop, 0):
                failures.append('%s: loop at 0x%s' % (entry, found.group(1)))
            else:
                print('%s: loop at 0x%s' % (path, found.group(1)))
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())

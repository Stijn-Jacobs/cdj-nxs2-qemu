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
# The signature the models carry as MODEL_MIXER_DSP_POLL_SIGS.
SIGNATURE = '0x64:4=0x02280fd8,8=0x002c89f8'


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
            for extra in ([], ['-pollsig', SIGNATURE], ['-pollsig', '0x64:4=0x12345678']):
                run = subprocess.run([str(out_dir / 'c6747run'), '-c', str(RUN_CYCLES), '-pollskip'] + extra + [str(image)],
                                     capture_output=True, text=True, errors='replace', timeout=120)
                found = re.search(r'main loop 0x([0-9a-f]+)', run.stdout)
                if extra[1:] == ['0x64:4=0x12345678']:
                    # A signature the program does not have replaces the built-in one.
                    if found:
                        failures.append('%s: a foreign -pollsig still found a loop' % entry)
                elif 'no single main loop' in run.stderr or not found:
                    failures.append('%s: no loop found with %s' % (entry, extra))
                elif int(found.group(1), 16) != int(loop, 0):
                    failures.append('%s: loop at 0x%s' % (entry, found.group(1)))
                else:
                    print('%s %s: loop at 0x%s' % (path, ' '.join(extra), found.group(1)))
        bad = subprocess.run([str(out_dir / 'c6747run'), '-pollsig', 'nonsense'], capture_output=True, text=True)
        if bad.returncode != 2:
            failures.append('-pollsig nonsense exits %d, not 2' % bad.returncode)
    for f in failures:
        print('FAIL', f)
    if failures:
        return 1
    print('PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())

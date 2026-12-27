#!/usr/bin/env python3
"""Run tests/jit_dpread.s interpreted, compile its hot loop with dsp_jitgen.py,
run it again from the module, and check both of its sums 1..N exactly."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

N = 200000
IDLE = 1                # C66X_STOP_IDLE

DRIVER = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "c66x.h"

static uint8_t l2[0x10000];

int main(int argc, char **argv)
{
    FILE *f = fopen(argv[1], "rb");
    if (!f || !fread(l2, 1, sizeof l2, f))
        return 2;
    fclose(f);
    c66x_core *c = c66x_new(NULL);
    c66x_map_ram(c, 0x00800000, sizeof l2, l2);
    c66x_reset(c, 0x00800000);
    uint64_t ran;
    c66x_stop stop = c66x_step(c, 100000000, &ran);
    char report[1024];
    c66x_jit_report(c, report, sizeof report);
    printf("stop %d sum %08x%08x copies %08x%08x jit %llu\n", (int)stop, c66x_get_reg(c, 25),
           c66x_get_reg(c, 24), c66x_get_reg(c, 29), c66x_get_reg(c, 28), (unsigned long long)c66x_jit_cycles(c));
    c66x_free(c);
    return 0;
}
'''


def run(binary, image, env):
    out = subprocess.run([str(binary), str(image)], env=env, check=True, capture_output=True, text=True).stdout
    _, stop, _, sum_hex, _, copies_hex, _, jit = out.split()
    return int(stop), [struct.unpack('>d', bytes.fromhex(h))[0] for h in (sum_hex, copies_hex)], int(jit)


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    want = [N * (N + 1) / 2] * 2
    with tempfile.TemporaryDirectory(prefix='cdj-jit-dpread-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/jit_dpread.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        (d / 'drv.c').write_text(DRIVER)
        glib = subprocess.run(['pkg-config', '--cflags', '--libs', 'gmodule-2.0'], check=True,
                              capture_output=True, text=True).stdout.split()
        subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-I', str(core), str(d / 'drv.c'),
                        str(out_dir / 'libc66x.so'), '-Wl,-rpath,' + str(out_dir), '-o', str(d / 'drv')]
                       + glib, check=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith('C66X_JIT')}
        (d / 'prof').mkdir()
        stop, interp, _ = run(d / 'drv', d / 'p.bin', dict(env, C66X_JIT_PROFILE=str(d / 'prof')))
        subprocess.run([sys.executable, str(core / 'tools/dsp_jitgen.py'), str(d / 'prof'), str(d / 'm'),
                        '--lib', str(out_dir / 'libc66x.so'), '--min', '1000'],
                       check=True, capture_output=True)
        jstop, jitted, jit_cycles = run(d / 'drv', d / 'p.bin', dict(env, C66X_JIT=str(d / 'm.so')))
    for name, stopped, sums in (('interpreter', stop, interp), ('module', jstop, jitted)):
        if stopped != IDLE or sums != want:
            sys.exit('%s: stop %d, sums %r, want IDLE and %r' % (name, stopped, sums, want))
    if jit_cycles == 0:
        sys.exit('module: no cycle ran compiled')
    print('MPYDP high words read in E2 and E3: interpreter and module both sum 1..%d exactly, '
          '%d cycles compiled PASS' % (N, jit_cycles))


if __name__ == '__main__':
    main()

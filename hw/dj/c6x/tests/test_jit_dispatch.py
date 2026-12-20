#!/usr/bin/env python3
"""Run tests/jit_dispatch.s interpreted and from a module dsp_jitgen.py builds
of it, and check that both end with the same registers in the same cycle, that
the function's returns go on in the module instead of leaving it for a dynamic
pc, and that its conditional cross-path stall is compiled, not an exit."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PASSES = 100000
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
    printf("stop %d a4 %u b5 %u cycle %llu jit %llu\n", (int)stop, c66x_get_reg(c, 4), c66x_get_reg(c, 37),
           (unsigned long long)c66x_get_cycle(c), (unsigned long long)c66x_jit_cycles(c));
    fflush(stdout);
    c66x_free(c);
    return 0;
}
'''


def run(binary, image, env):
    p = subprocess.run([str(binary), str(image)], env=env, check=True, capture_output=True, text=True)
    t = p.stdout.split()
    result = {t[i]: int(t[i + 1]) for i in range(0, len(t), 2)}
    exits = re.search(r'jit exits:(.*)', p.stderr)
    if exits:
        for name, count in re.findall(r'([a-z][a-z ]*?) (\d+)', exits.group(1)):
            result[name.strip()] = int(count)
    return result


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='cdj-jit-dispatch-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/jit_dispatch.s'),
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
        interp = run(d / 'drv', d / 'p.bin', dict(env, C66X_JIT_PROFILE=str(d / 'prof')))
        subprocess.run([sys.executable, str(core / 'tools/dsp_jitgen.py'), str(d / 'prof'), str(d / 'm'),
                        '--lib', str(out_dir / 'libc66x.so'), '--min', '1000'],
                       check=True, capture_output=True)
        module = run(d / 'drv', d / 'p.bin', dict(env, C66X_JIT=str(d / 'm.so')))
    want = {'stop': IDLE, 'a4': 3 * PASSES // 2}
    for name, got in (('interpreter', interp), ('module', module)):
        for key, value in want.items():
            if got[key] != value:
                sys.exit('%s: %s %d, want %d' % (name, key, got[key], value))
    for key in ('b5', 'cycle'):
        if module[key] != interp[key]:
            sys.exit('module: %s %d, the interpreter %d' % (key, module[key], interp[key]))
    if module['jit'] == 0:
        sys.exit('module: no cycle ran compiled')
    if module.get('stall', 0):
        sys.exit('module: %d stall exits, want the stall compiled' % module['stall'])
    if module.get('dynamic pc', 0) > PASSES // 100:
        sys.exit('module: %d dynamic-pc exits in %d returns' % (module['dynamic pc'], PASSES))
    print('returns through B3 and a conditional cross-path stall: same registers and cycle %d, '
          '%d cycles compiled, %d dynamic-pc exits, %d stall exits PASS'
          % (module['cycle'], module['jit'], module.get('dynamic pc', 0), module.get('stall', 0)))


if __name__ == '__main__':
    main()

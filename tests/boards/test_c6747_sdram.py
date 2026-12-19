# SPDX-License-Identifier: GPL-2.0-or-later
"""The C6747's SDRAM size and wrap, and the CDJ_<chip>_STALL_MS hook's default.

dsp_ram (hw/cdj/boards/cdj2000/dsp_c6747.c) and host_stalled (dsp_host.c) are
cut out of the sources and compiled with stubs for their types, then asked
about addresses and times. Skips when there is no C compiler."""
import os
import shutil
import subprocess

import pytest

from helpers import path

MiB = 1 << 20

STUBS = r"""
#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define MiB (1u << 20)
#define KiB 1024u
#define SCALE_MS 1000000
#define warn_report(...) ((void)0)
#define L2_BASE 0x11800000u
#define L2_ALIAS 0x00800000u
#define L2_SIZE (256 * KiB)
#define SHRAM_BASE 0x80000000u
#define SHRAM_SIZE (128 * KiB)
#define SDRAM_BASE 0xC0000000u
#define SDRAM_WINDOW (64 * MiB)
#define L1P_BASE 0x11E00000u
#define L1D_BASE 0x11F00000u
#define L1_SIZE (32 * KiB)
typedef struct {
    uint8_t *l2, *l1p, *l1d, *shram, *sdram;
    uint32_t sdram_size;
} CdjC6747;
typedef struct {
    int64_t dsp_ns, stall_ns;
    bool stall_reported;
    const char *name, *env_prefix;
} CdjDspHost;
"""

MAIN = r"""
/* argv: "ram" sdram_mib offset, or "stall" stall_ms dsp_ms. */
int main(int argc, char **argv)
{
    static uint8_t l2[1], l1p[1], l1d[1], shram[1];
    uint8_t *sdram = (uint8_t *)0x10000000;
    uint8_t *p;
    CdjC6747 s = { l2, l1p, l1d, shram, sdram };
    CdjDspHost h = { 0 };

    if (argv[1][0] == 'r') {
        s.sdram_size = strtoul(argv[2], NULL, 0) * MiB;
        p = dsp_ram(&s, strtoul(argv[3], NULL, 0));
        if (p) {
            printf("%lu\n", (unsigned long)(p - sdram));
        } else {
            printf("none\n");
        }
    } else {
        h.stall_ns = strtoll(argv[2], NULL, 0) * SCALE_MS;
        h.dsp_ns = strtoll(argv[3], NULL, 0) * SCALE_MS;
        printf("%d\n", host_stalled(&h));
    }
    return 0;
}
"""


def between(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def read(*parts):
    with open(path(*parts), encoding="utf-8") as fh:
        return fh.read().replace("\r\n", "\n")


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    cdj2000 = ("hw", "cdj", "boards", "cdj2000")
    ram = between(read(*cdj2000, "dsp_c6747.c"), "static uint8_t *dsp_ram(", "static bool gpio_reg")
    stalled = between(read(*cdj2000, "dsp_host.c"), "static bool host_stalled(", "static void *host_thread")
    d = tmp_path_factory.mktemp("sdram")
    prog = d / "sdram.c"
    prog.write_text(STUBS + ram + stalled + MAIN, encoding="utf-8")
    exe = d / ("sdram.exe" if os.name == "nt" else "sdram")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", str(prog), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        pytest.fail("cannot compile the dsp_ram and host_stalled cut-outs:\n" + r.stderr[-3000:])

    def run(*args):
        r = subprocess.run([str(exe)] + [str(a) for a in args], capture_output=True, text=True, env=env, check=True)
        return r.stdout.strip()
    return run


def sdram_at(probe, mib, offset):
    return probe("ram", mib, 0xC0000000 + offset)


def test_32_mib_sdram_shows_twice_in_the_window(probe):
    assert sdram_at(probe, 32, 0) == "0"
    assert sdram_at(probe, 32, 32 * MiB) == "0"
    assert sdram_at(probe, 32, 32 * MiB + 0x1234) == "4660"
    assert sdram_at(probe, 32, 64 * MiB - 1) == str(32 * MiB - 1)


def test_64_mib_sdram_does_not_wrap(probe):
    assert sdram_at(probe, 64, 32 * MiB) == str(32 * MiB)
    assert sdram_at(probe, 64, 64 * MiB - 1) == str(64 * MiB - 1)


def test_nothing_above_the_window_is_ram(probe):
    for mib in (32, 64):
        assert sdram_at(probe, mib, 64 * MiB) == "none"


def test_sdram_size_defaults_to_64_mib_and_is_limited_to_32_or_64():
    src = read("hw", "cdj", "boards", "cdj2000", "dsp_c6747.c")
    assert ".sdram_size = SDRAM_SIZE" in src
    assert "#define SDRAM_SIZE      (64 * MiB)" in src
    assert "s->sdram_size != 32 * MiB && s->sdram_size != SDRAM_WINDOW" in src
    # Only the XDJ-700 asks for the smaller part.
    board = read("hw", "cdj", "boards", "xdj1000", "board.c")
    assert board.count(".dsp_sdram =") == 1
    assert board[board.index(".dsp_sdram ="):].startswith(".dsp_sdram = 32 * MiB")
    assert board.index(".dsp_sdram =") > board.index("xdj700_deck = {")
    assert board.index(".dsp_sdram =") < board.index("xdj1000mk2_deck = {")


def test_stall_is_off_unless_set(probe):
    assert probe("stall", 0, 10 ** 9) == "0"
    assert "h->stall_ns = stall ? strtoll(stall, NULL, 0) * SCALE_MS : 0;" in read(
        "hw", "cdj", "boards", "cdj2000", "dsp_host.c")


def test_stall_freezes_the_core_once_the_clock_passes_it(probe):
    assert probe("stall", 30000, 29999) == "0"
    assert probe("stall", 30000, 30000) == "1"
    assert probe("stall", 30000, 45000) == "1"

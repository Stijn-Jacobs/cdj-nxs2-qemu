# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2 main's clock while it boots its DSPs: a word's way to the runner and back is not the main's time. The
start-up gives up after 8 s of that clock, and the boot is 169,000 words."""
import os
import shutil
import subprocess

import pytest

DJ = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hw", "dj")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
HEAD = """
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define NANOSECONDS_PER_SECOND 1000000000LL
#define QEMU_CLOCK_REALTIME 0
typedef struct { void *link; int64_t sent_ns; uint64_t words; } DjmDsp;
static int64_t real, own;       /* the wall clock and the main's */
static bool ticks = true, running = true, stop_comes;
static int64_t wait_ns;
static void pass(int64_t ns) { real += ns; own += ticks ? ns : 0; }
static int64_t qemu_clock_get_ns(int clock) { return real; }
static void cpu_enable_ticks(void) { ticks = true; }
static void cpu_disable_ticks(void) { ticks = false; }
static bool runstate_is_running(void) { return running; }
static void aisboot_chr_send(void *link, const uint8_t *buf, unsigned n) { pass(10000); }
static void aisboot_chr_wait(void *link)
{
    if (stop_comes) {
        running = ticks = false;
    }
    pass(wait_ns);
}
"""
MAIN = """
int main(void)
{
    DjmDsp d = { 0 };

    wait_ns = 120000;
    for (int i = 0; i < 169000; i++) {
        djm_dsp_xfer(&d, i, 16);
        djm_dsp_wait(&d);
        pass(1000);                             /* the main's own work on a word */
    }
    printf("%lld ", (long long)(own / 1000000));
    /* nobody answers */
    own = 0;
    wait_ns = 5000000;
    djm_dsp_xfer(&d, 0, 16);
    for (int i = 0; i < 1000; i++) {
        djm_dsp_wait(&d);
    }
    printf("%lld ", (long long)(own / 1000000));
    /* the machine is stopped during the wait */
    stop_comes = true;
    djm_dsp_xfer(&d, 0, 16);
    djm_dsp_wait(&d);
    printf("%d\\n", ticks);
    return 0;
}
"""


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_the_link_does_not_age_the_main(tmp_path):
    with open(os.path.join(DJ, "boards", "djm900nxs2", "djm900nxs2.c"), encoding="utf-8") as f:
        src = f.read()
    hold = next(line for line in src.splitlines() if line.startswith("#define DSP_HOLD_NS"))
    body = src[src.index("static void djm_clock_go"):src.index("static DjmLine *djm_line(")]
    (tmp_path / "clock.c").write_text(HEAD + hold + "\n" + body + MAIN)
    subprocess.run([CC, "-w", "-o", str(tmp_path / "clock"), str(tmp_path / "clock.c")], check=True)
    out = subprocess.run([str(tmp_path / "clock")], check=True, capture_output=True, text=True, timeout=60).stdout
    boot_ms, unanswered_ms, ticks = map(int, out.split())
    assert boot_ms == 169           # its own work and nothing of the 22 s on the link
    assert 2900 < unanswered_ms < 3100      # without a runner the clock goes on after 2 s
    assert ticks == 0               # a stopped machine's clock stays stopped

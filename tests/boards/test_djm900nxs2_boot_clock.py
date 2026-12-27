# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2 main's clock while it boots its DSPs: a word's way to the runner and back is not the main's time. The
start-up gives up after 8 s of that clock, and the boot is 169,000 words. And the frames after it, which go whole."""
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
typedef struct {
    void *link, *spi;
    int channel;
    int64_t sent_ns;
    uint64_t words, asked, sent;
    unsigned frame_words, frame_at;
    bool answered;
    uint8_t frame_out[510], frame_in[510];
} DjmDsp;
static unsigned heard, wrong, frames;
static void stw_be_p(void *p, uint16_t v) { ((uint8_t *)p)[0] = v >> 8, ((uint8_t *)p)[1] = v; }
static unsigned lduw_be_p(const void *p) { return ((const uint8_t *)p)[0] << 8 | ((const uint8_t *)p)[1]; }
static void am335x_mcspi_receive(void *spi, int channel, uint32_t word) { heard = word; }
static void aisboot_chr_send_frame(void *link, const uint8_t *w, unsigned n)
{
    frames += n == 131;
    for (unsigned i = 0; i < n; i++) {
        wrong += lduw_be_p(w + 2 * i) != 0xA000 + i;
    }
}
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
    printf("%d ", ticks);
    /* the program runs: it asks once, and the main sends two frames */
    uint8_t words[2 * 131];
    uint64_t boot = d.words;

    for (int i = 0; i < 131; i++) {
        stw_be_p(words + 2 * i, 0x5000 + i);
    }
    djm_dsp_frame(&d, words, 131);
    for (int i = 0; i < 262; i++) {
        djm_dsp_xfer(&d, 0xA000 + i % 131, 16);
        wrong += heard != (i < 131 ? 0x5000 + i : 0);
    }
    printf("%u %u %d\\n", frames, wrong, (int)(d.words - boot));
    return 0;
}
"""


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_the_link_does_not_age_the_main(tmp_path):
    with open(os.path.join(DJ, "boards", "djm900nxs2", "djm900nxs2.c"), encoding="utf-8") as f:
        src = f.read()
    hold = next(line for line in src.splitlines() if line.startswith("#define DSP_HOLD_NS"))
    body = src[src.index("static void djm_clock_go"):src.index("static DjmLine *djm_line(")]
    frame = src[src.index("static void djm_dsp_frame("):src.index("static void djm_panel_xfer(")]
    (tmp_path / "clock.c").write_text(HEAD + hold + "\n" + body + frame + MAIN)
    subprocess.run([CC, "-w", "-o", str(tmp_path / "clock"), str(tmp_path / "clock.c")], check=True)
    out = subprocess.run([str(tmp_path / "clock")], check=True, capture_output=True, text=True, timeout=60).stdout
    boot_ms, unanswered_ms, ticks, frames, wrong, singles = map(int, out.split())
    assert boot_ms == 169           # its own work and nothing of the 22 s on the link
    assert 2900 < unanswered_ms < 3100      # without a runner the clock goes on after 2 s
    assert ticks == 0               # a stopped machine's clock stays stopped
    assert (frames, wrong, singles) == (2, 0, 0)    # whole both ways, and the dsp's words are for one frame only

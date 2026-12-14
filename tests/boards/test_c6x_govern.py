# SPDX-License-Identifier: GPL-2.0-or-later
"""The DSP clock governor's decision per 200 ms window, on wall time (the
default) and on MAIN's tick wait (CDJ_C6X_GOVERN_WAIT=1).

cdj_c6x_govern is cut out of hw/cdj/boards/nxs2/dsp_c6x.c and compiled with
stubs for the clock, the SoC and the fields of CdjC6x it reads, then fed
windows. Skips when there is no C compiler."""
import os
import shutil
import subprocess

import pytest

from helpers import path

MS = 1_000_000
WINDOW = 200 * MS

STUBS = r"""
#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define info_report(...) ((void)0)
#define SCALE_MS 1000000
typedef struct {
    bool booted_latch, gov_wait;
    uint64_t mhz, mhz_run, mhz_floor, mhz_need, cyc_rem;
    uint64_t cycles, host_ns, sync_waits_ns, idle_skipped_ns;
    struct {
        int64_t wall;
        uint64_t dsp_ns, host_ns, cycles, overruns, wait_ns, skipped_ns;
    } gov;
    void *soc;
} CdjC6x;
static int64_t wall_ns = 1000000000;
static uint64_t soc_ns, soc_overruns;
static int64_t get_clock(void) { return wall_ns; }
static uint64_t c6655_soc_now_ns(void *soc) { return soc_ns; }
static uint64_t c6655_soc_edma_overruns(void *soc) { return soc_overruns; }
"""

MAIN = r"""
/* argv: gov_wait floor mhz mhz_run need. Each stdin line is one window,
 * "<wall> <virtual> <busy> <cycles> <MAIN wait> <idle skipped> <overruns>",
 * and prints the clock and the dropped-completion minimum after it. */
int main(int argc, char **argv)
{
    static CdjC6x c;
    char line[160];

    c.booted_latch = true;
    c.gov_wait = atoi(argv[1]);
    c.mhz_floor = strtoull(argv[2], NULL, 0);
    c.mhz = strtoull(argv[3], NULL, 0);
    c.mhz_run = strtoull(argv[4], NULL, 0);
    c.mhz_need = strtoull(argv[5], NULL, 0);
    cdj_c6x_govern(&c);
    while (fgets(line, sizeof(line), stdin)) {
        uint64_t dw, dv, busy, dc, wait, skipped, overruns;

        sscanf(line, "%" SCNu64 " %" SCNu64 " %" SCNu64 " %" SCNu64 " %" SCNu64 " %" SCNu64 " %" SCNu64,
               &dw, &dv, &busy, &dc, &wait, &skipped, &overruns);
        wall_ns += dw;
        soc_ns += dv;
        c.host_ns += busy;
        c.cycles += dc;
        c.sync_waits_ns += wait;
        c.idle_skipped_ns += skipped;
        soc_overruns += overruns;
        cdj_c6x_govern(&c);
        printf("%" PRIu64 " %" PRIu64 "\n", c.mhz, c.mhz_need);
    }
    return 0;
}
"""


def between(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


@pytest.fixture(scope="module")
def govern(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    with open(path("hw", "cdj", "boards", "nxs2", "dsp_c6x.c"), encoding="utf-8") as fh:
        cut = between(fh.read(), "static void cdj_c6x_govern(CdjC6x *c)", "/*\n * The DSP's own thread")
    d = tmp_path_factory.mktemp("govern")
    prog = d / "govern.c"
    prog.write_text(STUBS + cut + MAIN, encoding="utf-8")
    exe = d / ("govern.exe" if os.name == "nt" else "govern")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", str(prog), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        pytest.fail("cannot compile the cdj_c6x_govern cut-out:\n" + r.stderr[-3000:])

    def run(windows, wait=False, floor=100, mhz=250, mhz_run=250, need=0):
        """(clock, dropped-completion minimum) after each window."""
        args = [str(exe)] + [str(int(v)) for v in (wait, floor, mhz, mhz_run, need)]
        r = subprocess.run(args, input="".join(" ".join(str(int(v)) for v in w) + "\n" for w in windows),
                           capture_output=True, text=True, env=env, check=True)
        return [tuple(map(int, row.split())) for row in r.stdout.splitlines()]
    return run


def window(mhz, pace, busy, wait=0.0, skipped=0.0, overruns=0, dw=WINDOW):
    """A window in which the machine made `pace` virtual seconds per wall
    second at a clock of `mhz`; busy and wait are shares of wall time, skipped
    a share of the virtual time."""
    dv = pace * dw
    return (dw, dv, busy * dw, mhz * dv * (1 - skipped) / 1000, wait * dw, skipped * dv, overruns)


# A native host that delivers 190 MHz to a deck asking for 250: saturated and
# 0.76 of real time, with MAIN held on the tick for a quarter of the window.
NATIVE_LATE = window(250, 0.76, 1.0, wait=0.24)
# The browser playing with an empty read-ahead: 0.45 of real time, the DSP
# thread 92 % busy, MAIN waiting 12 %.
BROWSER_HUNGRY = window(125, 0.45, 0.92, wait=0.12)
BROWSER_HUNGRY_TARGET = int(int(125 * 0.45 / 0.92 * (1 - 0.12) / 0.45) * 97 / 100)


def test_native_real_time_window_is_left_alone_by_both_rules(govern):
    on_time = window(250, 1.0, 0.85, wait=0.02)
    assert govern([on_time]) == [(250, 0)]
    assert govern([on_time], wait=True) == [(250, 0)]


def test_native_late_window_cuts_to_97_percent_of_the_host(govern):
    assert govern([NATIVE_LATE]) == [(184, 0)]


def test_wait_rule_has_the_wall_rule_target_where_main_keeps_real_time(govern):
    """MAIN at real time while it is not waiting: dv = dw - wait."""
    assert govern([NATIVE_LATE], wait=True) == govern([NATIVE_LATE])


def test_wall_rule_ignores_main_wait_and_idle_skip(govern):
    plain = window(250, 0.76, 1.0)
    assert govern([NATIVE_LATE]) == govern([plain])
    busy_idle = window(250, 0.9, 0.95, skipped=0.8)
    assert govern([busy_idle]) == [(100, 0)]


def test_wall_rule_raises_only_with_a_fifth_of_the_thread_free(govern):
    assert govern([window(113, 1.0, 0.79)], mhz=113) == [(117, 0)]
    assert govern([window(113, 1.0, 0.85)], mhz=113) == [(113, 0)]


def test_browser_wall_rule_rests_on_the_dropped_completion_minimum(govern):
    """Below real time every busy window is late by wall time, and no window
    has the slack to raise."""
    assert govern([BROWSER_HUNGRY] * 3, mhz=125, need=113) == [(113, 113)] * 3
    quiet = window(113, 0.48, 0.85, wait=0.005)
    assert govern([quiet], mhz=113, need=113) == [(113, 113)]


def test_browser_main_waiting_cuts_to_the_pace_main_makes(govern):
    assert BROWSER_HUNGRY_TARGET == 115
    assert govern([BROWSER_HUNGRY], wait=True, mhz=125, need=113) == [(115, 113)]


def test_browser_cut_stops_at_floor_and_minimum(govern):
    assert govern([BROWSER_HUNGRY], wait=True, mhz=140, floor=125, need=113) == [(125, 113)]
    assert govern([BROWSER_HUNGRY], wait=True, mhz=140, floor=100, need=120) == [(120, 120)]


def test_browser_cut_never_raises_the_clock(govern):
    assert govern([BROWSER_HUNGRY], wait=True, mhz=110) == [(110, 0)]


def test_browser_main_not_waiting_raises(govern):
    main_paces = window(113, 0.45, 0.92, wait=0.005)
    assert govern([main_paces] * 2, wait=True, mhz=113, need=113) == [(117, 113), (121, 113)]
    assert govern([main_paces], wait=True, mhz=248) == [(250, 0)]


def test_browser_holds_between_one_and_five_percent_wait(govern):
    assert govern([window(125, 0.45, 0.92, wait=0.03)], wait=True, mhz=125) == [(125, 0)]


def test_browser_holds_when_the_thread_is_under_90_percent_busy(govern):
    assert govern([window(125, 0.45, 0.85, wait=0.12)], wait=True, mhz=125) == [(125, 0)]


def test_idle_skipped_window_does_not_cut_on_main_wait(govern):
    """An idle deck: the DSP thread is busy with interrupt work and MAIN waits
    on it, but 87 % of the virtual time was skipped."""
    idle = window(250, 0.53, 0.93, wait=0.10, skipped=0.87)
    assert govern([idle], wait=True) == [(250, 0)]
    assert govern([idle]) == [(100, 0)]
    assert govern([window(250, 0.45, 0.93, wait=0.10, skipped=0.19)], wait=True)[0][0] < 250


def test_dropped_completion_raises_by_an_eighth_under_both_rules(govern):
    dropped = window(100, 0.45, 0.92, wait=0.12, overruns=10)
    for wait in (False, True):
        assert govern([dropped], wait=wait, mhz=100) == [(113, 113)]
        assert govern([dropped], wait=wait, mhz=240) == [(250, 250)]
    # At the full clock there is nothing to raise and no minimum to keep.
    assert govern([dropped], mhz=250) == govern([dropped], wait=True, mhz=250) == [(100, 0)]


def test_window_under_200_ms_decides_nothing(govern):
    short = window(125, 0.45, 0.92, wait=0.12, dw=WINDOW // 2)
    assert govern([short], wait=True, mhz=125) == [(125, 0)]
    assert govern([short, short], wait=True, mhz=125) == [(125, 0), (115, 0)]


def test_wait_longer_than_the_window_cuts_to_the_floor(govern):
    """A wait is added when it ends, so a window can be handed more wait than
    it lasted."""
    assert govern([window(125, 0.2, 0.95, wait=1.3)], wait=True, mhz=125) == [(100, 0)]


def test_window_after_a_stopped_machine_raises_one_step(govern):
    """Nothing ran and nobody waited for 30 s: one step up, as by wall time."""
    stopped = (30_000 * MS, 4 * MS, 6 * MS, 500_000, 0, 0, 0)
    assert govern([stopped], wait=True, mhz=113) == govern([stopped], mhz=113) == [(117, 0)]

# SPDX-License-Identifier: GPL-2.0-or-later
"""The jog counter the panel link reports on a board that declares its jog
fields: one count per pulse period of virtual time while the platter moves,
500 * ms / P, whatever the key socket writes at the counter's own bytes.

The reply builder and the key-line parser are cut out of
hw/dj/common/cdj_pnl_link.c and compiled with stubs, then fed key lines and
reply times. Skips when there is no C compiler."""
import os
import shutil
import subprocess

import pytest

from helpers import path

P = 278                 # a platter at nominal speed
MOVING, FORWARD = 0x80, 0x40

STUBS = r"""
#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define info_report(...) ((void)0)
#define warn_report(...) ((void)0)
#define g_renew(type, p, n) ((type *)realloc(p, (n) * sizeof(type)))
#define QEMU_CLOCK_VIRTUAL 0
#define SCALE_MS 1000000
#define CDJ_PNL_LINK_SIZE 0x1000
#define CDJ_PNL_LINK_PINS 0x100
typedef struct { int unused; } MemoryRegion;
typedef struct { int unused; } Notifier;
static int64_t clock_ns;
static int64_t qemu_clock_get_ns(int clock) { return clock_ns; }
static unsigned lduw_be_p(const uint8_t *p) { return p[0] << 8 | p[1]; }
static void stw_be_p(uint8_t *p, uint16_t v) { p[0] = v >> 8; p[1] = v; }
"""

MAIN = r"""
static const CdjPnlLinkJog jog = {
    .pos_off = 0x08, .per_off = 0x0A, .bits_off = 0x0F, .mov = 0x80, .fwd = 0x40,
};
static const CdjPnlLinkHooks with_jog = { .jog = &jog };

/* "key <line>" is one key-socket datagram, "reply <ns>" builds the reply at
 * that virtual time and prints its payload, "pins" prints the port keys that
 * were down at the last reply, "load <version> <ns>" is the post_load of a
 * state saved at that time. */
int main(int argc, char **argv)
{
    static CdjPnlLinkState s;
    char line[96];
    unsigned i;

    s.frame_len = 0x28;
    s.payload_len = 0x26;
    s.hooks = argc > 1 ? &with_jog : NULL;
    s.rx = calloc(1, s.frame_len);
    s.lvl_val = calloc(1, s.payload_len);
    s.lvl_live = calloc(s.payload_len, sizeof(bool));
    while (fgets(line, sizeof(line), stdin)) {
        line[strcspn(line, "\n")] = '\0';
        if (!strncmp(line, "key ", 4)) {
            cdj_pnl_link_key(&s, line + 4, clock_ns / SCALE_MS);
        } else if (!strncmp(line, "load ", 5)) {
            char *at;
            int version = strtol(line + 5, &at, 0);

            clock_ns = strtoll(at, NULL, 0);
            cdj_pnl_link_post_load(&s, version);
        } else if (!strcmp(line, "pins")) {
            printf("%02x\n", cdj_pnl_link_pins());
        } else {
            clock_ns = strtoll(line + 6, NULL, 0);
            cdj_pnl_link_build_reply(&s);
            for (i = 0; i < s.payload_len; i++) {
                printf("%02x", s.rx[i]);
            }
            printf("\n");
        }
    }
    return 0;
}
"""


def between(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


@pytest.fixture(scope="module")
def link(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    with open(path("hw", "dj", "common", "cdj_pnl_link.h"), encoding="utf-8") as fh:
        header = between(fh.read(), "typedef struct CdjPnlLinkState", "/*\n * Maps the panel")
    with open(path("hw", "dj", "common", "cdj_pnl_link.c"), encoding="utf-8") as fh:
        src = fh.read()
    cut = (between(src, "typedef struct CdjPnlLinkPress", "void cdj_pnl_link_press")
           + between(src, "/* One live key line", "/* Live presses from the key socket")
           + "static void cdj_pnl_link_drain_keys(CdjPnlLinkState *s, int64_t now) {}\n"
           + between(src, "/* Build the panel's answer", "static uint64_t cdj_pnl_link_read")
           + between(src, "/* A state older than version 3", "static const VMStateDescription vmstate_cdj_pnl_link"))
    d = tmp_path_factory.mktemp("jog")
    prog = d / "jog.c"
    prog.write_text(STUBS + header + cut + MAIN, encoding="utf-8")
    exe = d / ("jog.exe" if os.name == "nt" else "jog")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", str(prog), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        pytest.fail("cannot compile the cdj_pnl_link.c cut-out:\n" + r.stderr[-3000:])

    def run(script, jog=True):
        """The payload of every reply in `script`, as bytes."""
        r = subprocess.run([str(exe)] + (["jog"] if jog else []), input="\n".join(script) + "\n",
                           capture_output=True, text=True, env=env, check=True)
        return [bytes.fromhex(row) for row in r.stdout.split()]
    return run


def lvl(off, word):
    return [f"key 0x{off:02x}:{word >> 8}:0:lvl", f"key 0x{off + 1:02x}:{word & 0xFF}:0:lvl"]


def turn(period, forward=True):
    return lvl(0x0A, period) + [f"key 0x0f:{MOVING | (FORWARD if forward else 0)}:0:hold"]


def counter(reply):
    return int.from_bytes(reply[8:10], "big")


def pulses(ns, period):
    return ns // (2000 * period)


def test_forward_counter_follows_500_ms_over_period(link):
    replies = link(["reply 0"] + turn(P) + [f"reply {ms * 1_000_000}" for ms in range(1, 201)])
    assert [counter(r) for r in replies[1:]] == [500 * ms // P for ms in range(1, 201)]
    assert counter(replies[-1]) == 359


def test_reverse_counts_down_through_zero(link):
    replies = link(["reply 0"] + turn(P, forward=False)
                   + [f"reply {ms * 1_000_000}" for ms in range(1, 201)])
    assert [counter(r) for r in replies[1:]] == [-(500 * ms // P) & 0xFFFF for ms in range(1, 201)]


def test_remainder_is_carried_across_uneven_replies(link):
    times, t = [], 0
    for i in range(3000):
        t += (700_000, 1_300_000, 3_100_000, 250_000)[i % 4] + 37 * (i % 11)
        times.append(t)
    replies = link(["reply 0"] + turn(P) + [f"reply {t}" for t in times])
    assert [counter(r) for r in replies[1:]] == [pulses(t, P) & 0xFFFF for t in times]
    steps = [pulses(b, P) - pulses(a, P) for a, b in zip([0] + times, times)]
    assert max(steps) - min(steps) > 1          # the replies really were uneven


def test_counter_wraps_at_16_bits(link):
    replies = link(["reply 0"] + turn(2) + [f"reply {ms * 1_000_000}" for ms in range(1, 301)])
    assert pulses(300_000_000, 2) > 0xFFFF
    assert [counter(r) for r in replies[1:]] == [250 * ms & 0xFFFF for ms in range(1, 301)]


def test_period_zero_stops_the_counter_and_the_pause_is_not_counted(link):
    replies = link(["reply 0"] + turn(P) + ["reply 10000000"]
                   + lvl(0x0A, 0) + ["reply 20000000", "reply 500000000"]
                   + lvl(0x0A, P) + ["reply 501000000", "reply 511000000"])
    assert [counter(r) for r in replies[1:]] == [17, 17, 17, 18, 36]


def test_counter_stops_when_the_moving_bit_lapses(link):
    replies = link(["reply 0"] + lvl(0x0A, P) + [f"key 0x0f:{MOVING | FORWARD}:10:or"]
                   + [f"reply {ms * 1_000_000}" for ms in (5, 9, 10, 30)])
    assert [counter(r) for r in replies[1:]] == [8, 16, 16, 16]


def test_newest_press_gives_the_direction_while_the_older_one_still_holds_forward(link):
    replies = link(["reply 0"] + lvl(0x0A, P) + [f"key 0x0f:{MOVING | FORWARD}:150:or", "reply 10000000",
                                                f"key 0x0f:{MOVING}:150:or", "reply 20000000"])
    assert replies[2][0x0F] == MOVING | FORWARD
    assert [counter(r) for r in replies[1:]] == [17, 0xFFFF]


def test_counter_bytes_from_the_key_socket_are_not_reported(link):
    script = ["reply 0"] + turn(P) + ["reply 1000000"]
    script += ["key 0x08:0x12:0:lvl", "reply 2000000", "key 0x09:0x34:0:lvl", "reply 3000000"]
    assert [counter(r) for r in link(script)[1:]] == [1, 3, 5]


def test_both_counter_bytes_change_together(link):
    # 500 * ms / 2 passes 0x00FF -> 0x01xx inside one reply interval.
    replies = link(["reply 0"] + turn(2) + ["reply 1000000", "reply 2000000"])
    assert [r[8:10].hex() for r in replies[1:]] == ["00fa", "01f4"]


def test_a_board_without_jog_fields_reports_the_written_counter(link):
    script = ["reply 0"] + turn(P) + lvl(0x08, 0x1234) + ["reply 50000000", "key 0x08:0x56:0:lvl",
                                                         "reply 90000000"]
    assert [counter(r) for r in link(script, jog=False)[1:]] == [0x1234, 0x5634]


def test_a_state_without_the_counter_goes_on_from_the_last_reply(link):
    # The running deck is 100 ms in; the state was saved at 5 s with the
    # counter of the last reply, which a load leaves in the reply buffer.
    replies = link(["reply 0"] + turn(P) + ["reply 100000000", "load 2 5000000000",
                                            "reply 5001000000", "reply 5010000000"])
    assert [counter(r) for r in replies[1:]] == [179, 179 + pulses(1000000, P), 179 + pulses(10000000, P)]


def test_a_state_with_the_counter_keeps_its_fields(link):
    replies = link(["reply 0"] + turn(P) + ["reply 100000000", "load 3 100000000", "reply 101000000"])
    assert [counter(r) for r in replies[1:]] == [179, 181]


def test_a_port_key_is_a_pin_and_stays_out_of_the_report(link):
    ms = 1000000
    rows = link(["key 0x100:1:0:hold", f"reply {10 * ms}", "pins", "key 0x100:1:0:rel", f"reply {70 * ms}", "pins",
                 f"reply {80 * ms}", "pins", "key 0x100:1:0:lvl", f"reply {90 * ms}", "pins"], jog=False)
    assert [r[0] for r in rows[1::2]] == [1, 1, 0, 0]       # at least 75 ms, three of MAIN's port reads
    assert not any(any(r) for r in rows[0::2])

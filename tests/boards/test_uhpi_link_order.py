# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's end of a DSP's host port (hw/dj/common/uhpi_link.c) compiled on
its own: posted writes gather on a board that asks for it, every record is
on the wire, in the order the host made it, before anything that depends on it,
and the two halves of a word go in one send."""

import os
import re
import shutil
import subprocess

import pytest

HW = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hw", "dj")

STUBS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t hwaddr;
typedef struct { int unused; } MemoryRegion, Chardev, QemuMutex, QemuCond;
typedef struct CharFrontend { int unused; } CharFrontend;
typedef struct { void (*cb)(void *); void *opaque; bool due; } QEMUBH;
typedef enum { CHR_EVENT_OPENED, CHR_EVENT_CLOSED } QEMUChrEvent;
typedef struct { void (*fn)(void *, int, int); void *opaque; } *qemu_irq;
typedef struct {
    uint64_t (*read)(void *, hwaddr, unsigned);
    void (*write)(void *, hwaddr, uint64_t, unsigned);
    int endianness;
    struct { unsigned min_access_size, max_access_size; } valid;
} MemoryRegionOps;
enum { DEVICE_BIG_ENDIAN, DEVICE_LITTLE_ENDIAN };
enum { QEMU_CLOCK_REALTIME };
#define error_fatal (*(int *)0)
#define g_autofree
#define g_new0(t, n) ((t *)calloc(n, sizeof(t)))
#define g_strdup_printf(...) NULL
#define info_report(...) ((void)0)
#define warn_report(...) ((void)0)
#define memory_region_init_io(...) ((void)0)
#define memory_region_init_alias(...) ((void)0)
#define memory_region_add_subregion(...) ((void)0)
#define qemu_mutex_init(m) ((void)0)
#define qemu_mutex_lock(m) ((void)0)
#define qemu_mutex_unlock(m) ((void)0)
#define qemu_cond_init(c) ((void)0)
#define qemu_cond_signal(c) ((void)0)
#define qemu_chr_fe_init(...) ((void)0)
#define qemu_chr_fe_set_handlers(...) ((void)0)
static bool bql_locked(void) { return true; }
static void bql_lock(void) {}
static void bql_unlock(void) {}
enum { RUN_STATE_RUNNING, RUN_STATE_SHUTDOWN };
static int run_state;
static bool runstate_check(int state) { return run_state == state; }
static int64_t now;
static int64_t qemu_clock_get_ms(int c) { return now; }
static QEMUBH bh;
static QEMUBH *qemu_bh_new(void (*cb)(void *), void *o) { bh.cb = cb; bh.opaque = o; return &bh; }
static void qemu_bh_schedule(QEMUBH *b) { b->due = true; }
static qemu_irq qemu_allocate_irq(void (*fn)(void *, int, int), void *o, int n)
{
    qemu_irq i = calloc(1, sizeof(*i));
    i->fn = fn; i->opaque = o;
    return i;
}
static void qemu_set_irq(qemu_irq i, int level) { i->fn(i->opaque, 0, level); }
static uint8_t wire[65536];
static unsigned nwire, sends, last_send;
static int qemu_chr_fe_write_all(CharFrontend *c, const uint8_t *b, int n)
{
    memcpy(wire + nwire, b, n); nwire += n;
    sends++; last_send = n;
    return n;
}
static void answer(void);
static void qemu_cond_timedwait(QemuCond *c, QemuMutex *m, int ms) { now += ms; answer(); }
"""

CHECKS = r"""
static UhpiLink *s;
static unsigned at_wait;
static bool silent;

/* The runner: answers a read only from what has reached it. */
static void answer(void)
{
    if (nwire && !at_wait && !silent) {
        const uint8_t r[] = { 'R', 0, 0x22, 0x11, 'R', 0, 0x44, 0x33 };
        at_wait = nwire;
        link_receive(s, r, sizeof(r));
    }
}

static void fresh(bool big_endian, bool gather)
{
    const UhpiConfig cfg = { "test", 0, 0, big_endian, gather };

    s = uhpi_link_init(NULL, &cfg, NULL);
    link_event(s, CHR_EVENT_OPENED);
    link_receive(s, (const uint8_t *)"HPI1", 4);
    bh.cb(bh.opaque);
    bh.due = false;
    nwire = at_wait = sends = 0;
}

static void post(unsigned n)
{
    for (unsigned i = 0; i < n; i++) {
        uhpi_write(s, 4, 0xA0000000u + i, 4);
    }
}

/* The n posted words are the first records on the wire, in order. */
static void posted_first(unsigned n, bool big_endian)
{
    assert(nwire >= 8 * n);
    for (unsigned i = 0; i < n; i++) {
        const uint8_t *r = wire + 8 * i;
        uint16_t first = r[1] | r[2] << 8, second = r[5] | r[6] << 8;

        assert(r[0] == 0x40 && r[4] == 0x50);
        assert(first == (big_endian ? 0xA000 : i));
        assert(second == (big_endian ? i : 0xA000));
    }
}

int main(void)
{
    for (int be = 0; be < 2; be++) {
        /* they gather, and the main loop sends them */
        fresh(be, true); post(3);
        assert(nwire == 0 && bh.due);
        bh.cb(bh.opaque);
        assert(nwire == 24); posted_first(3, be);
        /* a data read asks behind them */
        fresh(be, true); post(3);
        assert(uhpi_read(s, 0x14, 4) == (be ? 0x11223344 : 0x33441122));
        posted_first(3, be);
        assert(at_wait == 32 && wire[24] == 0xC0 && wire[28] == 0xD0);
        /* so does a look at the HPIC */
        fresh(be, true); post(3);
        uhpi_read(s, 0x10, 4);
        assert(nwire == 24); posted_first(3, be);
        /* an HPIC write goes out at once, behind them */
        fresh(be, true); post(3);
        uhpi_write(s, 0, 0x00030003, 4);
        posted_first(3, be);
        assert(nwire == 32 && wire[24] == 0x00 && wire[25] == 3 && wire[28] == 0x10);
        /* the reset pin of the port itself */
        fresh(be, true); post(3);
        qemu_set_irq(uhpi_link_reset_pin(s), 0);
        posted_first(3, be);
        assert(nwire == 28 && wire[24] == REC_PIN && wire[25] == 0 && wire[26] == 0);
        /* more than the buffer holds */
        fresh(be, true); post(300);
        bh.cb(bh.opaque);
        assert(nwire == 2400); posted_first(300, be);
        /* a word that no longer fits goes into the next send whole */
        fresh(be, true);
        uhpi_write(s, 4, 0, 2); post(OUT_MAX / 8);
        assert(sends == 1 && nwire == OUT_MAX - 4);
        /* without gathering each is on the wire as it is made */
        fresh(be, false);
        uhpi_write(s, 4, 0xA0000000u, 4);
        assert(nwire == 8 && !bh.due); posted_first(1, be);
        assert(uhpi_read(s, 0x14, 4) == (be ? 0x11223344 : 0x33441122));
        assert(at_wait == 16);
        /* and both halves of a word go in one send, so that the DSP takes one
         * DSPINT for them */
        fresh(be, false);
        uhpi_write(s, 0, 0x00030003, 4);
        assert(sends == 1 && last_send == 8 && wire[1] == 3 && wire[5] == 3);
        /* a DSP that is gone is waited for, but not while QEMU ends */
        silent = true;
        for (int ending = 0; ending < 2; ending++) {
            fresh(be, false);
            run_state = ending ? RUN_STATE_SHUTDOWN : RUN_STATE_RUNNING;
            now = 0;
            assert(uhpi_read(s, 0x14, 4) == 0xffffffff);
            assert(now == (ending ? 0 : HPI_READ_WAIT_MS));
        }
        silent = false;
        run_state = RUN_STATE_RUNNING;
    }
    return 0;
}
"""


def source(*path):
    with open(os.path.join(HW, *path), encoding="utf-8") as f:
        return re.sub(r'^#include ["<].*\n', "", f.read(), flags=re.M)


def test_every_record_is_sent_before_what_depends_on_it(tmp_path):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    prog, exe = tmp_path / "order.c", tmp_path / "order"
    prog.write_text("\n".join([STUBS, source("common", "uhpi_link.h"), source("common", "uhpi_link.c"), CHECKS]), encoding="utf-8")
    env = dict(os.environ, PATH=os.path.dirname(os.path.abspath(cc)) + os.pathsep + os.environ.get("PATH", ""))
    r = subprocess.run([cc, "-std=gnu11", "-O1", str(prog), "-o", str(exe)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr

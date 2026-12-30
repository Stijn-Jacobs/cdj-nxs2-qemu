# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's end of a DSP's host port (hw/dj/common/uhpi_link.c) compiled on
its own: posted writes gather on a board that asks for it, every record is
on the wire, in the order the host made it, before anything that depends on it,
and the two halves of a word go in one send. With the DSP's L2 shared
(c6x/soc_hpishare.h) its words are read and written there, at once and only
once all that was posted has been applied, and what the runner has not seen
reaches it before a cycle it still has to do."""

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
#define g_strcmp0(a, b) (!(a) || strcmp(a, b))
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
static unsigned at_wait, syncs;
static bool silent;

/* The runner: answers a read only from what has reached it. */
static void answer(void)
{
    if (nwire && (wire[nwire - 4] & 0x83) == REC_SYNC) {
        syncs++;
        link_receive(s, (const uint8_t[]){ 'S', 0, 0, 0 }, 4);
        return;
    }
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

/* The runner's side of the shared words, and a link that has opened them. */
static uint8_t l2[HPI_SHARE_L2];
static hpi_share *shared(bool big_endian)
{
    uint32_t id;
    hpi_share *m = hpi_share_new(&id);

    assert(m);
    fresh(big_endian, true);
    link_receive(s, (const uint8_t[]){ 'V', 0, 3, 0, 'M', 0, id, id >> 8,
                                       'M', 1, id >> 16, id >> 24 }, 12);
    assert(s->share && nwire == 4 && wire[0] == REC_PIN && wire[1] == PIN_JOINED && wire[2] == 1);
    hpi_share_unname(id);
    nwire = syncs = 0;
    return m;
}

/* The runner between two steps. */
static unsigned turn(hpi_share *m)
{
    static const uint16_t block[] = { 0x3f0, 0x3f4 };
    uint32_t at = m->tail, was = at, off, val;

    while (hpi_share_take(m, &at, &off, &val)) {
        memcpy(l2 + off, &val, 4);
    }
    hpi_share_show(m, l2, block, 2);
    hpi_share_taken(m, at);
    return at - was;
}

static uint32_t word_of(const uint8_t *r, bool big_endian)
{
    uint16_t first = r[1] | r[2] << 8, second = r[5] | r[6] << 8;

    return big_endian ? (uint32_t)first << 16 | second : (uint32_t)second << 16 | first;
}

static void check_shared(bool be)
{
    const uint32_t hpic = 0x0a000a00 | (be ? 0 : 0x00010001);   /* a word's own order on either bus */
    hpi_share *m = shared(be);

    /* while the core is held all goes to the runner, the address first */
    uhpi_write(s, 0, hpic & ~0x08000800, 4);
    uhpi_write(s, 8, 0x1183f000, 4);
    uhpi_write(s, 4, 0x11111111, 4);
    link_flush(s);
    assert(nwire == 32 && wire[0] == 0 && wire[4] == 0x10 && wire[8] == REC_PIN && wire[9] == PIN_ADDRESS);
    assert(wire[16] == REC_PIN && wire[18] == 1 && wire[24] == 0x40);
    assert(wire[12] == 0 && wire[13] == 0xf0 && wire[14] == 0x83 && wire[15] == 0x11);
    assert(!m->head);
    /* once it runs, a word waits for what was posted before it, and no longer */
    m->live = 1; nwire = 0;
    uhpi_write(s, 4, 0x12345678, 4);
    assert(syncs == 1 && nwire == 4);
    uhpi_write(s, 4, 0x9abcdef0, 4);
    uhpi_write(s, 0, hpic, 4);
    /* its own words are read back before the runner has them, the last one written */
    uhpi_write(s, 0, hpic & ~0x08000800, 4);
    uhpi_write(s, 8, 0x0083f008, 4);
    uhpi_write(s, 0xc, 0x9abcdef1, 4);
    uhpi_write(s, 0, hpic, 4);
    uhpi_write(s, 8, 0x1183f004, 4);
    assert(uhpi_read(s, 0x14, 4) == 0x12345678 && uhpi_read(s, 0x14, 4) == 0x9abcdef1);
    assert(syncs == 1 && nwire == 4 && !s->nout);
    /* a block the runner has not shown is asked for, and then never again */
    uhpi_write(s, 8, 0x1183f400, 4);
    at_wait = nwire = 0;
    assert(uhpi_read(s, 0xc, 4) == (be ? 0x11223344 : 0x33441122) && nwire);
    memcpy(l2 + 0x3f400, "\x01\x00\x00\x80\x5a", 5);
    nwire = 0;
    assert(turn(m) == 3);
    m->shown[0x3f0] = m->shown[0x3f4] = 1;
    assert(!memcmp(l2 + 0x3f004, "\x78\x56\x34\x12\xf1\xde\xbc\x9a", 8));
    assert(uhpi_read(s, 0xc, 4) == 0x80000001 && uhpi_read(s, 0x14, 4) == 0x80000001);
    assert(uhpi_read(s, 0x14, 4) == 0x5a && !nwire);
    /* a store of the DSP's shows from the next turn, a word of the host's at once */
    l2[0x3f408] = 7;
    assert(uhpi_read(s, 0xc, 4) == 0);
    turn(m);
    assert(uhpi_read(s, 0xc, 4) == 7);
    uhpi_write(s, 0, hpic & ~0x08000800, 4);
    uhpi_write(s, 8, 0x1183f408, 4);
    uhpi_write(s, 0xc, 0, 4);
    uhpi_write(s, 8, 0x1183f00c, 4);
    uhpi_write(s, 0, hpic, 4);
    assert(uhpi_read(s, 0xc, 4) == 0 && l2[0x3f408] == 7);
    turn(m);
    assert(uhpi_read(s, 0xc, 4) == 0 && l2[0x3f408] == 0 && !nwire);
    /* DSPINT goes to the runner */
    uhpi_write(s, 0, hpic | 0x00020002, 4);
    assert(nwire == 8 && (wire[1] & 2));
    /* a word it has to see too, behind the addresses as they are by now */
    m->shown[0x3f4] = 0; nwire = at_wait = 0;
    assert(uhpi_read(s, 0x14, 4) == (be ? 0x11223344 : 0x33441122));
    assert(wire[8] == REC_PIN && wire[10] == 0 && wire[12] == 0x0c && wire[13] == 0xf0);
    assert(wire[16] == REC_PIN && wire[18] == 1 && wire[20] == 0x08 && wire[21] == 0xf4);
    assert(wire[24] == 0xC0 && wire[28] == 0xD0);
    /* a full ring is waited for, and what does not fit goes by the stream */
    m->shown[0x3f4] = 1; m->live = 1; turn(m); nwire = syncs = 0;
    for (unsigned i = 0; i < HPI_SHARE_RING; i++) {
        uhpi_write(s, 0xc, i, 4);
    }
    assert(!syncs && !nwire);
    uhpi_write(s, 0xc, 1, 4); link_flush(s);
    assert(syncs == 1 && nwire > 8 && s->posted && turn(m) == HPI_SHARE_RING);
    /* the DSP's own HPIC leaves the host's bits alone */
    link_receive(s, (const uint8_t[]){ 'C', 0, 0x4c, 0 }, 4);
    assert((uhpi_read(s, 0, 4) & 0xffff) == ((hpic & 0xffff) | (be ? 0 : 0x100) | 0x4c));
    /* half a word ends it: only the runner follows those */
    nwire = 0;
    uhpi_write(s, 8, 0x1183, 2);
    assert(!s->share);
    hpi_share_leave(m);
    /* a runner that has none, an older one, and a number nobody made */
    fresh(be, true);
    link_receive(s, (const uint8_t[]){ 'V', 0, 3, 0, 'M', 2, 0, 0 }, 8);
    assert(!s->share && !nwire);
    fresh(be, true);
    link_receive(s, (const uint8_t[]){ 'V', 0, 3, 0, 'M', 0, 1, 0, 'M', 1, 0, 0 }, 12);
    assert(!s->share && nwire == 4 && wire[1] == PIN_JOINED && !wire[2]);
    nwire = 0;
    uhpi_write(s, 8, 0x1183f000, 4); post(1); link_flush(s);
    assert(nwire == 16 && wire[0] == 0x20 && word_of(wire, be) == 0x1183f000);
}

/* A board's own choice, unless CDJ_HPI_SHARED makes it. */
static void check_asked(void)
{
    const UhpiConfig yes = { .name = "test", .shared = true }, no = { .name = "test" };

    putenv("CDJ_HPI_SHARED=");
    assert(uhpi_link_init(NULL, &yes, NULL)->share_asked && !uhpi_link_init(NULL, &no, NULL)->share_asked);
    putenv("CDJ_HPI_SHARED=0");
    assert(!uhpi_link_init(NULL, &yes, NULL)->share_asked);
    putenv("CDJ_HPI_SHARED=1");
    assert(uhpi_link_init(NULL, &no, NULL)->share_asked);
    putenv("CDJ_HPI_SHARED=");
}

int main(void)
{
    check_asked();
    check_shared(false);
    check_shared(true);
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
    share = '#include "%s"' % os.path.join(HW, "c6x", "soc_hpishare.h").replace("\\", "/")
    prog.write_text("\n".join([share, STUBS, source("common", "uhpi_link.h"), source("common", "uhpi_link.c"), CHECKS]), encoding="utf-8")
    env = dict(os.environ, PATH=os.path.dirname(os.path.abspath(cc)) + os.pathsep + os.environ.get("PATH", ""))
    r = subprocess.run([cc, "-std=gnu11", "-O1", str(prog), "-o", str(exe)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr

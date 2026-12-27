# SPDX-License-Identifier: GPL-2.0-or-later
"""How a transfer on the NXS2's MAIN <-> display link ends on each board.

The DMA models are cut out of hw/dj/sh7269/sh7269_dmac.c with the display's
link in hw/dj/boards/nxs2/sh7269_dmalink.c (the display's DMAC and what
the link adds to it) and dma1_link.c (MAIN's DMA1, with its state from
cdj.h) and compiled with stubs for the guest memory, the socket, the timers
and the virtual clock. A script of register writes and clock steps drives
them and every "?" prints the two link channels. Skips when there is no C
compiler."""
import collections
import os
import shutil
import subprocess
import sys

import pytest

from helpers import path

CHUNK_NS = 0x400 * 3810         # one 0x400-longword transfer on the wire
DE, TE = 1, 2

STUBS = r"""
#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define KiB 1024
#define MiB (1024 * 1024)
#define info_report(...) ((void)0)
#define g_malloc malloc
#define g_free free
#define g_autofree __attribute__((cleanup(free_at)))
#define g_usleep(us) ((void)0)
#define g_get_monotonic_time() 0
#define QEMU_CLOCK_VIRTUAL 0
#define QEMU_CLOCK_REALTIME 1
typedef unsigned guint;
typedef uint64_t hwaddr;
typedef struct { int ram; } MemoryRegion;
typedef struct { int unused; } Notifier;
typedef struct { int unused; } CharFrontend;
static void free_at(void *p) { free(*(void **)p); }

typedef struct { uint8_t *data; guint len; } GByteArray;
static GByteArray *g_byte_array_new(void) { return calloc(1, sizeof(GByteArray)); }
static void g_byte_array_set_size(GByteArray *a, guint len)
{
    a->data = realloc(a->data, len + 1);
    a->len = len;
}
static void g_byte_array_append(GByteArray *a, const uint8_t *buf, guint len)
{
    g_byte_array_set_size(a, a->len + len);
    memcpy(a->data + a->len - len, buf, len);
}
static void g_byte_array_remove_range(GByteArray *a, guint at, guint len)
{
    memmove(a->data + at, a->data + at + len, a->len - at - len);
    a->len -= len;
}

static int64_t clock_ns;
static int64_t qemu_clock_get_ns(int clock) { return clock_ns; }

typedef struct { void (*cb)(void *); void *opaque; int64_t expire; } QEMUTimer;
static QEMUTimer timers[2];
static QEMUTimer *timer_new(unsigned i, void (*cb)(void *), void *opaque)
{
    timers[i] = (QEMUTimer){ cb, opaque, -1 };
    return &timers[i];
}
static void timer_mod(QEMUTimer *t, int64_t ns) { t->expire = ns; }
static void timer_del(QEMUTimer *t) { t->expire = -1; }
static void timer_mod_anticipate_ns(QEMUTimer *t, int64_t ns)
{
    if (t->expire < 0 || ns < t->expire) {
        t->expire = ns;
    }
}
static void run_until(int64_t ns)
{
    for (;;) {
        QEMUTimer *due = NULL;
        unsigned i;

        for (i = 0; i < ARRAY_SIZE(timers); i++) {
            QEMUTimer *t = &timers[i];

            if (t->expire >= 0 && t->expire <= ns && (!due || t->expire < due->expire)) {
                due = t;
            }
        }
        if (!due) {
            break;
        }
        clock_ns = MIN(ns, due->expire > clock_ns ? due->expire : clock_ns);
        due->expire = -1;
        due->cb(due->opaque);
    }
    clock_ns = ns;
}

/* Guest memory reads back its own page number, so a byte on the socket names
 * the buffer it came from. */
static unsigned stored, reads;
static void guest_read(uint32_t addr, void *buf, unsigned len) { reads++; memset(buf, addr >> 12, len); }
static void guest_write(unsigned len) { stored += len; }

/* The socket: what it took in all, the first byte of the last write, and how
 * much it will still take. */
static unsigned sent, last, room = ~0u;
static int socket_write(const uint8_t *buf, int len)
{
    int n = MIN((unsigned)len, room);

    if (n) {
        last = buf[0];
    }
    sent += n;
    room -= room == ~0u ? 0 : n;
    return n;
}
"""

# "w <offset> <value>" is a 32-bit register write, "at <ns>" runs the timers up
# to that virtual time, "clock <ns>" sets the time as a loaded state does,
# "rx <bytes>" is data from the other board, "room <bytes>" what the socket
# still takes, "preload" the pre_load of a state. "?" prints the transmit and
# the receive channel: CHCR, pending, interrupts raised, wire end.
LOOP = r"""
    char line[64];

    while (fgets(line, sizeof(line), stdin)) {
        char *arg = strchr(line, ' ');
        long long n = arg ? strtoll(arg, &arg, 0) : 0;

        if (line[0] == 'w') {
            WRITE(n, strtoul(arg, NULL, 0));
        } else if (line[0] == 'a') {
            run_until(n);
        } else if (line[0] == 'c') {
            clock_ns = n;
        } else if (line[0] == 'p') {
            PRE_LOAD();
        } else if (!strncmp(line, "rx", 2)) {
            g_byte_array_set_size(RX, RX->len + n);
        } else if (!strncmp(line, "room", 4)) {
            room = n;
        } else {
            printf("%u %d %u %" PRId64 " %u %d %u %" PRId64 " %u %u %u %d %u\n",
                   CHCR(TX), s.pending[TX], DEI(TX), s.wire_end[TX],
                   CHCR(RX_CH), s.pending[RX_CH], DEI(RX_CH), s.wire_end[RX_CH],
                   sent, last, stored, s.wire->expire >= 0, reads);
        }
    }
    return 0;
}
"""

DISPLAY_STUBS = r"""
#include "rspi_link.h"
#define MEMTXATTRS_UNSPECIFIED 0
#define SH7269_LCD_BASE 0x2C000000
#define SH7269_LCD_SIZE 0x1000
#define SPILINK_FRAME 4096
typedef struct { struct { uint32_t pc, pr, gregs[16]; } env; } SuperHCPU;
typedef struct { int unused; } AddressSpace;
typedef struct { AddressSpace *as; } CPUState;
typedef struct { uint8_t reg[0x100]; } Sh7269Rspi;
static AddressSpace address_space;
static CPUState cpu_state = { &address_space };
static const uint8_t *sh7269_rspi_regs(Sh7269Rspi *r) { return r->reg; }
/* Everything below the peripherals at 0xE0000000 is RAM. */
#define RCU_READ_LOCK_GUARD() ((void)0)
static MemoryRegion *address_space_translate(AddressSpace *as, uint32_t addr, hwaddr *offset,
                                             hwaddr *len, bool is_write, int attrs)
{
    static MemoryRegion ram = { 1 }, port;

    return addr < 0xE0000000 ? &ram : &port;
}
static bool memory_region_is_ram(MemoryRegion *mr) { return mr->ram; }
#define CPU(cpu) (&cpu_state)
#define SUPERH_CPU(cpu) (cpu)
#define cpu_env(cpu) (&(cpu)->env)
static struct {
    CharFrontend chr;
    bool present;
    GByteArray *rx;
    uint8_t last_hb[SPILINK_FRAME];
    bool have_hb;
} spilink;
static unsigned dei[256];
static void sh7269_irq_raise(uint16_t vector, uint8_t level) { dei[vector]++; }
static uint8_t sh7269_intc_level(uint16_t vector) { return 3; }
static void address_space_read(AddressSpace *as, uint32_t addr, int attrs, void *buf, unsigned len)
{
    guest_read(addr, buf, len);
}
static void address_space_write(AddressSpace *as, uint32_t addr, int attrs, const void *buf, unsigned len)
{
    guest_write(len);
}
static void address_space_rw(AddressSpace *as, uint32_t addr, int attrs, void *buf, unsigned len, bool write)
{
    if (write)
        guest_write(len);
    else
        guest_read(addr, buf, len);
}
static void physical_memory_read(uint32_t addr, void *buf, unsigned len) { guest_read(addr, buf, len); }
static uint32_t ldl_be_p(const uint8_t *p) { return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
static void qemu_chr_fe_write_all(CharFrontend *chr, const uint8_t *buf, int len) { socket_write(buf, len); }
static bool qemu_chr_fe_backend_connected(CharFrontend *chr) { return true; }
static void qemu_chr_fe_accept_input(CharFrontend *chr) {}
static int spilink_idle_ms(void) { return 0; }
static void spilink_hash_sync(void) {}
static void spilink_rxdump(const uint8_t *buf, unsigned len) {}
static void spilink_consume_hashes(unsigned len) {}
static void lcd_mark_dirty(void) {}
"""

DISPLAY_MAIN = r"""
#define TX 4
#define RX_CH 5
#define RX spilink.rx
#define WRITE(off, val) dmac_write(&dmac, off, val, 4)
#define PRE_LOAD() ((void)0)
#define CHCR(ch) dmac.chcr[ch]
#define DEI(ch) dei[SH7269_DEI_VECTOR(ch)]

int main(void)
{
    static Sh7269Dmac dmac;
    static GuiDmaLink s;
    static SuperHCPU cpu;
    /* SPBR, SPCKD and SPCMD0 as the display firmware programs them. */
    static Sh7269Rspi rspi = { .reg = { [0x0A] = 0x02, [0x0C] = 0x07, [0x10] = 0x82 } };

    dmac.cpu = &cpu;
    dmac.board = (Sh7269DmacBoard) {
        .opaque = &s, .run_chcr = link_run_chcr, .idle = link_idle,
        .de_cleared = link_de_cleared, .claim = link_claim, .dei_level = 3,
        .clear_de = true,
    };
    dmac.dmaor = 1;
    s.dmac = &dmac;
    s.cpu = &cpu;
    s.retry = timer_new(0, link_retry, &s);
    s.wire = timer_new(1, link_retry, &s);
    gui_rspi1 = &rspi;
    spilink.present = true;
    spilink.rx = g_byte_array_new();
"""

MAIN_STUBS = r"""
#include "rspi_link.h"
#define A7ADDR(x) ((x) & 0x1fffffff)
#define CDJ_AREA6_PHYS 0x18000000
typedef struct IRQState { bool level; unsigned raised; } *qemu_irq;
static void qemu_set_irq(qemu_irq irq, int level)
{
    irq->raised += level && !irq->level;
    irq->level = level;
}
static void physical_memory_read(uint32_t addr, void *buf, unsigned len) { guest_read(addr, buf, len); }
static void physical_memory_write(uint32_t addr, const void *buf, unsigned len) { guest_write(len); }
static int qemu_chr_fe_write(CharFrontend *chr, const uint8_t *buf, int len)
{
    return socket_write(buf, len);
}
static bool cdj_c6x_on(void) { return false; }
static bool cdj_dsp_present(void) { return false; }
static int64_t cdj_dsp_ready_at(void) { return 0; }
#define cdj_c6x_link_tx(...) true
#define cdj_c6x_link_rx(...) true
#define cdj_c6x_upp_ship(...) ((void)0)
#define cdj_audio_out(...) ((void)0)
#define cdj_capture_write(...) ((void)0)
#define cdj_audio_queue_ship(...) ((void)0)
#define cdj_dsp_engine_ship(...) ((void)0)
#define cdj_link_census(...) ((void)0)
#define cdj_link_frame(...) ((void)0)
#define cdj_link_ramp(...) ((void)0)
#define cdj_beat_drive(...) ((void)0)
#define cdj_pitch_drive(...) ((void)0)
#define cdj_stateout_frame(...) ((void)0)
#define cdj_ch4_patch(...) ((void)0)
#define cdj_ch4_dump(...) ((void)0)
#define cdj_dsp_take(...) ((void)0)
#define cdj_dsp_defer() ((void)0)
#define cdj_dsp_sent(...) ((void)0)
#define cdj_dsp_fill(...) ((void)0)
"""

MAIN_MAIN = r"""
#define TX 0
#define RX_CH 1
#define RX cdj_spilink.rx
#define WRITE(off, val) cdj_dma1_write(&s, off, val, 4)
#define PRE_LOAD() cdj_dma1_pre_load(&s)
#define CHCR(ch) s.reg[cdj_dma1_chbase(ch) / 4 + 3]
#define DEI(ch) lines[ch].raised

int main(void)
{
    static CdjDma1State s;
    static struct IRQState lines[CDJ_DMA1_CHANS];
    unsigned i;

    for (i = 0; i < CDJ_DMA1_CHANS; i++) {
        s.dei[i] = &lines[i];
    }
    s.retry = timer_new(0, cdj_dma1_retry, &s);
    s.wire = timer_new(1, cdj_dma1_retry, &s);
    s.reg[CDJ_DMA1_DMAOR / 4] = 1;
    cdj_spilink.present = true;
    cdj_spilink.rx = g_byte_array_new();
"""

State = collections.namedtuple("State", "chcr pending dei wire_end")
Link = collections.namedtuple("Link", "tx rx sent last stored wire_timer reads")


def between(src, start, end):
    i = src.index(start)
    return src[i:src.index(end, i)]


def source(*parts):
    with open(path("hw", "dj", "boards", "nxs2", *parts), encoding="utf-8") as fh:
        return fh.read()


def display_program():
    dmac = source("..", "..", "sh7269", "sh7269_dmac.c")
    link = source("sh7269_dmalink.c")
    header = source("..", "..", "sh7269", "sh7269.h")
    return (STUBS + DISPLAY_STUBS
            + between(header, "typedef struct Sh7269Dmac Sh7269Dmac;", "Sh7269Dmac *sh7269_dmac_init")
            + "void sh7269_dmac_run(Sh7269Dmac *s, unsigned ch);\n"
            + "uint32_t sh7269_dmac_reg(Sh7269Dmac *s, unsigned ch, unsigned reg);\n"
            + between(header, "enum { SH7269_SAR", "/*\n * RSPI")
            + between(dmac, "#define SH7269_DMAC_BASE", "static const MemoryRegionOps dmac_ops")
            + between(link, "typedef struct {\n    Sh7269Dmac *dmac;", "static const unsigned dmac_unit")
            + between(link, "/* RSPI SPDR", "/* Frame blit census")
            + DISPLAY_MAIN + LOOP)


def main_program():
    src = source("dma1_link.c")
    return (STUBS + MAIN_STUBS
            + between(source("cdj.h"), "#define CDJ_DMA1_BASE", "typedef struct CdjDspEng")
            + "void cdj_dma1_run(CdjDma1State *s, unsigned ch);\n"
            + between(src, "static inline unsigned cdj_dma1_chbase", "static int cdj_spilink_can_receive")
            + between(src, "static int64_t cdj_spilink_pace_ns", "static const MemoryRegionOps cdj_dma1_ops")
            + between(src, "static int cdj_dma1_pre_load", "/* dei carries CDJ_DMA1_CHANS")
            + MAIN_MAIN + LOOP)


class Board:
    """One board's link channels: register offsets, the CHCR the firmware
    arms each with (IE and DE set), and the buffers it programs."""

    def __init__(self, run, tx, rx, tx_chcr, rx_chcr, tx_fifo, rx_fifo, tx_buf, rx_buf):
        self.run, self.tx, self.rx = run, tx, rx
        self.tx_chcr, self.rx_chcr = tx_chcr | 5, rx_chcr | 5
        self.tx_fifo, self.rx_fifo, self.tx_buf, self.rx_buf = tx_fifo, rx_fifo, tx_buf, rx_buf

    def arm_tx(self, buf=None):
        return [f"w {self.tx:#x} {buf or self.tx_buf:#x}", f"w {self.tx + 4:#x} {self.tx_fifo:#x}",
                f"w {self.tx + 8:#x} 0x400", f"w {self.tx + 12:#x} {self.tx_chcr:#x}"]

    def arm_rx(self):
        return [f"w {self.rx:#x} {self.rx_fifo:#x}", f"w {self.rx + 4:#x} {self.rx_buf:#x}",
                f"w {self.rx + 8:#x} 0x400", f"w {self.rx + 12:#x} {self.rx_chcr:#x}"]

    def stop_tx(self):
        return [f"w {self.tx + 12:#x} {self.tx_chcr & ~5:#x}"]

    def stop_rx(self):
        return [f"w {self.rx + 12:#x} {self.rx_chcr & ~5:#x}"]


def build(tmp_path_factory, name, program):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp(name)
    prog = d / (name + ".c")
    prog.write_text(program, encoding="utf-8")
    exe = d / (name + (".exe" if os.name == "nt" else ""))
    env = {k: v for k, v in os.environ.items() if not k.startswith("CDJ_")}
    env.update(TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    # A MinGW gcc found late on PATH loads the wrong runtime DLLs and fails silently.
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", "-I", path("hw", "dj", "boards", "nxs2"),
                        str(prog), "-o", str(exe)], capture_output=True, text=True, env=env)
    if r.returncode:
        if sys.platform == "win32" and "error" not in r.stderr:
            pytest.skip("the C compiler did not run here: " + r.stderr[:200])
        pytest.fail(f"cannot compile the {name} cut-out:\n" + r.stderr[-3000:])

    def run(script, wire=True):
        """The link's state at every "?" in `script`."""
        r = subprocess.run([str(exe)], input="\n".join(script) + "\n", capture_output=True,
                           text=True, check=True, env=env if wire else dict(env, CDJ_SPILINK_WIRE="0"))
        rows = [[int(v) for v in row.split()] for row in r.stdout.splitlines()]
        return [Link(State(*row[0:4]), State(*row[4:8]), *row[8:]) for row in rows]
    return run


@pytest.fixture(scope="module")
def display(tmp_path_factory):
    return Board(build(tmp_path_factory, "display", display_program()), tx=0x40, rx=0x50,
                 tx_chcr=0x30001810, rx_chcr=0x30004810, tx_fifo=0xE800E804, rx_fifo=0xE800E804,
                 tx_buf=0x3C27C000, rx_buf=0x3C27B000)


@pytest.fixture(scope="module")
def main(tmp_path_factory):
    return Board(build(tmp_path_factory, "main", main_program()), tx=0x20, rx=0x30,
                 tx_chcr=0x40001810, rx_chcr=0x40004810, tx_fifo=0xA4C50050, rx_fifo=0xA4C50060,
                 tx_buf=0xA907E000, rx_buf=0xA9080000)


@pytest.fixture(params=["display", "main"])
def board(request):
    return request.getfixturevalue(request.param)


def ended(state):
    return state.chcr & (DE | TE) == TE


def on_wire(state):
    return state.chcr & (DE | TE) == DE and state.pending


@pytest.mark.parametrize("source, reads", [(0x3C27A060, 1), (0xE8008014, 0x40)])
def test_a_fixed_source_is_read_once_only_when_it_is_ram(display, source, reads):
    """An auto-request channel 0 moves 0x40 longwords from a fixed source: a
    fill from RAM, and every word from a data port."""
    done, = display.run([f"w 0 {source:#x}", "w 4 0x3c100000", "w 8 0x40", "w 12 0x4411", "?"])
    assert done.reads == reads and done.stored == 0x40 * 4


def test_a_transmit_ends_once_when_its_words_are_off_the_wire(board):
    armed, early, end, later = board.run(
        board.arm_tx() + ["?", f"at {CHUNK_NS - 1}", "?", f"at {CHUNK_NS}", "?", "at 50000000", "?"])
    assert armed.sent == 4096 and armed.last == board.tx_buf >> 12 & 0xFF
    assert on_wire(armed.tx) and on_wire(early.tx) and early.tx.dei == 0
    assert ended(end.tx) and end.tx.dei == 1 and not end.tx.pending
    assert later == end._replace(wire_timer=0)


def test_a_receive_with_its_data_ends_once_after_the_wire_time(board):
    armed, early, end, later = board.run(
        ["rx 4096"] + board.arm_rx() + ["?", f"at {CHUNK_NS - 1}", "?", f"at {CHUNK_NS}", "?",
                                        "at 50000000", "?"])
    assert on_wire(armed.rx) and on_wire(early.rx) and early.rx.dei == 0
    assert ended(end.rx) and end.rx.dei == 1 and end.stored == 4096
    assert later == end._replace(wire_timer=0)


def test_a_receive_short_of_data_waits_for_it(board):
    short, late = board.run(board.arm_rx() + ["at 20000000", "?", "rx 4096", "at 21000000", "?"])
    assert on_wire(short.rx) and short.rx.dei == 0 and short.stored == 0
    # The wire time counts from the arm and is long over.
    assert ended(late.rx) and late.rx.dei == 1 and late.stored == 4096


def test_each_end_counts_from_its_own_arm(board):
    script = ["rx 4096"] + board.arm_rx() + ["at 1000000"] + board.arm_tx()
    script += [f"at {CHUNK_NS}", "?", f"at {1000000 + CHUNK_NS - 1}", "?", f"at {1000000 + CHUNK_NS}", "?"]
    rx_end, before, tx_end = board.run(script)
    assert ended(rx_end.rx) and on_wire(rx_end.tx)
    assert on_wire(before.tx) and ended(tx_end.tx)
    assert (tx_end.tx.dei, tx_end.rx.dei) == (1, 1)


def test_clearing_de_stops_a_transmit_on_the_wire(board):
    stopped, later = board.run(board.arm_tx() + ["at 1000000"] + board.stop_tx()
                               + ["?", "at 50000000", "?"])
    for link in (stopped, later):
        assert link.tx.chcr & (DE | TE) == 0 and not link.tx.pending and link.tx.dei == 0


def test_a_transmit_armed_again_inside_the_hold_sends_its_own_buffer(board):
    other = board.tx_buf + 0x5000
    script = board.arm_tx() + ["at 1000000"] + board.stop_tx() + ["at 2000000"] + board.arm_tx(other)
    script += ["?", f"at {2000000 + CHUNK_NS - 1}", "?", f"at {2000000 + CHUNK_NS}", "?", "at 50000000", "?"]
    armed, early, end, later = board.run(script)
    assert armed.sent == 8192 and armed.last == other >> 12 & 0xFF
    # The first transfer's end time passes without a completion.
    assert on_wire(early.tx) and early.tx.dei == 0
    assert ended(end.tx) and end.tx.dei == 1 and later.tx.dei == 1


def test_a_chcr_write_that_keeps_de_does_not_send_again(board):
    script = board.arm_tx() + ["at 1000000", f"w {board.tx + 12:#x} {board.tx_chcr & ~4:#x}", "?",
                               f"at {CHUNK_NS}", "?"]
    rewritten, end = board.run(script)
    assert rewritten.sent == 4096 and on_wire(rewritten.tx)
    assert ended(end.tx) and end.sent == 4096


def test_without_wire_time_a_transfer_ends_as_it_is_armed(board):
    link, = board.run(["rx 4096"] + board.arm_rx() + board.arm_tx() + ["?"], wire=False)
    assert ended(link.tx) and ended(link.rx) and (link.tx.dei, link.rx.dei) == (1, 1)
    assert link.sent == link.stored == 4096 and not link.wire_timer


def test_an_older_state_brings_no_wire_time(board, request):
    """A version 1 state saved with the receive short of data, loaded into a
    machine that had armed its own at 50 ms: pre_load, then the saved time.
    The retry timer is left as the running machine set it, for 51 ms."""
    if request.node.callspec.params["board"] == "display":
        pytest.skip("the display's link device has no older state")
    script = ["at 50000000"] + board.arm_rx() + board.arm_tx() + ["?", "preload", "clock 1000000", "?",
                                                                  "rx 4096", "at 52000000", "?"]
    running, loaded, fed = board.run(script)
    assert running.rx.wire_end == running.tx.wire_end == 50000000 + CHUNK_NS and running.wire_timer
    assert loaded.rx.wire_end == loaded.tx.wire_end == 0 and not loaded.wire_timer
    assert ended(fed.rx) and fed.rx.dei == 1


def test_display_finishes_a_deferred_receive_after_de_is_cleared(display):
    """The link task's timeout path clears DE on a receive MAIN has not fed
    yet; the transfer was accepted and still completes with the IE it was
    armed with."""
    script = display.arm_rx() + ["at 5000000"] + display.stop_rx() + ["?", "rx 4096", "at 6000000", "?"]
    stopped, fed = display.run(script)
    assert stopped.rx.pending and stopped.rx.dei == 0
    assert ended(fed.rx) and fed.rx.dei == 1 and fed.stored == 4096


def test_main_drops_a_receive_whose_de_is_cleared_and_times_the_next(main):
    """MAIN's link watchdog re-initialises a receive that is still waiting for
    data; the next arm is a new transfer with its own wire time."""
    script = main.arm_rx() + ["at 5000000"] + main.stop_rx() + ["?", "rx 4096", "at 6000000"]
    script += main.arm_rx() + ["?", f"at {6000000 + CHUNK_NS - 1}", "?", f"at {6000000 + CHUNK_NS}", "?"]
    stopped, armed, early, end = main.run(script)
    assert not stopped.rx.pending
    assert armed.rx.wire_end == 6000000 + CHUNK_NS
    assert on_wire(early.rx) and early.rx.dei == 0
    assert ended(end.rx) and end.rx.dei == 1 and end.stored == 4096


def test_main_deferred_transmit_ends_once_its_tail_is_out(main):
    """The socket takes 1000 bytes: DE stays set until the retry has written
    the rest, and the wire time still counts from the arm."""
    script = ["room 1000"] + main.arm_tx() + ["?", "room 100000", "at 1000000", "?",
                                              f"at {CHUNK_NS - 1}", "?", f"at {CHUNK_NS}", "?",
                                              "at 50000000", "?"]
    partial, flushed, early, end, later = main.run(script)
    assert partial.sent == 1000 and on_wire(partial.tx)
    assert flushed.sent == 4096 and on_wire(flushed.tx) and flushed.tx.dei == 0
    assert on_wire(early.tx) and ended(end.tx) and end.tx.dei == 1
    assert later.tx.dei == 1 and later.sent == 4096


def test_main_deferred_transmit_keeps_the_channel_when_de_is_cleared(main):
    script = ["room 1000"] + main.arm_tx() + main.stop_tx() + ["?", "room 100000", f"at {CHUNK_NS}", "?"]
    stopped, end = main.run(script)
    assert stopped.tx.pending and stopped.sent == 1000
    assert end.sent == 4096 and end.tx.chcr & TE and end.tx.dei == 0

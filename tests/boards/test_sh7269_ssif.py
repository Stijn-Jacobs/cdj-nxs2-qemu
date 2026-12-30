# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH7269's audio ports with its DMAC (hw/dj/sh7269/sh7269_ssif.c and
sh7269_dmac.c) compiled on their own, driven as the DJM-750MK2's ssi_ini
(0xFFF8E428) does: SSIF0 both ways, eight 32-bit words a frame, blocks of 0x180
words that reload themselves, each end an interrupt whose handler clears TE. A
block must end once a millisecond at 48 kHz. With a receive code the DMAC does
not know the block ended again as soon as the handler was done, and SH0 never
came out of it."""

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
#define be32_to_cpu __builtin_bswap32
#define cpu_to_be32 __builtin_bswap32
typedef uint64_t hwaddr;
typedef struct { int unused; } VMStateDescription, SuperHCPU;
typedef struct { void *as; } CPUState;
typedef void AddressSpace;
typedef struct {
    uint64_t (*read)(void *, hwaddr, unsigned);
    void (*write)(void *, hwaddr, uint64_t, unsigned);
    int endianness;
    struct { unsigned min_access_size, max_access_size; } valid;
} MemoryRegionOps;
typedef struct { const MemoryRegionOps *ops; void *opaque; uint32_t base, size; } MemoryRegion;
typedef struct { void (*cb)(void *); void *opaque; int64_t at; } QEMUTimer;
enum { DEVICE_BIG_ENDIAN, QEMU_CLOCK_VIRTUAL };
#define KiB 1024
#define NANOSECONDS_PER_SECOND 1000000000LL
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MEMTXATTRS_UNSPECIFIED 0
#define g_autofree
#define g_malloc malloc
#define g_new0(t, n) ((t *)calloc(n, sizeof(t)))
#define RCU_READ_LOCK_GUARD() ((void)0)
#define vmstate_register_any(...) ((void)0)
static CPUState cpu_state;
#define CPU(x) (&cpu_state)
static uint64_t muldiv64(uint64_t a, uint32_t b, uint32_t c) { return (unsigned __int128)a * b / c; }
static int64_t now;
static int64_t qemu_clock_get_ns(int c) { return now; }
static QEMUTimer timer;
static QEMUTimer *timer_new_ns(int c, void (*cb)(void *), void *o) { timer = (QEMUTimer){ cb, o, -1 }; return &timer; }
static void timer_mod_anticipate(QEMUTimer *t, int64_t at) { if (t->at < 0 || at < t->at) t->at = at; }
static void timer_del(QEMUTimer *t) { t->at = -1; }
static MemoryRegion *io[4];
static unsigned nio;
static void memory_region_init_io(MemoryRegion *r, void *o, const MemoryRegionOps *ops, void *opaque, const char *n, uint64_t size)
{ r->ops = ops; r->opaque = opaque; r->size = size; }
static void memory_region_add_subregion(MemoryRegion *s, hwaddr base, MemoryRegion *r) { r->base = base; io[nio++] = r; }
static uint8_t ram[0x10000];            /* at 0x3C040000 */
static bool memory_region_is_ram(void *r) { return false; }
static void *address_space_translate(void *as, hwaddr a, hwaddr *o, hwaddr *l, bool w, int t) { return NULL; }
static unsigned bus;
static void address_space_rw(void *as, uint32_t a, int t, void *b, uint64_t n, bool write)
{
    uint8_t *p = b;

    bus++;
    for (unsigned i = 0; i < nio; i++) {
        if (a - io[i]->base < io[i]->size) {
            uint64_t v = 0;
            if (write) {
                for (unsigned k = 0; k < n; k++) v = v << 8 | p[k];
                io[i]->ops->write(io[i]->opaque, a - io[i]->base, v, n);
            } else {
                v = io[i]->ops->read(io[i]->opaque, a - io[i]->base, n);
                for (unsigned k = 0; k < n; k++) p[k] = v >> (8 * (n - 1 - k));
            }
            return;
        }
    }
    a -= 0x3C040000;
    assert(a + n <= sizeof(ram));
    if (write) memcpy(ram + a, p, n); else memcpy(p, ram + a, n);
}
#define address_space_read(as, a, t, b, n) address_space_rw(as, a, t, b, n, false)
#define address_space_write(as, a, t, b, n) address_space_rw(as, a, t, b, n, true)
static unsigned raised[256];
static uint8_t masked[256];
uint8_t sh7269_intc_level(uint16_t vec) { return masked[vec] ? 0 : 5; }
void sh7269_irq_raise(uint16_t vec, uint8_t level) { raised[vec]++; }
void sh7269_irq_raise_ipr(uint16_t vec) { if (sh7269_intc_level(vec)) raised[vec]++; }
"""

CHECKS = r"""
#define DMAC 0xFFFE1000u
#define SSI(n) (0xFFFF0000u + (n) * 0x800)
static void put(uint32_t a, uint32_t v) { v = cpu_to_be32(v); address_space_write(NULL, a, 0, &v, 4); }
static void put2(uint32_t a, uint16_t v) { v = __builtin_bswap16(v); address_space_write(NULL, a, 0, &v, 2); }
static void put1(uint32_t a, uint8_t v) { address_space_write(NULL, a, 0, &v, 1); }
static uint32_t get(uint32_t a) { uint32_t v; address_space_read(NULL, a, 0, &v, 4); return be32_to_cpu(v); }
static uint8_t get1(uint32_t a) { uint8_t v; address_space_read(NULL, a, 0, &v, 1); return v; }

static Sh7269Dmac *dmac;
static unsigned ends[16];

/* The CPU: takes each DEI and clears its channel's TE, as 0x1C091B66 does. */
static void handlers(void)
{
    for (unsigned ch = 0; ch < 16; ch++) {
        while (raised[108 + 4 * ch] && ends[ch] < 1000) {
            uint32_t low = DMAC + ch * 16 + 15;
            raised[108 + 4 * ch] = 0;
            ends[ch]++;
            put1(low, get1(low) & ~2);
        }
    }
}

static void run(int64_t ns)
{
    int64_t end = now + ns;

    handlers();
    while (timer.at >= 0 && timer.at <= end) {
        now = timer.at;
        timer.at = -1;
        timer.cb(timer.opaque);
        handlers();
    }
    now = end;
}

static void fresh(uint32_t fs)
{
    static MemoryRegion sys;
    static SuperHCPU cpu;

    nio = 0;
    now = 0;
    timer.at = -1;
    memset(raised, 0, sizeof(raised));
    memset(masked, 0, sizeof(masked));
    memset(ends, 0, sizeof(ends));
    memset(ram, 0xEE, sizeof(ram));
    dmac = sh7269_dmac_init(&sys, &cpu, NULL);
    PORTS(&sys, fs);
}

/* A channel as 0x1C091BAC sets it up: long words, reload, TEMASK, DEI. */
static void channel(unsigned ch, uint32_t from, uint32_t to, uint32_t count, uint32_t modes)
{
    uint32_t r = DMAC + ch * 16;

    put(r, from); put(r + 4, to); put(r + 8, count);
    put(r + 0x100, from); put(r + 0x104, to); put(r + 0x108, count);
    put(r + 12, 0x30100814 | modes);
}

#define RX_BUF 0x3C0408E8u
#define TX_BUF 0x3C0414E8u
/* 32-bit words, eight a frame, no delay, clocked from outside, muted. */
#define CONFIG 0x00F30108u

static void ssi_ini(void)
{
    channel(2, SSI(0) + 0x1C, RX_BUF, 0x180, 0x4000);
    channel(3, TX_BUF, SSI(0) + 0x18, 0x180, 0x1000);
    put2(DMAC + 0x304, 0x2122);
    put(SSI(0), CONFIG);
    put(SSI(0) + 0x20, 1);
    put2(DMAC + 0x200, 1);
    put1(DMAC + 0x2F, get1(DMAC + 0x2F) | 1);
    put1(DMAC + 0x3F, get1(DMAC + 0x3F) | 1);
    put(SSI(0), CONFIG | 0x3C000000);
    put(SSI(0) + 0x10, 0x0C);
    put(SSI(0), CONFIG | 0x3C000003);
}
"""

BLOCKS = r"""
int main(void)
{
    fresh(48000);
    ssi_ini();
    run(20000000);
    printf("%u receive and %u transmit ends in 20 ms\n", ends[2], ends[3]);
    assert(ends[2] >= 19 && ends[2] <= 21);
    assert(ends[3] >= 19 && ends[3] <= 21);
    return 0;
}
"""

REST = r"""
static Sh7269Ssif *ssif;
static uint32_t sent[4096], nsent, nreceived;
static void take(void *o, const uint32_t *w, uint32_t n) { for (uint32_t i = 0; i < n; i++) sent[nsent++ % 4096] = w[i]; }
static void give(void *o, uint32_t *w, uint32_t n) { for (uint32_t i = 0; i < n; i++) w[i] = 0xA0000000u + nreceived++; }

static void ports(MemoryRegion *sys, uint32_t fs)
{
    Sh7269SsifClocks k = { .outside_fs = fs };
    Sh7269SsifPeer p = { take, give, NULL };

    ssif = sh7269_ssif_init(sys, dmac, &k);
    sh7269_ssif_set_peer(ssif, 0, &p);
    nsent = nreceived = 0;
}

int main(void)
{
    /* the values after a reset, and what a write may change */
    fresh(48000);
    assert(get(SSI(5)) == 0 && get(SSI(5) + 4) == 0x02000013 && get(SSI(5) + 0x14) == 0x00010000);
    put(SSI(5) + 4, 0);
    assert(get(SSI(5) + 4) == 0x02000013);

    /* no clock: idle, the FIFO filled, and nothing more */
    fresh(0);
    ssi_ini();
    run(50000000);
    assert((get(SSI(0) + 4) & 1) && !ends[2] && !ends[3]);
    assert(get(SSI(0) + 0x14) >> 24 == 8 && get(DMAC + 0x38) == 0x180 - 8);
    assert(timer.at < 0);

    /* every word once and in order, both ways, across the reloads */
    fresh(48000);
    for (uint32_t i = 0; i < 0x180; i++) put(TX_BUF + 4 * i, 0xB0000000u + i);
    ssi_ini();
    put(SSI(0), get(SSI(0)) & ~8u);
    assert(get(SSI(0) + 4) & 1);
    bus = 0;
    run(2600000);
    assert(!(get(SSI(0) + 4) & 1));
    assert(nsent >= 900 && nsent <= 1000 && nreceived == nsent);
    for (uint32_t i = 0; i < nsent; i++) assert(sent[i] == 0xB0000000u + i % 0x180);
    for (uint32_t i = nsent - 0x100; i < nsent; i++) assert(get(RX_BUF + 4 * (i % 0x180)) == 0xA0000000u + i);
    assert(!(get(SSI(0) + 4) & 0x3C000000) && !raised[224] && !raised[225] && !raised[226]);
    assert(bus < 1000);

    /* muted: zeros go out, at the same rate */
    fresh(48000);
    ssi_ini();
    run(1000000);
    assert(nsent >= 0x180 - 96 && sent[0] == 0 && sent[200] == 0);

    /* a late main loop loses time; it does not end many blocks at once */
    now += 100000000;
    timer.at = now;
    ends[2] = 0;
    run(0);
    assert(ends[2] <= 2);

    /* switched off: idle again and quiet */
    put(SSI(0), CONFIG);
    ends[2] = 0;
    run(10000000);
    assert((get(SSI(0) + 4) & 1) && !ends[2] && timer.at < 0);

    /* without the DMAC: a request to the CPU, and an underflow if it does nothing */
    fresh(48000);
    put(SSI(0), 0x001B0000 | 0x20000000);
    put(SSI(0) + 0x10, 0x88);
    put(SSI(0), 0x001B0000 | 0x20000002);
    assert(raised[226] == 1);
    for (int i = 0; i < 8; i++) put(SSI(0) + 0x18, 7);
    put(SSI(0) + 0x14, 0);
    assert(!(get(SSI(0) + 0x14) & 0x10000));
    run(40000);
    assert(raised[226] == 1 && !raised[224]);
    run(1000000);
    assert(raised[226] == 2 && raised[224] == 1);
    assert(get(SSI(0) + 4) & 0x20000000);
    put(SSI(0) + 4, 0);
    assert(!(get(SSI(0) + 4) & 0x20000000));
    /* one FIFO word too many */
    put(SSI(0), 0);
    for (int i = 0; i < 9; i++) put(SSI(0) + 0x18, i);
    assert(get(SSI(0) + 4) & 0x10000000);
    assert(get(SSI(0) + 0x1C) == 0 && (get(SSI(0) + 4) & 0x08000000));

    /* received and not read: an overflow; masked at first, given later */
    fresh(48000);
    masked[227] = 1;
    put(SSI(1), 0x001B0000 | 0x04000001);
    run(1000000);
    assert((get(SSI(1) + 4) & 0x04000000) && !raised[227]);
    masked[227] = 0;
    run(100000);
    assert(raised[227] == 1 && get(SSI(1) + 0x14) == 0x00010801);

    /* SSIF4 with the code the DJM-250MK2 gives its channel: a word moves when
     * one has come in, a block of 32 frames in two thirds of a millisecond */
    fresh(48000);
    sh7269_ssif_set_peer(ssif, 4, &(Sh7269SsifPeer){ take, give, NULL });
    channel(4, SSI(4) + 0x1C, RX_BUF, 0x40, 0x4000);
    put2(DMAC + 0x308, 0xBDB9);
    put2(DMAC + 0x200, 1);
    put1(DMAC + 0x4F, get1(DMAC + 0x4F) | 1);
    run(1000000);
    assert(!ends[4] && !nreceived);         /* the port is still off */
    put(SSI(4) + 0x10, 4);
    put(SSI(4), 0x002B0001);
    run(3400000);
    assert(ends[4] >= 4 && ends[4] <= 5);
    assert(nreceived >= 0x40 * 4 && nreceived <= 0x40 * 6);
    for (uint32_t i = 0; i < 0x40; i++) assert(get(RX_BUF + 4 * i) >= 0xA0000000u);

    /* a master with no oversampling clock stands still */
    fresh(48000);
    put(SSI(2), 0x001BC002);
    run(1000000);
    assert(get(SSI(2) + 4) & 1);
    return 0;
}
"""


def source(*path):
    with open(os.path.join(HW, *path), encoding="utf-8") as f:
        return re.sub(r'^#include ["<].*\n', "", f.read(), flags=re.M)


def declarations():
    """What sh7269.h says of the two blocks, without the rest of the chip."""
    text = source("sh7269", "sh7269.h")
    dmac = text[text.index("typedef struct Sh7269Dmac Sh7269Dmac;"):text.index("/*\n * RSPI (")]
    ssif = text[text.index("typedef struct Sh7269Ssif Sh7269Ssif;"):text.index("/* MTU2 at")] if "Sh7269Ssif;" in text else ""
    return dmac + ssif


def without_vmstate(text):
    return re.sub(r"^static const VMStateDescription .*?^};\n", "", text, flags=re.M | re.S)


def build_and_run(tmp_path, name, *parts):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    prog, exe = tmp_path / (name + ".c"), tmp_path / name
    prog.write_text("\n".join((STUBS, declarations(), without_vmstate(source("sh7269", "sh7269_dmac.c"))) + parts), encoding="utf-8")
    env = dict(os.environ, PATH=os.path.dirname(os.path.abspath(cc)) + os.pathsep + os.environ.get("PATH", ""))
    r = subprocess.run([cc, "-std=gnu11", "-O1", "-Wno-unused", str(prog), "-o", str(exe)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


def mixer_ports():
    """The audio ports as the mixer's board has them: the SSIF, or before it
    the codes the board told the DMAC of."""
    board = source("boards", "xdjxz", "mixer.c")
    if "sh7269_ssif_init(sysmem, dmac, &audio);" in board:
        return without_vmstate(source("sh7269", "sh7269_ssif.c")) + """
static void board_ports(MemoryRegion *sys, uint32_t fs)
{
    Sh7269SsifClocks audio = { .outside_fs = fs };
    sh7269_ssif_init(sys, dmac, &audio);
}
"""
    codes = re.search(r"ssif_dmars\[\] = (\{.*?\});", board).group(1)
    return """
static uint32_t never(void *o) { return 0; }
static uint64_t none(void *o, hwaddr a, unsigned n) { return 0; }
static void drop(void *o, hwaddr a, uint64_t v, unsigned n) {}
static void board_ports(MemoryRegion *sys, uint32_t fs)
{
    static const MemoryRegionOps ops = { none, drop };
    static MemoryRegion r;
    static const uint8_t codes[] = %s;
    Sh7269DmaPeer p = { never, NULL };
    for (unsigned i = 0; i < sizeof(codes); i++) sh7269_dmac_peer(dmac, codes[i], &p);
    memory_region_init_io(&r, NULL, &ops, NULL, "", 0x4000);
    memory_region_add_subregion(sys, 0xFFFF0000, &r);
}
""" % codes


def test_a_block_ends_once_a_millisecond(tmp_path):
    before = "static Sh7269Dmac *dmac;\nstatic void board_ports(MemoryRegion *, uint32_t);\n#define PORTS board_ports\n"
    build_and_run(tmp_path, "blocks", before, mixer_ports(), CHECKS, BLOCKS)


def test_the_registers_the_fifos_and_the_interrupts(tmp_path):
    before = "static Sh7269Dmac *dmac;\nstatic void ports(MemoryRegion *, uint32_t);\n#define PORTS ports\n"
    build_and_run(tmp_path, "ssif", without_vmstate(source("sh7269", "sh7269_ssif.c")), before, CHECKS, REST)

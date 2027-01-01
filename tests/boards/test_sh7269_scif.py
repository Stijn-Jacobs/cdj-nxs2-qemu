# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH7269's clocked serial port as a master with its DMAC
(hw/dj/sh7269/sh7269_scif.c, sh7269_dmac.c), compiled on their own and driven
as the DJM-750MK2's SH0 drives SCIF7 (0x1C090AB2): 100 bytes each way, the ends
of both blocks interrupts. Its answers arrive in a burst; when that came before
the receive DMA was on, all but sixteen were lost, and every frame after it was
shifted."""

from test_sh7269_ssif import build_and_run, source, without_vmstate

STUBS = r"""
typedef struct Chardev Chardev;
typedef struct { bool there; } CharFrontend;
typedef struct { uint8_t *data; unsigned len; } GByteArray;
static int error_fatal;
#define g_autofree
#define vmstate_register(...) ((void)0)
#define g_strdup_printf(...) NULL
static GByteArray *g_byte_array_new(void) { return calloc(1, sizeof(GByteArray)); }
static void g_byte_array_append(GByteArray *a, const uint8_t *b, unsigned n)
{ a->data = realloc(a->data, a->len + n); memcpy(a->data + a->len, b, n); a->len += n; }
static void g_byte_array_remove_index(GByteArray *a, unsigned i) { memmove(a->data + i, a->data + i + 1, --a->len - i); }
static void g_byte_array_set_size(GByteArray *a, unsigned n) { assert(n <= a->len); a->len = n; }

/* the slave: it answers each byte clocked, 100 different ones a frame */
static unsigned clocked, given;
static uint8_t sent[4096];
static unsigned sends;
typedef struct { void (*cb)(void *); void *opaque; bool due; } QEMUBH;
static QEMUBH bh;
static QEMUBH *qemu_bh_new(void (*cb)(void *), void *o) { bh.cb = cb; bh.opaque = o; return &bh; }
static void qemu_bh_schedule(QEMUBH *b) { b->due = true; }
static int (*may)(void *);
static void (*take)(void *, const uint8_t *, int);
static void *port;
static void qemu_chr_fe_init(CharFrontend *c, Chardev *d, void *e) { c->there = true; }
static bool qemu_chr_fe_backend_connected(CharFrontend *c) { return c->there; }
static void qemu_chr_fe_write_all(CharFrontend *c, const uint8_t *b, int n) { sends++; while (n--) sent[clocked++ % 4096] = *b++; }
static void qemu_chr_fe_set_handlers(CharFrontend *c, int (*m)(void *), void (*t)(void *, const uint8_t *, int),
                                     void *e, void *b, void *o, void *x, bool s) { may = m; take = t; port = o; }
static uint8_t answer(unsigned n) { return n * 7 + n / 100; }
/* The main loop brings up to n answers, as many at a time as the port says. */
static void bring(unsigned n)
{
    if (bh.due) { bh.due = false; bh.cb(bh.opaque); }
    while (n && given < clocked) {
        uint8_t b[64];
        unsigned k = 0, room = may(port);
        assert(room && room <= 64);
        while (k < room && n && given < clocked) { b[k++] = answer(given++); n--; }
        take(port, b, k);
    }
}
"""

CHECKS = r"""
#define DMAC 0xFFFE1000u
#define SCIF 0xE800A800u
#define TX_BUF 0x3C040380u
#define RX_BUF 0x3C0403E4u
#define FRAME 100u
static void put(uint32_t a, uint32_t v) { v = cpu_to_be32(v); address_space_write(NULL, a, 0, &v, 4); }
static void put2(uint32_t a, uint16_t v) { v = __builtin_bswap16(v); address_space_write(NULL, a, 0, &v, 2); }
static void put1(uint32_t a, uint8_t v) { address_space_write(NULL, a, 0, &v, 1); }
static uint16_t get2(uint32_t a) { uint16_t v; address_space_read(NULL, a, 0, &v, 2); return __builtin_bswap16(v); }
static uint8_t get1(uint32_t a) { uint8_t v; address_space_read(NULL, a, 0, &v, 1); return v; }
#define SCSCR (SCIF + 8)
#define SCFCR (SCIF + 0x18)

static Sh7269Dmac *dmac;

static void init(void)
{
    static MemoryRegion sys;
    static SuperHCPU cpu;
    static int far_end;
    dmac = sh7269_dmac_init(&sys, &cpu, NULL);

    sh7269_scif_init(&sys, SCIF, 7, dmac, (Chardev *)&far_end);
    for (unsigned i = 0; i < FRAME; i++) put1(TX_BUF + i, 0x40 + i);
    put2(SCSCR, 0);
    put2(SCFCR, 6);
    put2(SCFCR, 0);
    for (unsigned bank = 0; bank <= 0x100; bank += 0x100) {
        put(DMAC + bank, TX_BUF); put(DMAC + bank + 4, SCIF + 0x0C); put(DMAC + bank + 8, FRAME);
        put(DMAC + bank + 0x10, SCIF + 0x14); put(DMAC + bank + 0x14, RX_BUF); put(DMAC + bank + 0x18, FRAME);
    }
    put(DMAC + 0x0C, 0x20001804);
    put(DMAC + 0x1C, 0x10004804);
    put2(DMAC + 0x300, 0x9E9D);
    put2(DMAC + 0x200, 1);
}

/* 0x1C0909DC and 0x1C090A10: the requests off, the channel off, TE away. */
static void end_of(unsigned ch, uint16_t enable)
{
    uint32_t low = DMAC + ch * 16 + 15;

    assert(raised[108 + 4 * ch] == 1);
    raised[108 + 4 * ch] = 0;
    put2(SCSCR, get2(SCSCR) & ~enable);
    put1(low, get1(low) & ~1);
    put1(low, get1(low) & ~2);
}

/* One frame, with so many answers there before the DMA may take them. */
static void frame(unsigned n, unsigned early)
{
    assert(sh7269_dmac_left(dmac, 0x9E) == 0);
    put1(DMAC + 0x1F, get1(DMAC + 0x1F) | 1);
    assert(sh7269_dmac_left(dmac, 0x9E) == FRAME);  /* what a slave's master may clock */
    put1(DMAC + 0x0F, get1(DMAC + 0x0F) | 1);
    bring(early);
    put2(SCSCR, get2(SCSCR) | 0xC8);
    put2(SCSCR, get2(SCSCR) | 0x10);
    put2(SCSCR, get2(SCSCR) | 0x20);
    bring(FRAME);
    assert(clocked == (n + 1) * FRAME && given == clocked);
    end_of(0, 0x80);
    end_of(1, 0x40);
    for (unsigned i = 0; i < FRAME; i++) {
        assert(sent[(n * FRAME + i) % 4096] == 0x40 + i);
        assert(get1(RX_BUF + i) == answer(n * FRAME + i));
    }
    assert(!(get2(SCIF + 0x24) & 1) && get2(SCIF + 0x1C) == 0);
}

int main(void)
{
    init();
    frame(0, 0);
    assert(sends == 1);     /* the frame in one, not a hundred */
    frame(1, 0);
    /* the handler took TIE away between the program's read and its write */
    put2(SCSCR, get2(SCSCR) | 0x80);
    frame(2, 60);
    frame(3, 0);
    put2(SCSCR, get2(SCSCR) | 0x80);
    frame(4, 100);

    /* a receive FIFO reset ends what was clocked before it */
    put2(SCSCR, 0x30);
    for (unsigned i = 0; i < 40; i++) put1(SCIF + 0x0C, i);
    bring(30);
    assert((get2(SCIF + 0x1C) & 0x1F) == 16);
    put2(SCFCR, 2);
    put2(SCFCR, 0);
    bring(10);
    assert((get2(SCIF + 0x1C) & 0x1F) == 0);
    put1(SCIF + 0x0C, 1);
    bring(1);
    assert(get1(SCIF + 0x14) == answer(given - 1) && !(get2(SCIF + 0x24) & 1));

    /* a program that never reads does overrun */
    for (unsigned i = 0; i < 2000; i++) put1(SCIF + 0x0C, i);
    bring(2000);
    assert(get2(SCIF + 0x24) & 1);
    return 0;
}
"""


def test_no_answer_is_lost_before_the_receive_dma_is_on(tmp_path):
    text = source("sh7269", "sh7269.h")
    scif = text[text.index("typedef struct Sh7269Scif Sh7269Scif;"):text.index("/*\n * SSIF0-5 at")]
    build_and_run(tmp_path, "scif", STUBS, scif, without_vmstate(source("sh7269", "sh7269_scif.c")), CHECKS)

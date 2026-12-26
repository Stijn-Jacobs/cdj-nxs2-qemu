/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G quad SPI flash controller (SPRUHY8I 11.15), registers only: flash
 * commands (STIG), indirect reads and writes through the SRAM, and direct
 * access. The flash is whatever takes the bytes; lanes are not told apart,
 * and 8 dummy clocks are a byte.
 *
 * The SRAM is never seen filling: a read fetches from the flash as the data
 * window is read, a write programs each page once it is complete. The
 * watermarks, the DMA peripheral interface, write protection and the legacy
 * mode are not here.
 */
#ifndef K2G_QSPI_CORE_H
#define K2G_QSPI_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_QSPI_REGS   0x100
enum { K2G_QSPI_CONFIG = 0x00, K2G_QSPI_RD = 0x04, K2G_QSPI_WR = 0x08,
       K2G_QSPI_SIZE = 0x14, K2G_QSPI_PART = 0x18, K2G_QSPI_TRIGGER = 0x1c,
       K2G_QSPI_REMAP = 0x24, K2G_QSPI_MODE = 0x28, K2G_QSPI_FILL = 0x2c,
       K2G_QSPI_COMPLETION = 0x38, K2G_QSPI_IRQ = 0x40, K2G_QSPI_MASK = 0x44,
       K2G_QSPI_IND_RD = 0x60, K2G_QSPI_IND_WR = 0x70, K2G_QSPI_CMD = 0x90,
       K2G_QSPI_CMD_ADDR = 0x94, K2G_QSPI_CMD_RD = 0xa0,
       K2G_QSPI_CMD_WR = 0xa8, K2G_QSPI_ID = 0xfc };

/* An indirect operation; the flash address and the bytes still to go */
typedef struct K2gQspiInd {
    uint32_t addr, left;
    uint32_t done;                      /* finished ones, not yet cleared */
} K2gQspiInd;

typedef struct K2gQspiCore {
    uint32_t regs[K2G_QSPI_REGS / 4];
    K2gQspiInd rd, wr;
    bool reading;                       /* the read command is on the wire */
    uint8_t page[4096];                 /* what is to be programmed */
    uint32_t page_len;

    uint8_t (*xfer)(void *opaque, uint8_t byte);
    void (*select)(void *opaque, bool on);
    void *opaque;
} K2gQspiCore;

static inline void k2g_qspi_reset(K2gQspiCore *s)
{
    uint32_t *r = s->regs;

    if (s->reading) {
        s->select(s->opaque, false);
    }
    s->reading = false;
    s->page_len = 0;
    memset(&s->rd, 0, sizeof(s->rd));
    memset(&s->wr, 0, sizeof(s->wr));
    memset(r, 0, sizeof(s->regs));
    r[K2G_QSPI_CONFIG / 4] = 0x80780081;
    r[K2G_QSPI_RD / 4] = 3;
    r[K2G_QSPI_WR / 4] = 2;
    r[0x10 / 4] = 1;
    r[K2G_QSPI_SIZE / 4] = 0x101002;
    r[K2G_QSPI_PART / 4] = 0x80;
    r[0x30 / 4] = r[0x34 / 4] = 1;
    r[K2G_QSPI_COMPLETION / 4] = 0x10005;
    r[0x3c / 4] = 0xffffffff;
    r[K2G_QSPI_IRQ / 4] = 0x100;
    r[0x74 / 4] = 0xffffffff;
    r[K2G_QSPI_ID / 4] = 0x1010309;
}

static inline bool k2g_qspi_irq(const K2gQspiCore *s)
{
    return s->regs[K2G_QSPI_IRQ / 4] & s->regs[K2G_QSPI_MASK / 4];
}

static inline void k2g_qspi_event(K2gQspiCore *s, uint32_t bit)
{
    s->regs[K2G_QSPI_IRQ / 4] |= bit & s->regs[K2G_QSPI_MASK / 4];
}

/* Take the bus from the indirect read, which starts anew where it was */
static inline void k2g_qspi_pause(K2gQspiCore *s)
{
    if (s->reading) {
        s->select(s->opaque, false);
        s->reading = false;
    }
}

static inline void k2g_qspi_addr(K2gQspiCore *s, uint32_t addr, unsigned n)
{
    while (n--) {
        s->xfer(s->opaque, addr >> 8 * n);
    }
}

static inline void k2g_qspi_dummy(K2gQspiCore *s, unsigned clocks)
{
    for (unsigned i = 0; i < (clocks + 7) / 8; i++) {
        s->xfer(s->opaque, 0);
    }
}

static inline void k2g_qspi_begin_read(K2gQspiCore *s, uint32_t addr)
{
    uint32_t rd = s->regs[K2G_QSPI_RD / 4];

    s->select(s->opaque, true);
    s->xfer(s->opaque, rd);
    k2g_qspi_addr(s, addr, (s->regs[K2G_QSPI_SIZE / 4] & 0xf) + 1);
    if (rd >> 20 & 1) {
        s->xfer(s->opaque, s->regs[K2G_QSPI_MODE / 4]);
    }
    k2g_qspi_dummy(s, rd >> 24 & 0x1f);
}

/* Program up to a page, as the controller does by itself: write enable, the
 * data, then status reads until the flash is ready */
static inline void k2g_qspi_program(K2gQspiCore *s, uint32_t addr,
                                    const uint8_t *data, uint32_t len)
{
    uint32_t wr = s->regs[K2G_QSPI_WR / 4];
    uint32_t end = s->regs[K2G_QSPI_COMPLETION / 4];

    k2g_qspi_pause(s);
    if (!(wr >> 8 & 1)) {
        s->select(s->opaque, true);
        s->xfer(s->opaque, 0x06);
        s->select(s->opaque, false);
    }
    s->select(s->opaque, true);
    s->xfer(s->opaque, wr);
    k2g_qspi_addr(s, addr, (s->regs[K2G_QSPI_SIZE / 4] & 0xf) + 1);
    k2g_qspi_dummy(s, wr >> 24 & 0x1f);
    for (uint32_t i = 0; i < len; i++) {
        s->xfer(s->opaque, data[i]);
    }
    s->select(s->opaque, false);
    if (!(end >> 14 & 1)) {
        s->select(s->opaque, true);
        s->xfer(s->opaque, end);
        for (unsigned i = 0; i < 1000; i++) {
            if ((s->xfer(s->opaque, 0) >> (end >> 8 & 7) & 1) ==
                (end >> 13 & 1)) {
                break;
            }
        }
        s->select(s->opaque, false);
    }
}

static inline void k2g_qspi_command(K2gQspiCore *s, uint32_t cmd)
{
    uint8_t in[8] = {0};
    uint32_t *r = s->regs;

    k2g_qspi_pause(s);
    s->select(s->opaque, true);
    s->xfer(s->opaque, cmd >> 24);
    if (cmd >> 19 & 1) {
        k2g_qspi_addr(s, r[K2G_QSPI_CMD_ADDR / 4], (cmd >> 16 & 3) + 1);
    }
    if (cmd >> 18 & 1) {
        s->xfer(s->opaque, r[K2G_QSPI_MODE / 4]);
    }
    k2g_qspi_dummy(s, cmd >> 7 & 0x1f);
    if (cmd >> 15 & 1) {
        for (unsigned i = 0; i <= (cmd >> 12 & 7); i++) {
            s->xfer(s->opaque, r[(K2G_QSPI_CMD_WR + i) / 4] >> 8 * (i & 3));
        }
    }
    if (cmd >> 23 & 1) {
        for (unsigned i = 0; i <= (cmd >> 20 & 7); i++) {
            in[i] = s->xfer(s->opaque, 0);
        }
        for (unsigned i = 0; i < 2; i++) {
            r[K2G_QSPI_CMD_RD / 4 + i] = in[4 * i] | in[4 * i + 1] << 8 |
                in[4 * i + 2] << 16 | (uint32_t)in[4 * i + 3] << 24;
        }
    }
    s->select(s->opaque, false);
}

static inline void k2g_qspi_finish(K2gQspiCore *s, K2gQspiInd *op)
{
    op->done = op->done < 3 ? op->done + 1 : 3;
    k2g_qspi_event(s, 1u << 2);
}

static inline uint32_t k2g_qspi_read(const K2gQspiCore *s, uint32_t off)
{
    const K2gQspiInd *op = off == K2G_QSPI_IND_RD ? &s->rd : &s->wr;
    uint32_t part = s->regs[K2G_QSPI_PART / 4] & 0xff, words;

    switch (off) {
    case K2G_QSPI_CONFIG:
        return s->regs[0] | 1u << 31;   /* always idle */
    case K2G_QSPI_FILL:
        words = s->rd.left / 4 + (s->rd.left % 4 != 0);
        return words < part ? words : part;
    case K2G_QSPI_IND_RD: case K2G_QSPI_IND_WR:
        return op->done << 6 | (op->done ? 1u << 5 : 0) |
               (op->left ? 1u << 2 : 0);
    }
    return off < K2G_QSPI_REGS ? s->regs[off / 4] : 0;
}

static inline void k2g_qspi_write(K2gQspiCore *s, uint32_t off, uint32_t val)
{
    K2gQspiInd *op = off == K2G_QSPI_IND_RD ? &s->rd : &s->wr;

    switch (off) {
    case K2G_QSPI_FILL: case K2G_QSPI_ID:
    case K2G_QSPI_CMD_RD: case K2G_QSPI_CMD_RD + 4:
        return;
    case K2G_QSPI_IRQ:
        s->regs[off / 4] &= ~val;
        return;
    case K2G_QSPI_IND_RD: case K2G_QSPI_IND_WR:
        if (val & 1u << 5 && op->done) {
            op->done--;
        }
        if (val & 2) {                  /* cancel */
            if (op == &s->rd) {
                k2g_qspi_pause(s);
            } else {
                s->page_len = 0;
            }
            op->left = 0;
        }
        if (val & 1) {
            if (op->left) {             /* no second one is queued */
                k2g_qspi_event(s, 1u << 3);
                return;
            }
            /* the start address and the count sit 8 and 12 further on */
            op->addr = s->regs[off / 4 + 2];
            op->left = s->regs[off / 4 + 3];
            if (!op->left) {
                k2g_qspi_finish(s, op);
            }
        }
        return;
    case K2G_QSPI_CMD:
        s->regs[off / 4] = val & ~3u;   /* done before it can be polled */
        if (val & 1) {
            k2g_qspi_command(s, val);
        }
        return;
    }
    if (off < K2G_QSPI_REGS) {
        s->regs[off / 4] = val;
    }
}

/* An access at off in the data window falls in the 16 bytes that lead to
 * the SRAM. The register takes a bus address; the window is 64 MB. */
static inline bool k2g_qspi_triggers(const K2gQspiCore *s, uint32_t off)
{
    return ((off - s->regs[K2G_QSPI_TRIGGER / 4]) & 0x3ffffff) < 16;
}

static inline uint32_t k2g_qspi_direct(const K2gQspiCore *s, uint32_t off)
{
    return s->regs[0] >> 16 & 1 ? off + s->regs[K2G_QSPI_REMAP / 4] : off;
}

static inline uint32_t k2g_qspi_data_read(K2gQspiCore *s, uint32_t off,
                                          unsigned size)
{
    uint32_t v = 0;

    if (s->rd.left && k2g_qspi_triggers(s, off)) {
        if (!s->reading) {
            k2g_qspi_begin_read(s, s->rd.addr);
            s->reading = true;
        }
        for (unsigned i = 0; i < size && s->rd.left; i++) {
            v |= (uint32_t)s->xfer(s->opaque, 0) << 8 * i;
            s->rd.addr++;
            if (--s->rd.left == 0) {
                k2g_qspi_pause(s);
                k2g_qspi_finish(s, &s->rd);
            }
        }
    } else if (s->regs[0] >> 7 & 1) {
        k2g_qspi_pause(s);
        k2g_qspi_begin_read(s, k2g_qspi_direct(s, off));
        for (unsigned i = 0; i < size; i++) {
            v |= (uint32_t)s->xfer(s->opaque, 0) << 8 * i;
        }
        s->select(s->opaque, false);
    }
    return v;
}

static inline void k2g_qspi_data_write(K2gQspiCore *s, uint32_t off,
                                       uint32_t val, unsigned size)
{
    uint32_t page = s->regs[K2G_QSPI_SIZE / 4] >> 4 & 0xfff;

    if (s->wr.left && k2g_qspi_triggers(s, off)) {
        for (unsigned i = 0; i < size && s->wr.left; i++) {
            s->page[s->page_len++] = val >> 8 * i;
            s->wr.left--;
            if (!s->wr.left || (page && (s->wr.addr + s->page_len) % page == 0)
                || s->page_len == sizeof(s->page)) {
                k2g_qspi_program(s, s->wr.addr, s->page, s->page_len);
                s->wr.addr += s->page_len;
                s->page_len = 0;
            }
        }
        if (!s->wr.left) {
            k2g_qspi_finish(s, &s->wr);
        }
    } else if (s->regs[0] >> 7 & 1) {
        uint8_t b[4] = { val, val >> 8, val >> 16, val >> 24 };

        k2g_qspi_program(s, k2g_qspi_direct(s, off), b, size);
    }
}

#endif

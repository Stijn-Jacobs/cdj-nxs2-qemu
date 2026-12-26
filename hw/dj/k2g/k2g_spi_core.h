/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G SPI controller (SPRUHY8I 11.16) as a master, registers only.
 *
 * A word is on the wire and back before the write that sends it returns, so
 * the transmit buffer is never full. Received words queue two deep, in
 * SPIBUF and in the RXBUF behind it, and a third overruns. rx_req and tx_req
 * are the DMA requests that have come up; whoever serves them clears them.
 */
#ifndef K2G_SPI_CORE_H
#define K2G_SPI_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_SPI_ENABLE      (1u << 24)  /* SPIGCR1 */
#define K2G_SPI_LOOPBACK    (1u << 16)
#define K2G_SPI_DMAREQEN    (1u << 16)  /* SPIINT0 */
#define K2G_SPI_TXINT       (1u << 9)   /* SPIFLG, SPIINT0 and SPILVL */
#define K2G_SPI_RXINT       (1u << 8)
#define K2G_SPI_OVRNINT     (1u << 6)

typedef struct K2gSpiCore {
    uint32_t gcr0, gcr1, int0, lvl, flg, pc0, dat0, dat1, delay, def, fmt[4];
    uint16_t buf, rxbuf;
    bool buf_full, rxbuf_full;
    bool rx_req, tx_req;
    uint8_t cs;                         /* the chip select pins */

    /* the slave: a word out, its answer back */
    uint32_t (*xfer)(void *opaque, uint32_t word, unsigned bits);
    /* the chip selects are about to change to cs */
    void (*select)(void *opaque, uint8_t cs);
    void *opaque;
} K2gSpiCore;

static inline void k2g_spi_drop(K2gSpiCore *s)
{
    s->flg = 0;
    s->dat0 = s->dat1 = 0;
    s->buf = s->rxbuf = 0;
    s->buf_full = s->rxbuf_full = false;
    s->rx_req = s->tx_req = false;
}

static inline void k2g_spi_reset(K2gSpiCore *s)
{
    s->gcr0 = s->gcr1 = s->int0 = s->lvl = s->pc0 = s->delay = 0;
    s->def = 1;
    memset(s->fmt, 0, sizeof(s->fmt));
    s->cs = 1;
    k2g_spi_drop(s);
}

static inline bool k2g_spi_dma(const K2gSpiCore *s)
{
    return s->gcr1 & K2G_SPI_ENABLE && s->int0 & K2G_SPI_DMAREQEN;
}

/* Interrupt line 0 or 1 */
static inline bool k2g_spi_line(const K2gSpiCore *s, unsigned line)
{
    uint32_t on = s->flg & s->int0 & 0x350;

    return on & (line ? s->lvl : ~s->lvl);
}

/* SPIBUF was read, or its flag cleared: the word behind it moves up. */
static inline void k2g_spi_next(K2gSpiCore *s)
{
    s->flg &= ~K2G_SPI_RXINT;
    s->buf_full = false;
    if (s->rxbuf_full) {
        s->buf = s->rxbuf;
        s->buf_full = true;
        s->rxbuf_full = false;
        s->flg |= K2G_SPI_RXINT;
        s->rx_req = k2g_spi_dma(s);
    }
}

static inline void k2g_spi_select(K2gSpiCore *s, uint8_t cs)
{
    if (cs != s->cs) {
        s->cs = cs;
        if (s->select) {
            s->select(s->opaque, cs);
        }
    }
}

static inline void k2g_spi_send(K2gSpiCore *s, uint32_t word)
{
    unsigned bits = s->fmt[s->dat1 >> 24 & 3] & 0x1f;
    uint32_t mask = bits && bits < 16 ? (1u << bits) - 1 : 0xffff, in = 0;

    if (!(s->gcr1 & K2G_SPI_ENABLE)) {
        return;
    }
    word &= mask;
    if (s->gcr1 & K2G_SPI_LOOPBACK) {
        in = word;
    } else {
        k2g_spi_select(s, s->dat1 >> 16);
        if (s->xfer) {
            in = s->xfer(s->opaque, word, bits) & mask;
        }
        if (!(s->dat1 >> 28 & 1)) {     /* CSHOLD */
            k2g_spi_select(s, s->def);
        }
    }
    s->flg |= K2G_SPI_TXINT;
    s->tx_req = k2g_spi_dma(s);
    if (!s->buf_full) {
        s->buf = in;
        s->buf_full = true;
        s->flg |= K2G_SPI_RXINT;
        s->rx_req = k2g_spi_dma(s);
    } else {
        if (s->rxbuf_full) {
            s->flg |= K2G_SPI_OVRNINT;
        }
        s->rxbuf = in;
        s->rxbuf_full = true;
    }
}

static inline uint32_t k2g_spi_vector(const K2gSpiCore *s, unsigned line)
{
    uint32_t on = s->flg & s->int0 & (line ? s->lvl : ~s->lvl);

    return on & K2G_SPI_OVRNINT ? 0x13 << 1 :
           on & K2G_SPI_RXINT ? 0x12 << 1 :
           on & K2G_SPI_TXINT ? 0x14 << 1 : 0;
}

static inline uint32_t k2g_spi_read(K2gSpiCore *s, uint32_t off)
{
    uint32_t v;

    switch (off) {
    case 0x00: return s->gcr0;
    case 0x04: return s->gcr1;
    case 0x08: return s->int0;
    case 0x0c: return s->lvl;
    case 0x10: return s->flg;
    case 0x14: return s->pc0;
    case 0x38: return s->dat0;
    case 0x3c: return s->dat1;
    case 0x40: case 0x44:
        v = s->buf | (s->buf_full ? 0 : 1u << 31) |
            (s->flg & K2G_SPI_OVRNINT ? 1u << 30 : 0);
        if (off == 0x40) {
            k2g_spi_next(s);            /* SPIEMU leaves it alone */
        }
        return v;
    case 0x48: return s->delay;
    case 0x4c: return s->def;
    case 0x50: case 0x54: case 0x58: case 0x5c:
        return s->fmt[(off - 0x50) / 4];
    case 0x60: case 0x64:
        v = k2g_spi_vector(s, off == 0x64);
        if (v == 0x13 << 1) {
            s->flg &= ~K2G_SPI_OVRNINT;
        } else if (v == 0x12 << 1) {
            s->flg &= ~K2G_SPI_RXINT;
        }
        return v;
    case 0x1fc: return 0x4a050300;
    }
    return 0;
}

static inline void k2g_spi_write(K2gSpiCore *s, uint32_t off, uint32_t val)
{
    bool dma = k2g_spi_dma(s);

    switch (off) {
    case 0x00:
        if (!(val & 1)) {               /* held in reset */
            k2g_spi_reset(s);
        }
        s->gcr0 = val & 1;
        return;
    case 0x04:
        s->gcr1 = val & 0x01010103;
        if (!(val & K2G_SPI_ENABLE)) {
            k2g_spi_drop(s);
        }
        break;
    case 0x08: s->int0 = val & 0x00010350; break;
    case 0x0c: s->lvl = val & 0x350; break;
    case 0x10:
        if (val & s->flg & K2G_SPI_RXINT) {
            k2g_spi_next(s);            /* the word is ignored */
        }
        s->flg &= ~(val & K2G_SPI_OVRNINT);
        break;
    case 0x14: s->pc0 = val; break;
    case 0x38:
        s->flg &= ~K2G_SPI_TXINT;
        s->dat0 = val & 0xffff;
        k2g_spi_send(s, s->dat0);
        break;
    case 0x3c:
        s->flg &= ~K2G_SPI_TXINT;
        s->dat1 = val & 0x17ffffff;
        k2g_spi_send(s, val & 0xffff);
        break;
    case 0x48: s->delay = val; break;
    case 0x4c: s->def = val & 0xff; break;
    case 0x50: case 0x54: case 0x58: case 0x5c:
        s->fmt[(off - 0x50) / 4] = val;
        break;
    }
    if (!dma && k2g_spi_dma(s)) {       /* the transmitter is empty */
        s->tx_req = true;
        s->rx_req = s->buf_full;
    }
}

/*
 * A write of one or two bytes, as the DMA makes them for short words. The
 * rest of the register stays: a word sent this way goes with the chip select
 * and format written before it (11.16, at the WDELAY period). Only the data
 * half sends.
 */
static inline void k2g_spi_write_part(K2gSpiCore *s, uint32_t off,
                                      uint32_t val, unsigned size)
{
    uint32_t reg = off & ~3u, shift = 8 * (off & 3);
    uint32_t mask = (size < 4 ? (1u << 8 * size) - 1 : ~0u) << shift;

    if (reg == 0x40 || reg == 0x44 || reg >= 0x60) {
        return;                         /* read only, and a read counts */
    }
    val = val << shift & mask;
    if (reg == 0x3c) {
        val |= s->dat1 & ~mask;
        if (!(mask & 0xffff)) {
            s->dat1 = val & 0x17ffffff;
            return;
        }
    } else if (reg == 0x38) {
        if (!(mask & 0xffff)) {
            return;
        }
        val |= s->dat0 & ~mask;
    } else if (reg != 0x10) {           /* flags: a 0 leaves them alone */
        val |= k2g_spi_read(s, reg) & ~mask;
    }
    k2g_spi_write(s, reg, val);
}

#endif

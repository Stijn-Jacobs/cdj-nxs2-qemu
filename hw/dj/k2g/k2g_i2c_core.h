/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G I2C controller (SPRUHY8I 11.8) as a master, registers only: 7-bit
 * addresses, no loopback, no free data format. The bus takes no time.
 */
#ifndef K2G_I2C_CORE_H
#define K2G_I2C_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum { K2G_I2C_AL = 1 << 0, K2G_I2C_NACK = 1 << 1, K2G_I2C_ARDY = 1 << 2,
       K2G_I2C_RRDY = 1 << 3, K2G_I2C_XRDY = 1 << 4, K2G_I2C_SCD = 1 << 5,
       K2G_I2C_XSMT = 1 << 10, K2G_I2C_BB = 1 << 12 };     /* ICSTR */
enum { K2G_I2C_IRS = 1 << 5, K2G_I2C_RM = 1 << 7, K2G_I2C_TRX = 1 << 9,
       K2G_I2C_MST = 1 << 10, K2G_I2C_STP = 1 << 11,
       K2G_I2C_STT = 1 << 13 };                             /* ICMDR */

typedef struct K2gI2cBus {
    bool (*start)(void *opaque, uint8_t addr, bool read);   /* acknowledged? */
    bool (*send)(void *opaque, uint8_t byte);               /* acknowledged? */
    uint8_t (*recv)(void *opaque);
    void (*stop)(void *opaque);
    void *opaque;
} K2gI2cBus;

typedef struct K2gI2cCore {
    uint32_t oar, imr, str, clkl, clkh, cnt, drr, sar, dxr, mdr, emdr, psc;
    uint32_t left;          /* words still to go */
    bool active;            /* a slave has answered its address */
    bool loaded;            /* ICDXR was written before the start */
    K2gI2cBus bus;
} K2gI2cCore;

/* What clearing ICMDR.IRS does */
static inline void k2g_i2c_quiet(K2gI2cCore *s)
{
    if (s->str & K2G_I2C_BB) {
        s->bus.stop(s->bus.opaque);
    }
    s->str = K2G_I2C_XSMT | K2G_I2C_XRDY;
    s->active = s->loaded = false;
    s->left = 0;
}

static inline void k2g_i2c_reset(K2gI2cCore *s)
{
    k2g_i2c_quiet(s);
    s->oar = s->imr = s->clkl = s->clkh = s->cnt = s->drr = s->sar = 0;
    s->dxr = s->mdr = s->psc = 0;
    s->emdr = 1;
}

static inline bool k2g_i2c_irq(const K2gI2cCore *s)
{
    return s->str & s->imr & 0x3f;
}

static inline void k2g_i2c_stop(K2gI2cCore *s)
{
    if (s->str & K2G_I2C_BB) {
        s->bus.stop(s->bus.opaque);
    }
    s->str = (s->str & ~K2G_I2C_BB) | K2G_I2C_SCD;
    s->mdr &= ~(K2G_I2C_STP | K2G_I2C_MST);
    s->active = false;
}

/* The count ran out: a STOP if one was asked for, else wait for software */
static inline void k2g_i2c_end(K2gI2cCore *s)
{
    if (s->mdr & K2G_I2C_STP) {
        k2g_i2c_stop(s);
    } else {
        s->str |= K2G_I2C_ARDY;
    }
}

static inline void k2g_i2c_receive(K2gI2cCore *s)
{
    s->drr = s->bus.recv(s->bus.opaque);
    s->str |= K2G_I2C_RRDY;
    if (!(s->mdr & K2G_I2C_RM) && --s->left == 0) {
        k2g_i2c_end(s);
    }
}

static inline void k2g_i2c_transmit(K2gI2cCore *s)
{
    s->loaded = false;
    if (!s->bus.send(s->bus.opaque, s->dxr)) {
        s->str |= K2G_I2C_NACK;
    }
    s->str |= K2G_I2C_XRDY;
    if (!(s->mdr & K2G_I2C_RM) && --s->left == 0) {
        k2g_i2c_end(s);
    }
}

static inline void k2g_i2c_start(K2gI2cCore *s)
{
    bool read = !(s->mdr & K2G_I2C_TRX);

    s->mdr &= ~K2G_I2C_STT;
    s->str = (s->str & ~(K2G_I2C_ARDY | K2G_I2C_NACK)) | K2G_I2C_BB;
    s->left = s->cnt ? s->cnt : 65536;
    s->active = s->bus.start(s->bus.opaque, s->sar & 0x7f, read);
    if (!s->active) {
        s->str |= K2G_I2C_NACK;
        if (s->mdr & K2G_I2C_STP) {
            k2g_i2c_stop(s);
        }
    } else if (read) {
        k2g_i2c_receive(s);
    } else if (s->loaded) {
        k2g_i2c_transmit(s);
    } else {
        /*
         * It asks for the first byte, also when software has cleared the flag
         * before. The manual does not say so; the RMX-IGNITE's driver
         * (0x8011b0fc) writes all of ICSTR back to clear SCD, then starts and
         * waits for this.
         */
        s->str |= K2G_I2C_XRDY;
    }
}

static inline uint32_t k2g_i2c_read(K2gI2cCore *s, uint32_t off)
{
    switch (off) {
    case 0x00: return s->oar;
    case 0x04: return s->imr;
    case 0x08: return s->str;
    case 0x0c: return s->clkl;
    case 0x10: return s->clkh;
    case 0x14: return s->cnt;
    case 0x18:
        s->str &= ~K2G_I2C_RRDY;
        if (s->active && !(s->mdr & K2G_I2C_TRX) &&
            (s->left || s->mdr & K2G_I2C_RM)) {
            uint32_t v = s->drr;

            k2g_i2c_receive(s);
            return v;
        }
        return s->drr;
    case 0x1c: return s->sar;
    case 0x20: return s->dxr;
    case 0x24: return s->mdr;
    case 0x28:                          /* ICIVR: the lowest flag, cleared */
        for (unsigned i = 0; i < 6; i++) {
            if (s->str & s->imr & 1u << i) {
                s->str &= ~(1u << i);
                return i + 1;
            }
        }
        return 0;
    case 0x2c: return s->emdr;
    case 0x30: return s->psc;
    case 0x34: return 0x4415;
    case 0x38: return 0x2206;
    }
    return 0;
}

static inline void k2g_i2c_write(K2gI2cCore *s, uint32_t off, uint32_t val)
{
    switch (off) {
    case 0x00: s->oar = val & 0x3ff; break;
    case 0x04: s->imr = val & 0x7f; break;
    case 0x08: s->str &= ~(val & 0x703f); break;
    case 0x0c: s->clkl = val & 0xffff; break;
    case 0x10: s->clkh = val & 0xffff; break;
    case 0x14: s->cnt = val & 0xffff; break;
    case 0x1c: s->sar = val & 0x3ff; break;
    case 0x20:
        s->dxr = val & 0xff;
        s->loaded = true;
        s->str &= ~K2G_I2C_XRDY;
        if (s->active && s->mdr & K2G_I2C_TRX &&
            (s->left || s->mdr & K2G_I2C_RM)) {
            k2g_i2c_transmit(s);
        } else if (s->str & K2G_I2C_BB) {
            /* nobody listens: the byte is lost, the register free */
            s->loaded = false;
            s->str |= K2G_I2C_XRDY;
        }
        break;
    case 0x24:
        s->mdr = val & 0xefff;
        if (!(val & K2G_I2C_IRS)) {
            k2g_i2c_quiet(s);
        } else if (val & K2G_I2C_MST && val & K2G_I2C_STT) {
            k2g_i2c_start(s);
        } else if (val & K2G_I2C_STP && s->str & K2G_I2C_BB &&
                   (!s->active || !s->left || val & K2G_I2C_RM)) {
            k2g_i2c_stop(s);
        }
        break;
    case 0x2c: s->emdr = val & 3; break;
    case 0x30: s->psc = val & 0xff; break;
    }
}

#endif

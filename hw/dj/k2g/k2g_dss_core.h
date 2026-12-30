/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G display controller (SPRUHY8I, "Display Subsystem"), registers only:
 * one video pipeline that fetches a picture from memory, through the overlay,
 * to one video port. Offsets are from 0x02540000.
 *
 * Here are what a board needs to show a picture and to keep its time by it:
 * the soft reset, the picture's address and size, the video port's enable, its
 * go bit, which hands the new address over at the next frame, and the vertical
 * sync interrupt. The scaler, colour conversion, the overlay's position and
 * colours, the write path and the FIFO levels are registers without effect.
 */
#ifndef K2G_DSS_CORE_H
#define K2G_DSS_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_DSS_SIZE    0x20000
enum { K2G_DSS_SYSCONFIG = 0x10004, K2G_DSS_SYSSTATUS = 0x10008,
       K2G_DSS_IRQ_RAW = 0x10024, K2G_DSS_IRQ = 0x10028,
       K2G_DSS_IRQ_SET = 0x1002c, K2G_DSS_IRQ_CLR = 0x10030,
       K2G_DSS_VID_ATTR = 0x17020, K2G_DSS_VID_BA = 0x17028,
       K2G_DSS_VID_PICTURE = 0x1720c, K2G_DSS_VID_ROW_INC = 0x1721c,
       K2G_DSS_VP_CONTROL = 0x1ac04, K2G_DSS_VP_IRQ_ENABLE = 0x1ac3c,
       K2G_DSS_VP_IRQ = 0x1ac40, K2G_DSS_VP_SCREEN = 0x1ac50 };

#define K2G_DSS_GO      (1u << 5)
#define K2G_DSS_VSYNC   (1u << 1)
#define K2G_DSS_RGB565  3               /* VID_ATTR's format field */

typedef struct K2gDssCore {
    uint32_t regs[K2G_DSS_SIZE / 4];
    uint32_t base;                      /* the picture on the screen */
} K2gDssCore;

static inline void k2g_dss_reset(K2gDssCore *s)
{
    memset(s, 0, sizeof(*s));
    s->regs[K2G_DSS_SYSSTATUS / 4] = 1;
    s->regs[K2G_DSS_VID_ROW_INC / 4] = 1;
}

static inline bool k2g_dss_on(const K2gDssCore *s)
{
    return s->regs[K2G_DSS_VP_CONTROL / 4] & 1;
}

static inline bool k2g_dss_irq(const K2gDssCore *s)
{
    return s->regs[K2G_DSS_IRQ_SET / 4] &&
           (s->regs[K2G_DSS_VP_IRQ / 4] & s->regs[K2G_DSS_VP_IRQ_ENABLE / 4]);
}

/* A frame begins */
static inline void k2g_dss_vsync(K2gDssCore *s)
{
    if (!k2g_dss_on(s)) {
        return;
    }
    if (s->regs[K2G_DSS_VP_CONTROL / 4] & K2G_DSS_GO) {
        s->regs[K2G_DSS_VP_CONTROL / 4] &= ~K2G_DSS_GO;
        s->base = s->regs[K2G_DSS_VID_BA / 4];
    }
    s->regs[K2G_DSS_VP_IRQ / 4] |= K2G_DSS_VSYNC;
}

static inline uint32_t k2g_dss_read(const K2gDssCore *s, uint32_t off)
{
    if (off == K2G_DSS_IRQ_RAW || off == K2G_DSS_IRQ) {
        /* one port, so what the ports report is in its own register */
        return k2g_dss_irq(s) ? s->regs[K2G_DSS_IRQ_SET / 4] : 0;
    }
    if (off == K2G_DSS_IRQ_CLR) {
        off = K2G_DSS_IRQ_SET;
    }
    return off < K2G_DSS_SIZE ? s->regs[off / 4] : 0;
}

static inline void k2g_dss_write(K2gDssCore *s, uint32_t off, uint32_t val)
{
    switch (off) {
    case K2G_DSS_SYSSTATUS: case K2G_DSS_IRQ_RAW: case K2G_DSS_IRQ:
        return;
    case K2G_DSS_SYSCONFIG:
        if (val & 2) {                  /* soft reset, over at once */
            k2g_dss_reset(s);
        }
        s->regs[off / 4] = val & ~2u;
        return;
    case K2G_DSS_IRQ_SET:
        s->regs[off / 4] |= val;
        return;
    case K2G_DSS_IRQ_CLR:
        s->regs[K2G_DSS_IRQ_SET / 4] &= ~val;
        return;
    case K2G_DSS_VP_IRQ:
        s->regs[off / 4] &= ~val;
        return;
    }
    if (off < K2G_DSS_SIZE) {
        s->regs[off / 4] = val;
    }
}

#endif

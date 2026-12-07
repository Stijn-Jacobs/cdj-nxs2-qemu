/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx pixel pipeline (PXP), the operations a 2D GUI library hands
 * it: the output rectangle filled from the process surface (PS) or its
 * background colour, with PS scaling, and the alpha surface (AS) blended
 * over it with its embedded, overriding or multiplied alpha. An operation
 * runs whole when CTRL.ENABLE is set; STAT.IRQ then reports it done.
 * Rotation, flips, colour keys, CSC/YUV input, the LUT and the NEXT command
 * queue are not modelled and are logged when asked for.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "hw/core/sysbus.h"
#include "system/address-spaces.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtPxp, IMXRT_PXP)

enum {
    CTRL = 0x000, STAT = 0x010, OUT_CTRL = 0x020, OUT_BUF = 0x030,
    OUT_PITCH = 0x050, OUT_LRC = 0x060, OUT_PS_ULC = 0x070,
    OUT_PS_LRC = 0x080, OUT_AS_ULC = 0x090, OUT_AS_LRC = 0x0A0,
    PS_CTRL = 0x0B0, PS_BUF = 0x0C0, PS_PITCH = 0x0F0,
    PS_BACKGROUND = 0x100, PS_SCALE = 0x110, PS_OFFSET = 0x120,
    AS_CTRL = 0x150, AS_BUF = 0x160, AS_PITCH = 0x170, NEXT = 0x400,
};

#define CTRL_ENABLE     (1u << 0)
#define CTRL_IRQ_ENABLE (1u << 1)
#define CTRL_SFTRST     (1u << 31)
#define CTRL_CLKGATE    (1u << 30)
#define CTRL_GEOMETRY   0x00000F00u     /* ROTATE, HFLIP, VFLIP */
#define STAT_IRQ        (1u << 0)

/* Pixel formats, as OUT_CTRL, PS_CTRL and AS_CTRL number them. */
enum {
    F_ARGB8888 = 0x0, F_RGB888 = 0x4, F_RGB888P = 0x5, F_ARGB1555 = 0x8,
    F_ARGB4444 = 0x9, F_RGB555 = 0xC, F_RGB444 = 0xD, F_RGB565 = 0xE,
    F_Y8 = 0x14,
};

struct ImxrtPxp {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq;
    uint32_t regs[0x4000 / 4];
};

static unsigned bytes_per_pixel(unsigned fmt)
{
    switch (fmt) {
    case F_ARGB8888: case F_RGB888: return 4;
    case F_RGB888P:                 return 3;
    case F_ARGB1555: case F_ARGB4444: case F_RGB555: case F_RGB444:
    case F_RGB565:                  return 2;
    case F_Y8:                      return 1;
    }
    return 0;
}

static unsigned expand(unsigned v, unsigned bits)
{
    return (v << (8 - bits)) | (v >> (2 * bits - 8));
}

/* A pixel of the given format as ARGB8888. */
static uint32_t to_argb(const uint8_t *p, unsigned fmt)
{
    uint32_t v = p[0] | p[1] << 8;

    switch (fmt) {
    case F_ARGB8888: return ldl_le_p(p);
    case F_RGB888:   return ldl_le_p(p) | 0xFF000000u;
    case F_RGB888P:  return 0xFF000000u | p[2] << 16 | p[1] << 8 | p[0];
    case F_ARGB1555:
        return (v & 0x8000 ? 0xFF000000u : 0) | expand(v >> 10 & 31, 5) << 16 |
               expand(v >> 5 & 31, 5) << 8 | expand(v & 31, 5);
    case F_ARGB4444:
        return expand(v >> 12, 4) << 24 | expand(v >> 8 & 15, 4) << 16 |
               expand(v >> 4 & 15, 4) << 8 | expand(v & 15, 4);
    case F_RGB555:
        return 0xFF000000u | expand(v >> 10 & 31, 5) << 16 |
               expand(v >> 5 & 31, 5) << 8 | expand(v & 31, 5);
    case F_RGB444:
        return 0xFF000000u | expand(v >> 8 & 15, 4) << 16 |
               expand(v >> 4 & 15, 4) << 8 | expand(v & 15, 4);
    case F_RGB565:
        return 0xFF000000u | expand(v >> 11, 5) << 16 |
               expand(v >> 5 & 63, 6) << 8 | expand(v & 31, 5);
    case F_Y8:
        return 0xFF000000u | p[0] * 0x010101u;
    }
    return 0;
}

static void from_argb(uint8_t *p, uint32_t c, unsigned fmt)
{
    unsigned a = c >> 24, r = c >> 16 & 0xFF, g = c >> 8 & 0xFF, b = c & 0xFF;
    uint16_t v;

    switch (fmt) {
    case F_ARGB8888:
    case F_RGB888:
        stl_le_p(p, c);
        return;
    case F_RGB888P:
        p[0] = b; p[1] = g; p[2] = r;
        return;
    case F_ARGB1555: v = (a >> 7) << 15 | (r >> 3) << 10 | (g >> 3) << 5 | b >> 3; break;
    case F_ARGB4444: v = (a >> 4) << 12 | (r >> 4) << 8 | (g >> 4) << 4 | b >> 4; break;
    case F_RGB555:   v = (r >> 3) << 10 | (g >> 3) << 5 | b >> 3; break;
    case F_RGB444:   v = (r >> 4) << 8 | (g >> 4) << 4 | b >> 4; break;
    case F_RGB565:   v = (r >> 3) << 11 | (g >> 2) << 5 | b >> 3; break;
    case F_Y8:
        p[0] = (r * 77 + g * 150 + b * 29) >> 8;
        return;
    default:
        return;
    }
    stw_le_p(p, v);
}

static bool in_rect(uint32_t ulc, uint32_t lrc, unsigned x, unsigned y)
{
    return x >= (ulc >> 16 & 0x3FFF) && x <= (lrc >> 16 & 0x3FFF) &&
           y >= (ulc & 0x3FFF) && y <= (lrc & 0x3FFF);
}

/* Whether a surface's rectangle is on: its upper-left corner is not past
 * its lower-right one. */
static bool rect_on(uint32_t ulc, uint32_t lrc)
{
    return in_rect(ulc, lrc, ulc >> 16 & 0x3FFF, ulc & 0x3FFF);
}

/* Reads row y of a surface into a host buffer. */
static void read_row(uint32_t base, uint32_t pitch, unsigned y, uint8_t *buf,
                     unsigned len)
{
    address_space_read(&address_space_memory, base + y * pitch,
                       MEMTXATTRS_UNSPECIFIED, buf, len);
}

static uint32_t blend(uint32_t src, uint32_t dst, unsigned a)
{
    uint32_t out = 0xFF000000u;

    for (int sh = 0; sh < 24; sh += 8) {
        unsigned s = src >> sh & 0xFF, d = dst >> sh & 0xFF;

        out |= ((s * a + d * (255 - a) + 127) / 255) << sh;
    }
    return out;
}

static void pxp_run(ImxrtPxp *s)
{
    uint32_t *r = s->regs;
    unsigned out_fmt = r[OUT_CTRL / 4] & 0x1F;
    unsigned ps_fmt = r[PS_CTRL / 4] & 0x1F;
    unsigned as_ctrl = r[AS_CTRL / 4], as_fmt = as_ctrl >> 4 & 0xF;
    unsigned as_mode = as_ctrl >> 1 & 3, as_alpha = as_ctrl >> 8 & 0xFF;
    unsigned w = (r[OUT_LRC / 4] >> 16 & 0x3FFF) + 1;
    unsigned h = (r[OUT_LRC / 4] & 0x3FFF) + 1;
    unsigned obpp = bytes_per_pixel(out_fmt), pbpp = bytes_per_pixel(ps_fmt);
    unsigned abpp = bytes_per_pixel(as_fmt);
    uint32_t ps_ulc = r[OUT_PS_ULC / 4], ps_lrc = r[OUT_PS_LRC / 4];
    uint32_t as_ulc = r[OUT_AS_ULC / 4], as_lrc = r[OUT_AS_LRC / 4];
    unsigned xscale = r[PS_SCALE / 4] & 0x7FFF;
    unsigned yscale = r[PS_SCALE / 4] >> 16 & 0x7FFF;
    unsigned xoff = r[PS_OFFSET / 4] & 0xFFF, yoff = r[PS_OFFSET / 4] >> 16 & 0xFFF;
    uint32_t bg = r[PS_BACKGROUND / 4] | 0xFF000000u;
    g_autofree uint8_t *out = g_malloc(w * MAX(obpp, 1));
    g_autofree uint8_t *ps = NULL, *as = NULL;
    unsigned ps_w = 0, as_w = 0;

    if (r[CTRL / 4] & CTRL_GEOMETRY)
        qemu_log_mask(LOG_UNIMP, "imxrt.pxp: rotation/flip 0x%x\n",
                      r[CTRL / 4] & CTRL_GEOMETRY);
    if (!obpp) {
        qemu_log_mask(LOG_UNIMP, "imxrt.pxp: output format 0x%x\n", out_fmt);
        return;
    }
    if (!xscale)
        xscale = 0x1000;
    if (!yscale)
        yscale = 0x1000;
    if (pbpp && rect_on(ps_ulc, ps_lrc)) {
        ps_w = xoff + (((ps_lrc >> 16 & 0x3FFF) - (ps_ulc >> 16 & 0x3FFF) + 1) *
                       xscale >> 12) + 1;
        ps = g_malloc(ps_w * pbpp);
    } else if (rect_on(ps_ulc, ps_lrc)) {
        qemu_log_mask(LOG_UNIMP, "imxrt.pxp: PS format 0x%x\n", ps_fmt);
    }
    if (abpp && rect_on(as_ulc, as_lrc)) {
        as_w = (as_lrc >> 16 & 0x3FFF) - (as_ulc >> 16 & 0x3FFF) + 1;
        as = g_malloc(as_w * abpp);
    }

    for (unsigned y = 0; y < h; y++) {
        bool ps_row = ps && y >= (ps_ulc & 0x3FFF) && y <= (ps_lrc & 0x3FFF);
        bool as_row = as && y >= (as_ulc & 0x3FFF) && y <= (as_lrc & 0x3FFF);

        if (ps_row)
            read_row(r[PS_BUF / 4], r[PS_PITCH / 4] & 0xFFFF,
                     yoff + ((y - (ps_ulc & 0x3FFF)) * yscale >> 12), ps,
                     ps_w * pbpp);
        if (as_row)
            read_row(r[AS_BUF / 4], r[AS_PITCH / 4] & 0xFFFF,
                     y - (as_ulc & 0x3FFF), as, as_w * abpp);
        for (unsigned x = 0; x < w; x++) {
            uint32_t c = bg;

            if (ps_row && in_rect(ps_ulc, ps_lrc, x, y)) {
                unsigned sx = xoff + ((x - (ps_ulc >> 16 & 0x3FFF)) * xscale >> 12);

                c = to_argb(ps + MIN(sx, ps_w - 1) * pbpp, ps_fmt) | 0xFF000000u;
            }
            if (as_row && in_rect(as_ulc, as_lrc, x, y)) {
                uint32_t a_px = to_argb(as + (x - (as_ulc >> 16 & 0x3FFF)) * abpp,
                                        as_fmt);
                unsigned a = a_px >> 24;

                if (as_mode == 1)
                    a = as_alpha;
                else if (as_mode == 2)
                    a = a * as_alpha / 255;
                if (as_ctrl & (1u << 20))
                    a = 255 - a;
                c = blend(a_px, c, a);
            }
            from_argb(out + x * obpp, c, out_fmt);
        }
        address_space_write(&address_space_memory,
                            r[OUT_BUF / 4] + y * (r[OUT_PITCH / 4] & 0xFFFF),
                            MEMTXATTRS_UNSPECIFIED, out, w * obpp);
    }
}

static void pxp_update_irq(ImxrtPxp *s)
{
    qemu_set_irq(s->irq, (s->regs[CTRL / 4] & CTRL_IRQ_ENABLE) &&
                         (s->regs[STAT / 4] & STAT_IRQ));
}

static uint64_t pxp_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtPxp *s = opaque;

    return s->regs[(off & ~0xFull) / 4];
}

static void pxp_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtPxp *s = opaque;
    uint32_t *reg = &s->regs[(off & ~0xFull) / 4];

    switch (off & 0xC) {
    case 0x0: *reg = val; break;
    case 0x4: *reg |= val; break;
    case 0x8: *reg &= ~val; break;
    case 0xC: *reg ^= val; break;
    }
    if ((off & ~0xFull) == CTRL) {
        /* A soft reset gates the clock, as on the eLCDIF. */
        if (*reg & CTRL_SFTRST)
            *reg |= CTRL_CLKGATE;
        if ((*reg & CTRL_ENABLE) && !(*reg & (CTRL_SFTRST | CTRL_CLKGATE))) {
            pxp_run(s);
            *reg &= ~CTRL_ENABLE;
            s->regs[STAT / 4] |= STAT_IRQ;
        }
    }
    if ((off & ~0xFull) == NEXT && (val & 1))
        qemu_log_mask(LOG_UNIMP, "imxrt.pxp: NEXT command queue\n");
    pxp_update_irq(s);
}

static const MemoryRegionOps pxp_ops = {
    .read = pxp_read,
    .write = pxp_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

static void pxp_reset(DeviceState *dev)
{
    ImxrtPxp *s = IMXRT_PXP(dev);

    memset(s->regs, 0, sizeof(s->regs));
    s->regs[CTRL / 4] = CTRL_SFTRST | CTRL_CLKGATE;
    s->regs[PS_SCALE / 4] = 0x10001000;
    pxp_update_irq(s);
}

static void pxp_init(Object *obj)
{
    ImxrtPxp *s = IMXRT_PXP(obj);

    memory_region_init_io(&s->mr, obj, &pxp_ops, s, TYPE_IMXRT_PXP, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
}

static void pxp_class_init(ObjectClass *klass, const void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), pxp_reset);
}

static const TypeInfo pxp_info = {
    .name = TYPE_IMXRT_PXP,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtPxp),
    .instance_init = pxp_init,
    .class_init = pxp_class_init,
};

static void pxp_register_types(void)
{
    type_register_static(&pxp_info);
}

type_init(pxp_register_types)

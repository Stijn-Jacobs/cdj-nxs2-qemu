/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G display controller, with the screen a board has on it as a QEMU
 * console. The picture is RGB565, the only format a board asked for so far. A
 * panel built in on its side gets a turned picture from the firmware; "turned"
 * puts it upright again.
 *
 * The frame rate is a guess: the timings are in the registers, the pixel clock
 * is not worked out from the PLL.
 */
#include "qemu/osdep.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "system/address-spaces.h"
#include "ui/pixel_ops.h"
#include "k2g.h"

#define FRAME_NS    (NANOSECONDS_PER_SECOND / 60)
#define MAX_SIDE    2048

static void dss_frame(void *opaque)
{
    K2gDss *s = opaque;

    k2g_dss_vsync(&s->core);
    qemu_set_irq(s->irq, k2g_dss_irq(&s->core));
    if (k2g_dss_on(&s->core)) {
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + FRAME_NS);
    }
}

static uint64_t dss_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_dss_read(&K2G_DSS(opaque)->core, off);
}

static void dss_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gDss *s = opaque;

    k2g_dss_write(&s->core, off, val);
    qemu_set_irq(s->irq, k2g_dss_irq(&s->core));
    if (k2g_dss_on(&s->core) && !timer_pending(s->timer)) {
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + FRAME_NS);
    }
}

static const MemoryRegionOps dss_ops = {
    .read = dss_read, .write = dss_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static bool dss_update(void *opaque)
{
    K2gDss *s = opaque;
    const uint32_t *r = s->core.regs;
    /* the picture as it lies in memory */
    int w = (r[K2G_DSS_VID_PICTURE / 4] & 0xfff) + 1;
    int h = (r[K2G_DSS_VID_PICTURE / 4] >> 16 & 0xfff) + 1;
    int pitch = 2 * w + (int32_t)r[K2G_DSS_VID_ROW_INC / 4] - 1;
    int sw = s->turned ? h : w, sh = s->turned ? w : h;
    g_autofree uint16_t *line = NULL;
    DisplaySurface *surface;
    bool shown = k2g_dss_on(&s->core) && s->core.base &&
        (r[K2G_DSS_VID_ATTR / 4] & 1) &&
        (r[K2G_DSS_VID_ATTR / 4] >> 1 & 0x3f) == K2G_DSS_RGB565;

    if (!shown || w > MAX_SIDE || h > MAX_SIDE) {
        return true;
    }
    if (qemu_console_get_width(s->con, 0) != sw ||
        qemu_console_get_height(s->con, 0) != sh) {
        qemu_console_resize(s->con, sw, sh);
    }
    surface = qemu_console_surface(s->con);
    line = g_new(uint16_t, w);
    for (int y = 0; y < h; y++) {
        address_space_read(&address_space_memory, s->core.base + y * pitch,
                           MEMTXATTRS_UNSPECIFIED, line, 2 * w);
        for (int x = 0; x < w; x++) {
            uint16_t v = le16_to_cpu(line[x]);
            int dx = s->turned ? y : x, dy = s->turned ? w - 1 - x : y;
            uint32_t *to = surface_data(surface) + dy * surface_stride(surface);

            to[dx] = rgb_to_pixel32((v >> 11) * 255 / 31,
                                    (v >> 5 & 63) * 255 / 63,
                                    (v & 31) * 255 / 31);
        }
    }
    qemu_console_update_full(s->con);
    return true;
}

static const GraphicHwOps dss_screen = {
    .gfx_update = dss_update,
};

static void dss_reset(DeviceState *dev)
{
    K2gDss *s = K2G_DSS(dev);

    k2g_dss_reset(&s->core);
    timer_del(s->timer);
    qemu_set_irq(s->irq, 0);
}

static void dss_realize(DeviceState *dev, Error **errp)
{
    K2gDss *s = K2G_DSS(dev);

    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dss_frame, s);
    memory_region_init_io(&s->mr, OBJECT(s), &dss_ops, s, TYPE_K2G_DSS,
                          K2G_DSS_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);
    if (s->screen) {
        s->con = qemu_graphic_console_create(dev, 0, &dss_screen, s);
    }
}

static const Property dss_props[] = {
    DEFINE_PROP_BOOL("screen", K2gDss, screen, false),
    DEFINE_PROP_BOOL("turned", K2gDss, turned, false),
};

static void dss_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = dss_realize;
    device_class_set_legacy_reset(dc, dss_reset);
    device_class_set_props(dc, dss_props);
}

static const TypeInfo dss_info = {
    .name = TYPE_K2G_DSS,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gDss),
    .class_init = dss_class_init,
};

static void dss_register(void)
{
    type_register_static(&dss_info);
}

type_init(dss_register)

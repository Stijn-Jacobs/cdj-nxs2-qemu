/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The front panel of a 66AK2G mixer on one of the chip's SPI buses: it raises
 * "request" at a steady rate and the firmware answers each rise with one
 * exchange. The rate is a guess, the firmware takes any. Nobody turns a knob
 * on it yet: it reports the model's idle bytes.
 *
 * It must not ask too soon. At power-on the DJM-V5's loader moves "main" up
 * and down and looks at the request pin each time: low both times starts the
 * mixer, other answers the updater or a fault signal. So the panel is quiet
 * until START_NS after "main" last fell, as one that is still starting.
 */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/error-report.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "k2g.h"

#define HALF_PERIOD_NS  (2 * SCALE_MS)
#define START_NS        (500 * SCALE_MS)        /* a guess */

static void panel_turn(void *opaque)
{
    K2gPanel *s = opaque;

    s->high = !s->high;
    if (s->high) {
        k2g_panel_begin(&s->core);
        s->requests++;
    }
    qemu_set_irq(s->request, s->high);
    if (s->stats && s->high && s->requests % 250 == 0) {
        info_report("k2g panel: %u requests, frames %u right, %u wrong, %u cut",
                    s->requests, s->core.good, s->core.bad, s->core.cut);
    }
    timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + HALF_PERIOD_NS);
}

/* the mixer's pin; once the panel asks, it no longer matters */
static void panel_main(void *opaque, int n, int level)
{
    K2gPanel *s = opaque;

    if (s->main && !level && !s->requests) {
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + START_NS);
    }
    s->main = level;
}

static uint32_t panel_transfer(SSIPeripheral *ssi, uint32_t val)
{
    return k2g_panel_byte(&K2G_PANEL(ssi)->core, val);
}

static void panel_realize(SSIPeripheral *ssi, Error **errp)
{
    K2gPanel *s = K2G_PANEL(ssi);

    if (s->core.len < 4 || s->core.len > K2G_PANEL_MAX ||
        (s->core.mark && s->core.mark > s->core.len - 4)) {
        error_setg(errp, "k2g panel: no such frame");
        return;
    }
    s->core.state[0] = s->head & 0xff;
    s->core.state[1] = s->head >> 8;
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, panel_turn, s);
    qdev_init_gpio_out_named(DEVICE(s), &s->request, "request", 1);
    qdev_init_gpio_in_named(DEVICE(s), panel_main, "main", 1);
}

static void panel_reset(DeviceState *dev)
{
    K2gPanel *s = K2G_PANEL(dev);

    s->core.pos = s->core.len;
    s->high = s->main = false;
    s->requests = 0;
    qemu_set_irq(s->request, 0);
    timer_del(s->timer);
}

static const Property panel_props[] = {
    DEFINE_PROP_UINT32("length", K2gPanel, core.len, 0x80),
    DEFINE_PROP_UINT32("mark", K2gPanel, core.mark, 0),
    DEFINE_PROP_UINT16("head", K2gPanel, head, 0),  /* the first two bytes */
    DEFINE_PROP_BOOL("stats", K2gPanel, stats, false),
};

static void panel_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    SSIPeripheralClass *k = SSI_PERIPHERAL_CLASS(oc);

    k->realize = panel_realize;
    k->transfer = panel_transfer;
    k->cs_polarity = SSI_CS_NONE;       /* the request frames it */
    device_class_set_legacy_reset(dc, panel_reset);
    device_class_set_props(dc, panel_props);
    dc->user_creatable = false;
}

static const TypeInfo panel_info = {
    .name = TYPE_K2G_PANEL,
    .parent = TYPE_SSI_PERIPHERAL,
    .instance_size = sizeof(K2gPanel),
    .class_init = panel_class_init,
};

static void panel_register(void)
{
    type_register_static(&panel_info);
}

type_init(panel_register)

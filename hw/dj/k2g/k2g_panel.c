/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The front panel of a 66AK2G mixer on one of the chip's SPI buses: it raises
 * "request" at a steady rate and the firmware answers each rise with one
 * exchange. The rate is a guess, the firmware takes any. It reports the
 * model's idle bytes, and what the writable property "state" puts in their
 * place: the hands on it, as offset:halfword pairs like those of "idle".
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
#include "hw/core/qdev-properties-system.h"
#include "k2g.h"

#define HALF_PERIOD_NS  (2 * SCALE_MS)
#define START_NS        (500 * SCALE_MS)        /* a guess */
#define TELL_MS         500

static void panel_frame(K2gPanel *s)
{
    const char *name = object_get_canonical_path_component(OBJECT(s));

    if (s->stats && s->core.bad && !s->told) {
        g_autoptr(GString) text = g_string_new(NULL);

        for (unsigned i = 0; i < s->core.len; i++) {
            g_string_append_printf(text, "%02x", s->core.in[i]);
        }
        info_report("k2g %s: a wrong frame: %s", name, text->str);
        s->told = true;
    }
    k2g_panel_begin(&s->core);
    s->requests++;
    if (s->stats && s->requests % 250 == 0) {
        info_report("k2g %s: %u requests, frames %u right, %u wrong, %u cut",
                    name, s->requests, s->core.good, s->core.bad, s->core.cut);
    }
}

static void panel_turn(void *opaque)
{
    K2gPanel *s = opaque;

    s->high = !s->high;
    if (s->high) {
        panel_frame(s);
    }
    qemu_set_irq(s->request, s->high);
    timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + HALF_PERIOD_NS);
}

/* the mixer's pin; once the panel asks, it no longer matters. A panel that is
 * led never asks: each rise of the pin is a frame, or each change of it. */
static void panel_main(void *opaque, int n, int level)
{
    K2gPanel *s = opaque;

    if (s->led) {
        if (s->edges ? !!level != s->main : level && !s->main) {
            panel_frame(s);
        }
    } else if (s->main && !level && !s->requests) {
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + START_NS);
    }
    s->main = level;
    qemu_set_irq(s->next, level);
}

/* A good frame of the mixer's goes to the far end when it says something new,
 * and now and then as a sign that the mixer still sends. */
static void panel_tell(K2gPanel *s)
{
    int64_t now = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);

    if (!qemu_chr_fe_backend_connected(&s->chr) ||
        (!memcmp(s->sent, s->core.shown, s->core.len) &&
         now - s->sent_ms < TELL_MS)) {
        return;
    }
    memcpy(s->sent, s->core.shown, s->core.len);
    s->sent_ms = now;
    qemu_chr_fe_write_all(&s->chr, s->sent, s->core.len);
}

static uint32_t panel_transfer(SSIPeripheral *ssi, uint32_t val)
{
    K2gPanelCore *s = &K2G_PANEL(ssi)->core;
    uint32_t good = s->good, low = k2g_panel_byte(s, val & 0xff);

    /* the bus is set to 16 bits a word for a frame of halfwords */
    if (s->words) {
        low |= k2g_panel_byte(s, val >> 8 & 0xff) << 8;
    }
    if (s->good != good) {
        panel_tell(K2G_PANEL(ssi));
    }
    return low;
}

/* The far end's frame holds from the next exchange on. Its first halfword,
 * its mark and its sum are the panel's own business. */
static int panel_can_hear(void *opaque)
{
    return K2G_PANEL_MAX;
}

static void panel_hear(void *opaque, const uint8_t *buf, int size)
{
    K2gPanel *s = opaque;

    for (int i = 0; i < size; i++) {
        s->heard[s->nheard++] = buf[i];
        if (s->nheard == s->core.len) {
            memcpy(s->core.state + 2, s->heard + 2, s->core.len - 4);
            s->nheard = 0;
        }
    }
}

static void panel_event(void *opaque, QEMUChrEvent event)
{
    if (event == CHR_EVENT_OPENED) {
        K2G_PANEL(opaque)->nheard = 0;
    }
}

/* spec: a:b+..., handed over pair by pair */
static bool panel_pairs(K2gPanel *s, const char *spec,
                        bool (*take)(K2gPanel *s, unsigned a, unsigned b))
{
    g_auto(GStrv) pairs = g_strsplit(spec ? spec : "", "+", 0);

    for (char **p = pairs; *p; p++) {
        unsigned a, b;
        int end = 0;

        if (sscanf(*p, "%i:%i%n", (int *)&a, (int *)&b, &end) != 2 ||
            (*p)[end] || b > 0xffff || !take(s, a, b)) {
            return false;
        }
    }
    return true;
}

/* A halfword of the frame, low byte first */
static bool panel_idle(K2gPanel *s, unsigned at, unsigned value)
{
    if (at > s->core.len - 4) {
        return false;
    }
    s->core.state[at] = value & 0xff;
    s->core.state[at + 1] = value >> 8;
    return true;
}

static bool panel_answer(K2gPanel *s, unsigned bit, unsigned value)
{
    if (bit >= 16) {
        return false;
    }
    s->core.answer[bit] = value;
    return true;
}

static void panel_realize(SSIPeripheral *ssi, Error **errp)
{
    K2gPanel *s = K2G_PANEL(ssi);

    if (s->core.len < 4 || s->core.len > K2G_PANEL_MAX || s->core.len % 2 ||
        (s->core.mark && s->core.mark > s->core.len - 4) ||
        (s->core.mark_in && s->core.mark_in > s->core.len - 4)) {
        error_setg(errp, "k2g panel: no such frame");
        return;
    }
    s->core.state[0] = s->head & 0xff;
    s->core.state[1] = s->head >> 8;
    if (!panel_pairs(s, s->idle, panel_idle)) {
        error_setg(errp, "k2g panel: bad idle '%s'", s->idle);
        return;
    }
    if (!panel_pairs(s, s->answers, panel_answer)) {
        error_setg(errp, "k2g panel: bad answers '%s'", s->answers);
        return;
    }
    if (qemu_chr_fe_backend_connected(&s->chr)) {
        qemu_chr_fe_set_handlers(&s->chr, panel_can_hear, panel_hear,
                                 panel_event, NULL, s, NULL, true);
    }
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, panel_turn, s);
    qdev_init_gpio_out_named(DEVICE(s), &s->request, "request", 1);
    qdev_init_gpio_in_named(DEVICE(s), panel_main, "main", 1);
    qdev_init_gpio_out_named(DEVICE(s), &s->next, "next", 1);
}

static void panel_reset(DeviceState *dev)
{
    K2gPanel *s = K2G_PANEL(dev);

    s->core.pos = s->core.len;
    memset(s->core.shown, 0, sizeof(s->core.shown));
    s->high = s->main = false;
    s->requests = 0;
    qemu_set_irq(s->request, 0);
    timer_del(s->timer);
}

static void panel_set_state(Object *obj, const char *spec, Error **errp)
{
    if (!panel_pairs(K2G_PANEL(obj), spec, panel_idle)) {
        error_setg(errp, "k2g panel: bad state '%s'", spec);
    }
}

static const Property panel_props[] = {
    DEFINE_PROP_UINT32("length", K2gPanel, core.len, 0x80),
    DEFINE_PROP_BOOL("words", K2gPanel, core.words, false),
    DEFINE_PROP_UINT32("mark", K2gPanel, core.mark, 0),
    DEFINE_PROP_UINT32("mark-in", K2gPanel, core.mark_in, 0),
    DEFINE_PROP_UINT16("head", K2gPanel, head, 0),  /* the first two bytes */
    DEFINE_PROP_STRING("idle", K2gPanel, idle),
    DEFINE_PROP_STRING("answers", K2gPanel, answers),
    DEFINE_PROP_CHR("chardev", K2gPanel, chr),
    DEFINE_PROP_BOOL("led", K2gPanel, led, false),
    DEFINE_PROP_BOOL("edges", K2gPanel, edges, false),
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
    object_class_property_add_str(oc, "state", NULL, panel_set_state);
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

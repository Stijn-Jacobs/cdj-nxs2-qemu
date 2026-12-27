/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx quad timer (TMR1-4): four 16-bit counters, one interrupt.
 * Modelled: counting up the rising edges of the IP bus clock through its
 * prescaler (CTRL.CM 1, PCS 8-15) or cascaded from another counter's compare
 * events (CM 7), LENGTH reinitialising from LOAD on a COMP1 match, ONCE
 * stopping there until CTRL is written again, the compare, overflow and edge
 * flags with their interrupt enables, ENBL, and input capture from the
 * counter 0 pin, with CSCTRL.ROC reloading the counter on it. That pin is an
 * encoder's PHASEA (the "pin0" link), whose every cycle is one edge to
 * capture; the other input pins carry no signal, and the pin-clocked modes do
 * not count.
 *
 * A counter is not stepped: its count is worked out from the time since it
 * was last set, and a timer is armed only for the next compare whose
 * interrupt is enabled.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtQtmr, IMXRT_QTMR)

#define NCH 4

enum {
    COMP1 = 0x00, COMP2 = 0x02, CAPT = 0x04, LOAD = 0x06, HOLD = 0x08,
    CNTR = 0x0A, CTRL = 0x0C, SCTRL = 0x0E, CMPLD1 = 0x10, CMPLD2 = 0x12,
    CSCTRL = 0x14, FILT = 0x16, DMA = 0x18, ENBL = 0x1E,
};

#define CTRL_CM(v)     extract32(v, 13, 3)
#define CTRL_PCS(v)    extract32(v, 9, 4)
#define CTRL_SCS(v)    extract32(v, 7, 2)
#define CTRL_LENGTH    (1u << 5)
#define CTRL_ONCE      (1u << 6)
#define SCTRL_TCF      (1u << 15)
#define SCTRL_TCFIE    (1u << 14)
#define SCTRL_TOF      (1u << 13)
#define SCTRL_TOFIE    (1u << 12)
#define SCTRL_IEF      (1u << 11)
#define SCTRL_IEFIE    (1u << 10)
#define SCTRL_CAPTURE  (3u << 6)
#define SCTRL_FLAGS    (SCTRL_TCF | SCTRL_TOF | SCTRL_IEF)
#define CSCTRL_TCF1    (1u << 4)
#define CSCTRL_TCF2    (1u << 5)
#define CSCTRL_TCF1EN  (1u << 6)
#define CSCTRL_TCF2EN  (1u << 7)
#define CSCTRL_ROC     (1u << 11)
#define CSCTRL_FLAGS   (CSCTRL_TCF1 | CSCTRL_TCF2)

typedef struct QtmrChannel {
    uint16_t comp1, comp2, capt, load, hold, ctrl, sctrl, cmpld1, cmpld2;
    uint16_t csctrl, filt, dma;
    uint16_t cntr;              /* the count at base_ns */
    int64_t base_ns;
    bool stopped;               /* ONCE reached its compare */
    int64_t pin_ns;             /* the pin's cycles up to here are captured */
} QtmrChannel;

struct ImxrtQtmr {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq;
    ImxrtEnc *pin0;
    QEMUTimer *timer;
    uint16_t enbl;
    QtmrChannel ch[NCH];
};

/* The ticks a counter counts per compare event: from LOAD to COMP1 with
 * LENGTH, else round the whole 16 bits. */
static uint32_t cycle_ticks(QtmrChannel *c)
{
    if (c->ctrl & CTRL_LENGTH)
        return (uint16_t)(c->comp1 - c->load) + 1;
    return 0x10000;
}

/* The IP bus clocks one count of channel n takes, or 0 when it is not counting. */
static int64_t tick_clocks(ImxrtQtmr *s, int n, int depth)
{
    QtmrChannel *c = &s->ch[n];
    unsigned pcs = CTRL_PCS(c->ctrl);

    if (!(s->enbl & (1u << n)) || c->stopped || depth > NCH)
        return 0;
    switch (CTRL_CM(c->ctrl)) {
    case 1:
        return pcs >= 8 ? 1 << (pcs - 8) : 0;
    case 7:
        if (pcs < 4 || pcs - 4 == n)
            return 0;
        return tick_clocks(s, pcs - 4, depth + 1) * cycle_ticks(&s->ch[pcs - 4]);
    default:
        return 0;
    }
}

/* Brings channel n's count up to now, raising the flags of the compares and
 * overflows it passed on the way. */
static void channel_sync(ImxrtQtmr *s, int n, int64_t now)
{
    QtmrChannel *c = &s->ch[n];
    int64_t t = tick_clocks(s, n, 0), ticks;
    uint32_t to_comp, period;

    if (!t) {
        c->base_ns = now;
        return;
    }
    ticks = muldiv64(now - c->base_ns, imxrt_ipg_hz(), NANOSECONDS_PER_SECOND) / t;
    if (ticks <= 0)
        return;
    c->base_ns += muldiv64(ticks * t, NANOSECONDS_PER_SECOND, imxrt_ipg_hz());
    to_comp = (uint16_t)(c->comp1 - c->cntr);
    if (ticks <= to_comp) {
        c->cntr += ticks;
        return;
    }
    c->sctrl |= SCTRL_TCF;
    c->csctrl |= CSCTRL_TCF1;
    if (c->ctrl & CTRL_ONCE) {
        c->stopped = true;
        c->cntr = c->ctrl & CTRL_LENGTH ? c->load : c->comp1;
        return;
    }
    if (c->ctrl & CTRL_LENGTH) {
        period = cycle_ticks(c);
        c->cntr = c->load + (ticks - to_comp - 1) % period;
        return;
    }
    if (c->cntr + ticks > 0xFFFF)
        c->sctrl |= SCTRL_TOF;
    c->cntr += ticks;
}

/* When the next edge channel n captures comes. */
static int64_t next_capture(ImxrtQtmr *s, int n)
{
    QtmrChannel *c = &s->ch[n];

    if (!s->pin0 || !(c->sctrl & SCTRL_CAPTURE) || CTRL_SCS(c->ctrl) != 0)
        return INT64_MAX;
    return imxrt_enc_next_cycle(s->pin0, c->pin_ns);
}

static void qtmr_sync(ImxrtQtmr *s)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), edge;

    for (int n = 0; n < NCH; n++) {
        QtmrChannel *c = &s->ch[n];

        while ((edge = next_capture(s, n)) <= now) {
            channel_sync(s, n, edge);
            /* CAPT keeps the first edge until IEF is cleared. */
            if (!(c->sctrl & SCTRL_IEF))
                c->capt = c->cntr;
            c->sctrl |= SCTRL_IEF;
            if (c->csctrl & CSCTRL_ROC) {
                c->cntr = c->load;
                c->base_ns = edge;
            }
            c->pin_ns = edge;
        }
        c->pin_ns = now;
        channel_sync(s, n, now);
    }
}

/* The interrupt from the flags, and the timer for the next compare or
 * capture whose interrupt is enabled and not yet pending. */
static void qtmr_update(ImxrtQtmr *s)
{
    int64_t next = INT64_MAX;
    bool level = false;

    for (int n = 0; n < NCH; n++) {
        QtmrChannel *c = &s->ch[n];
        bool want = ((c->sctrl & SCTRL_TCFIE) && !(c->sctrl & SCTRL_TCF)) ||
                    ((c->csctrl & CSCTRL_TCF1EN) && !(c->csctrl & CSCTRL_TCF1));
        int64_t t = tick_clocks(s, n, 0);

        level |= (c->sctrl & SCTRL_TCF && c->sctrl & SCTRL_TCFIE) ||
                 (c->sctrl & SCTRL_TOF && c->sctrl & SCTRL_TOFIE) ||
                 (c->sctrl & SCTRL_IEF && c->sctrl & SCTRL_IEFIE) ||
                 (c->csctrl & CSCTRL_TCF1 && c->csctrl & CSCTRL_TCF1EN) ||
                 (c->csctrl & CSCTRL_TCF2 && c->csctrl & CSCTRL_TCF2EN);
        if (want && t)
            next = MIN(next, c->base_ns + 1 + muldiv64(((uint16_t)(c->comp1 - c->cntr) + 1) * t,
                                                       NANOSECONDS_PER_SECOND, imxrt_ipg_hz()));
        if ((c->sctrl & SCTRL_IEFIE) && !(c->sctrl & SCTRL_IEF))
            next = MIN(next, next_capture(s, n));
    }
    qemu_set_irq(s->irq, level);
    if (next == INT64_MAX)
        timer_del(s->timer);
    else
        timer_mod(s->timer, next);
}

static void qtmr_tick(void *opaque)
{
    ImxrtQtmr *s = opaque;

    qtmr_sync(s);
    qtmr_update(s);
}

/* The encoder raises this line before its motion changes, to have the edges
 * until then captured, and lowers it after. */
static void qtmr_pin0_moved(void *opaque, int n, int level)
{
    qtmr_tick(opaque);
}

static uint64_t qtmr_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtQtmr *s = opaque;
    QtmrChannel *c = &s->ch[off / 0x20 % NCH];

    qtmr_sync(s);
    switch (off % 0x20) {
    case COMP1:  return c->comp1;
    case COMP2:  return c->comp2;
    case CAPT:   return c->capt;
    case LOAD:   return c->load;
    case HOLD:   return c->hold;
    case CNTR:   return c->cntr;
    case CTRL:   return c->ctrl;
    case SCTRL:  return c->sctrl;
    case CMPLD1: return c->cmpld1;
    case CMPLD2: return c->cmpld2;
    case CSCTRL: return c->csctrl;
    case FILT:   return c->filt;
    case DMA:    return c->dma;
    case ENBL:   return off == ENBL ? s->enbl : 0;
    }
    qemu_log_mask(LOG_UNIMP, "imxrt.qtmr: read of 0x%02x\n", (unsigned)off);
    return 0;
}

static void qtmr_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtQtmr *s = opaque;
    QtmrChannel *c = &s->ch[off / 0x20 % NCH];

    qtmr_sync(s);
    switch (off % 0x20) {
    case COMP1:  c->comp1 = val; break;
    case COMP2:  c->comp2 = val; break;
    case CAPT:   c->capt = val; break;
    case LOAD:   c->load = val; break;
    case HOLD:   c->hold = val; break;
    case CNTR:   c->cntr = val; break;
    case CTRL:
        c->ctrl = val;
        c->stopped = false;
        break;
    /* The flags clear by writing 0 to them and are never set by a write. */
    case SCTRL:  c->sctrl = (val & ~SCTRL_FLAGS) | (c->sctrl & val & SCTRL_FLAGS); break;
    case CMPLD1: c->cmpld1 = val; break;
    case CMPLD2: c->cmpld2 = val; break;
    case CSCTRL: c->csctrl = (val & ~CSCTRL_FLAGS) | (c->csctrl & val & CSCTRL_FLAGS); break;
    case FILT:   c->filt = val; break;
    case DMA:    c->dma = val; break;
    case ENBL:
        if (off == ENBL)
            s->enbl = val & 0xF;
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "imxrt.qtmr: write of 0x%02x\n", (unsigned)off);
        return;
    }
    qtmr_update(s);
}

static const MemoryRegionOps qtmr_ops = {
    .read = qtmr_read,
    .write = qtmr_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 2,
    .impl.max_access_size = 2,
    .valid.min_access_size = 2,
    .valid.max_access_size = 4,
};

static void qtmr_reset(DeviceState *dev)
{
    ImxrtQtmr *s = IMXRT_QTMR(dev);
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    memset(s->ch, 0, sizeof(s->ch));
    for (int n = 0; n < NCH; n++)
        s->ch[n].base_ns = s->ch[n].pin_ns = now;
    s->enbl = 0xF;
    timer_del(s->timer);
    qemu_set_irq(s->irq, 0);
}

static void qtmr_init(Object *obj)
{
    ImxrtQtmr *s = IMXRT_QTMR(obj);

    memory_region_init_io(&s->mr, obj, &qtmr_ops, s, TYPE_IMXRT_QTMR, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    qdev_init_gpio_in_named(DEVICE(obj), qtmr_pin0_moved, "pin0-moved", 1);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, qtmr_tick, s);
}

static const Property qtmr_properties[] = {
    DEFINE_PROP_LINK("pin0", ImxrtQtmr, pin0, TYPE_IMXRT_ENC, ImxrtEnc *),
};

static void qtmr_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    device_class_set_legacy_reset(dc, qtmr_reset);
    device_class_set_props(dc, qtmr_properties);
}

static const TypeInfo qtmr_info = {
    .name = TYPE_IMXRT_QTMR,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtQtmr),
    .instance_init = qtmr_init,
    .class_init = qtmr_class_init,
};

static void qtmr_register_types(void)
{
    type_register_static(&qtmr_info);
}

type_init(qtmr_register_types)

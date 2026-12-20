/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx quadrature decoder (ENC), with the encoder on its PHASEA and
 * PHASEB pins: a wheel turned from the far end of a chardev. Each 8-byte
 * record there sends the wheel on to a place, {int32 count, uint32 ns per
 * count} little-endian, the count in quarter cycles since power-on; it turns
 * at that speed and stops there. Modelled: the position counter and its hold
 * registers, and a software load of it from INIT. The position difference
 * and revolution counters read 0, and no interrupt is raised.
 *
 * The wheel is not stepped: its place is worked out from the time, and so is
 * the time of its next PHASEA cycle, which a quad timer can capture.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "chardev/char-fe.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"

#define RECORD 8

enum {
    CTRL = 0x00, FILT = 0x02, WTR = 0x04, POSD = 0x06, REV = 0x0A,
    UPOS = 0x0E, LPOS = 0x10, UPOSH = 0x12, LPOSH = 0x14, UINIT = 0x16,
    LINIT = 0x18, CTRL2 = 0x1E, REGS = 0x28,
};

#define CTRL_SWIP (1u << 11)

struct ImxrtEnc {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    CharFrontend chr;
    qemu_irq moved;             /* raised before the wheel's motion changes, lowered after */
    uint16_t regs[REGS / 2];
    uint32_t hold;
    uint32_t offset;            /* the position counter less the wheel's count */
    int32_t count, target;      /* the wheel's count at base_ns, and where it stops */
    int64_t base_ns, step_ns;
    uint8_t record[RECORD];
    unsigned got;
};

static int32_t wheel_count(ImxrtEnc *s, int64_t now)
{
    int64_t left = (int64_t)s->target - s->count;
    int64_t moved = MIN((now - s->base_ns) / s->step_ns, ABS(left));

    return s->count + (left < 0 ? -moved : moved);
}

int64_t imxrt_enc_next_cycle(ImxrtEnc *s, int64_t after)
{
    int64_t left = (int64_t)s->target - s->count;
    int64_t passed = MAX(after - s->base_ns, 0) / s->step_ns;
    int64_t n;

    if (passed >= ABS(left))
        return INT64_MAX;
    /* PHASEA falls between the counts 3 and 0 of each cycle. */
    if (left > 0)
        n = passed + 4 - ((s->count + passed) & 3);
    else
        n = passed + 1 + ((s->count - passed) & 3);
    return n > ABS(left) ? INT64_MAX : s->base_ns + n * s->step_ns;
}

static int enc_can_receive(void *opaque)
{
    ImxrtEnc *s = opaque;

    return RECORD - s->got;
}

static void enc_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtEnc *s = opaque;
    int64_t now;
    int32_t count;

    memcpy(s->record + s->got, buf, size);
    s->got += size;
    if (s->got < RECORD)
        return;
    s->got = 0;
    qemu_irq_raise(s->moved);
    now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    count = wheel_count(s, now);
    /* A wheel still turning keeps its place between two counts. */
    s->base_ns = count == s->target ? now : s->base_ns + ABS((int64_t)count - s->count) * s->step_ns;
    s->count = count;
    s->target = ldl_le_p(s->record);
    s->step_ns = MAX(ldl_le_p(s->record + 4), 1);
    qemu_irq_lower(s->moved);
}

static uint64_t enc_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtEnc *s = opaque;
    uint32_t pos = wheel_count(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL)) + s->offset;

    switch (off) {
    /* Reading any of the counters holds them all. */
    case UPOS:
        s->hold = pos;
        return pos >> 16;
    case LPOS:
        s->hold = pos;
        return pos & 0xFFFF;
    case POSD:
    case REV:
        s->hold = pos;
        return 0;
    case UPOSH: return s->hold >> 16;
    case LPOSH: return s->hold & 0xFFFF;
    }
    return off < REGS ? s->regs[off / 2] : 0;
}

static void enc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtEnc *s = opaque;

    if (off >= REGS) {
        qemu_log_mask(LOG_GUEST_ERROR, "imxrt.enc: write of 0x%02x\n", (unsigned)off);
        return;
    }
    if (off == CTRL && (val & CTRL_SWIP)) {
        uint32_t init = s->regs[UINIT / 2] << 16 | s->regs[LINIT / 2];

        s->offset = init - wheel_count(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
        val &= ~CTRL_SWIP;
    }
    s->regs[off / 2] = val;
}

static const MemoryRegionOps enc_ops = {
    .read = enc_read,
    .write = enc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 2,
    .impl.max_access_size = 2,
    .valid.min_access_size = 2,
    .valid.max_access_size = 4,
};

static void enc_reset(DeviceState *dev)
{
    ImxrtEnc *s = IMXRT_ENC(dev);

    memset(s->regs, 0, sizeof(s->regs));
    s->hold = s->offset = 0;
}

static void enc_realize(DeviceState *dev, Error **errp)
{
    ImxrtEnc *s = IMXRT_ENC(dev);

    s->step_ns = 1;
    qemu_chr_fe_set_handlers(&s->chr, enc_can_receive, enc_receive, NULL, NULL, s, NULL, true);
}

static void enc_init(Object *obj)
{
    ImxrtEnc *s = IMXRT_ENC(obj);

    memory_region_init_io(&s->mr, obj, &enc_ops, s, TYPE_IMXRT_ENC, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    qdev_init_gpio_out_named(DEVICE(obj), &s->moved, "moved", 1);
}

static const Property enc_properties[] = {
    DEFINE_PROP_CHR("chardev", ImxrtEnc, chr),
};

static void enc_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = enc_realize;
    device_class_set_legacy_reset(dc, enc_reset);
    device_class_set_props(dc, enc_properties);
}

static const TypeInfo enc_info = {
    .name = TYPE_IMXRT_ENC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtEnc),
    .instance_init = enc_init,
    .class_init = enc_class_init,
};

static void enc_register_types(void)
{
    type_register_static(&enc_info);
}

type_init(enc_register_types)

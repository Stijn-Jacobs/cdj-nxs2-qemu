/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G audio port on the bus. It runs on the clock it is given, the DSP's,
 * which also asks for the slots to be caught up with; without one on virtual
 * time, every 250 us. They are caught up with before any register is looked at
 * too, one by one, so that each has its DMA.
 *
 * What is sent goes to the chardev 512 words at a time, a write for each slot
 * would be slow: 32-bit little endian words, slot after slot, in each the
 * transmitting serializers from the lowest up. What comes from the chardev is
 * received, in the same form with the receiving serializers. It is taken at
 * the port's own rate, so whoever sends may send as fast as he can.
 *
 * One serializer may be heard as well: its first two slots, left and right, go
 * to the host's voice in the upper 16 of their 32 bits.
 */
#include "qemu/osdep.h"
#include "qemu/bswap.h"
#include "qemu/error-report.h"
#include "qemu/main-loop.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "k2g.h"

#define BATCH_NS 250000
#define LATE_NS  2000000

/* Ask for DMA until there is no need, or nobody answers */
static void mcasp_ask(K2gMcasp *s, unsigned d)
{
    while (k2g_mcasp_asks(&s->core, d)) {
        unsigned level = s->core.dir[d].level;

        qemu_irq_pulse(s->dma[d]);
        if (s->core.dir[d].level == level) {
            break;
        }
    }
}

static void mcasp_send_flush(K2gMcasp *s)
{
    if (s->sent) {
        qemu_chr_fe_write_all(&s->chr, (uint8_t *)s->send,
                              s->sent * sizeof(s->send[0]));
        s->sent = 0;
    }
}

static void mcasp_hear(K2gMcasp *s)
{
    unsigned slot = s->core.dir[K2G_MCASP_TX].seen %
                    k2g_mcasp_slots(&s->core, K2G_MCASP_TX);
    int16_t v = (int32_t)s->core.shift[s->heard] >> 16;

    s->loudest = MAX(s->loudest, abs(v));

    if (slot == 0) {
        s->left = v;
    } else if (slot == 1 && s->speakers) {
        cdj_host_audio_put(s->speakers, s->left, v);
    }
}

/* The slot that has just begun */
static void mcasp_send(K2gMcasp *s)
{
    if (s->hears && s->core.dir[K2G_MCASP_TX].started) {
        mcasp_hear(s);
    }
    if (!s->core.dir[K2G_MCASP_TX].started ||
        !qemu_chr_fe_backend_connected(&s->chr)) {
        return;
    }
    if (s->sent + K2G_MCASP_SERS > ARRAY_SIZE(s->send)) {
        mcasp_send_flush(s);
    }
    for (unsigned i = 0; i < K2G_MCASP_SERS; i++) {
        if ((s->core.regs[MCASP_SRCTL / 4 + i] & 3) == 1) {
            s->send[s->sent++] = cpu_to_le32(s->core.shift[i]);
        }
    }
}

static int mcasp_can_feed(void *opaque)
{
    K2gMcasp *s = opaque;

    /* before the port runs there is no telling what a frame is */
    return k2g_mcasp_runs(&s->core, K2G_MCASP_RX) ?
           k2g_mcasp_feed_room(&s->core) * 4 - s->part_len : 0;
}

static void mcasp_feed(void *opaque, const uint8_t *buf, int len)
{
    K2gMcasp *s = opaque;

    for (int i = 0; i < len; i++) {
        s->part[s->part_len++] = buf[i];
        if (s->part_len == sizeof(s->part)) {
            k2g_mcasp_feed(&s->core, ldl_le_p(s->part));
            s->part_len = 0;
        }
    }
}

/* The port's own time. When it is not looked at for long, the DMA would run
 * through many buffers at once, which the program can only miss: that time is
 * lost to the port, as it is to the DSP. */
static uint64_t mcasp_now(K2gMcasp *s)
{
    uint64_t now;

    if (s->clock) {
        return qatomic_read(s->clock);
    }
    now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - s->lost;

    if (s->running && now - s->synced > LATE_NS) {
        s->lost += now - s->synced - LATE_NS;
        now = s->synced + LATE_NS;
    }
    s->synced = now;
    return now;
}

static uint64_t mcasp_sync(K2gMcasp *s)
{
    uint64_t now = mcasp_now(s);
    bool more = !s->busy;

    s->busy = true;                     /* the DMA may look at a register */
    while (more) {
        more = false;
        for (unsigned d = 0; d < 2; d++) {
            if (k2g_mcasp_step(&s->core, d, now)) {
                if (d == K2G_MCASP_TX) {
                    mcasp_send(s);
                }
                mcasp_ask(s, d);
                more = true;
            }
        }
        if (!more) {
            s->busy = false;
        }
    }
    return now;
}

static void mcasp_arm(K2gMcasp *s)
{
    bool running = k2g_mcasp_runs(&s->core, 0) || k2g_mcasp_runs(&s->core, 1);

    qatomic_set(&s->running, running);
    if (!running) {
        timer_del(s->timer);
        mcasp_send_flush(s);
    } else if (!s->clock && !timer_pending(s->timer)) {
        timer_mod(s->timer,
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + BATCH_NS);
    }
}

static void mcasp_tick(void *opaque)
{
    K2gMcasp *s = opaque;

    mcasp_sync(s);
    mcasp_arm(s);
    if (mcasp_can_feed(s) > 0) {
        qemu_chr_fe_accept_input(&s->chr);
    }
}

void k2g_mcasp_catch_up(K2gMcasp *s)
{
    if (!qatomic_read(&s->running)) {
        return;
    }
    if (s->clock) {
        bql_lock();
        mcasp_tick(s);
        bql_unlock();
    } else {
        qemu_bh_schedule(s->bh);
    }
}

static uint64_t mcasp_read(void *opaque, hwaddr off, unsigned size)
{
    K2gMcasp *s = opaque;
    uint64_t now = mcasp_sync(s);

    return k2g_mcasp_read(&s->core, off, now);
}

static void mcasp_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gMcasp *s = opaque;
    uint64_t now = mcasp_sync(s);

    k2g_mcasp_write(&s->core, off, val, now);
    mcasp_ask(s, K2G_MCASP_TX);
    mcasp_ask(s, K2G_MCASP_RX);
    mcasp_arm(s);
}

static uint64_t mcasp_port_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_mcasp_port_read(&K2G_MCASP(opaque)->core);
}

static void mcasp_port_write(void *opaque, hwaddr off, uint64_t val,
                             unsigned size)
{
    k2g_mcasp_port_write(&K2G_MCASP(opaque)->core, val);
}

static const MemoryRegionOps mcasp_ops = {
    .read = mcasp_read, .write = mcasp_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static const MemoryRegionOps mcasp_port_ops = {
    .read = mcasp_port_read, .write = mcasp_port_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void mcasp_reset(DeviceState *dev)
{
    K2gMcasp *s = K2G_MCASP(dev);

    k2g_mcasp_reset(&s->core);
    s->busy = false;
    s->sent = 0;
    s->part_len = 0;
    qatomic_set(&s->running, false);
    timer_del(s->timer);
    qemu_bh_cancel(s->bh);
}

static void mcasp_realize(DeviceState *dev, Error **errp)
{
    K2gMcasp *s = K2G_MCASP(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    memory_region_init_io(&s->mr, OBJECT(s), &mcasp_ops, s, "k2g.mcasp",
                          0x1500);
    memory_region_init_io(&s->port_mr, OBJECT(s), &mcasp_port_ops, s,
                          "k2g.mcasp-data", 0x400);
    /* the DMA answers from inside an access to the registers */
    s->port_mr.disable_reentrancy_guard = true;
    sysbus_init_mmio(sbd, &s->mr);
    sysbus_init_mmio(sbd, &s->port_mr);
    qdev_init_gpio_out_named(dev, &s->dma[K2G_MCASP_TX], "dma-tx", 1);
    qdev_init_gpio_out_named(dev, &s->dma[K2G_MCASP_RX], "dma-rx", 1);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, mcasp_tick, s);
    s->bh = qemu_bh_new(mcasp_tick, s);
    qemu_chr_fe_set_handlers(&s->chr, mcasp_can_feed, mcasp_feed, NULL, NULL,
                             s, NULL, true);
}

static const Property mcasp_props[] = {
    DEFINE_PROP_UINT32("hz", K2gMcasp, core.hz, 0),
    DEFINE_PROP_CHR("chardev", K2gMcasp, chr),
};

static void mcasp_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = mcasp_realize;
    device_class_set_legacy_reset(dc, mcasp_reset);
    device_class_set_props(dc, mcasp_props);
}

static const TypeInfo mcasp_info = {
    .name = TYPE_K2G_MCASP,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gMcasp),
    .class_init = mcasp_class_init,
};

static void mcasp_register(void)
{
    type_register_static(&mcasp_info);
}

type_init(mcasp_register)

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x McSPI as a master (AM335x TRM, chapter 24), the way the
 * DJM-900NXS2 main drives it in polled mode: CHxCONF gives the word length,
 * CHxCTRL.EN enables the channel, a write to CHxTX shifts a word out and the
 * slave's word is in CHxRX when CHxSTAT.RXS is set; TXS and EOT read set
 * while no word is in flight. The interrupt and DMA requests, the FIFO,
 * the turbo mode and the slave mode are not modelled.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/error-report.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/irq.h"
#include "migration/vmstate.h"
#include "am335x_mcspi.h"

#define REG_SYSCONFIG   0x110
#define REG_SYSSTATUS   0x114
#define REG_IRQSTATUS   0x118
#define REG_IRQENABLE   0x11c
#define REG_MODULCTRL   0x128
#define REG_CHBASE      0x12c
#define REG_CHSTRIDE    0x14
#define REG_XFERLEVEL   0x17c

#define CH_CONF         0x00
#define CH_STAT         0x04
#define CH_CTRL         0x08
#define CH_TX           0x0c
#define CH_RX           0x10

#define SYSCONFIG_SOFTRESET (1u << 1)
#define CONF_WL_SHIFT   7
#define STAT_RXS        (1u << 0)
#define STAT_TXS        (1u << 1)
#define STAT_EOT        (1u << 2)
#define CTRL_EN         (1u << 0)
#define CONF_DMAW       (1u << 14)
#define CONF_DMAR       (1u << 15)
#define TRACE_MAX       40

static unsigned word_bits(const Am335xMcspiChannel *c)
{
    return ((c->conf >> CONF_WL_SHIFT) & 0x1f) + 1;
}

static uint32_t word_mask(unsigned bits)
{
    return bits >= 32 ? 0xffffffffu : (1u << bits) - 1;
}

/* A DMA request goes out from a bottom half: a controller that moves the
 * word at once would write TX inside the register access that raised it, which
 * the memory API refuses as a re-entrant access. A slave that answers at once
 * has its whole frame moved here: a turn of the main loop for each word would
 * take longer than the wire. The answer is read before the next word goes
 * out, which would overwrite it. */
static void mcspi_bh(void *opaque)
{
    Am335xMcspi *s = opaque;

    while (s->pend_rx | s->pend_tx) {
        for (int i = 0; i < AM335X_MCSPI_CHANNELS; i++) {
            if (s->pend_rx >> i & 1) {
                s->pend_rx &= ~(1u << i);
                qemu_irq_pulse(s->dma_rx[i]);
            }
            if (s->pend_tx >> i & 1) {
                s->pend_tx &= ~(1u << i);
                qemu_irq_pulse(s->dma_tx[i]);
            }
        }
    }
}

/* Ask the DMA for the next TX word once the channel can take one. */
static void mcspi_tx_request(Am335xMcspi *s, int channel)
{
    Am335xMcspiChannel *c = &s->ch[channel];

    if ((c->ctrl & CTRL_EN) && (c->conf & CONF_DMAW) && !c->waiting &&
        !c->tx_req) {
        c->tx_req = true;
        s->pend_tx |= 1u << channel;
        qemu_bh_schedule(s->bh);
    }
}

/* A write that configures the channel asks again for the TX word: the DMA
 * request is a level, so the one left out after a frame's last word, which
 * the spent transfer could not take, is still up when the next frame is
 * armed. */
static void mcspi_tx_rearm(Am335xMcspi *s, int channel)
{
    s->ch[channel].tx_req = false;
    mcspi_tx_request(s, channel);
}

void am335x_mcspi_receive(Am335xMcspi *s, int channel, uint32_t word)
{
    Am335xMcspiChannel *c = &s->ch[channel];

    c->rx = word & word_mask(c->bits);
    c->rx_full = true;
    c->waiting = false;
    if (c->conf & CONF_DMAR) {
        s->pend_rx |= 1u << channel;
        qemu_bh_schedule(s->bh);
    }
    mcspi_tx_request(s, channel);
}

static void mcspi_trace(Am335xMcspi *s, hwaddr addr, uint64_t val)
{
    if (s->trace && s->traced++ < TRACE_MAX) {
        info_report("mcspi 0x%03x <- 0x%08x", (unsigned)addr, (unsigned)val);
    }
}

void am335x_mcspi_set_peer(Am335xMcspi *s, int channel,
                           const Am335xMcspiPeer *peer)
{
    s->ch[channel].peer = *peer;
}

static uint32_t channel_stat(const Am335xMcspiChannel *c)
{
    uint32_t stat = 0;

    if (c->rx_full) {
        stat |= STAT_RXS;
    }
    if (!c->waiting) {
        stat |= STAT_TXS | STAT_EOT;
    }
    return stat;
}

static uint64_t mcspi_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xMcspi *s = opaque;

    if (addr >= REG_CHBASE && addr < REG_CHBASE + AM335X_MCSPI_CHANNELS * REG_CHSTRIDE) {
        Am335xMcspiChannel *c = &s->ch[(addr - REG_CHBASE) / REG_CHSTRIDE];

        switch ((addr - REG_CHBASE) % REG_CHSTRIDE) {
        case CH_CONF:
            return c->conf;
        case CH_STAT:
            if (c->waiting && c->peer.wait) {
                c->peer.wait(c->peer.opaque);
            }
            return channel_stat(c);
        case CH_CTRL:
            return c->ctrl;
        case CH_TX:
            return c->tx;
        case CH_RX:
            c->rx_full = false;
            return c->rx;
        }
    }
    switch (addr) {
    case 0x00:                          /* revision */
        return 0x40300000;
    case REG_SYSCONFIG:
        return s->sysconfig;
    case REG_SYSSTATUS:
        return 1;                       /* reset done */
    case REG_IRQSTATUS:
        return s->irqstatus;
    case REG_IRQENABLE:
        return s->irqenable;
    case REG_MODULCTRL:
        return s->modulctrl;
    case REG_XFERLEVEL:
        return s->xferlevel;
    }
    qemu_log_mask(LOG_UNIMP, "am335x-mcspi: read of 0x%x\n", (unsigned)addr);
    return 0;
}

static void mcspi_reset(DeviceState *dev)
{
    Am335xMcspi *s = AM335X_MCSPI(dev);

    s->sysconfig = s->modulctrl = s->irqstatus = s->irqenable = 0;
    s->xferlevel = 0;
    s->pend_tx = s->pend_rx = 0;
    for (int i = 0; i < AM335X_MCSPI_CHANNELS; i++) {
        Am335xMcspiChannel *c = &s->ch[i];

        c->conf = c->ctrl = c->tx = c->rx = 0;
        c->rx_full = c->waiting = c->tx_req = false;
    }
}

static void mcspi_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xMcspi *s = opaque;

    if (addr >= REG_CHBASE && addr < REG_CHBASE + AM335X_MCSPI_CHANNELS * REG_CHSTRIDE) {
        Am335xMcspiChannel *c = &s->ch[(addr - REG_CHBASE) / REG_CHSTRIDE];

        switch ((addr - REG_CHBASE) % REG_CHSTRIDE) {
        case CH_CONF:
            mcspi_trace(s, addr, val);
            c->conf = val;
            mcspi_tx_rearm(s, c - s->ch);
            break;
        case CH_CTRL:
            mcspi_trace(s, addr, val);
            c->ctrl = val;
            mcspi_tx_rearm(s, c - s->ch);
            break;
        case CH_TX:
            c->tx_req = false;
            c->tx = val;
            if (!(c->ctrl & CTRL_EN)) {
                break;
            }
            c->bits = word_bits(c);
            c->rx_full = false;
            if (c->peer.xfer) {
                c->waiting = true;
                c->peer.xfer(c->peer.opaque, val & word_mask(c->bits), c->bits);
            } else {
                am335x_mcspi_receive(s, (addr - REG_CHBASE) / REG_CHSTRIDE, 0);
            }
            break;
        }
        return;
    }
    switch (addr) {
    case REG_SYSCONFIG:
        if (val & SYSCONFIG_SOFTRESET) {
            mcspi_reset(DEVICE(s));
            val &= ~SYSCONFIG_SOFTRESET;
        }
        s->sysconfig = val;
        break;
    case REG_IRQSTATUS:
        s->irqstatus &= ~(uint32_t)val;
        break;
    case REG_IRQENABLE:
        s->irqenable = val;
        break;
    case REG_MODULCTRL:
        mcspi_trace(s, addr, val);
        s->modulctrl = val;
        break;
    case REG_XFERLEVEL:
        mcspi_trace(s, addr, val);
        s->xferlevel = val;
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "am335x-mcspi: write of 0x%x to 0x%x\n",
                      (unsigned)val, (unsigned)addr);
    }
}

static const MemoryRegionOps mcspi_ops = {
    .read = mcspi_read,
    .write = mcspi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static const Property mcspi_props[] = {
    DEFINE_PROP_BOOL("trace", Am335xMcspi, trace, false),
};

static void mcspi_realize(DeviceState *dev, Error **errp)
{
    Am335xMcspi *s = AM335X_MCSPI(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &mcspi_ops, s,
                          TYPE_AM335X_MCSPI, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    qdev_init_gpio_out_named(dev, s->dma_tx, "dma-tx", AM335X_MCSPI_CHANNELS);
    qdev_init_gpio_out_named(dev, s->dma_rx, "dma-rx", AM335X_MCSPI_CHANNELS);
    s->bh = qemu_bh_new(mcspi_bh, s);
}

static const VMStateDescription vmstate_mcspi = {
    .name = TYPE_AM335X_MCSPI,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(sysconfig, Am335xMcspi),
        VMSTATE_UINT32(modulctrl, Am335xMcspi),
        VMSTATE_UINT32(irqstatus, Am335xMcspi),
        VMSTATE_UINT32(irqenable, Am335xMcspi),
        VMSTATE_UINT32(xferlevel, Am335xMcspi),
        VMSTATE_END_OF_LIST()
    }
};

static void mcspi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = mcspi_realize;
    device_class_set_legacy_reset(dc, mcspi_reset);
    device_class_set_props(dc, mcspi_props);
    dc->vmsd = &vmstate_mcspi;
}

static const TypeInfo mcspi_info = {
    .name = TYPE_AM335X_MCSPI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xMcspi),
    .class_init = mcspi_class_init,
};

static void mcspi_register_types(void)
{
    type_register_static(&mcspi_info);
}

type_init(mcspi_register_types)

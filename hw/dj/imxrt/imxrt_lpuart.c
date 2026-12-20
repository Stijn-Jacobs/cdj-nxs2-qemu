/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx LPUART, to a chardev. Transmission is instant, so TDRE and TC
 * always read set; received bytes wait in the 4-word FIFO the RT1050's
 * LPUART PARAM reports, and with BAUD.RDMAE set raise the receive DMA
 * request while any wait.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "chardev/char-fe.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtLpuart, IMXRT_LPUART)

#define RXFIFO 4

enum {
    VERID = 0x00, PARAM = 0x04, GLOBAL = 0x08, PINCFG = 0x0C, BAUD = 0x10,
    STAT = 0x14, CTRL = 0x18, DATA = 0x1C, MATCH = 0x20, MODIR = 0x24,
    FIFO = 0x28, WATER = 0x2C,
};

#define BAUD_RDMAE (1u << 21)
#define STAT_TDRE (1u << 23)
#define STAT_TC   (1u << 22)
#define STAT_RDRF (1u << 21)
#define STAT_IDLE (1u << 20)
#define STAT_W1C  0xC01F0000u       /* LBKDIF RXEDGIF IDLE OR NF FE PF */
#define CTRL_TIE  (1u << 23)
#define CTRL_TCIE (1u << 22)
#define CTRL_RIE  (1u << 21)
#define CTRL_ILIE (1u << 20)
#define CTRL_TE   (1u << 19)
#define CTRL_RE   (1u << 18)
#define FIFO_TXEMPT  (1u << 23)
#define FIFO_RXEMPT  (1u << 22)
#define FIFO_TXFLUSH (1u << 15)
#define FIFO_RXFLUSH (1u << 14)
#define FIFO_RXFE    (1u << 3)
#define FIFO_SIZES   0x11u          /* 4 words each way */
#define DATA_RXEMPT  (1u << 12)

struct ImxrtLpuart {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    CharFrontend chr;
    qemu_irq irq, dma_rx;
    uint32_t baud, stat, ctrl, fifo, water, modir, match, pincfg;
    uint8_t rx[RXFIFO];
    unsigned rx_head, rx_count;
};

static void lpuart_update(ImxrtLpuart *s)
{
    unsigned rxwater = (s->water >> 16) & 3;

    s->stat |= STAT_TDRE | STAT_TC;
    if (s->rx_count > ((s->fifo & FIFO_RXFE) ? rxwater : 0))
        s->stat |= STAT_RDRF;
    else
        s->stat &= ~STAT_RDRF;
    qemu_set_irq(s->irq, ((s->ctrl & CTRL_TIE) && (s->stat & STAT_TDRE)) ||
                         ((s->ctrl & CTRL_TCIE) && (s->stat & STAT_TC)) ||
                         ((s->ctrl & CTRL_RIE) && (s->stat & STAT_RDRF)) ||
                         ((s->ctrl & CTRL_ILIE) && (s->stat & STAT_IDLE)));
    qemu_set_irq(s->dma_rx, (s->baud & BAUD_RDMAE) && s->rx_count);
}

static void lpuart_reset(DeviceState *dev)
{
    ImxrtLpuart *s = IMXRT_LPUART(dev);

    s->baud = 0x0F000004;
    s->stat = STAT_TDRE | STAT_TC;
    s->ctrl = 0;
    s->fifo = FIFO_TXEMPT | FIFO_RXEMPT | FIFO_SIZES;
    s->water = s->modir = s->match = s->pincfg = 0;
    s->rx_head = s->rx_count = 0;
    lpuart_update(s);
}

static uint64_t lpuart_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtLpuart *s = opaque;
    uint32_t v;

    switch (off) {
    case VERID:  return 0x04010003;
    case PARAM:  return 0x0202;
    case GLOBAL: return 0;
    case PINCFG: return s->pincfg;
    case BAUD:   return s->baud;
    case STAT:   return s->stat;
    case CTRL:   return s->ctrl;
    case MATCH:  return s->match;
    case MODIR:  return s->modir;
    case FIFO:
        return (s->fifo & ~FIFO_RXEMPT) | (s->rx_count ? 0 : FIFO_RXEMPT);
    case WATER:
        return (s->water & 0x00030003) | s->rx_count << 24;
    case DATA:
        if (!s->rx_count)
            return DATA_RXEMPT;
        v = s->rx[s->rx_head];
        s->rx_head = (s->rx_head + 1) % RXFIFO;
        s->rx_count--;
        lpuart_update(s);
        qemu_chr_fe_accept_input(&s->chr);
        return v | (s->rx_count ? 0 : DATA_RXEMPT);
    }
    qemu_log_mask(LOG_UNIMP, "imxrt.lpuart: read of 0x%02x\n", (unsigned)off);
    return 0;
}

static void lpuart_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtLpuart *s = opaque;
    uint8_t ch;

    switch (off) {
    case GLOBAL:
        if (val & 2)
            lpuart_reset(DEVICE(s));
        return;
    case PINCFG: s->pincfg = val; return;
    case BAUD:   s->baud = val; break;
    case MATCH:  s->match = val; return;
    case MODIR:  s->modir = val; return;
    case WATER:  s->water = val & 0x00030003; return;
    case STAT:
        s->stat &= ~(val & STAT_W1C);
        break;
    case CTRL:
        s->ctrl = val;
        break;
    case FIFO:
        if (val & FIFO_RXFLUSH)
            s->rx_head = s->rx_count = 0;
        s->fifo = (s->fifo & (FIFO_TXEMPT | FIFO_SIZES)) |
                  (val & 0x00031FC8 & ~(FIFO_TXFLUSH | FIFO_RXFLUSH));
        break;
    case DATA:
        if (s->ctrl & CTRL_TE) {
            ch = val;
            qemu_chr_fe_write_all(&s->chr, &ch, 1);
        }
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "imxrt.lpuart: write of 0x%02x\n",
                      (unsigned)off);
        return;
    }
    lpuart_update(s);
}

static const MemoryRegionOps lpuart_ops = {
    .read = lpuart_read,
    .write = lpuart_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static int lpuart_can_receive(void *opaque)
{
    ImxrtLpuart *s = opaque;

    return (s->ctrl & CTRL_RE) ? RXFIFO - s->rx_count : 0;
}

static void lpuart_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtLpuart *s = opaque;

    for (int i = 0; i < size && s->rx_count < RXFIFO; i++)
        s->rx[(s->rx_head + s->rx_count++) % RXFIFO] = buf[i];
    s->stat |= STAT_IDLE;
    lpuart_update(s);
}

static void lpuart_realize(DeviceState *dev, Error **errp)
{
    ImxrtLpuart *s = IMXRT_LPUART(dev);

    qemu_chr_fe_set_handlers(&s->chr, lpuart_can_receive, lpuart_receive,
                             NULL, NULL, s, NULL, true);
}

static void lpuart_init(Object *obj)
{
    ImxrtLpuart *s = IMXRT_LPUART(obj);

    memory_region_init_io(&s->mr, obj, &lpuart_ops, s, TYPE_IMXRT_LPUART,
                          0x4000);
    /* The eDMA a BAUD write starts reads the bytes through DATA. */
    s->mr.disable_reentrancy_guard = true;
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dma_rx, "dma-rx", 1);
}

static const Property lpuart_properties[] = {
    DEFINE_PROP_CHR("chardev", ImxrtLpuart, chr),
};

static void lpuart_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = lpuart_realize;
    device_class_set_legacy_reset(dc, lpuart_reset);
    device_class_set_props(dc, lpuart_properties);
}

static const TypeInfo lpuart_info = {
    .name = TYPE_IMXRT_LPUART,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtLpuart),
    .instance_init = lpuart_init,
    .class_init = lpuart_class_init,
};

static void lpuart_register_types(void)
{
    type_register_static(&lpuart_info);
}

type_init(lpuart_register_types)

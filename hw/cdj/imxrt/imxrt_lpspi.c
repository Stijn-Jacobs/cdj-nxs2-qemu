/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx LPSPI, master or slave, its far end a chardev carrying the
 * wire's bytes, most significant first, (FRAMESZ + 1) / 8 bytes per word (4
 * for frames longer than 32 bits).
 *
 * As master a word leaves the moment it is written to TDR; the word clocked
 * in at the same time is the next one the far end has sent, or 0 when it has
 * sent none. As slave every word the far end sends is clocked in, and the
 * word in the TX FIFO (0 on underrun) goes back to it, so the far end reads
 * as many bytes as it writes. FIFOs are the RT's 16 words; the DMA request
 * lines follow TDF and RDF.
 */
#include "qemu/osdep.h"
#include "qemu/fifo8.h"
#include "qemu/log.h"
#include "chardev/char-fe.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtLpspi, IMXRT_LPSPI)

#define FIFO 16

enum {
    VERID = 0x00, PARAM = 0x04, CR = 0x10, SR = 0x14, IER = 0x18, DER = 0x1C,
    CFGR0 = 0x20, CFGR1 = 0x24, DMR0 = 0x30, DMR1 = 0x34, CCR = 0x40,
    FCR = 0x58, FSR = 0x5C, TCR = 0x60, TDR = 0x64, RSR = 0x70, RDR = 0x74,
};

#define CR_MEN    (1u << 0)
#define CR_RST    (1u << 1)
#define CR_RTF    (1u << 8)
#define CR_RRF    (1u << 9)
#define SR_TDF    (1u << 0)
#define SR_RDF    (1u << 1)
#define SR_WCF    (1u << 8)
#define SR_FCF    (1u << 9)
#define SR_TCF    (1u << 10)
#define SR_TEF    (1u << 11)
#define SR_REF    (1u << 12)
#define SR_W1C    0x3F00u
#define DER_TDDE  (1u << 0)
#define DER_RDDE  (1u << 1)
#define CFGR1_MASTER (1u << 0)
#define TCR_CONT  (1u << 21)
#define TCR_TXMSK (1u << 18)
#define TCR_RXMSK (1u << 19)
#define RSR_RXEMPTY (1u << 1)

struct ImxrtLpspi {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    CharFrontend chr;
    qemu_irq irq, dma_tx, dma_rx;
    uint32_t cr, sr, ier, der, cfgr0, cfgr1, dmr0, dmr1, ccr, fcr, tcr;
    uint32_t tx[FIFO], rx[FIFO];
    unsigned tx_head, tx_count, rx_head, rx_count;
    Fifo8 miso;                 /* master: bytes the far end has sent */
    uint32_t in_word;           /* slave: the word being clocked in */
    unsigned in_bytes;
};

static unsigned word_bytes(ImxrtLpspi *s)
{
    unsigned bits = (s->tcr & 0xFFF) + 1;

    return bits >= 32 ? 4 : (bits + 7) / 8;
}

static void lpspi_update(ImxrtLpspi *s)
{
    unsigned txwater = s->fcr & 0xF, rxwater = s->fcr >> 16 & 0xF;
    bool en = s->cr & CR_MEN;

    s->sr &= ~(SR_TDF | SR_RDF);
    if (s->tx_count <= txwater)
        s->sr |= SR_TDF;
    if (s->rx_count > rxwater)
        s->sr |= SR_RDF;
    qemu_set_irq(s->irq, !!(s->sr & s->ier & (SR_W1C | SR_TDF | SR_RDF)));
    qemu_set_irq(s->dma_tx, en && (s->der & DER_TDDE) && (s->sr & SR_TDF));
    qemu_set_irq(s->dma_rx, en && (s->der & DER_RDDE) && (s->sr & SR_RDF));
}

static void rx_push(ImxrtLpspi *s, uint32_t word)
{
    if (s->tcr & TCR_RXMSK)
        return;
    if (s->rx_count == FIFO) {
        s->sr |= SR_REF;
        return;
    }
    s->rx[(s->rx_head + s->rx_count++) % FIFO] = word;
}

static uint32_t tx_pop(ImxrtLpspi *s)
{
    uint32_t word = s->tx[s->tx_head];

    s->tx_head = (s->tx_head + 1) % FIFO;
    s->tx_count--;
    return word;
}

static void send_word(ImxrtLpspi *s, uint32_t word)
{
    unsigned n = word_bytes(s);
    uint8_t b[4];

    for (unsigned i = 0; i < n; i++)
        b[i] = word >> (8 * (n - 1 - i));
    qemu_chr_fe_write_all(&s->chr, b, n);
}

/* Master: clocks out every queued word. */
static void master_shift(ImxrtLpspi *s)
{
    unsigned n = word_bytes(s);

    while (s->tx_count) {
        uint32_t in = 0;

        send_word(s, tx_pop(s));
        if (fifo8_num_used(&s->miso) >= n)
            for (unsigned i = 0; i < n; i++)
                in = in << 8 | fifo8_pop(&s->miso);
        rx_push(s, in);
        s->sr |= SR_WCF;
    }
    s->sr |= SR_TCF | (s->tcr & TCR_CONT ? 0 : SR_FCF);
}

static void lpspi_reset(DeviceState *dev)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    s->cr = s->sr = s->ier = s->der = s->cfgr0 = s->cfgr1 = 0;
    s->dmr0 = s->dmr1 = s->ccr = s->fcr = 0;
    s->tcr = 0x1F;
    s->tx_head = s->tx_count = s->rx_head = s->rx_count = 0;
    s->in_word = s->in_bytes = 0;
    fifo8_reset(&s->miso);
    lpspi_update(s);
}

static uint64_t lpspi_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtLpspi *s = opaque;
    uint32_t v;

    switch (off) {
    case VERID: return 0x01020004;
    case PARAM: return 0x00000404;
    case CR:    return s->cr;
    case SR:    return s->sr;
    case IER:   return s->ier;
    case DER:   return s->der;
    case CFGR0: return s->cfgr0;
    case CFGR1: return s->cfgr1;
    case DMR0:  return s->dmr0;
    case DMR1:  return s->dmr1;
    case CCR:   return s->ccr;
    case FCR:   return s->fcr;
    case FSR:   return s->tx_count | s->rx_count << 16;
    case TCR:   return s->tcr;
    case RSR:   return s->rx_count ? 0 : RSR_RXEMPTY;
    case RDR:
        if (!s->rx_count)
            return 0;
        v = s->rx[s->rx_head];
        s->rx_head = (s->rx_head + 1) % FIFO;
        s->rx_count--;
        lpspi_update(s);
        qemu_chr_fe_accept_input(&s->chr);
        return v;
    }
    qemu_log_mask(LOG_UNIMP, "imxrt.lpspi: read of 0x%02x\n", (unsigned)off);
    return 0;
}

static void lpspi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtLpspi *s = opaque;

    switch (off) {
    case CR:
        if (val & CR_RST) {
            lpspi_reset(DEVICE(s));
            s->cr = val & ~(CR_RTF | CR_RRF);
            break;
        }
        if (val & CR_RTF)
            s->tx_head = s->tx_count = 0;
        if (val & CR_RRF)
            s->rx_head = s->rx_count = 0;
        s->cr = val & 0xB;
        break;
    case SR:    s->sr &= ~(val & SR_W1C); break;
    case IER:   s->ier = val; break;
    case DER:   s->der = val & 3; break;
    case CFGR0: s->cfgr0 = val; break;
    case CFGR1: s->cfgr1 = val; break;
    case DMR0:  s->dmr0 = val; break;
    case DMR1:  s->dmr1 = val; break;
    case CCR:   s->ccr = val; break;
    case FCR:   s->fcr = val & 0x000F000F; break;
    case TCR:
        s->tcr = val;
        break;
    case TDR:
        if (s->tx_count < FIFO)
            s->tx[(s->tx_head + s->tx_count++) % FIFO] = val;
        if ((s->cr & CR_MEN) && (s->cfgr1 & CFGR1_MASTER))
            master_shift(s);
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "imxrt.lpspi: write of 0x%02x\n",
                      (unsigned)off);
        return;
    }
    lpspi_update(s);
}

static const MemoryRegionOps lpspi_ops = {
    .read = lpspi_read,
    .write = lpspi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static int lpspi_can_receive(void *opaque)
{
    ImxrtLpspi *s = opaque;

    if (s->cfgr1 & CFGR1_MASTER)
        return fifo8_num_free(&s->miso);
    if (!(s->cr & CR_MEN) || s->rx_count == FIFO)
        return 0;
    /* One word at a time, so the eDMA runs between words as it keeps pace
     * with the clock on the chip: it refills the TX FIFO a whole frame
     * arriving at once would otherwise find empty after its first word. */
    return word_bytes(s) - s->in_bytes;
}

static void lpspi_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtLpspi *s = opaque;
    unsigned n = word_bytes(s);

    if (s->cfgr1 & CFGR1_MASTER) {
        fifo8_push_all(&s->miso, buf, MIN(size, fifo8_num_free(&s->miso)));
        return;
    }
    for (int i = 0; i < size; i++) {
        s->in_word = s->in_word << 8 | buf[i];
        if (++s->in_bytes < n)
            continue;
        rx_push(s, s->in_word);
        if (s->tx_count) {
            send_word(s, tx_pop(s));
        } else {
            s->sr |= SR_TEF;
            send_word(s, 0);
        }
        s->in_word = s->in_bytes = 0;
        s->sr |= SR_WCF;
    }
    lpspi_update(s);
}

static void lpspi_realize(DeviceState *dev, Error **errp)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    fifo8_create(&s->miso, 4096);
    qemu_chr_fe_set_handlers(&s->chr, lpspi_can_receive, lpspi_receive,
                             NULL, NULL, s, NULL, true);
}

static void lpspi_init(Object *obj)
{
    ImxrtLpspi *s = IMXRT_LPSPI(obj);
    SysBusDevice *sbd = SYS_BUS_DEVICE(obj);

    memory_region_init_io(&s->mr, obj, &lpspi_ops, s, TYPE_IMXRT_LPSPI,
                          0x4000);
    sysbus_init_mmio(sbd, &s->mr);
    sysbus_init_irq(sbd, &s->irq);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dma_tx, "dma-tx", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dma_rx, "dma-rx", 1);
}

static const Property lpspi_properties[] = {
    DEFINE_PROP_CHR("chardev", ImxrtLpspi, chr),
};

static void lpspi_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = lpspi_realize;
    device_class_set_legacy_reset(dc, lpspi_reset);
    device_class_set_props(dc, lpspi_properties);
}

static const TypeInfo lpspi_info = {
    .name = TYPE_IMXRT_LPSPI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtLpspi),
    .instance_init = lpspi_init,
    .class_init = lpspi_class_init,
};

static void lpspi_register_types(void)
{
    type_register_static(&lpspi_info);
}

type_init(lpspi_register_types)

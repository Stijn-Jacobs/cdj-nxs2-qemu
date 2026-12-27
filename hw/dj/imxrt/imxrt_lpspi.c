/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx LPSPI, master or slave, its far end a chardev carrying the
 * wire's bytes, most significant first, (FRAMESZ + 1) / 8 bytes per word (4
 * for frames longer than 32 bits).
 *
 * As master a word is clocked the moment it is written to TDR; the word clocked
 * in at the same time is the next one the far end has sent, or 0 when it has
 * sent none. As slave every word the far end sends is clocked in, and the
 * word in the TX FIFO goes back to it, so the far end reads as many bytes as
 * it writes. A slave with no word to send holds the far end off, before a
 * frame and within one: the players' MCUs raise a ready line once the next
 * transfer is set up, and the master clocks no frame before it. What the far
 * end sends early waits here until it can be clocked in. Some firmware sets
 * its transfer going only on the edge of a start line the master raises for each
 * frame: "start" rises for a frame that waits while "ready", the MCU's own
 * line, is up. FIFOs are the RT's 16 words; the DMA request lines follow TDF
 * and RDF.
 *
 * "gap-ns" is the least time on the chip's clock from the end of a slave's
 * frame to the start of the next. The master pauses between frames by the
 * computer's clock, and while the chip runs behind that, two of them would
 * reach firmware that looks for a frame every 2 ms within one look, and the
 * first would be lost.
 *
 * With a DSP boot ROM on its wire (imxrt_dsprom.h) a master talks to that
 * until the DSP has started, and to the far end from then on.
 */
#include "qemu/osdep.h"
#include "qemu/fifo8.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "chardev/char-fe.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"
#include "imxrt_dsprom.h"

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
#define SR_REF    (1u << 12)
#define SR_W1C    0x3F00u
#define DER_TDDE  (1u << 0)
#define DER_RDDE  (1u << 1)
#define CFGR1_MASTER (1u << 0)
#define TCR_CONT  (1u << 21)
#define TCR_TXMSK (1u << 18)
#define TCR_RXMSK (1u << 19)
#define RSR_RXEMPTY (1u << 1)

/* How long a slave keeps the words of an unfinished transfer before it sends
 * them on: the far end may stop short of the length the firmware set up. */
#define OUT_WAIT_NS (1 * SCALE_MS)

/* A master's words go to the far end together, this long after the first: the
 * firmware writes a frame's words back to back, and each write to the socket
 * costs more than the word's emulation. */
#define MASTER_OUT_WAIT_NS (20 * SCALE_US)

/* From the ready line to the start line, and to the next one while no word is
 * clocked. The firmware raises ready before it notes that it waits for the
 * start, and the players' masters offer a frame every millisecond. */
#define START_WAIT_NS (100 * SCALE_US)
#define START_AGAIN_NS (1 * SCALE_MS)

/* Between two changes of the ready line of a booted DSP that nothing runs. */
#define DSP_READY_NS (2 * SCALE_MS)

struct ImxrtLpspi {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    CharFrontend chr;
    qemu_irq irq, dma_tx, dma_rx;
    uint32_t cr, sr, ier, der, cfgr0, cfgr1, dmr0, dmr1, ccr, fcr, tcr;
    uint32_t tx[FIFO], rx[FIFO];
    unsigned tx_head, tx_count, rx_head, rx_count;
    Fifo8 in;                   /* bytes the far end has sent, not yet shifted */
    uint8_t out[256];           /* words shifted out, not yet on the chardev */
    unsigned out_len;
    QEMUTimer *out_timer;
    QEMUTimer *start_timer;
    qemu_irq start;
    bool ready;
    uint64_t gap_ns;            /* 0: a frame is clocked in as it comes */
    int64_t frame_end;
    QEMUTimer *gap_timer;
    imxrt_dsprom *dsprom;       /* NULL without one on the wire */
    QEMUTimer *dsp_timer;
    qemu_irq dsp_ready;
    bool dsp_level;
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

static void out_flush(void *opaque)
{
    ImxrtLpspi *s = opaque;

    timer_del(s->out_timer);
    if (s->out_len)
        qemu_chr_fe_write_all(&s->chr, s->out, s->out_len);
    s->out_len = 0;
}

static void start_raise(void *opaque)
{
    ImxrtLpspi *s = opaque;

    qemu_irq_lower(s->start);
    qemu_irq_raise(s->start);
    timer_mod(s->start_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + START_AGAIN_NS);
}

static void start_stop(ImxrtLpspi *s)
{
    timer_del(s->start_timer);
    qemu_irq_lower(s->start);
}

static void start_offer(ImxrtLpspi *s)
{
    if (s->ready && !fifo8_is_empty(&s->in) && !timer_pending(s->start_timer)) {
        timer_mod(s->start_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + START_WAIT_NS);
    }
}

static void ready_changed(void *opaque, int n, int level)
{
    ImxrtLpspi *s = opaque;

    s->ready = level;
    if (s->ready)
        start_offer(s);
    else
        start_stop(s);
}

static void out_word(ImxrtLpspi *s, uint32_t word)
{
    if (s->out_len + 4 > sizeof(s->out))
        out_flush(s);
    for (int i = word_bytes(s) - 1; i >= 0; i--)
        s->out[s->out_len++] = word >> (8 * i);
}

static uint32_t in_word(ImxrtLpspi *s)
{
    uint32_t word = 0;

    for (unsigned i = 0; i < word_bytes(s); i++)
        word = word << 8 | fifo8_pop(&s->in);
    return word;
}

static uint32_t dsprom_word(ImxrtLpspi *s, uint32_t word)
{
    uint32_t in = 0;

    for (int i = word_bytes(s) - 1; i >= 0; i--)
        in = in << 8 | imxrt_dsprom_clock(s->dsprom, word >> (8 * i));
    return in;
}

/* The firmware sends the DSP a frame each time its ready line changes, and
 * tasks that queue settings for it wait for that. With no program behind the
 * booted DSP the line still changes, so the frames go, answered with zeros. */
static void dsp_ready(void *opaque)
{
    ImxrtLpspi *s = opaque;

    s->dsp_level = !s->dsp_level;
    qemu_set_irq(s->dsp_ready, s->dsp_level);
    timer_mod(s->dsp_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + DSP_READY_NS);
}

/* Master: clocks out every queued word. */
static void master_shift(ImxrtLpspi *s)
{
    unsigned n = word_bytes(s);

    while (s->tx_count) {
        uint32_t in = 0;

        if (s->dsprom && !imxrt_dsprom_started(s->dsprom)) {
            in = dsprom_word(s, tx_pop(s));
            if (imxrt_dsprom_started(s->dsprom) && !qemu_chr_fe_backend_connected(&s->chr))
                timer_mod(s->dsp_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + DSP_READY_NS);
        } else {
            out_word(s, tx_pop(s));
            if (fifo8_num_used(&s->in) >= n)
                in = in_word(s);
        }
        rx_push(s, in);
        s->sr |= SR_WCF;
    }
    if (s->out_len && !timer_pending(s->out_timer))
        timer_mod(s->out_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + MASTER_OUT_WAIT_NS);
    s->sr |= SR_TCF | (s->tcr & TCR_CONT ? 0 : SR_FCF);
}

/* Slave: clocks in what the far end has sent, as far as the FIFOs go. */
static void slave_shift(ImxrtLpspi *s)
{
    unsigned n = word_bytes(s);
    bool shifted = false, refused = fifo8_is_full(&s->in);

    if (!(s->cr & CR_MEN) || (s->cfgr1 & CFGR1_MASTER) || timer_pending(s->gap_timer))
        return;
    while (fifo8_num_used(&s->in) >= n && s->rx_count < FIFO &&
           (s->tx_count || (s->tcr & TCR_TXMSK))) {
        rx_push(s, in_word(s));
        out_word(s, s->tx_count ? tx_pop(s) : 0);
        shifted = true;
    }
    if (!shifted)
        return;
    start_stop(s);
    s->sr |= SR_WCF;
    if (fifo8_is_empty(&s->in)) {
        s->frame_end = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        out_flush(s);
    } else {
        timer_mod(s->out_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + OUT_WAIT_NS);
    }
    /* Wakes the main loop, so only when there was no room for more. */
    if (refused)
        qemu_chr_fe_accept_input(&s->chr);
}

static void lpspi_reset(DeviceState *dev)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    /* What the far end of a slave has yet to be clocked for stays on its wire. */
    if (s->cfgr1 & CFGR1_MASTER)
        fifo8_reset(&s->in);
    s->cr = s->sr = s->ier = s->der = s->cfgr0 = s->cfgr1 = 0;
    s->dmr0 = s->dmr1 = s->ccr = s->fcr = 0;
    s->tcr = 0x1F;
    s->tx_head = s->tx_count = s->rx_head = s->rx_count = 0;
    out_flush(s);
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
        slave_shift(s);
        lpspi_update(s);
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
        slave_shift(s);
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
        slave_shift(s);
        break;
    case TDR:
        if (s->tx_count < FIFO)
            s->tx[(s->tx_head + s->tx_count++) % FIFO] = val;
        if ((s->cr & CR_MEN) && (s->cfgr1 & CFGR1_MASTER))
            master_shift(s);
        else
            slave_shift(s);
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

    return fifo8_num_free(&s->in);
}

/* A frame of the far end is on the wire. */
static void frame_in(void *opaque)
{
    ImxrtLpspi *s = opaque;

    start_offer(s);
    slave_shift(s);
    lpspi_update(s);
}

static void lpspi_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtLpspi *s = opaque;

    if (s->gap_ns && !(s->cfgr1 & CFGR1_MASTER) && fifo8_is_empty(&s->in) &&
        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) < s->frame_end + (int64_t)s->gap_ns)
        timer_mod(s->gap_timer, s->frame_end + s->gap_ns);
    fifo8_push_all(&s->in, buf, size);
    if (!timer_pending(s->gap_timer))
        frame_in(s);
}

/* The firmware's own CR.RST leaves the DSP running; the board's reset does not. */
static void lpspi_machine_reset(DeviceState *dev)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    if (s->dsprom)
        imxrt_dsprom_reset(s->dsprom);
    timer_del(s->dsp_timer);
    timer_del(s->gap_timer);
    s->frame_end = -(int64_t)s->gap_ns;
    lpspi_reset(dev);
}

int imxrt_lpspi_boot_dsp(DeviceState *dev, const uint8_t *flash, size_t size)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    s->dsprom = g_new0(imxrt_dsprom, 1);
    return imxrt_dsprom_init(s->dsprom, flash, size);
}

static void lpspi_realize(DeviceState *dev, Error **errp)
{
    ImxrtLpspi *s = IMXRT_LPSPI(dev);

    fifo8_create(&s->in, 4096);
    s->out_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, out_flush, s);
    s->start_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, start_raise, s);
    s->gap_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, frame_in, s);
    s->dsp_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dsp_ready, s);
    qemu_chr_fe_set_handlers(&s->chr, lpspi_can_receive, lpspi_receive,
                             NULL, NULL, s, NULL, true);
}

static void lpspi_init(Object *obj)
{
    ImxrtLpspi *s = IMXRT_LPSPI(obj);
    SysBusDevice *sbd = SYS_BUS_DEVICE(obj);

    memory_region_init_io(&s->mr, obj, &lpspi_ops, s, TYPE_IMXRT_LPSPI,
                          0x4000);
    /* The eDMA a DER write starts moves the words through TDR and RDR. */
    s->mr.disable_reentrancy_guard = true;
    sysbus_init_mmio(sbd, &s->mr);
    sysbus_init_irq(sbd, &s->irq);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dma_tx, "dma-tx", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dma_rx, "dma-rx", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->start, "start", 1);
    qdev_init_gpio_out_named(DEVICE(obj), &s->dsp_ready, "dsp-ready", 1);
    qdev_init_gpio_in_named(DEVICE(obj), ready_changed, "ready", 1);
}

static const Property lpspi_properties[] = {
    DEFINE_PROP_CHR("chardev", ImxrtLpspi, chr),
    DEFINE_PROP_UINT64("gap-ns", ImxrtLpspi, gap_ns, 0),
};

static void lpspi_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = lpspi_realize;
    device_class_set_legacy_reset(dc, lpspi_machine_reset);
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

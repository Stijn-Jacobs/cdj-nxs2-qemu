/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 serial sound interface, SSIF0-5 at 0xFFFF0000 + n * 0x800 (manual
 * section 21):
 *
 *   +0x00 SSICR    CKS 30, TUIEN 29, TOIEN 28, RUIEN 27, ROIEN 26, IIEN 25,
 *                  CHNL 23:22, DWL 21:19, SWL 18:16, SCKD 15 and SWSD 14
 *                  (both: this end clocks), CKDV 7:4, MUEN 3, TEN 1, REN 0
 *   +0x04 SSISR    TUIRQ 29, TOIRQ 28, RUIRQ 27, ROIRQ 26 (writing 0
 *                  clears), IIRQ 25, IDST 0
 *   +0x10 SSIFCR   TTRG 7:6, RTRG 5:4, TIE 3, RIE 2, TFRST 1, RFRST 0
 *   +0x14 SSIFSR   TDC 27:24, TDE 16, RDC 11:8, RDF 0
 *   +0x18 SSIFTDR, +0x1C SSIFRDR: FIFOs of eight 32-bit words
 *   +0x20 SSITDMR  CONT 8, TDM 0
 *
 * A channel moves words only while a bit clock runs: its own, the board's
 * oversampling clock divided by CKDV, or as a slave the one from outside,
 * which the board gives as a frame rate. With no clock an enabled channel
 * fills its transmit FIFO, stays idle (IDST 1) and asks for nothing more.
 *
 * Words are moved in batches, a quarter of a millisecond of them while the
 * DMAC feeds the channel: a timer per word would be some hundred thousand a
 * second. A channel the CPU feeds gets a batch it can keep up with. What goes
 * out goes to the board's peer, and what comes in is the peer's, or silence.
 *
 * Not kept: the channel and word numbers of SSISR, which batches would make
 * meaningless, and how data words shorter than 32 bits lie in a word; the
 * bus is idle as soon as TEN and REN are clear, not a system word later.
 */
#include "sh7269.h"

#define SSIF_BASE       0xFFFF0000
#define SSIF_CHANS      6
#define SSIF_FIFO       8
#define SSIF_BATCH      64

#define CR_CKS          (1u << 30)
#define CR_IIEN         (1u << 25)
#define CR_SCKD         (1u << 15)
#define CR_MUEN         (1u << 3)
#define CR_TEN          (1u << 1)
#define CR_REN          (1u << 0)
#define CR_BITS         0x7EFFFFFBu
#define SR_TUIRQ        (1u << 29)
#define SR_TOIRQ        (1u << 28)
#define SR_RUIRQ        (1u << 27)
#define SR_ROIRQ        (1u << 26)
#define SR_ERRORS       (SR_TUIRQ | SR_TOIRQ | SR_RUIRQ | SR_ROIRQ)
#define SR_IDLE         ((1u << 25) | 1)        /* IIRQ, IDST */
#define SR_WORD_NUMBERS ((1u << 4) | (1u << 1)) /* as after a reset */
#define FCR_TIE         (1u << 3)
#define FCR_RIE         (1u << 2)
#define FCR_TFRST       (1u << 1)
#define FCR_RFRST       (1u << 0)
#define FSR_TDE         (1u << 16)
#define FSR_RDF         (1u << 0)
#define TDMR_TDM        (1u << 0)
#define TDMR_BITS       0x101u

#define SSIF_TICK_NS    250000
/* What a late timer makes up for; the rest of the time is lost, for the
 * ends of several DMA blocks at once would reach the CPU as one. */
#define SSIF_LATE_NS    1000000

typedef struct {
    uint32_t w[SSIF_FIFO];
    uint32_t head, len;
} SsifFifo;

typedef struct {
    Sh7269Ssif *s;
    unsigned ch;
    Sh7269SsifPeer peer;
    uint32_t cr, errors, fcr, tdmr;
    bool tde, rdf;
    bool active;                /* the bus has moved words since enabled */
    bool err_up, tx_up, rx_up;  /* requests the CPU has been given */
    SsifFifo tx, rx;
    uint32_t last;              /* repeated on an underflow */
    int64_t since;              /* when the channel was enabled */
    uint64_t moved;             /* words moved each way since then */
} SsifChan;

struct Sh7269Ssif {
    MemoryRegion iomem;
    Sh7269Dmac *dmac;
    Sh7269SsifClocks clocks;
    QEMUTimer *timer;
    SsifChan chan[SSIF_CHANS];
};

/* DMARS and vectors: channel 0 has its own for each direction, the others,
 * which go one way at a time, share one (R01UH0048EJ0300 tables 11.3 and 7.4;
 * the DJM-250MK2's program gives channel 4 the same 0xB9, 1C004A26). */
static const uint8_t ssif_dmars_tx[SSIF_CHANS] = {
    0x21, 0x27, 0x2B, 0x2F, 0xB9, 0xBD
};
static const uint8_t ssif_dmars_rx[SSIF_CHANS] = {
    0x22, 0x27, 0x2B, 0x2F, 0xB9, 0xBD
};
static const uint16_t ssif_vec_err[SSIF_CHANS] = { 224, 227, 229, 231, 233, 235 };
static const uint16_t ssif_vec_rx[SSIF_CHANS] = { 225, 228, 230, 232, 234, 236 };
static const uint16_t ssif_vec_tx[SSIF_CHANS] = { 226, 228, 230, 232, 234, 236 };

static void ssif_push(SsifFifo *f, uint32_t v)
{
    f->w[(f->head + f->len++) % SSIF_FIFO] = v;
}

static uint32_t ssif_pop(SsifFifo *f)
{
    uint32_t v = f->w[f->head];

    f->head = (f->head + 1) % SSIF_FIFO;
    f->len--;
    return v;
}

static unsigned ssif_tx_trigger(SsifChan *c)
{
    static const uint8_t left[4] = { 7, 6, 4, 2 };

    return left[(c->fcr >> 6) & 3];
}

static unsigned ssif_rx_trigger(SsifChan *c)
{
    static const uint8_t got[4] = { 1, 2, 4, 6 };

    return got[(c->fcr >> 4) & 3];
}

static bool ssif_tx_dma(SsifChan *c)
{
    return (c->cr & CR_TEN) && (c->fcr & FCR_TIE);
}

static bool ssif_rx_dma(SsifChan *c)
{
    return (c->cr & CR_REN) && (c->fcr & FCR_RIE);
}

static uint32_t ssif_tx_ready(void *opaque)
{
    SsifChan *c = opaque;

    return ssif_tx_dma(c) && !(c->fcr & FCR_TFRST) &&
           c->tx.len <= ssif_tx_trigger(c) ? SSIF_FIFO - c->tx.len : 0;
}

static uint32_t ssif_rx_ready(void *opaque)
{
    SsifChan *c = opaque;

    return ssif_rx_dma(c) && c->rx.len >= ssif_rx_trigger(c) ? c->rx.len : 0;
}

static uint32_t ssif_either_ready(void *opaque)
{
    return ssif_tx_ready(opaque) ?: ssif_rx_ready(opaque);
}

/* FIFO words a second each way, 0 with no clock. */
static uint32_t ssif_rate(SsifChan *c)
{
    static const uint8_t divider[16] = {
        1, 2, 4, 8, 16, 32, 64, 128, 6, 12, 24, 48, 96, 0, 0, 0
    };
    static const uint16_t word_bits[8] = { 8, 16, 24, 32, 48, 64, 128, 256 };
    const Sh7269SsifClocks *k = &c->s->clocks;
    unsigned dwl = (c->cr >> 19) & 7;
    unsigned words = (((c->cr >> 22) & 3) + 1) * 2;     /* in a frame */
    unsigned packed = dwl == 0 ? 4 : dwl == 1 ? 2 : 1;  /* in a FIFO word */
    uint64_t frames = k->outside_fs;

    if (c->cr & CR_SCKD) {
        unsigned div = divider[(c->cr >> 4) & 0xf];
        unsigned system_words = c->tdmr & TDMR_TDM ? words : 2;

        if (!div) {
            return 0;
        }
        frames = (c->cr & CR_CKS ? k->clk_hz : k->x1_hz) /
                 (div * system_words * word_bits[(c->cr >> 16) & 7]);
    }
    return frames * words / packed;
}

/* One request to the CPU each time a condition comes up. While the source's
 * priority masks it, it is not given, and is tried again. */
static void ssif_line(bool *up, bool on, uint16_t vec)
{
    if (!on) {
        *up = false;
    } else if (!*up && sh7269_intc_level(vec)) {
        *up = true;
        sh7269_irq_raise_ipr(vec);
    }
}

/* The FIFO flags, which the DMAC clears for itself, and the interrupts. A
 * source the DMAC is set to does not reach the CPU (manual 7.9). */
static void ssif_update(SsifChan *c)
{
    bool tx_fed = sh7269_dmac_selected(c->s->dmac, ssif_dmars_tx[c->ch]);
    bool rx_fed = sh7269_dmac_selected(c->s->dmac, ssif_dmars_rx[c->ch]);
    bool tx, rx;

    if (c->tx.len <= ssif_tx_trigger(c)) {
        c->tde = true;
    } else if (tx_fed) {
        c->tde = false;
    }
    if (c->rx.len >= ssif_rx_trigger(c)) {
        c->rdf = true;
    } else if (rx_fed) {
        c->rdf = false;
    }

    ssif_line(&c->err_up, (c->errors & c->cr) ||
              ((c->cr & CR_IIEN) && !c->active), ssif_vec_err[c->ch]);
    tx = ssif_tx_dma(c) && c->tde && !tx_fed;
    rx = ssif_rx_dma(c) && c->rdf && !rx_fed;
    if (c->ch) {
        ssif_line(&c->tx_up, tx || rx, ssif_vec_tx[c->ch]);
    } else {
        ssif_line(&c->tx_up, tx, ssif_vec_tx[0]);
        ssif_line(&c->rx_up, rx, ssif_vec_rx[0]);
    }
}

static void ssif_request(SsifChan *c)
{
    if (ssif_tx_ready(c)) {
        sh7269_dmac_request(c->s->dmac, ssif_dmars_tx[c->ch]);
    }
    if (ssif_rx_ready(c)) {
        sh7269_dmac_request(c->s->dmac, ssif_dmars_rx[c->ch]);
    }
}

/* n words go out: the FIFO's, and behind them straight from the DMAC what it
 * would have put through the FIFO in that time. */
static void ssif_transmit(SsifChan *c, uint32_t n)
{
    uint32_t w[SSIF_BATCH], i = 0, k, got;

    while (i < n) {
        if (c->tx.len) {
            w[i++] = ssif_pop(&c->tx);
            continue;
        }
        got = ssif_tx_ready(c)
              ? sh7269_dmac_stream(c->s->dmac, ssif_dmars_tx[c->ch],
                                   (uint8_t *)&w[i], n - i, 4, false) : 0;
        if (got) {
            for (k = 0; k < got; k++) {
                w[i + k] = be32_to_cpu(w[i + k]);
            }
            i += got;
            continue;
        }
        ssif_request(c);
        if (!c->tx.len) {
            break;
        }
    }
    if (i) {
        c->last = w[i - 1];
    }
    if (i < n) {
        c->errors |= SR_TUIRQ;
        while (i < n) {
            w[i++] = c->last;
        }
    }
    if (c->cr & CR_MUEN) {
        memset(w, 0, n * 4);
    }
    if (c->peer.send) {
        c->peer.send(c->peer.opaque, w, n);
    }
}

static void ssif_receive(SsifChan *c, uint32_t n)
{
    uint32_t w[SSIF_BATCH] = { 0 }, i, got = 0;

    if (c->peer.receive) {
        c->peer.receive(c->peer.opaque, w, n);
    }
    if (c->fcr & FCR_RFRST) {
        return;
    }
    if (!c->rx.len && ssif_rx_dma(c)) {
        for (i = 0; i < n; i++) {
            w[i] = cpu_to_be32(w[i]);
        }
        got = sh7269_dmac_stream(c->s->dmac, ssif_dmars_rx[c->ch],
                                 (uint8_t *)w, n, 4, true);
        for (i = got; i < n; i++) {
            w[i] = be32_to_cpu(w[i]);
        }
    }
    for (i = got; i < n; i++) {
        if (c->rx.len == SSIF_FIFO) {
            c->errors |= SR_ROIRQ;
            return;
        }
        ssif_push(&c->rx, w[i]);
        ssif_request(c);
    }
}

/* Moves the words whose time has come. */
static void ssif_run(SsifChan *c, int64_t now)
{
    uint32_t rate = ssif_rate(c), n;
    uint64_t due, most = muldiv64(SSIF_LATE_NS, rate, NANOSECONDS_PER_SECOND);

    if (!(c->cr & (CR_TEN | CR_REN)) || !rate) {
        return;
    }
    due = muldiv64(now - c->since, rate, NANOSECONDS_PER_SECOND);
    due = due > c->moved ? due - c->moved : 0;
    if (due > most + 1) {
        c->moved += due - most;
        due = most;
    }
    c->active |= due > 0;
    while (due) {
        n = MIN(due, SSIF_BATCH);
        if (c->cr & CR_TEN) {
            ssif_transmit(c, n);
        }
        if (c->cr & CR_REN) {
            ssif_receive(c, n);
        }
        c->moved += n;
        due -= n;
    }
    ssif_request(c);
    ssif_update(c);
}

/* How long the channel can be left alone, 0 for ever. */
static int64_t ssif_interval(SsifChan *c)
{
    uint32_t rate = ssif_rate(c);
    bool by_cpu;

    if (!(c->cr & (CR_TEN | CR_REN)) || !rate) {
        return 0;
    }
    by_cpu = ((c->cr & CR_TEN) &&
              !sh7269_dmac_selected(c->s->dmac, ssif_dmars_tx[c->ch])) ||
             ((c->cr & CR_REN) &&
              !sh7269_dmac_selected(c->s->dmac, ssif_dmars_rx[c->ch]));
    return by_cpu ? MIN(2 * NANOSECONDS_PER_SECOND / rate + 1, SSIF_TICK_NS)
                  : SSIF_TICK_NS;
}

static void ssif_schedule(Sh7269Ssif *s)
{
    int64_t wait = 0, one;
    unsigned i;

    for (i = 0; i < SSIF_CHANS; i++) {
        one = ssif_interval(&s->chan[i]);
        if (one && (!wait || one < wait)) {
            wait = one;
        }
    }
    if (wait) {
        /* never later: the CPU may write registers more often than that */
        timer_mod_anticipate(s->timer,
                             qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + wait);
    } else {
        timer_del(s->timer);
    }
}

static void ssif_tick(void *opaque)
{
    Sh7269Ssif *s = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    unsigned i;

    for (i = 0; i < SSIF_CHANS; i++) {
        ssif_run(&s->chan[i], now);
    }
    ssif_schedule(s);
}

static uint32_t ssif_reg(SsifChan *c, unsigned reg)
{
    switch (reg) {
    case 0x00:
        return c->cr;
    case 0x04:
        return c->errors | SR_WORD_NUMBERS | (c->active ? 0 : SR_IDLE);
    case 0x10:
        return c->fcr;
    case 0x14:
        return c->tx.len << 24 | (c->tde ? FSR_TDE : 0) |
               c->rx.len << 8 | (c->rdf ? FSR_RDF : 0);
    case 0x20:
        return c->tdmr;
    }
    return 0;
}

static uint64_t ssif_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Ssif *s = opaque;
    SsifChan *c = &s->chan[off / 0x800];
    unsigned reg = (off % 0x800) & ~3u;
    uint32_t v = 0;

    if (reg == 0x1C) {
        if (c->rx.len) {
            v = ssif_pop(&c->rx);
        } else {
            c->errors |= SR_RUIRQ;
        }
        ssif_update(c);
        return v;
    }
    v = ssif_reg(c, reg) >> ((4 - (off & 3) - size) * 8);
    return size == 4 ? v : v & ((1u << (size * 8)) - 1);
}

static void ssif_write_cr(SsifChan *c, uint32_t v)
{
    uint32_t on = CR_TEN | CR_REN;
    bool was = c->cr & on;

    c->cr = v & CR_BITS;
    if (!(v & on)) {
        c->active = false;
    } else if (!was) {
        c->since = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        c->moved = 0;
    }
}

static void ssif_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Ssif *s = opaque;
    SsifChan *c = &s->chan[off / 0x800];
    unsigned reg = (off % 0x800) & ~3u;
    uint32_t v = val;

    if (reg == 0x18) {
        if (c->tx.len == SSIF_FIFO) {
            c->errors |= SR_TOIRQ;
        } else if (!(c->fcr & FCR_TFRST)) {
            ssif_push(&c->tx, v);
        }
        ssif_update(c);
        return;
    }
    if (size < 4) {
        unsigned shift = (4 - (off & 3) - size) * 8;
        uint32_t mask = ((1u << (size * 8)) - 1) << shift;

        v = (ssif_reg(c, reg) & ~mask) | ((v << shift) & mask);
    }
    switch (reg) {
    case 0x00:
        ssif_write_cr(c, v);
        break;
    case 0x04:
        c->errors &= v & SR_ERRORS;
        break;
    case 0x10:
        c->fcr = v & 0xff;
        if (v & FCR_TFRST) {
            c->tx.len = 0;
        }
        if (v & FCR_RFRST) {
            c->rx.len = 0;
        }
        break;
    case 0x14:
        /* ssif_update sets them again while the FIFO is past its trigger */
        c->tde &= !!(v & FSR_TDE);
        c->rdf &= !!(v & FSR_RDF);
        break;
    case 0x20:
        c->tdmr = v & TDMR_BITS;
        break;
    }
    ssif_request(c);
    ssif_update(c);
    ssif_schedule(s);
}

static const MemoryRegionOps ssif_ops = {
    .read = ssif_read,
    .write = ssif_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_ssif_fifo = {
    .name = "sh7269-ssif-fifo",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(w, SsifFifo, SSIF_FIFO),
        VMSTATE_UINT32(head, SsifFifo),
        VMSTATE_UINT32(len, SsifFifo),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_ssif_chan = {
    .name = "sh7269-ssif-channel",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(cr, SsifChan),
        VMSTATE_UINT32(errors, SsifChan),
        VMSTATE_UINT32(fcr, SsifChan),
        VMSTATE_UINT32(tdmr, SsifChan),
        VMSTATE_BOOL(tde, SsifChan),
        VMSTATE_BOOL(rdf, SsifChan),
        VMSTATE_BOOL(active, SsifChan),
        VMSTATE_BOOL(err_up, SsifChan),
        VMSTATE_BOOL(tx_up, SsifChan),
        VMSTATE_BOOL(rx_up, SsifChan),
        VMSTATE_STRUCT(tx, SsifChan, 1, vmstate_ssif_fifo, SsifFifo),
        VMSTATE_STRUCT(rx, SsifChan, 1, vmstate_ssif_fifo, SsifFifo),
        VMSTATE_UINT32(last, SsifChan),
        VMSTATE_INT64(since, SsifChan),
        VMSTATE_UINT64(moved, SsifChan),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_ssif = {
    .name = "sh7269-ssif",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_STRUCT_ARRAY(chan, Sh7269Ssif, SSIF_CHANS, 1,
                             vmstate_ssif_chan, SsifChan),
        VMSTATE_TIMER_PTR(timer, Sh7269Ssif),
        VMSTATE_END_OF_LIST()
    }
};

void sh7269_ssif_set_peer(Sh7269Ssif *s, unsigned ch,
                          const Sh7269SsifPeer *peer)
{
    s->chan[ch].peer = *peer;
}

Sh7269Ssif *sh7269_ssif_init(MemoryRegion *sysmem, Sh7269Dmac *dmac,
                             const Sh7269SsifClocks *clocks)
{
    Sh7269Ssif *s = g_new0(Sh7269Ssif, 1);
    unsigned i;

    s->dmac = dmac;
    s->clocks = *clocks;
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, ssif_tick, s);
    for (i = 0; i < SSIF_CHANS; i++) {
        SsifChan *c = &s->chan[i];
        Sh7269DmaPeer tx = { i ? ssif_either_ready : ssif_tx_ready, c };
        Sh7269DmaPeer rx = { i ? ssif_either_ready : ssif_rx_ready, c };

        c->s = s;
        c->ch = i;
        c->tde = true;
        sh7269_dmac_peer(dmac, ssif_dmars_tx[i], &tx);
        sh7269_dmac_peer(dmac, ssif_dmars_rx[i], &rx);
    }
    vmstate_register_any(NULL, &vmstate_ssif, s);
    memory_region_init_io(&s->iomem, NULL, &ssif_ops, s, "sh7269.ssif",
                          SSIF_CHANS * 0x800);
    memory_region_add_subregion(sysmem, SSIF_BASE, &s->iomem);
    return s;
}

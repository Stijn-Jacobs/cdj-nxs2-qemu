/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 SCIF channel n at 0xE8007000 + n * 0x800 in clocked synchronous
 * mode (SCSMR.C/A = 1; manual section 22):
 *
 *   +0x00 SCSMR   +0x04 SCBRR (8)  +0x08 SCSCR: TIE 7, RIE 6, TE 5, RE 4,
 *                                         REIE 3, CKE 1:0 (2, 3: external)
 *   +0x0C SCFTDR (8)  +0x10 SCFSR: TEND 6, TDFE 5, BRK 4, RDF 1, DR 0
 *   +0x14 SCFRDR (8)  +0x18 SCFCR: RTRG 7:6, TTRG 5:4, TFRST 2, RFRST 1
 *   +0x1C SCFDR: bytes to send in 12:8, received in 4:0
 *   +0x24 SCLSR: ORER 0
 *
 * The far end is the chardev, or a board's peer that frames the bytes for a
 * protocol of its own; one byte per byte clocked, so the exchange is SPI's:
 * every byte that crosses the wire one way has a byte crossing the other
 * way.
 *
 * Master (internal clock): a byte written to SCFTDR goes out at once, and
 * the byte clocked in at the same time is the next byte the peer has sent;
 * a peer may send ahead, and if it has not, the receive waits for it. It is
 * received only if RE was set when it was clocked: the XDJ-XZ mixer sends
 * the D810's boot words with RE clear (0x1C0084B4) and then clocks the
 * answers in with RE set (0x1C008552). With no chardev the line idles high
 * and 0xFF comes in.
 *
 * The DMAC writes a whole frame to SCFTDR at once, so its answers come in a
 * burst, not one a byte time. What the receive FIFO has no room for waits
 * (held) until it has: on the wire that byte is yet to come. Dropped as an
 * overrun, it would shift every later frame of a program that counts bytes,
 * as the DJM-750MK2's SH0 does. A receive FIFO reset ends the bytes clocked
 * before it, those still on their way too.
 *
 * Slave (external clock): the peer's bytes are the clock. Each one is
 * received (RE) and answered with the next byte of the transmit FIFO, or
 * 0xFF when it is empty.
 *
 * The DMA requests are TXI (DMARS (0x20 + n) << 2 | 1) while TIE is set and
 * the transmit FIFO has room, and RXI (| 2) while RIE is set and a byte
 * waits. A slave's receive overrun sets ORER and, with REIE, raises BRI.
 */
#include "sh7269.h"
#include "qemu/main-loop.h"
#include "chardev/char.h"

#define SCIF_FIFO       16
#define SCIF_HELD       1024    /* far more than a frame: nobody reads them */
#define SCIF_BRI(n)     (258 + 4 * (n))

#define SCSCR_TIE       0x80
#define SCSCR_RIE       0x40
#define SCSCR_TE        0x20
#define SCSCR_RE        0x10
#define SCSCR_REIE      0x08

typedef struct {
    uint8_t b[SCIF_FIFO];
    uint32_t head, len;
} ScifFifo;

struct Sh7269Scif {
    MemoryRegion iomem;
    Sh7269Dmac *dmac;
    CharFrontend chr;
    Sh7269ScifPeer peer;
    unsigned ch;
    uint16_t smr, scr, fsr, fcr, sptr, lsr, emr;
    uint8_t brr;
    ScifFifo tx, rx;
    GByteArray *ahead;          /* master: the peer's bytes not yet clocked */
    GByteArray *owed;           /* master: per byte clocked whose answer is
                                 * not in yet, whether RE was set */
    GByteArray *held;           /* master: received, no room in the FIFO */
    GByteArray *wire;           /* clocked out, for the next send */
    QEMUBH *send;
};

static void fifo_push(ScifFifo *f, uint8_t v)
{
    f->b[(f->head + f->len++) % SCIF_FIFO] = v;
}

static uint8_t fifo_pop(ScifFifo *f)
{
    uint8_t v = f->b[f->head];

    f->head = (f->head + 1) % SCIF_FIFO;
    f->len--;
    return v;
}

static bool scif_slave(Sh7269Scif *s)
{
    return (s->scr & 3) >= 2;
}

static uint8_t scif_dmars(Sh7269Scif *s, bool rx)
{
    return (0x20 + s->ch) << 2 | (rx ? 2 : 1);
}

static void scif_request(Sh7269Scif *s)
{
    if (s->dmac) {
        sh7269_dmac_request(s->dmac, scif_dmars(s, true));
        sh7269_dmac_request(s->dmac, scif_dmars(s, false));
    }
}

static void scif_receive_byte(Sh7269Scif *s, uint8_t v)
{
    if (!(s->scr & SCSCR_RE)) {
        return;
    }
    if (s->rx.len == SCIF_FIFO) {
        s->lsr |= 1;
        if (s->scr & SCSCR_REIE) {
            sh7269_irq_raise_ipr(SCIF_BRI(s->ch));
        }
        return;
    }
    fifo_push(&s->rx, v);
    if (s->dmac) {
        sh7269_dmac_request(s->dmac, scif_dmars(s, true));
    }
}

static void scif_send(void *opaque)
{
    Sh7269Scif *s = opaque;

    if (s->wire->len) {
        qemu_chr_fe_write_all(&s->chr, s->wire->data, s->wire->len);
        g_byte_array_set_size(s->wire, 0);
    }
}

/* The DMAC moves a frame within one register access: its bytes go to the
 * chardev in one send, as soon as the main loop runs, not in one each. */
static void scif_out(Sh7269Scif *s, uint8_t v)
{
    if (s->peer.send) {
        s->peer.send(s->peer.opaque, v);
        return;
    }
    if (!s->wire->len) {
        qemu_bh_schedule(s->send);
    }
    g_byte_array_append(s->wire, &v, 1);
    if (s->wire->len >= SCIF_HELD) {
        scif_send(s);
    }
}

/* The answer to a byte a master clocked while RE was set. */
static void scif_take_answer(Sh7269Scif *s, uint8_t v)
{
    if (s->rx.len == SCIF_FIFO && s->held->len < SCIF_HELD) {
        g_byte_array_append(s->held, &v, 1);
    } else {
        scif_receive_byte(s, v);
    }
}

/* A master clocks one byte out, and one in. */
static void scif_clock_out(Sh7269Scif *s, uint8_t v)
{
    uint8_t keep = !!(s->scr & SCSCR_RE);

    scif_out(s, v);
    if (s->ahead->len) {
        if (keep) {
            scif_take_answer(s, s->ahead->data[0]);
        }
        g_byte_array_remove_index(s->ahead, 0);
    } else if (!s->peer.send && !qemu_chr_fe_backend_connected(&s->chr)) {
        if (keep) {
            scif_take_answer(s, 0xff);
        }
    } else {
        g_byte_array_append(s->owed, &keep, 1);
    }
}

/* Always room: what the FIFO cannot take is held or an overrun. So a read of
 * SCFRDR has nothing to tell the chardev. */
static int scif_can_receive(void *opaque)
{
    return SCIF_FIFO;
}

void sh7269_scif_receive(Sh7269Scif *s, const uint8_t *buf, int size)
{
    int i;

    for (i = 0; i < size; i++) {
        if (scif_slave(s)) {
            uint8_t out = s->tx.len && (s->scr & SCSCR_TE) ? fifo_pop(&s->tx)
                                                           : 0xff;

            scif_receive_byte(s, buf[i]);
            scif_out(s, out);
        } else if (s->owed->len) {
            if (s->owed->data[0]) {
                scif_take_answer(s, buf[i]);
            }
            g_byte_array_remove_index(s->owed, 0);
        } else {
            g_byte_array_append(s->ahead, buf + i, 1);
        }
        scif_request(s);
    }
    scif_send(s);
}

static void scif_receive(void *opaque, const uint8_t *buf, int size)
{
    sh7269_scif_receive(opaque, buf, size);
}

static unsigned scif_tx_trigger(Sh7269Scif *s)
{
    static const unsigned ttrg[4] = { 8, 4, 2, 0 };

    return ttrg[(s->fcr >> 4) & 3];
}

static unsigned scif_rx_trigger(Sh7269Scif *s)
{
    static const unsigned rtrg[4] = { 1, 4, 8, 14 };

    return rtrg[(s->fcr >> 6) & 3];
}

static uint16_t scif_fsr(Sh7269Scif *s)
{
    uint16_t v = s->fsr & 0x9c;

    if (!s->tx.len) {
        v |= 0x40;
    }
    if (s->tx.len <= scif_tx_trigger(s)) {
        v |= 0x20;
    }
    if (s->rx.len >= scif_rx_trigger(s)) {
        v |= 0x02;
    }
    if (s->rx.len) {
        v |= 0x01;
    }
    return v;
}

static uint32_t scif_tx_ready(void *opaque)
{
    Sh7269Scif *s = opaque;

    if ((s->scr & (SCSCR_TIE | SCSCR_TE)) != (SCSCR_TIE | SCSCR_TE)) {
        return 0;
    }
    return SCIF_FIFO - s->tx.len;
}

static uint32_t scif_rx_ready(void *opaque)
{
    Sh7269Scif *s = opaque;

    return (s->scr & SCSCR_RIE) ? s->rx.len : 0;
}

static uint64_t scif_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Scif *s = opaque;

    switch (off & ~1u) {
    case 0x00: return s->smr;
    case 0x04: return s->brr;
    case 0x08: return s->scr;
    case 0x10: return scif_fsr(s);
    case 0x14:
        if (s->rx.len) {
            uint8_t v = fifo_pop(&s->rx);

            if (s->held->len) {
                fifo_push(&s->rx, s->held->data[0]);
                g_byte_array_remove_index(s->held, 0);
            }
            return v;
        }
        return 0;
    case 0x18: return s->fcr;
    case 0x1C: return s->tx.len << 8 | s->rx.len;
    case 0x20: return s->sptr;
    case 0x24: return s->lsr;
    case 0x28: return s->emr;
    default:   return 0;
    }
}

static void scif_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Scif *s = opaque;

    switch (off & ~1u) {
    case 0x00: s->smr = val; break;
    case 0x04: s->brr = val; break;
    case 0x08: s->scr = val; break;
    case 0x0C:
        if (!(s->scr & SCSCR_TE)) {
            break;
        }
        if (scif_slave(s)) {
            if (s->tx.len < SCIF_FIFO) {
                fifo_push(&s->tx, val);
            }
        } else {
            scif_clock_out(s, val);
        }
        break;
    case 0x10: s->fsr &= val | ~0x9cu; break;
    case 0x18:
        s->fcr = val;
        if (val & 4) {
            s->tx.len = 0;
        }
        if (val & 2) {
            s->rx.len = 0;
            g_byte_array_set_size(s->held, 0);
            memset(s->owed->data, 0, s->owed->len);
        }
        break;
    case 0x20: s->sptr = val; break;
    case 0x24: s->lsr &= val; break;
    case 0x28: s->emr = val; break;
    }
    scif_request(s);
}

static const MemoryRegionOps scif_ops = {
    .read = scif_read,
    .write = scif_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 2 },
};

static const VMStateDescription vmstate_scif_fifo = {
    .name = "sh7269-scif-fifo",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(b, ScifFifo, SCIF_FIFO),
        VMSTATE_UINT32(head, ScifFifo),
        VMSTATE_UINT32(len, ScifFifo),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_scif = {
    .name = "sh7269-scif",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT16(smr, Sh7269Scif),
        VMSTATE_UINT16(scr, Sh7269Scif),
        VMSTATE_UINT16(fsr, Sh7269Scif),
        VMSTATE_UINT16(fcr, Sh7269Scif),
        VMSTATE_UINT16(sptr, Sh7269Scif),
        VMSTATE_UINT16(lsr, Sh7269Scif),
        VMSTATE_UINT16(emr, Sh7269Scif),
        VMSTATE_UINT8(brr, Sh7269Scif),
        VMSTATE_STRUCT(tx, Sh7269Scif, 1, vmstate_scif_fifo, ScifFifo),
        VMSTATE_STRUCT(rx, Sh7269Scif, 1, vmstate_scif_fifo, ScifFifo),
        VMSTATE_END_OF_LIST()
    }
};

void sh7269_scif_set_peer(Sh7269Scif *s, const Sh7269ScifPeer *peer)
{
    s->peer = *peer;
}

Sh7269Scif *sh7269_scif_init(MemoryRegion *sysmem, hwaddr base, unsigned ch,
                             Sh7269Dmac *dmac, Chardev *chr)
{
    Sh7269Scif *s = g_new0(Sh7269Scif, 1);
    g_autofree char *name = g_strdup_printf("sh7269.scif%u", ch);
    Sh7269DmaPeer tx = { scif_tx_ready, s }, rx = { scif_rx_ready, s };

    s->ch = ch;
    s->dmac = dmac;
    s->ahead = g_byte_array_new();
    s->owed = g_byte_array_new();
    s->held = g_byte_array_new();
    s->wire = g_byte_array_new();
    s->send = qemu_bh_new(scif_send, s);
    if (chr) {
        qemu_chr_fe_init(&s->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&s->chr, scif_can_receive, scif_receive,
                                 NULL, NULL, s, NULL, true);
    }
    if (dmac) {
        sh7269_dmac_peer(dmac, scif_dmars(s, false), &tx);
        sh7269_dmac_peer(dmac, scif_dmars(s, true), &rx);
    }
    vmstate_register(NULL, ch, &vmstate_scif, s);
    memory_region_init_io(&s->iomem, NULL, &scif_ops, s, name, 0x30);
    memory_region_add_subregion(sysmem, base, &s->iomem);
    return s;
}

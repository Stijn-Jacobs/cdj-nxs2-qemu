/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 RSPI channel n at 0xE800E000 + n * 0x800 (manual section 33):
 *
 *   +0x00 SPCR    bit7 SPRIE, bit6 SPE, bit5 SPTIE, bit3 MSTR
 *   +0x03 SPSR    bit7 SPRF (receive data), bit6 TEND, bit5 SPTEF
 *   +0x04 SPDR    data; one access is one frame
 *   +0x0A SPBR, +0x0B SPDCR (bit7 TXDMY: a read clocks a dummy frame out),
 *   +0x0C SPCKD, +0x0D SSLND, +0x0E SPND, +0x10 SPCMD0..3
 *   +0x20 SPBFCR  bit7 TXRST, bit6 RXRST
 *   +0x22 SPBFDR  bits 11:8 frames to send, bits 5:0 frames received
 *
 * With a slave attached the channel is a master: a frame written to SPDR is
 * exchanged at once and the slave's answer queues in the receive FIFO, so
 * TEND and SPTEF always read 1. Its DMA requests (DMARS 0x51 + 4n transmit,
 * 0x52 + 4n receive) follow SPTIE and SPRIE as on the chip. The XDJ-XZ
 * mixer's loader polls SPSR (0xFFF80014) and its flash task runs both DMA
 * channels (0x1C0199F6, 0x1C019ACC).
 *
 * Without a slave the registers are storage: the NXS2 display moves its
 * RSPI1 data with the DMAC alone and reads the registers only for timing.
 */
#include "sh7269.h"

#define RSPI_SPCR           0x00
#define RSPI_SPSR           0x03
#define RSPI_SPDR           0x04
#define RSPI_SPDCR          0x0B
#define RSPI_SPBFCR         0x20
#define RSPI_SPBFDR         0x22

#define SPCR_SPRIE          0x80
#define SPCR_SPE            0x40
#define SPCR_SPTIE          0x20
#define SPDCR_TXDMY         0x80
#define SPBFCR_RXRST        0x40
#define RSPI_RX_FIFO        32

struct Sh7269Rspi {
    MemoryRegion iomem;
    Sh7269Dmac *dmac;
    unsigned ch;
    uint8_t reg[0x100];
    Sh7269SpiSlave slave;
    bool selected;
    uint8_t rx[RSPI_RX_FIFO];
    unsigned rx_head, rx_len;
};

static bool rspi_dummy(Sh7269Rspi *s)
{
    return (s->reg[RSPI_SPCR] & SPCR_SPE) &&
           (s->reg[RSPI_SPDCR] & SPDCR_TXDMY);
}

static uint8_t rspi_exchange(Sh7269Rspi *s, uint8_t mosi)
{
    return s->slave.xfer(s->slave.opaque, mosi);
}

static void rspi_push(Sh7269Rspi *s, uint8_t v)
{
    if (s->rx_len < RSPI_RX_FIFO) {
        s->rx[(s->rx_head + s->rx_len++) % RSPI_RX_FIFO] = v;
    }
}

static uint8_t rspi_pop(Sh7269Rspi *s)
{
    uint8_t v;

    if (!s->rx_len) {
        return rspi_dummy(s) ? rspi_exchange(s, 0xff) : 0;
    }
    v = s->rx[s->rx_head];
    s->rx_head = (s->rx_head + 1) % RSPI_RX_FIFO;
    s->rx_len--;
    return v;
}

static uint32_t rspi_tx_ready(void *opaque)
{
    Sh7269Rspi *s = opaque;

    return (s->reg[RSPI_SPCR] & (SPCR_SPE | SPCR_SPTIE)) ==
           (SPCR_SPE | SPCR_SPTIE) ? 8 : 0;
}

static uint32_t rspi_rx_ready(void *opaque)
{
    Sh7269Rspi *s = opaque;

    if (!(s->reg[RSPI_SPCR] & SPCR_SPRIE)) {
        return 0;
    }
    return s->rx_len ? s->rx_len : rspi_dummy(s) ? 8 : 0;
}

static void rspi_request(Sh7269Rspi *s)
{
    if (s->dmac) {
        sh7269_dmac_request(s->dmac, 0x51 + s->ch * 4);
        sh7269_dmac_request(s->dmac, 0x52 + s->ch * 4);
    }
}

static uint8_t rspi_byte(Sh7269Rspi *s, unsigned a)
{
    if (!s->slave.xfer) {
        return s->reg[a];
    }
    switch (a) {
    case RSPI_SPSR:
        return (s->rx_len || rspi_dummy(s) ? 0x80 : 0) | 0x60;
    case RSPI_SPBFDR:
        return 0;
    case RSPI_SPBFDR + 1:
        return MIN(s->rx_len, 0x3f);
    default:
        return s->reg[a];
    }
}

static uint64_t rspi_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Rspi *s = opaque;
    uint64_t v = 0;
    unsigned i;

    if (s->slave.xfer && off >= RSPI_SPDR && off < RSPI_SPDR + 4) {
        return rspi_pop(s);
    }
    for (i = 0; i < size; i++) {
        v = (v << 8) | rspi_byte(s, (off + i) & 0xff);
    }
    return v;
}

static void rspi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Rspi *s = opaque;
    bool was_on = s->reg[RSPI_SPCR] & SPCR_SPE;
    unsigned i;

    if (s->slave.xfer && off >= RSPI_SPDR && off < RSPI_SPDR + 4) {
        rspi_push(s, rspi_exchange(s, val));
        if (s->dmac) {
            sh7269_dmac_request(s->dmac, 0x52 + s->ch * 4);
        }
        return;
    }
    for (i = 0; i < size; i++) {
        s->reg[(off + size - 1 - i) & 0xff] = val >> (8 * i);
    }
    if (!s->slave.xfer) {
        return;
    }
    if (s->reg[RSPI_SPBFCR] & SPBFCR_RXRST) {
        s->rx_len = 0;
    }
    if (was_on != !!(s->reg[RSPI_SPCR] & SPCR_SPE) && s->slave.select) {
        s->slave.select(s->slave.opaque, !was_on);
    }
    rspi_request(s);
}

static const MemoryRegionOps rspi_ops = {
    .read = rspi_read,
    .write = rspi_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_rspi = {
    .name = "sh7269-rspi",
    .version_id = 2,
    .minimum_version_id = 2,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Rspi, 0x100),
        VMSTATE_UINT8_ARRAY(rx, Sh7269Rspi, RSPI_RX_FIFO),
        VMSTATE_UINT32(rx_head, Sh7269Rspi),
        VMSTATE_UINT32(rx_len, Sh7269Rspi),
        VMSTATE_END_OF_LIST()
    }
};

const uint8_t *sh7269_rspi_regs(Sh7269Rspi *s)
{
    return s->reg;
}

void sh7269_rspi_attach(Sh7269Rspi *s, const Sh7269SpiSlave *slave)
{
    Sh7269DmaPeer tx = { rspi_tx_ready, s }, rx = { rspi_rx_ready, s };

    s->slave = *slave;
    if (s->dmac) {
        sh7269_dmac_peer(s->dmac, 0x51 + s->ch * 4, &tx);
        sh7269_dmac_peer(s->dmac, 0x52 + s->ch * 4, &rx);
    }
}

Sh7269Rspi *sh7269_rspi_init(MemoryRegion *sysmem, hwaddr base, unsigned ch,
                             Sh7269Dmac *dmac)
{
    Sh7269Rspi *s = g_new0(Sh7269Rspi, 1);
    g_autofree char *name = g_strdup_printf("sh7269.rspi%u", ch);

    s->ch = ch;
    s->dmac = dmac;
    vmstate_register(NULL, ch, &vmstate_rspi, s);
    memory_region_init_io(&s->iomem, NULL, &rspi_ops, s, name, 0x100);
    memory_region_add_subregion(sysmem, base, &s->iomem);
    return s;
}

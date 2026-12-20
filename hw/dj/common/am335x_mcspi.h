/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x McSPI (SPI master, four channels): a word written to a channel's
 * TX register is clocked to the slave on that channel, most significant bit
 * first, and the slave's word comes back in RX. With the channel's DMA bits
 * set, a pulse on its dma-tx line asks for the next TX word when the slave
 * has answered the last, and on its dma-rx line when an answer is waiting
 * to be read (no FIFO).
 */
#ifndef CDJ_AM335X_MCSPI_H
#define CDJ_AM335X_MCSPI_H

#include "hw/core/sysbus.h"
#include "qom/object.h"
#include "qemu/main-loop.h"

#define TYPE_AM335X_MCSPI "am335x-mcspi"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xMcspi, AM335X_MCSPI)

#define AM335X_MCSPI_CHANNELS 4

/*
 * What is on a channel's chip select. xfer gets each word the master clocks
 * out (the low `bits` bits of it); the slave answers with
 * am335x_mcspi_receive(), at once or later. The channel's RX flag stays
 * down until it does.
 */
typedef struct Am335xMcspiPeer {
    void (*xfer)(void *opaque, uint32_t word, unsigned bits);
    /* called when the master polls a channel whose answer is still due: the
     * slave may let the rest of the machine run for a moment */
    void (*wait)(void *opaque);
    void *opaque;
} Am335xMcspiPeer;

typedef struct Am335xMcspiChannel {
    uint32_t conf, ctrl, tx, rx;
    bool rx_full;           /* the word clocked in has not been read */
    bool waiting;           /* the slave has not answered the last word */
    unsigned bits;          /* width of the word in flight */
    bool tx_req;            /* a TX DMA request is out and not yet served */
    bool rx_dma;            /* the word in flight was clocked with DMAR set: its
                             * RX request stands even if the driver has since
                             * cleared DMAR, which a real word beats to the RX
                             * register but a slave's answer does not */
    Am335xMcspiPeer peer;
} Am335xMcspiChannel;

struct Am335xMcspi {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq dma_tx[AM335X_MCSPI_CHANNELS];
    qemu_irq dma_rx[AM335X_MCSPI_CHANNELS];
    QEMUBH *bh;             /* raises the DMA requests outside the MMIO call */
    uint32_t pend_tx, pend_rx;  /* channels with a request to raise */
    bool trace;             /* report the first configuration writes */
    unsigned traced;

    uint32_t sysconfig, modulctrl, irqstatus, irqenable, xferlevel;
    Am335xMcspiChannel ch[AM335X_MCSPI_CHANNELS];
};

void am335x_mcspi_set_peer(Am335xMcspi *s, int channel,
                           const Am335xMcspiPeer *peer);
/* The slave's answer to the word last clocked on the channel. */
void am335x_mcspi_receive(Am335xMcspi *s, int channel, uint32_t word);

#endif

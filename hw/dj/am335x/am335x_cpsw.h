/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The Ethernet switch of a TI AM335x (AM335x TRM, chapter 14): the CPU's own
 * port with its DMA, and one of the two outside ports, with the PHY behind it.
 */
#ifndef CDJ_AM335X_CPSW_H
#define CDJ_AM335X_CPSW_H

#include "hw/core/sysbus.h"
#include "net/net.h"
#include "qom/object.h"

#define TYPE_AM335X_CPSW "am335x-cpsw"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xCpsw, AM335X_CPSW)

#define AM335X_CPSW_SIZE        0x4000
#define AM335X_CPSW_CHANNELS    8
#define AM335X_CPSW_PHY_REGS    32

/* its interrupts, in the order of the sysbus lines */
enum { CPSW_IRQ_RX, CPSW_IRQ_TX, CPSW_IRQ_MISC, CPSW_IRQS };

struct Am335xCpsw {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    NICState *nic;
    NICConf conf;
    uint32_t port;              /* the port that is wired, 1 or 2 */
    uint32_t phy_addr;
    qemu_irq irq[CPSW_IRQS];

    uint32_t regs[AM335X_CPSW_SIZE / 4];    /* as written, and the CPPI RAM */
    uint32_t phy[AM335X_CPSW_PHY_REGS];
    /* channels with a packet done, until the CPU acknowledges it */
    uint32_t tx_pend, rx_pend;
    uint32_t tx_mask, rx_mask, dma_mask;
    uint32_t link_raw;          /* MDIO LINKINTRAW */
};

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x EDMA3 channel controller (TRM chapter 11) with its transfer
 * controllers folded in: an event, or a QDMA trigger, moves its data at
 * once through the system address space.
 *
 * A DMA event is a rising edge on one of the device's input lines, one per
 * channel. A completion sets the channel's TCC bit in IPR; the completion
 * interrupt line is IPR & IER, the same for the global register view and
 * every shadow region, whose DRAE masks are not applied.
 *
 * With regions=on (the 66AK2G) they are: a shadow region shows only the
 * channels of its DRAE and QRAE, and has an interrupt line of its own, after
 * the global one. param-sets is the size of the PaRAM.
 */
#ifndef CDJ_AM335X_EDMA_H
#define CDJ_AM335X_EDMA_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_EDMA "am335x-edma"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xEdma, AM335X_EDMA)

#define AM335X_EDMA_CHANNELS    64
#define AM335X_EDMA_QCHANNELS   8
#define AM335X_EDMA_PARAMS      256
#define AM335X_EDMA_MAX_PARAMS  512
#define AM335X_EDMA_REGIONS     8

struct Am335xEdma {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq comp_irq;
    qemu_irq region_irq[AM335X_EDMA_REGIONS];

    uint64_t er, eer, ier, ipr, ser;
    uint64_t cer;                       /* chained, for the running channel
                                         * to start: 0 between accesses */
    bool chaining;
    uint32_t qeer;
    uint32_t dchmap[AM335X_EDMA_CHANNELS];
    uint32_t qchmap[AM335X_EDMA_QCHANNELS];
    uint32_t param[AM335X_EDMA_PARAMS][8];
    uint32_t param_hi[AM335X_EDMA_MAX_PARAMS - AM335X_EDMA_PARAMS][8];
    uint32_t raw[0x1000 / 4];   /* the registers nothing here acts on */

    unsigned traced;
    bool trace;                 /* report the first events and transfers */
    uint64_t base;
    uint32_t param_sets;        /* property: 256 unless told otherwise */
    bool regions;               /* property: DRAE applies */
};

/* For a processor with a thread of its own, without the big lock. A read
 * changes nothing here. A write is done if it is to a parameter, also one that
 * starts a QDMA channel, or clears completion bits, and neither chains nor
 * touches an interrupt; otherwise false, and it has to go over the bus. */
uint32_t am335x_edma_quick_read(Am335xEdma *s, uint32_t offset);
bool am335x_edma_quick_write(Am335xEdma *s, uint32_t offset, uint32_t val);

#endif

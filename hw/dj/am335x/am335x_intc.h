/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x interrupt controller (MPU INTC): 128 lines, per-line priority,
 * a priority threshold, mask and software-set registers.
 */
#ifndef CDJ_AM335X_INTC_H
#define CDJ_AM335X_INTC_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_INTC "am335x-intc"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xIntc, AM335X_INTC)

#define AM335X_INTC_LINES 128

struct Am335xIntc {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq, fiq;

    uint32_t itr[AM335X_INTC_LINES / 32];   /* input levels */
    uint32_t isr[AM335X_INTC_LINES / 32];   /* software-set lines */
    uint32_t mir[AM335X_INTC_LINES / 32];   /* 1 = masked */
    uint32_t ilr[AM335X_INTC_LINES];        /* priority << 2 | FIQ */
    uint32_t threshold;
    uint32_t sysconfig;
    bool irq_held, fiq_held;                /* waiting for a new-agreement */

    /* how often each line was handed to the CPU (SIR_IRQ reads) */
    uint64_t taken[AM335X_INTC_LINES];
};

#endif

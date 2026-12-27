/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x DMTIMER2..7: a 32-bit up-counter with auto-reload, a match
 * register and one interrupt line.
 */
#ifndef CDJ_AM335X_TIMER_H
#define CDJ_AM335X_TIMER_H

#include "hw/core/sysbus.h"
#include "qemu/timer.h"
#include "qom/object.h"

#define TYPE_AM335X_TIMER "am335x-timer"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xTimer, AM335X_TIMER)

struct Am335xTimer {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;
    QEMUTimer *timer;

    uint32_t clock_hz;      /* property: the functional clock */

    uint32_t tiocp, irqraw, irqenable, tclr, tldr, tmar, tsicr;
    /* The counter read as base_val at virtual time base_ns, counting on
     * while TCLR.ST is set. */
    uint32_t base_val;
    int64_t base_ns;
    int64_t next_ns;        /* when the timer event fires */
    bool next_is_match;

    uint64_t overflows;
};

#endif

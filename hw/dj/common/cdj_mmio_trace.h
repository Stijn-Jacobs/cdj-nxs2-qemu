/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A catch-all for a window of address space no device models: reads return 0,
 * writes are dropped, and the first access to each 4 KB page is reported,
 * in the order the guest reaches them.
 */
#ifndef CDJ_MMIO_TRACE_H
#define CDJ_MMIO_TRACE_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_CDJ_MMIO_TRACE "cdj-mmio-trace"
OBJECT_DECLARE_SIMPLE_TYPE(CdjMmioTrace, CDJ_MMIO_TRACE)

struct CdjMmioTrace {
    SysBusDevice parent_obj;
    MemoryRegion iomem;

    uint64_t base;              /* properties: the window */
    uint64_t size;
    uint32_t page_shift;        /* the reporting granule, 12 by default */
    char *name;

    GHashTable *seen;
    unsigned pages;
};

#endif

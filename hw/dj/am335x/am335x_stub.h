/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A register file standing in for an AM335x peripheral that is not modelled
 * yet. Registers keep what is written, so a driver's set-up reads back; a
 * table of quirks makes the few status bits a driver polls come out right.
 */
#ifndef CDJ_AM335X_STUB_H
#define CDJ_AM335X_STUB_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_STUB "am335x-stub"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xStub, AM335X_STUB)

typedef struct Am335xStubQuirk {
    enum {
        STUB_READ_SET,      /* reads have the bits set */
        STUB_WRITE_CLEAR,   /* the bits are cleared by a write: self-clearing */
    } kind;
    hwaddr offset;
    uint32_t bits;
} Am335xStubQuirk;

struct Am335xStub {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint64_t size;                  /* property */
    hwaddr base;
    const char *name;
    bool *page_seen;                /* first touch of each 4 KB is reported */
    const Am335xStubQuirk *quirks;  /* set by am335x_stub_new */
    int nquirks;
    uint32_t *regs;
};

/* Create a stub of size bytes at base in the system address space. */
Am335xStub *am335x_stub_new(MemoryRegion *sys, const char *name, hwaddr base,
                            uint64_t size, const Am335xStubQuirk *quirks,
                            int nquirks);

#endif

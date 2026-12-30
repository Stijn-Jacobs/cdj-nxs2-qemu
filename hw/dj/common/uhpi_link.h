/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A C674x DSP's host port on a CPU's external bus, carried to c6747run over
 * a chardev in the hpi1 protocol (c6x/soc_uhpi.h).
 */
#ifndef CDJ_UHPI_LINK_H
#define CDJ_UHPI_LINK_H

#include "system/memory.h"
#include "hw/core/irq.h"
#include "chardev/char.h"

typedef struct UhpiLink UhpiLink;

typedef struct UhpiConfig {
    const char *name;       /* of the memory region */
    hwaddr base;            /* the chip select the port is on */
    hwaddr alias;           /* a second address of it, or 0 */
    bool big_endian;        /* the bus: which half of a word goes first */
    bool gather;            /* send posted writes together, not one by one */
    bool shared;            /* ask for the DSP's memory (CDJ_HPI_SHARED) */
} UhpiConfig;

/* Without a chardev the port is there and nothing answers it. */
UhpiLink *uhpi_link_init(MemoryRegion *sysmem, const UhpiConfig *cfg,
                         Chardev *chr);
/* The DSP's reset input, for the host pin that drives it. */
qemu_irq uhpi_link_reset_pin(UhpiLink *s);
/* The DSP's HINT output, active low, to the host pin it is wired to: high
 * until the DSP is there and pulls it. */
void uhpi_link_connect_hint(UhpiLink *s, qemu_irq pin);

#endif

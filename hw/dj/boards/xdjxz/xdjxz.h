/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The XDJ-XZ mixer board (machine sh7269mixer): what one file uses of
 * another. */
#ifndef XDJXZ_H
#define XDJXZ_H
#include "sh7269.h"

#define TYPE_CDJ_I2C_REGS   "cdj-i2c-regs"

/*
 * The D810's host port on CS1, carried to c6747run over the chardev with
 * id hpi in the hpi1 protocol (c6x/soc_uhpi.h); its reset pin is the
 * D810's reset input, for the MCU pin that drives it.
 */
typedef struct UhpiLink UhpiLink;

UhpiLink *uhpi_link_init(MemoryRegion *sysmem, hwaddr base, hwaddr alias,
                         Chardev *chr);
qemu_irq uhpi_link_reset_pin(UhpiLink *s);

/*
 * The D810's SPI boot wire on a SCIF, carried to c6747run over the chardev
 * with id aisboot (c6x/soc_aisboot.h); ready is the MCU input the boot
 * ROM's ready line drives.
 */
typedef struct AisbootLink AisbootLink;

AisbootLink *aisboot_link_init(Sh7269Scif *scif, Chardev *chr, qemu_irq ready);
qemu_irq aisboot_link_reset_pin(AisbootLink *s);

#endif

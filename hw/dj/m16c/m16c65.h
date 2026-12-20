/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Renesas M16C/65, the panel MCU of the i.MX6 players and the XDJ-XZ: the
 * M16C/63's peripherals (m16c63.h) on the /65's clock generator, whose PLL
 * the panel firmwares switch on at reset. Their memory map (program ROM 2
 * at 0x10000, data flash at 0xE000) and the PLL control register PLC0 rule
 * out the /63; nothing they touch tells the /65 from the M16C/64A, which
 * has the same PLL.
 */
#ifndef M16C65_H
#define M16C65_H

#include "m16c63.h"

m16c63 *m16c65_new(const uint8_t *flash, uint32_t base, uint32_t size,
                   uint32_t xin_hz, const m16c63_ops *ops);

#endif

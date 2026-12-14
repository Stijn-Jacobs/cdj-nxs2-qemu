/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The M16C/65's clock generator, from the M16C/65 Group User's Manual:
 * Hardware (8.2.6 PLC0, 8.4.2 peripheral function clocks). f1 is the PLL
 * clock undivided while CM11 selects it, the main clock otherwise; the
 * CM0/CM1 dividers divide only the CPU clock.
 */
#include "m16c65.h"

#define CM1   0x007
#define CM11  0x02
#define PLC0  0x01C
#define PLC07 0x80

static uint32_t m16c65_clock(uint32_t xin_hz, const uint8_t *sfr)
{
    static const unsigned multiply[8] = { 0, 2, 4, 6, 8 };
    static const unsigned divide[4] = { 1, 2, 4 };
    uint8_t plc0 = sfr[PLC0];
    unsigned mul = multiply[plc0 & 7], div = divide[plc0 >> 4 & 3];

    if (!(sfr[CM1] & CM11) || !(plc0 & PLC07) || !mul || !div) {
        return xin_hz;
    }
    return (uint64_t)xin_hz * mul / div;
}

m16c63 *m16c65_new(const uint8_t *flash, uint32_t base, uint32_t size,
                   uint32_t xin_hz, const m16c63_ops *ops)
{
    return m16c63_new_clocked(flash, base, size, xin_hz, m16c65_clock, ops);
}

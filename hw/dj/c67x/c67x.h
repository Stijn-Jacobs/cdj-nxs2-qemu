/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The TI C67x-family DSPs the older decks' MAIN boards start: the C6747 and
 * the C6727, each behind its host port. */
#ifndef CDJ_C67X_H
#define CDJ_C67X_H
#include "cdj_common.h"

/* The wires between the board's port latch and a DSP: MAIN drives a 2-bit
 * command, the DSP answers on a busy line. */
typedef struct CdjDspWires {
    void *opaque;
    void (*command)(void *opaque, unsigned bits);
    bool (*busy)(void *opaque);
} CdjDspWires;

/* The CDJ-2000NXS's C6747-class DSP, behind its host port on MAIN's area 3;
 * returns its end of the latch wires. */
const CdjDspWires *cdj_c6747_init(MemoryRegion *sysmem, hwaddr hpi_base);
/* The clock of the DSP's Timer64P0 where the board's differs from the
 * CDJ-2000NXS's 16.9344 MHz. */
void cdj_c6747_set_timer_clock(uint32_t hz);
/* The DSP's SDRAM where the board's differs from 64 MiB: 32 MiB, shown
 * again above itself at 0xC2000000. Before cdj_c6747_init. */
void cdj_c6747_set_sdram_size(uint32_t bytes);
/* Called with every word MAIN reads ('R') or writes ('W') through the
 * C6747's host port data register, and the DSP address it went to. */
typedef void CdjHpiWatch(char kind, uint32_t addr, uint32_t val);
void cdj_c6747_watch_hpi(CdjHpiWatch *watch);
/* The CDJ-2000's C6727, behind a full-address host port on area 3. */
const CdjDspWires *cdj_c6727_init(MemoryRegion *sysmem, hwaddr hpi_base);

#endif

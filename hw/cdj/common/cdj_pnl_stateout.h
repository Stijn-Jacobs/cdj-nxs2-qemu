/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef CDJ_PNL_STATEOUT_H
#define CDJ_PNL_STATEOUT_H
#include "cdj_common.h"

/* Publish MAIN's latest frame to the panel MCU as "pnl <hex>" on the state
 * socket (CDJ_PANEL_STATESOCK, or CDJ_PANEL_KEYSOCK with "panel-keys" read
 * as "panel-state"). */
void cdj_pnl_stateout(const uint8_t *frame, unsigned len);

/* The same for a board whose MAIN sends the panel more than one status page:
 * page N (1-4) goes out as "pnl<N> <hex>", page 1 as "pnl <hex>". */
void cdj_pnl_stateout_page(unsigned page, const uint8_t *frame, unsigned len);

#endif

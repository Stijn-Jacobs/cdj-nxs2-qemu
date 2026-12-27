/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 audio DSP (IC105 DSPC56371AF180) SHI bootstrap peer.
 *
 * Connected to MCF5249 QSPI:
 *   XDSPCS  = MBAR2 +0x04 bit 5 (active low)
 *   DSPRST  = MBAR2 +0xB5 bit 2 (high = reset released)
 *   DSPDREQ = MBAR2 +0xB3 bit 7 (input to MAIN)
 *
 * Tracks the 4-stage SHI Mode 5 bootstrap sequence in dsp_boot_download
 * (0x3108BDB0) and runtime SHI transfers thereafter.
 */
#ifndef CDJ400_DSP_SHI_H
#define CDJ400_DSP_SHI_H

#include "qemu/osdep.h"
#include "hw/core/sysbus.h"

void cdj400_dsp_shi_init(DeviceState *soc);
void cdj400_dsp_shi_exit_report(void);

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The SPI boot wire of a C674x DSP, carried to c6747run over a chardev: the
 * bytes the SPI master clocks out go to the DSP's boot ROM, the bytes it
 * clocks back (one for each) and the ROM's ready line come back. The
 * framing is the runner's (c6x/soc_aisboot.h): "AIS1" both ways, then
 * 'D' n bytes each way and 'P' pin level for the ready line.
 */
#ifndef CDJ_AISBOOT_CHR_H
#define CDJ_AISBOOT_CHR_H

#include "hw/core/irq.h"
#include "chardev/char-fe.h"

typedef struct AisbootChr AisbootChr;

/* reply gets the bytes the ROM shifted back for one record sent; ready is
 * driven with the ROM's ready line; pin gets every other level the DSP
 * drives, as the number of the DSP GPIO pin (DSP_GPIO_PINS). Bytes sent
 * before the runner has connected wait and go out behind the hello. */
AisbootChr *aisboot_chr_new(Chardev *chr, qemu_irq ready,
                            void (*reply)(void *opaque, const uint8_t *buf,
                                          unsigned len),
                            void (*pin)(void *opaque, unsigned gpio, int level),
                            void *opaque);

/* The level the board drives on a DSP GPIO pin. */
void aisboot_chr_send_pin(AisbootChr *a, unsigned gpio, int level);

/* Clock len (1..255) bytes to the boot ROM, as the DSP's SPI shifts them in
 * (most significant bit first). */
void aisboot_chr_send(AisbootChr *a, const uint8_t *buf, unsigned len);

/* From the vCPU thread, with the BQL: let the main loop run until the runner
 * has sent something, or a few milliseconds have passed. */
void aisboot_chr_wait(AisbootChr *a);

#endif

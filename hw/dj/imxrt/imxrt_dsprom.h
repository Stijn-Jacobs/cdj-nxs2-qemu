/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The boot ROM of a C674x DSP (D810, OMAP-L1x) that boots as an SPI slave, on
 * the wire of the LPSPI master that boots it. The mixer MCU holds the DSP's
 * program as a TI Application Image Script (AIS, SPRAB41) in its own flash and
 * reads an acknowledgement after each command; one that does not come, or not
 * between the two transfers, ends its start. A program at the far end of a
 * socket cannot promise that, so the machine answers.
 *
 * The bytes are those of 16-bit words, most significant first, a 32-bit value
 * as two of them, the low half first:
 *   0x5853                  answered by 0x5253
 *   0x5853590B (ping)       answered by 0x5253590B
 *   a count N, N numbers    each echoed
 *   each command of the script: its opcode, answered by the opcode with 0x52
 *   for its top byte, then its operands, unanswered. A CRC request is answered
 *   by the CRC the script holds for it: the ROM loads nothing, it follows the
 *   script.
 * No QEMU dependency, so the tests build it on its own.
 */
#ifndef IMXRT_DSPROM_H
#define IMXRT_DSPROM_H

#include <stdint.h>
#include <stddef.h>

typedef struct imxrt_dsprom {
    const uint8_t *ais;         /* the script, from its magic word          */
    size_t len, at;             /* at: the next command                     */
    int state;
    uint8_t in[4], reply[8];
    unsigned have, need, nreply, replied;
    uint32_t count, operands;   /* numbers to echo; operand bytes to come   */
    int last;                   /* the command is the jump                  */
} imxrt_dsprom;

/* Finds the script in the flash. Returns 0, or -1 when there is none. */
int imxrt_dsprom_init(imxrt_dsprom *r, const uint8_t *flash, size_t size);

/* The DSP held in reset: its ROM starts over. */
void imxrt_dsprom_reset(imxrt_dsprom *r);

/* One byte clocked out by the master; the byte it gets back. */
uint8_t imxrt_dsprom_clock(imxrt_dsprom *r, uint8_t out);

/* Whether the DSP has started its program: the wire is no longer the ROM's. */
int imxrt_dsprom_started(const imxrt_dsprom *r);

#endif

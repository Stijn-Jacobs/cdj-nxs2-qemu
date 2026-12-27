/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The boot ROM of a C674x/OMAP-L1x DSP that boots as an SPI slave, behind a
 * TCP stream. A master MCU clocks a TI Application Image Script (AIS) into it
 * the way TI's slave boot defines (the opcodes of SPRAB41); this model
 * answers the handshake, executes each command through the owner's callback
 * and starts the core at the jump's entry, as the ROM does.
 *
 * Host to model, after the host's "AIS1" (answered by "AIS1"):
 *   'D' n b[0..n)   the n (1..255) bytes the master clocked out on its MOSI
 *                   pin, in order, each as the DSP's SPI shifts it in (most
 *                   significant bit first: a master whose shifter is least
 *                   significant bit first, as an SH SCIF is, sends the
 *                   bit-reversed byte). Chip select is not part of the
 *                   stream: the ROM's reply bytes do not depend on it.
 *   'P' pin level   pin 0 is the DSP's reset, active low. A low level
 *                   stops the core and restarts the handshake; the DSP's
 *                   memory is kept. Pin 16 + n is the level the board
 *                   drives on DSP GPIO n (soc_gpio.h); it reaches the ops'
 *                   pin callback.
 *   'F' n w[0..n)   a whole frame of n (1..255) 16-bit words, most significant
 *                   byte first, clocked into the program's SPI after the
 *                   boot: for a host that answers the model's 'F'.
 *
 * Model to host:
 *   'D' n b[0..n)   one byte on the MISO pin for every byte the master
 *                   clocked, in the same order, so the n of a reply is the
 *                   n of the bytes it answers (a reply is sent per record
 *                   the host sent, and the host may keep sending without
 *                   waiting for it). The byte shifted out while a command is
 *                   still arriving is 0; a reply the ROM has to give (see
 *                   below) is shifted out during the bytes that follow it.
 *   'P' pin level   pin 0 is the ready line the master polls: low from reset
 *                   until the core starts, then high. It is sent on hello,
 *                   and again whenever it changes. Pin 16 + n is the level
 *                   the program drives on DSP GPIO n, sent when the pin
 *                   becomes an output and whenever its level changes.
 *   'F' n w[0..n)   what the program's SPI shifts out when the host clocks
 *                   its next frame; the edge that asks for that frame follows
 *                   (aisboot_ask()). Only from an owner that uses it.
 *
 * The ROM's protocol, in 16-bit words the master clocks, the most significant
 * byte first. A 32-bit value goes as two such words, the low half first, so a
 * little-endian AIS word b0 b1 b2 b3 is the four bytes b1 b0 b3 b2. The
 * master sends, and the ROM answers during the next words the master clocks:
 *   0x5853 ("XS")                      answered by 0x5253 ("RS")
 *   ping 0x5853590B                    answered by 0x5253590B
 *   a count N (2), then N words        the count and each word echoed
 *   then each AIS command, as its opcode word (0x5853590x), answered by the
 *   opcode with 0x52 for its top byte; the operands follow unanswered:
 *     0x01 SectionLoad  address, size, then size bytes
 *     0x02 RequestCRC   nothing; the ROM then gives the 32-bit CRC of what
 *                       it has received since the previous request
 *     0x03 EnableCRC, 0x04 DisableCRC   nothing
 *     0x05 Jump, 0x06 JumpClose         the entry; the core starts there
 *     0x07 Set          type, address, value, delay
 *     0x0A SectionFill  address, size, type, pattern
 *     0x0D FunctionExec function | argument count << 16, then the arguments
 * A word the ROM does not know ends the boot (the model then answers 0 until
 * the next reset), as a ROM that has lost sync does.
 */
#ifndef SOC_AISBOOT_H
#define SOC_AISBOOT_H

#include <stdint.h>
#include <stddef.h>
#include <stdio.h>

#include "c66x_ais.h"

typedef struct aisboot aisboot;

typedef struct aisboot_ops {
    /* One command of the script, cmds[0] of a script of one command (loads
     * point into the model's buffer for the call). Returns -1 when it cannot
     * be done. */
    int (*command)(void *opaque, const c66x_ais *one);
    /* The jump: start the core at entry. */
    void (*start)(void *opaque, uint32_t entry);
    /* The host drove the reset pin: low stops the core, high releases it. */
    void (*reset)(void *opaque, int level);
    /* The host drove a pin other than reset (pin 16 + GPIO number). May be
     * NULL. */
    void (*pin)(void *opaque, unsigned pin, int level);
    /* Once the core runs, each 16-bit word the master clocks (most
     * significant byte first). May be NULL, which leaves the bytes to the
     * ROM's parser. */
    void (*spi)(void *opaque, uint32_t word);
    /* A frame of n words, most significant byte first, once the core runs.
     * May be NULL. */
    void (*frame)(void *opaque, const uint8_t *words, unsigned n);
} aisboot_ops;

#define AISBOOT_PIN_GPIO 16

/* Tells the host of a level the DSP drives on a pin. */
void aisboot_pin(aisboot *a, unsigned pin, int level);

/* Asks the host for a frame: the n (1..255) words it gets for it, and the
 * level of the program's ready line, in one send. */
void aisboot_ask(aisboot *a, const uint16_t *words, unsigned n, unsigned pin,
                 int level);

/* The host's connection on fd; log, when not NULL, gets the transcript. */
aisboot *aisboot_new(const aisboot_ops *ops, void *opaque, int fd, FILE *log);

/* Applies what the host has sent, waiting up to timeout_ms for the first of
 * it. Returns -1 once the host has hung up. */
int aisboot_serve(aisboot *a, int timeout_ms);

/* The AIS the master will send, when it is known: a RequestCRC is then
 * answered with the CRC the script holds for it, in request order, in place
 * of the model's own CRC of the bytes it received. The XDJ-XZ's mixer MCU
 * compares the answer with that stored word and, on a mismatch, sends
 * StartOver and the section again without end; its stored words are not a
 * standard CRC-32 of the section bytes, so only this answer lets it go on. */
void aisboot_set_crcs(aisboot *a, const uint8_t *image, size_t len);

int aisboot_booted(const aisboot *a);

void aisboot_close(aisboot *a);

#endif

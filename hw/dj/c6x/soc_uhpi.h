/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The C674x UHPI as a host drives it, behind a TCP stream. The host's
 * half-word cycles arrive as 4-byte records ("hpi1"); this model keeps the
 * HPIC, HPIA and HPID behind them and moves 32-bit words to and from the
 * DSP's address space through the owner's callbacks, so a write to a
 * peripheral register is the owner's bus write, not a store into RAM.
 *
 * Host to model, little-endian, byte 0 = R<<7 | HCNTL<<5 | HHWIL<<4 | type:
 *   type 0  cycle  bytes 1-2 the data16 of a write, byte 3 the tag of a read;
 *                  a read (R=1) is answered by "R tag data16", a write is posted
 *   type 1  pin    byte 1 the pin (0 = the DSP's reset, active low), byte 2 its level
 *   type 2  burst  bytes 1-2 a count of half-words, then that many data16; writes
 *                  with HHWIL alternating from the one given
 *   type 3  sync   byte 3 a tag, answered by "S tag" once all before it is applied
 * HCNTL is 0 HPIC, 1 HPIA, 2 HPID with autoincrement, 3 HPID without.
 * The stream starts with the host's "HPI1", answered by "HPI1".
 *
 * Model to host, 4 bytes, byte 0 an ASCII tag:
 *   'R' tag data16   a read cycle's reply, in request order
 *   'C' 0 hpic16     the HPIC as the host reads it, sent whenever it changes
 *   'P' pin level    HINT as a pin level (pin 0, active low), when it changes
 *   'S' tag          a sync's answer
 */
#ifndef SOC_UHPI_H
#define SOC_UHPI_H

#include <stdint.h>
#include <stdio.h>

#include "c66x_ais.h"

/* The DSP-side registers, from the block's base. */
#define UHPI_HPIC  0x30
#define UHPI_HPIAW 0x34
#define UHPI_HPIAR 0x38
#define UHPI_DSP_REGS 0x0C

typedef struct uhpi uhpi;

typedef struct uhpi_ops {
    uint32_t (*read)(void *opaque, uint32_t addr);
    void (*write)(void *opaque, uint32_t addr, uint32_t val);
    /* DSPINT went to level: the host raised it, or the DSP cleared it */
    void (*dspint)(void *opaque, int level);
    /* the host drove the DSP's reset pin */
    void (*reset)(void *opaque, int level);
    /* the host's bytes as they arrive, before they are applied; NULL for none */
    void (*arrived)(void *opaque, const uint8_t *bytes, size_t n);
} uhpi_ops;

/* The host's connection on fd; log, when not NULL, gets the transcript. */
uhpi *uhpi_new(const uhpi_ops *ops, void *opaque, int fd, FILE *log);

/* Applies what the host has sent, waiting up to timeout_ms for the first of
 * it. Returns -1 once the host has hung up. */
int uhpi_serve(uhpi *h, int timeout_ms);

/* Applies n bytes as if the host had just sent them (a recording's, on a model
 * made with fd -1, whose answers go nowhere). Returns -1 for no "HPI1". */
int uhpi_feed(uhpi *h, const uint8_t *bytes, size_t n);

uint32_t uhpi_dsp_read(uhpi *h, uint32_t off);
void uhpi_dsp_write(uhpi *h, uint32_t val);

/* Compares every word the host writes against the script's sections and Set
 * commands. ais must outlive h. */
void uhpi_verify(uhpi *h, const c66x_ais *ais);

/* Prints what the host's writes made of the script; start is where the core
 * started. Returns the number of words that differed. */
unsigned uhpi_verify_report(const uhpi *h, uint32_t start);

void uhpi_log(uhpi *h, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
void uhpi_close(uhpi *h);

#endif

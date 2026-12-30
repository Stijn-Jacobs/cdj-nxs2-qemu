/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The C674x UHPI as a host drives it, behind a TCP stream. The host's
 * half-word cycles arrive as 4-byte records ("hpi1"); this model keeps the
 * HPIC, HPIAW, HPIAR and HPID behind them and moves 32-bit words to and from the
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
 * HCNTL is 0 HPIC, 1 HPIA, 2 HPID with autoincrement, 3 HPID without. Reads go by
 * HPIAR and writes by HPIAW; they are one register, HPIA, until the host sets
 * DUALHPIA (HPIC bit 9), and HPIASEL (bit 11) then says which one a HPIA cycle is.
 * The stream starts with the host's "HPI1", answered by "HPI1".
 *
 * Read-ahead (version 2). A host that wants it follows the hello with a pin
 * record, pin 1, level 2 ("I speak version 2"); a model that knows version 2
 * answers 'V' 0 2, and an older model, which ignores unknown pins, does not
 * answer, so neither side needs to know the other's version beforehand. Once
 * answered, a read cycle of the second half-word (HHWIL 1) of an
 * autoincrementing HPID word is followed, after its 'R', by what comes next in
 * the same 256-byte aligned block, never beyond it, as up to 63 further words:
 *   'N' tag count    count half-words follow (0 when nothing is offered); tag is
 *                    the tag of the read the words belong to
 *   'A' tag data16   one half-word, in the order the host's next reads of
 *                    HPID with autoincrement would return them (HWOB applied)
 * A word is offered only from the DSP's own RAM, where a read has no side
 * effect. The words are a snapshot taken when the read was applied. The host
 * serves its next autoincrementing reads from them without a cycle, and must
 * drop them, before it sends anything else to the model, on a write to HPIC,
 * HPIA or HPID, on a read of HPID without autoincrement, on a 'C' or 'P'
 * record (the DSP changed the HPIC), and when they run out. A record whose
 * tag is not that of the read it last offered words for is ignored.
 * The host's own count of words it served that way is returned in
 *   type 1, pin 2   byte 2 the tag, byte 3 the number of words served;
 *                   sent before the next record the host sends to the model, if
 *                   that number is not 0. The model's HPIA had advanced by one
 *                   word per read it saw, so it moves ahead by the served words.
 * so the model's HPIA is where an unassisted host's would be.
 *
 * Why a snapshot is not stale for the D810's firmware: the DSP changes the
 * block the host reads only while the block's first half-word (the
 * handshake flag) is 0, and the host clears the flag with an HPID write, which
 * drops the words. A block is therefore constant from the host's read of its
 * flag, in the same snapshot, to that write.
 *
 * Shared L2 (version 3, soc_hpishare.h). A host that says 3 in its pin record
 * gets, after the 'V', the number of a shared memory for words of L2:
 *   'M' 0 data16   its low half, followed by
 *   'M' 1 data16   its high half; or alone
 *   'M' 2 0        there is none, the host stays with the stream
 * and answers with
 *   type 1, pin 3   byte 2: 1 when it has opened it, 0 when it could not.
 * It then works with L2 through that memory, keeps the HPIA and what it
 * writes of its own bits in the HPIC to itself, and before a cycle that rests
 * on them brings this side up to date with an HPIC write and
 *   type 1, pin 4   byte 2: 1 for HPIAR, 0 for HPIAW, then 4 bytes more, the address.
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
#define UHPI_HPIC_DSPINT 2

typedef struct uhpi uhpi;

typedef struct uhpi_ops {
    uint32_t (*read)(void *opaque, uint32_t addr);
    void (*write)(void *opaque, uint32_t addr, uint32_t val);
    /* DSPINT went to level: the host raised it, or the DSP cleared it */
    void (*dspint)(void *opaque, int level);
    /* the host drove the DSP's reset pin */
    void (*reset)(void *opaque, int level);
    /* len bytes at addr are plain RAM, which may be read ahead; NULL for none */
    int (*readable)(void *opaque, uint32_t addr, uint32_t len);
    /* the host's bytes as they arrive, before they are applied; NULL for none */
    void (*arrived)(void *opaque, const uint8_t *bytes, size_t n);
    /* the host asks for shared memory for its words of L2: 1 with its number, or 0; NULL for never */
    int (*offer)(void *opaque, uint32_t *id);
    /* it has opened it, or could not */
    void (*joined)(void *opaque, int joined);
} uhpi_ops;

/* The host's connection on fd; log, when not NULL, gets the transcript. */
uhpi *uhpi_new(const uhpi_ops *ops, void *opaque, int fd, FILE *log);

/* The DSP's boot ROM waits for the host: HINT is set at the hello and after
 * each reset, as the C6747's ROM does (SPRABB1, 4.1), until the host clears it. */
void uhpi_boot_rom(uhpi *h);

/* Applies what the host has sent, waiting up to timeout_ms for the first of
 * it. Returns -1 once the host has hung up. */
int uhpi_serve(uhpi *h, int timeout_ms);

/* The host's connection, for a caller that waits for something else too. */
int uhpi_fd(const uhpi *h);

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

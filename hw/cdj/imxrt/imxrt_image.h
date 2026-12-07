/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * NXP i.MX RT10xx boot images, read the way the boot ROM reads them (i.MX RT
 * reference manuals, "System Boot" chapter): a FlexSPI NOR image starts with
 * the flash configuration block (FCFB, "FCFB" at offset 0), the image vector
 * table (IVT) sits at offset 0x1000, and its entry is the address of an ARM
 * vector table, from which the ROM takes the initial SP and PC. The IVT may
 * point at a device configuration data (DCD) script, register writes and
 * polls the ROM runs before the jump (SDRAM set-up, mostly).
 *
 * The images arrive as Motorola S-records (the players' .mot files) or as a
 * plain binary of the flash from its first byte. No QEMU dependency, so the
 * tests build it on its own.
 */
#ifndef IMXRT_IMAGE_H
#define IMXRT_IMAGE_H

#include <stdint.h>
#include <stddef.h>

#define IMXRT_IVT_TAG 0xD1
#define IMXRT_DCD_TAG 0xD2

typedef struct imxrt_ivt {
    uint32_t at;            /* where the IVT was found                       */
    uint32_t entry;         /* the vector table                              */
    uint32_t dcd;           /* 0 when there is no DCD                        */
    uint32_t boot_data;
    uint32_t self;
    uint32_t start;         /* boot data: the image's load address          */
    uint32_t length;        /* boot data: its size                           */
    uint32_t plugin;
    uint32_t sp, pc;        /* vector table words 0 and 1                   */
} imxrt_ivt;

/* Places the S-records in text into flash, the window [base, base + size)
 * (S0 and the S5-S9 records are skipped). *hi receives the end of the highest
 * record. Returns the number of data records, or -1 for a malformed line, a
 * bad checksum or a record outside the window. */
int imxrt_srec_load(const char *text, size_t len, uint32_t base,
                    uint8_t *flash, size_t size, uint32_t *hi);

/* Whether the bytes look like S-records rather than a binary. */
int imxrt_is_srec(const uint8_t *buf, size_t len);

/* Finds the IVT of the image whose flash starts at base: at offset 0x1000
 * (serial NOR) or 0x400 (the other boot devices), the first whose tag,
 * length, version and self pointer agree. Fills in the boot data and the
 * vector table's SP and PC when they lie in the flash. Returns 0, or -1 when
 * there is no IVT or its entry is not a Thumb vector table in the flash. */
int imxrt_ivt_find(const uint8_t *flash, size_t size, uint32_t base,
                   uint32_t offset_hint, imxrt_ivt *ivt);

typedef enum imxrt_dcd_kind {
    IMXRT_DCD_WRITE,        /* *addr = value                                 */
    IMXRT_DCD_CLEAR,        /* *addr &= ~value                               */
    IMXRT_DCD_SET,          /* *addr |= value                                */
    IMXRT_DCD_CHECK,        /* poll addr until (value & mask) matches        */
} imxrt_dcd_kind;

typedef struct imxrt_dcd_op {
    imxrt_dcd_kind kind;
    unsigned width;         /* 1, 2 or 4 bytes                               */
    uint32_t addr, value;
    /* CHECK: set says the masked bits must be ones (else zeros); any says
     * one matching bit is enough (else all of them). count is the poll
     * limit, 0 when the ROM polls forever. */
    int set, any;
    uint32_t count;
} imxrt_dcd_op;

/* Runs fn over the DCD at buf in order; fn returning non-zero stops it.
 * Returns the number of operations, or -1 for a malformed DCD. */
int imxrt_dcd_walk(const uint8_t *buf, size_t len,
                   int (*fn)(void *opaque, const imxrt_dcd_op *op),
                   void *opaque);

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A TI Application Image Script (AIS, SPRAB41 / SPRAAT2), the boot format of
 * the C674x/OMAP-L1x ROM bootloader: the magic 0x41504954, then a stream of
 * 32-bit little-endian commands. The script is kept as a list of the commands
 * a loader has to act on; CRC requests are counted but not checked.
 */
#ifndef C66X_AIS_H
#define C66X_AIS_H

#include <stdint.h>
#include <stddef.h>

#define C66X_AIS_MAGIC 0x41504954u

typedef enum c66x_ais_kind {
    C66X_AIS_LOAD,          /* copy size bytes of data to addr             */
    C66X_AIS_FILL,          /* fill size bytes at addr with arg[1] (arg[0] the access type) */
    C66X_AIS_SET,           /* store arg[1] at addr; arg[0] type, arg[2] delay */
    C66X_AIS_EXEC,          /* ROM function number addr with arg[0..nargs) */
} c66x_ais_kind;

typedef struct c66x_ais_cmd {
    c66x_ais_kind kind;
    uint32_t addr, size;
    const uint8_t *data;    /* points into the caller's buffer */
    uint32_t arg[8];
    unsigned nargs;
} c66x_ais_cmd;

typedef struct c66x_ais {
    uint32_t entry;         /* the Jump/JumpClose target */
    unsigned ncmds;
    unsigned crc_requests;
    c66x_ais_cmd cmds[64];
} c66x_ais;

/* Parses the script at buf. Returns 0 when it ends in a jump; -1 for a bad
 * magic, an unknown command, a command running past len or 64 commands or
 * more. buf must outlive ais. */
int c66x_ais_parse(c66x_ais *ais, const uint8_t *buf, size_t len);

/* The offset of the first 4-byte aligned AIS magic in buf, or -1. */
long c66x_ais_find(const uint8_t *buf, size_t len);

#endif

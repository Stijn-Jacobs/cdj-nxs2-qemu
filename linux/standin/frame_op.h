/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The ops a panel line applies to a byte of a controls frame (hold, rel, w8,
 * add8, f<mask>, w10, w16, w16be, add16, add16be), shared by framelink.c and
 * mixpanel.c. add16 counts in a little-endian word, add16be in a big-endian
 * one (a counter the MCU reads most significant byte first), w16be assigns
 * a big-endian word. */
#ifndef STANDIN_FRAME_OP_H
#define STANDIN_FRAME_OP_H

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* The mask of an f<mask> op, 0 when op is not one. */
static unsigned frame_field_mask(const char *op)
{
    char *end;
    unsigned long mask;

    if (op[0] != 'f' || !op[1]) {
        return 0;
    }
    mask = strtoul(op + 1, &end, 0);
    return *end || mask > 0xff ? 0 : mask;
}

/* The bytes op writes: two for the 16-bit ops, else one. */
static unsigned frame_op_width(const char *op)
{
    return strcmp(op, "w10") && strcmp(op, "w16") && strcmp(op, "w16be") && strcmp(op, "add16") && strcmp(op, "add16be") ? 1 : 2;
}

/* Whether op is one frame_op applies. */
static inline int frame_op_known(const char *op)
{
    static const char *const names[] = { "hold", "rel", "w8", "add8", "w10", "w16", "w16be", "add16", "add16be" };
    unsigned i;

    for (i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        if (!strcmp(op, names[i])) {
            return 1;
        }
    }
    return frame_field_mask(op) != 0;
}

/* Apply op with val to f[0] (and f[1] for the 16-bit ops). `unseen` holds the
 * bits of f[0] a rel leaves set: a key the guest has not yet read as pressed
 * (framelink's latch); a mixer panel has none and passes 0. */
static void frame_op(uint8_t *f, long val, const char *op, uint8_t unseen)
{
    unsigned mask = frame_field_mask(op);

    if (!strcmp(op, "hold")) {
        f[0] |= val;
    } else if (!strcmp(op, "rel")) {
        f[0] &= ~(val & ~unseen);
    } else if (!strcmp(op, "w8")) {
        f[0] = val;
    } else if (!strcmp(op, "add8")) {
        f[0] = f[0] + val < 0 ? 0 : f[0] + val > 0xff ? 0xff : f[0] + val;
    } else if (mask) {
        f[0] = (f[0] & ~mask) | ((val * (mask & -mask)) & mask);
    } else if (!strcmp(op, "w10")) {
        f[0] = val & 0xff;
        f[1] = (f[1] & ~3) | ((val >> 8) & 3);
    } else if (!strcmp(op, "w16be") || !strcmp(op, "add16be")) {
        uint16_t v = !strcmp(op, "w16be") ? val : (f[0] << 8 | f[1]) + val;

        f[0] = v >> 8;
        f[1] = v & 0xff;
    } else {
        uint16_t v = !strcmp(op, "w16") ? val : (f[0] | f[1] << 8) + val;

        f[0] = v & 0xff;
        f[1] = v >> 8;
    }
}

#endif

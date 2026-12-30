/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The C66x's MPAX: 16 segments that turn its 32-bit addresses into the chip's
 * 36-bit ones (TI SPRUGW0C 7.3). Two registers a segment, XMPAXL then XMPAXH,
 * at 0x08000000 of the DSP's own space.
 *
 * The permission bits are kept and not checked.
 */
#ifndef K2G_MPAX_CORE_H
#define K2G_MPAX_CORE_H

#include <stdint.h>
#include <string.h>

#define K2G_MPAX_BASE       0x08000000u
#define K2G_MPAX_SIZE       0x80u
#define K2G_MPAX_FIXED      0x0c000000u     /* below it nothing is remapped */
#define K2G_MPAX_NONE       UINT64_MAX

typedef struct K2gMpaxCore {
    uint32_t regs[32];
} K2gMpaxCore;

/* 7.3.1.3: the lower 2 GB as they are, the upper 2 GB at 8:0000_0000 */
static inline void k2g_mpax_reset(K2gMpaxCore *s)
{
    memset(s, 0, sizeof(*s));
    s->regs[0] = 0x000000bf;
    s->regs[1] = 0x0000001e;
    s->regs[2] = 0x800000bf;
    s->regs[3] = 0x8000001e;
}

static inline void k2g_mpax_write(K2gMpaxCore *s, uint32_t off, uint32_t v)
{
    s->regs[off / 4] = off & 4 ? v & 0xfffff01f : v;
}

/* The highest segment that holds the address decides (7.3.2.1.1). SEGSZ n is
 * 2^(n + 1) bytes, from 4 KB on; smaller values switch a segment off. */
static inline uint64_t k2g_mpax(const K2gMpaxCore *s, uint32_t addr)
{
    if (addr < K2G_MPAX_FIXED) {
        return addr;
    }
    for (int i = 15; i >= 0; i--) {
        uint32_t low = s->regs[2 * i], high = s->regs[2 * i + 1];
        unsigned size = high & 0x1f;
        uint64_t in = (2ull << size) - 1;

        if (size >= 11 && !((addr ^ high) & ~in & 0xfffff000)) {
            return ((uint64_t)(low >> 8) << 12 & ~in) | (addr & in);
        }
    }
    return K2G_MPAX_NONE;
}

#endif

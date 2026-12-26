/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G BOOT_CFG, the control module (SPRUHY8I 5.1), registers only.
 *
 * Registers keep what is written. The ones that say what the chip is are
 * read only, and the IPC pairs do what they are for: a write to IPCGRn sets
 * source bits and interrupts the core n stands for, a write to IPCARn takes
 * them away. The kicker lock is not enforced.
 */
#ifndef K2G_BOOTCFG_CORE_H
#define K2G_BOOTCFG_CORE_H

#include <stdint.h>
#include <string.h>

#define K2G_BOOTCFG_SIZE        0x2000
#define K2G_BOOTCFG_REVISION    0x000
#define K2G_BOOTCFG_JTAGID      0x018
#define K2G_BOOTCFG_DEVSTAT     0x020
#define K2G_BOOTCFG_DSP_BOOT    0x040
#define K2G_BOOTCFG_IPCGR       0x240
#define K2G_BOOTCFG_IPCAR       0x280
#define K2G_BOOTCFG_EFUSE       0xc90   /* DEVICE_SPEED, ARM_SPEED */
#define K2G_IPC_DSP             0
#define K2G_IPC_ARM             8

typedef struct K2gBootcfgCore {
    uint32_t regs[K2G_BOOTCFG_SIZE / 4];
    uint32_t speed_mhz;                 /* the part's speed grade */
} K2gBootcfgCore;

static inline void k2g_bootcfg_reset(K2gBootcfgCore *s)
{
    /* the PLL control registers' resets, 5.1.4.47 and on */
    static const uint16_t pll[] = { 0x358, 0x360, 0x370, 0x380, 0x388, 0x390 };

    memset(s->regs, 0, sizeof(s->regs));
    s->regs[K2G_BOOTCFG_REVISION / 4] = 0x4e842901;
    s->regs[K2G_BOOTCFG_JTAGID / 4] = 0x8bb0602f;
    s->regs[K2G_BOOTCFG_DEVSTAT / 4] = 1;
    s->regs[K2G_BOOTCFG_DSP_BOOT / 4] = 0x20b00000;
    s->regs[0x350 / 4] = 0x05000000;
    s->regs[0x354 / 4] = 0x40;
    for (unsigned i = 0; i < sizeof(pll) / sizeof(pll[0]); i++) {
        s->regs[pll[i] / 4] = 0x098804c0;
        s->regs[pll[i] / 4 + 1] = 0x40;
    }
    s->regs[K2G_BOOTCFG_EFUSE / 4] =
        s->speed_mhz >= 1000 ? 0x00080010 : 0x00010002;
}

static inline uint32_t k2g_bootcfg_read(const K2gBootcfgCore *s, uint32_t off)
{
    if (off >= K2G_BOOTCFG_IPCAR && off < K2G_BOOTCFG_IPCAR + 0x40) {
        off -= K2G_BOOTCFG_IPCAR - K2G_BOOTCFG_IPCGR;
    }
    return off < K2G_BOOTCFG_SIZE ? s->regs[off / 4] : 0;
}

/* Returns the core to interrupt, or -1 */
static inline int k2g_bootcfg_write(K2gBootcfgCore *s, uint32_t off,
                                    uint32_t val)
{
    unsigned n = off >> 2 & 0xf;

    if (off >= K2G_BOOTCFG_IPCGR && off < K2G_BOOTCFG_IPCGR + 0x40) {
        s->regs[off / 4] |= val & ~0xfu;
        return val & 1 ? (int)n : -1;
    }
    if (off >= K2G_BOOTCFG_IPCAR && off < K2G_BOOTCFG_IPCAR + 0x40) {
        s->regs[K2G_BOOTCFG_IPCGR / 4 + n] &= ~(val & ~0xfu);
        return -1;
    }
    if (off < K2G_BOOTCFG_SIZE && off != K2G_BOOTCFG_REVISION &&
        off != K2G_BOOTCFG_JTAGID && off != K2G_BOOTCFG_EFUSE) {
        s->regs[off / 4] = val;
    }
    return -1;
}

#endif

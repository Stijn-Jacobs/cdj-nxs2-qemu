/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The DSP's GPIO block (soc_gpio.h). */
#include "soc_gpio.h"

#define PAIR_BASE       0x10
#define PAIR_STRIDE     0x28
#define R_DIR           0x00
#define R_OUT           0x04
#define R_SET           0x08
#define R_CLR           0x0C
#define R_IN            0x10

static int decode(uint32_t addr, unsigned *pair, unsigned *reg)
{
    uint32_t off = addr - SOC_GPIO_BASE;

    if (off < PAIR_BASE || off >= PAIR_BASE + SOC_GPIO_PAIRS * PAIR_STRIDE)
        return 0;
    *pair = (off - PAIR_BASE) / PAIR_STRIDE;
    *reg = (off - PAIR_BASE) % PAIR_STRIDE;
    return *reg <= R_IN;
}

void soc_gpio_init(soc_gpio *g, void (*driven)(void *opaque, unsigned pin, int level),
                   void *opaque)
{
    for (unsigned p = 0; p < SOC_GPIO_PAIRS; p++)
        g->dir[p] = 0xFFFFFFFFu;
    g->driven = driven;
    g->opaque = opaque;
}

int soc_gpio_owns(uint32_t addr)
{
    unsigned pair, reg;

    return decode(addr, &pair, &reg);
}

static uint32_t pins(const soc_gpio *g, unsigned p)
{
    return (g->ext[p] & g->dir[p]) | (g->out[p] & ~g->dir[p]);
}

uint32_t soc_gpio_read(const soc_gpio *g, uint32_t addr)
{
    unsigned p, reg;

    if (!decode(addr, &p, &reg))
        return 0;
    switch (reg) {
    case R_DIR:
        return g->dir[p];
    case R_IN:
        return pins(g, p);
    default:
        return g->out[p];
    }
}

/* Tells the board of each output pin that has a level it has not seen. */
static void announce(soc_gpio *g, unsigned p)
{
    uint32_t outs = ~g->dir[p];

    for (unsigned bit = 0; bit < 32; bit++) {
        uint32_t m = 1u << bit;

        if (!(outs & m))
            continue;
        if ((g->known[p] & m) && !((g->out[p] ^ g->sent[p]) & m))
            continue;
        g->known[p] |= m;
        g->sent[p] = (g->sent[p] & ~m) | (g->out[p] & m);
        if (g->driven)
            g->driven(g->opaque, p * 32 + bit, !!(g->out[p] & m));
    }
    g->known[p] &= outs;
}

void soc_gpio_write(soc_gpio *g, uint32_t addr, uint32_t val)
{
    unsigned p, reg;

    if (!decode(addr, &p, &reg))
        return;
    switch (reg) {
    case R_DIR:
        g->dir[p] = val;
        break;
    case R_OUT:
        g->out[p] = val;
        break;
    case R_SET:
        g->out[p] |= val;
        break;
    case R_CLR:
        g->out[p] &= ~val;
        break;
    default:
        return;
    }
    announce(g, p);
}

void soc_gpio_input(soc_gpio *g, unsigned pin, int level)
{
    unsigned p = pin / 32;

    if (p >= SOC_GPIO_PAIRS)
        return;
    g->ext[p] = (g->ext[p] & ~(1u << pin % 32)) | (uint32_t)!!level << pin % 32;
}

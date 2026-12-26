/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G GPIO controller (SPRUHY8I 11.7), registers only: up to 144 pins in
 * banks of 16, two banks to a group of registers. GPIO_0 has nine banks,
 * GPIO_1 has five (Table 6 of the ARM interrupts: a line for each bank).
 */
#ifndef K2G_GPIO_CORE_H
#define K2G_GPIO_CORE_H

#include <stdint.h>
#include <string.h>

#define K2G_GPIO_GROUPS 5
#define K2G_GPIO_PINS   (32 * K2G_GPIO_GROUPS)
#define K2G_GPIO_BANKS  9

typedef struct K2gGpioGroup {
    uint32_t dir;                       /* 1: input */
    uint32_t out, in;                   /* the latch; what the board drives */
    uint32_t rising, falling, stat;
} K2gGpioGroup;

typedef struct K2gGpioCore {
    uint32_t binten;
    K2gGpioGroup g[K2G_GPIO_GROUPS];
} K2gGpioCore;

/* What a group's pins carry */
static inline uint32_t k2g_gpio_level(const K2gGpioCore *s, unsigned n)
{
    const K2gGpioGroup *g = &s->g[n];

    return (g->in & g->dir) | (g->out & ~g->dir);
}

/* Reset keeps what the board drives. */
static inline void k2g_gpio_reset(K2gGpioCore *s)
{
    s->binten = 0;
    for (unsigned i = 0; i < K2G_GPIO_GROUPS; i++) {
        uint32_t in = s->g[i].in;

        memset(&s->g[i], 0, sizeof(s->g[i]));
        s->g[i].dir = 0xffffffff;
        s->g[i].in = in;
    }
}

/* Latch the edges between two levels of a group; returns the banks whose
 * interrupt fires, one bit each. */
static inline uint32_t k2g_gpio_edges(K2gGpioCore *s, unsigned n, uint32_t was)
{
    K2gGpioGroup *g = &s->g[n];
    uint32_t now = k2g_gpio_level(s, n);
    uint32_t hit = (now & ~was & g->rising) | (was & ~now & g->falling);
    uint32_t banks = (hit & 0xffff ? 1u : 0) | (hit >> 16 ? 2u : 0);

    g->stat |= hit;
    return banks << 2 * n & s->binten;
}

static inline uint32_t k2g_gpio_drive(K2gGpioCore *s, unsigned pin, int level)
{
    unsigned n = pin / 32;
    uint32_t was = k2g_gpio_level(s, n), bit = 1u << pin % 32;

    s->g[n].in = level ? s->g[n].in | bit : s->g[n].in & ~bit;
    return k2g_gpio_edges(s, n, was);
}

static inline uint32_t k2g_gpio_read(const K2gGpioCore *s, uint32_t off)
{
    const K2gGpioGroup *g;

    if (off == 0x08) {
        return s->binten;
    }
    if (off < 0x10 || off >= 0x10 + 0x28 * K2G_GPIO_GROUPS) {
        return 0;
    }
    g = &s->g[(off - 0x10) / 0x28];
    switch ((off - 0x10) % 0x28) {
    case 0x00: return g->dir;
    case 0x04: case 0x08: case 0x0c: return g->out;
    case 0x10: return k2g_gpio_level(s, (off - 0x10) / 0x28);
    case 0x14: case 0x18: return g->rising;
    case 0x1c: case 0x20: return g->falling;
    default: return g->stat;
    }
}

/* Returns the banks whose interrupt fires: a pin the chip drives itself can
 * trigger too. */
static inline uint32_t k2g_gpio_write(K2gGpioCore *s, uint32_t off,
                                      uint32_t val)
{
    unsigned n = (off - 0x10) / 0x28;
    K2gGpioGroup *g;
    uint32_t was;

    if (off == 0x08) {
        s->binten = val & 0xffff;
        return 0;
    }
    if (off < 0x10 || off >= 0x10 + 0x28 * K2G_GPIO_GROUPS) {
        return 0;
    }
    g = &s->g[n];
    was = k2g_gpio_level(s, n);
    switch ((off - 0x10) % 0x28) {
    case 0x00: g->dir = val; break;
    case 0x04: g->out = val; break;
    case 0x08: g->out |= val; break;
    case 0x0c: g->out &= ~val; break;
    case 0x14: g->rising |= val; break;
    case 0x18: g->rising &= ~val; break;
    case 0x1c: g->falling |= val; break;
    case 0x20: g->falling &= ~val; break;
    case 0x24: g->stat &= ~val; break;
    }
    return k2g_gpio_edges(s, n, was);
}

#endif

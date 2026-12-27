/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The GPIO block of a C674x/OMAP-L1x DSP (base 0x01E26000): bank pairs of
 * 32 pins, each with DIR, OUT_DATA, SET_DATA, CLR_DATA and IN_DATA. A pin is
 * numbered 16 * bank + bit. An input pin reads the level the board drives
 * on it, an output pin the level the program has written; the board is told
 * of every level an output pin takes. The trigger and interrupt registers of
 * the block are not modelled.
 */
#ifndef SOC_GPIO_H
#define SOC_GPIO_H

#include <stdint.h>

#define SOC_GPIO_BASE    0x01E26000u
#define SOC_GPIO_PAIRS   5
#define SOC_GPIO_PINS    (SOC_GPIO_PAIRS * 32)

typedef struct soc_gpio {
    uint32_t dir[SOC_GPIO_PAIRS];       /* 1 = input, the reset state */
    uint32_t out[SOC_GPIO_PAIRS];
    uint32_t ext[SOC_GPIO_PAIRS];       /* what the board drives */
    uint32_t known[SOC_GPIO_PAIRS];     /* output levels the board has been told */
    uint32_t sent[SOC_GPIO_PAIRS];
    void (*driven)(void *opaque, unsigned pin, int level);
    void *opaque;
} soc_gpio;

void soc_gpio_init(soc_gpio *g, void (*driven)(void *opaque, unsigned pin, int level),
                   void *opaque);

/* Whether addr is one of the registers this models. */
int soc_gpio_owns(uint32_t addr);
uint32_t soc_gpio_read(const soc_gpio *g, uint32_t addr);
void soc_gpio_write(soc_gpio *g, uint32_t addr, uint32_t val);

/* The board drives an input pin. */
void soc_gpio_input(soc_gpio *g, unsigned pin, int level);

#endif

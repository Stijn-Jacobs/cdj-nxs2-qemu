/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Renesas 78K0R/KG3 (uPD78F1162 to 1168) around the 78K0R core.
 *
 * Written from the 78K0R/KG3 hardware manual (U17894EJ9V0UD). Modelled are the
 * memory map with the flash mirror, the clock generator, ports, the
 * interrupt controller, the timers as interval timers, the serial channels
 * as CSI and UART, the A/D converter, DMA, the multiplier and the external
 * bus. Every other
 * register keeps what is written to it, and each access is told to the note
 * hook, so a run shows what it lacks.
 */
#ifndef K0R_KX3_H
#define K0R_KX3_H

#include "k0r.h"

typedef struct k0r_kx3 k0r_kx3;

#define K0R_KX3_PORTS 16

/* Serial channels: unit * 4 + channel. */
enum {
    K0R_KX3_CSI00 = 0, K0R_KX3_CSI01 = 1, K0R_KX3_CSI10 = 2, K0R_KX3_CSI20 = 4,
    K0R_KX3_TXD0 = 0, K0R_KX3_RXD0 = 1, K0R_KX3_TXD1 = 2, K0R_KX3_RXD1 = 3,
    K0R_KX3_TXD2 = 4, K0R_KX3_RXD2 = 5, K0R_KX3_TXD3 = 6, K0R_KX3_RXD3 = 7,
};

typedef struct k0r_kx3_cfg {
    const uint8_t *flash;       /* copied; the rest of the flash reads FF  */
    uint32_t flash_len;
    uint32_t flash_size;        /* 0x10000 (1162) to 0x80000 (1168)        */
    uint32_t ram_size;          /* 0x1000 to 0x7800, ends below 0xFFF00    */
    uint32_t fx;                /* Hz of the crystal on X1, 0 for none     */

    void *opaque;               /* for the hooks; each may be NULL         */
    /* Level of the pins of a port. */
    uint8_t (*port_in)(void *opaque, unsigned port);
    /* Output latch and mode (1: input) of a port after a write to either. */
    void (*port_out)(void *opaque, unsigned port, uint8_t latch, uint8_t mode);
    /* The external bus, addresses as the program gives them. */
    uint32_t (*ext_read)(void *opaque, uint32_t addr, unsigned size);
    void (*ext_write)(void *opaque, uint32_t addr, uint32_t val, unsigned size);
    /* A channel on its own clock has shifted val out. As CSI, returns what
     * came in meanwhile. */
    uint8_t (*serial)(void *opaque, unsigned ch, uint8_t val);
    /* The voltage at an A/D input, 0 to 0x3FF of the reference. */
    unsigned (*analog)(void *opaque, unsigned input);
    /* An access to a register, or a mode set in it, that is not modelled. */
    void (*note)(void *opaque, uint32_t addr, uint32_t val, int is_write);
} k0r_kx3_cfg;

k0r_kx3  *k0r_kx3_new(const k0r_kx3_cfg *cfg);
void      k0r_kx3_free(k0r_kx3 *k);
k0r_core *k0r_kx3_core(k0r_kx3 *k);

/* The reset pin. */
void k0r_kx3_reset(k0r_kx3 *k);

/* Runs to the clock count until, through HALT, or to one of the core's other
 * stops. A write to WDTE that resets the chip resets it here. */
k0r_stop k0r_kx3_run(k0r_kx3 *k, uint64_t until);

/* Resets the program brought about itself, since the last reset pin. */
unsigned k0r_kx3_self_resets(const k0r_kx3 *k);

/* CPU clock in Hz, and time since the reset pin. */
uint32_t k0r_kx3_fclk(const k0r_kx3 *k);
uint64_t k0r_kx3_ns(const k0r_kx3 *k);

/* Level of the pin INTP0 to INTP11. The pins start high. */
void k0r_kx3_intp(k0r_kx3 *k, unsigned n, int level);

/* A byte arrives at a UART's receive channel, or a master clocks one through
 * a CSI channel in slave mode. Returns what the slave shifted out, else -1;
 * also -1 when the channel does not listen. */
int k0r_kx3_serial_in(k0r_kx3 *k, unsigned ch, uint8_t val);

/* The special function registers: their names (NULL for none) and values
 * after reset. */
const char *k0r_kx3_sfr_name(uint32_t addr);
uint8_t     k0r_kx3_sfr_reset(uint32_t addr);

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Renesas M16C/63 as the CDJ-900's GUI processor: the m16c core with its
 * flash, 27 KiB of RAM and the peripherals its firmware uses (the SFR window
 * at 0x000-0x3FF): interrupt control, six clock-synchronous UARTs, four DMA
 * channels, the timers, the CRC unit, the A/D converter and ports 0-10.
 *
 * The M16C/65 (m16c65.h) has the same peripherals at the same addresses; the
 * two hardware manuals' SFR tables differ only in the clock generator, the
 * real-time clock and the 128-pin ports 11-14. So this peripheral set serves
 * both parts, each with its own clock generator: the part gives f1 from its
 * main clock input and the clock registers as the firmware set them.
 *
 * The chip talks to the rest of the board through m16c63_ops: the byte-wise
 * link to its host, the serial streams it shifts out, and the port pins.
 * Time is counted in f1 cycles of the core (20 MHz on the CDJ-900), so a run
 * is "this many cycles", not "this many instructions".
 */
#ifndef M16C63_H
#define M16C63_H

#include "m16c.h"

typedef struct m16c63 m16c63;

/* The UARTs by unit number, and their registers' base address. */
enum {
    M16C63_UART1,       /* 0x258: the CDJ-900 GUI's link to MAIN     */
    M16C63_UART_272,    /* 0x272                                      */
    M16C63_UART7,       /* 0x2A8: the CDJ-900 GUI's display stream    */
    M16C63_UART0,       /* 0x248: the panel MCUs' link to the player  */
    M16C63_UART5,       /* 0x288                                      */
    M16C63_UART6,       /* 0x298                                      */
    M16C63_NUM_UART,
};

typedef struct m16c63_ops {
    void *opaque;
    /* A byte a UART on its own clock has shifted out. */
    void (*uart_tx)(void *opaque, unsigned unit, uint8_t byte);
    /* Pin levels of port 0-10 for the bits its direction register leaves as
     * inputs, and a port written or its direction changed. */
    uint8_t (*port_in)(void *opaque, unsigned port);
    void (*port_out)(void *opaque, unsigned port, uint8_t latch, uint8_t dir);
    /* First access to an address nothing here models: an SFR, or memory
     * outside the flash and RAM. pc is where the core was. */
    void (*unmodelled)(void *opaque, uint32_t addr, int write, uint32_t val,
                       uint32_t pc);
    /* The level on an analogue input as the A/D converter reads it,
     * 0-1023; NULL reads 0. The input is numbered by its group: AN0-AN7
     * (port 10) are 0-7, AN0_0-AN0_7 (port 0) 16-23, AN2_0-AN2_7 (port 2)
     * 24-31. */
    uint16_t (*adc_in)(void *opaque, unsigned channel);
} m16c63_ops;

/* A part's clock generator: f1 in Hz from the main clock input f(XIN) and
 * the SFR window. */
typedef uint32_t m16c63_clock(uint32_t xin_hz, const uint8_t *sfr);

/* The M16C/63 on a 20 MHz main clock, as on the CDJ-900. */
m16c63 *m16c63_new(const uint8_t *flash, uint32_t base, uint32_t size,
                   const m16c63_ops *ops);
/* This peripheral set on another part's clock generator. */
m16c63 *m16c63_new_clocked(const uint8_t *flash, uint32_t base, uint32_t size,
                           uint32_t xin_hz, m16c63_clock *clock,
                           const m16c63_ops *ops);
void    m16c63_free(m16c63 *s);
void    m16c63_reset(m16c63 *s);
m16c_core *m16c63_cpu(m16c63 *s);
uint32_t m16c63_f1_hz(const m16c63 *s);

/* Runs the chip for at least this many f1 cycles; returns why it stopped
 * early (undefined instruction, break address) or M16C_STOP_BUDGET. */
m16c_stop m16c63_run(m16c63 *s, uint64_t cycles);

/* The host clocks one byte over a UART set up as a clock-synchronous slave:
 * the chip receives in and returns the byte it shifted out at the same time,
 * 0xFF when it had none loaded. */
uint8_t m16c63_uart_clock(m16c63 *s, unsigned unit, uint8_t in);
/* The same on UART1, the CDJ-900 GUI's link to MAIN. */
uint8_t m16c63_link_clock(m16c63 *s, uint8_t in);

#endif

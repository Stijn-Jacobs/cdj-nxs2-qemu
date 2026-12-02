/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef CDJ_DSP56300_H
#define CDJ_DSP56300_H
#ifndef DSP_TEST_COMMON
#include "qemu/osdep.h"
#endif

/*
 * DSP56371 (DSP56300 family) emulator core for Pioneer CDJ audio DSPs
 * (DSPC56371AF180). Board specifics come in through Dsp56300BoardOps.
 *
 * Executes the four SHI-bootstrapped program segments (boot mode 5: SPI
 * slave, 24-bit count + address + data words, re-entering bootstrap ROM at
 * P:$FF0000 between stages), drives DSPDREQ, exchanges 24-bit SHI command/status
 * words with MAIN, receives audio via ESAI RX0/RX1, and outputs 44.1 kHz
 * stereo samples via ESAI TX0 to cdj_host_audio_put().
 */
typedef struct Dsp56300BoardOps {
    const char *label;          /* log prefix, e.g. "cdj850-dsp" */
    const char *voice;          /* host audio voice name */
    const char *vmstate_name;   /* VMState identifier */
    uint32_t default_idle_pc;   /* idle-skip PC, 0 = disabled */
    unsigned slot_budget;      /* instructions per ESAI slot, 0 = shared default */
    bool esai1_rx0_valid;       /* RX0 of ESAI1 carries a data-valid strobe */
    void (*set_dspdreq)(void *opaque, bool level);
    bool (*get_dspdreq)(void *opaque);
    void (*notify_rx_space)(void *opaque);
    bool (*is_play_held)(void *opaque);
    bool (*trace_enabled)(void *opaque);
    uint64_t (*vms)(void *opaque);
    void *opaque;
} Dsp56300BoardOps;

void dsp56300_init_ops(const Dsp56300BoardOps *ops);
void dsp56300_hw_reset(void);
void dsp56300_shi_tx(uint8_t byte);
uint8_t dsp56300_shi_rx(void);
void dsp56300_shi_cs(bool active);
void dsp56300_set_pf(uint16_t pfdrh, uint16_t pfdrl);
void dsp56300_esai_rx_push(unsigned ch, uint32_t word24);
void dsp56300_esai_rx_push_pair(bool has0, uint32_t w0, bool has1, uint32_t w1);
void dsp56300_esai_rx_push_quad(uint8_t mask, uint32_t w0, uint32_t w1,
                                uint32_t w2, uint32_t w3);
unsigned dsp56300_esai_rx_count(unsigned ch);

#endif

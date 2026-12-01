/* SPDX-License-Identifier: GPL-2.0-or-later */
/* CDJ-850 panel CPU as seen over SCIF1 (clock master peer, xc/panel_peer.c). */
#ifndef CDJ850_PANEL_PEER_H
#define CDJ850_PANEL_PEER_H
#include "cdj_common.h"
#include "panel_wire.h"
#include "vfd_display.h"

typedef struct {
    const char *name;
    uint8_t word;       /* 0 -> btn_rx1[0..1], 1..4 -> btn_rx2[(word-1)*2..] */
    uint16_t mask;
} PanelButtonDef;

/* What differs between the panel CPUs that share this MAIN board and its
 * SCIF1 link: the button words, the second RX frame, what MAIN's frames are
 * decoded into and the display they feed. */
typedef struct CdjPanelDesc {
    const char *title;
    const PanelButtonDef *buttons;
    unsigned n_buttons;
    /* Optional: last touch to frame 1 before its checksum. */
    void (*build_rx1_post)(uint8_t f[PANEL_FRAME_LEN]);
    void (*build_rx2)(uint8_t f[PANEL_FRAME_LEN], uint64_t now_ms);
    /* MAIN's frames of a completed transaction. */
    void (*end_transaction)(const uint8_t tx[][PANEL_FRAME_LEN],
                            unsigned frames, uint64_t ms);
    void (*reset_readouts)(uint64_t ns);
    /* NULL for the CDJ-850's DATA FL. */
    const VfdDisplay *display;
} CdjPanelDesc;

extern const CdjPanelDesc cdj850_panel;

/* Env: CDJ850_PANEL=0 disables the peer, CDJ850_PANEL_PERIOD_MS=<n> sets the
 * idle gap between transactions (default 10), CDJ850_PANEL_SCRIPT schedules
 * inputs (<ms>:<btn>[:<hold_ms>], <ms>:+<btn>, <ms>:-<btn>, <ms>:rot+/-N,
 * <ms>:pitch=V|pitch+/-N, <ms>:fader=<raw 0-1023>, <ms>:jog+/-N[:period]|jog=0,
 * <ms>:vinyl=V), CDJ_PANEL_KEYSOCK binds a live UDP socket for desktop/keyboard
 * input, and CDJ850_SCIF1_CAPTURE=<new path> records MAIN TX in closed windows. */
void cdj850_panel_peer_init(const CdjPanelDesc *desc);

/* The frame 2 every panel starts from: type byte, the first n bytes of the
 * button words and the live levels and presses for bytes 1..n. */
void cdj850_panel_peer_fill_rx2(uint8_t f[PANEL_FRAME_LEN], unsigned n,
                                uint64_t now_ms);

/* Invalidate the status readouts and discard pre-reset status windows for them. */
void cdj850_panel_peer_reset_readouts(void);

/* Completed transactions (at least frames 1 and 2 exchanged). */
unsigned cdj850_panel_peer_transactions(void);
/* MAIN's TX frame n (0-2 = frame 1-3) from the most recent transaction. */
const uint8_t *cdj850_panel_peer_last_tx(unsigned n);

/* 8-bit end-around-carry sum of n bytes, as the firmware's 0x0C0F9EE8. */
uint8_t cdj850_panel_sum8ec(const uint8_t *p, unsigned n);

/* Programmatic panel controls (buttons, rotary, pitch, jog, vinyl speed). */
bool cdj850_panel_peer_set_button(const char *name, bool pressed);
void cdj850_panel_peer_rotate(int delta);
uint16_t cdj850_panel_peer_rotary(void);
void cdj850_panel_peer_set_pitch(uint16_t raw);
uint16_t cdj850_panel_peer_pitch(void);
void cdj850_panel_peer_set_jog(int delta, uint16_t period);
uint16_t cdj850_panel_peer_jog(void);
uint16_t cdj850_panel_peer_jog_period(void);
void cdj850_panel_peer_set_vinyl_speed(uint8_t val);

/* Process one live key/level/rotary datagram (same format as CDJ_PANEL_KEYSOCK). */
void cdj850_panel_peer_feed_key(const char *msg, uint64_t now_ms);

/* Build frame 0 (type 1) or 1 (type 2) using current input state. */
void cdj850_panel_peer_build_rx(unsigned frame, uint8_t f[16]);

/* Decoded 3-line display state from MAIN->panel 0x80..0xAE frames. */
uint8_t cdj850_panel_peer_display_mode(void);
const char *cdj850_panel_peer_display_line(unsigned row);
uint8_t cdj850_panel_peer_display_attr(unsigned row);
unsigned cdj850_panel_peer_display_updates(void);

/* Feed a raw 16-byte MAIN->panel frame into the display decoder
 * (used internally at transaction completion and by unit tests). */
void cdj850_panel_peer_feed_display_tx(const uint8_t tx[16]);
#endif

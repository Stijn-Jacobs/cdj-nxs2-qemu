/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_common.h"
#include "cdj_pnl_stateout.h"
#include "cdj350_vfd_render.h"
#include "panel.h"
#include "../cdj850/xc/vfd.h"

/*
 * CDJ-350 v1.14 (C350MAIN.UPD). Its MAIN unpacks frame 1 bytes 1..14 and
 * frame 2 bytes 1..6 into ten big-endian words (0x0C0C6804) and builds the
 * internal key words K0..K2 from words 7..9 (0x0C0DA740), as the CDJ-850 does
 * from its words 7..10 (0x0C0ECCB4). A name here is the CDJ-850 key that sets
 * the same K bit; the k*_ names set a K bit the CDJ-850 has no source for
 * (the BEAT LOOP / LOOP DIVIDE rocker, PLAYLIST and BPM LOCK, by their
 * effect and the operating instructions; k2_1 is left over).
 * Word 0 is frame 1 bytes 13..14 (as on the CDJ-850); words 1..3 are frame 2
 * bytes 1..2, 3..4, 5..6.
 */
static const PanelButtonDef panel_buttons[] = {
    { "enter",          0, 0x0100 },
    { "push",           0, 0x0100 },
    { "jog_touch",      0, 0x2000 },
    { "jog_fwd",        0, 0x4000 },
    { "jog_move",       0, 0x8000 },
    /* Word 1 -> frame 2 bytes 1..2 */
    { "usb_stop",       1, 0x0100 },    /* K2.3 */
    { "play",           1, 0x0200 },    /* K0.13 */
    { "cue",            1, 0x0400 },    /* K0.14 */
    { "loop_in",        1, 0x0800 },    /* K0.12 */
    { "loop_out",       1, 0x1000 },    /* K0.11 */
    { "reloop",         1, 0x2000 },    /* K0.10 */
    /* BEAT LOOP (LOOP DIVIDE) rocker: in play either half starts a
     * 4-beat loop; in a loop K0.9 adds one halving to the count at
     * 0x0C1AB7D8 (max 6) and K0.8 takes one off. */
    { "k0_9",           1, 0x4000 },    /* K0.9 */
    { "beat_loop",      1, 0x4000 },
    { "loop_divide_minus", 1, 0x4000 },
    { "k0_8",           1, 0x8000 },    /* K0.8 */
    { "beat_loop_2",    1, 0x8000 },
    { "loop_divide_plus", 1, 0x8000 },
    { "k2_2",           1, 0x0001 },    /* K2.2, no CDJ-850 source */
    { "bpm_lock",       1, 0x0001 },    /* BPM LOCK */
    { "k2_1",           1, 0x0002 },    /* K2.1: no key on the CDJ-350 */
    /* Word 2 -> frame 2 bytes 3..4 */
    { "menu",           2, 0x0100 },    /* K2.12 (CDJ-850 MENU) */
    { "utility",        2, 0x0100 },    /* probably DISPLAY/UTILITY */
    { "tr_search_prev", 2, 0x0200 },    /* K0.2 */
    { "prev",           2, 0x0200 },
    { "tr_search_next", 2, 0x0400 },    /* K0.3 */
    { "next",           2, 0x0400 },
    { "search_prev",    2, 0x0800 },    /* K0.5 */
    { "search_next",    2, 0x1000 },    /* K0.4 */
    { "eject",          2, 0x0001 },    /* K1.2 */
    { "vinyl",          2, 0x0002 },    /* K1.10 */
    { "master_tempo",   2, 0x0004 },    /* K1.8 */
    { "tempo",          2, 0x0008 },    /* K1.9 */
    /* Word 3 -> frame 2 bytes 5..6 */
    { "time",           3, 0x0100 },    /* K2.13 */
    { "back",           3, 0x0200 },    /* K1.3 */
    { "k2_4",           3, 0x0400 },    /* K2.4: PLAYLIST (ADD TO / NEW */
    { "playlist",       3, 0x0400 },    /* PLAYLIST) */
    { "usb",            3, 0x0001 },    /* K0.0 */
    { "disc",           3, 0x0002 },    /* K0.1 */
    { "cd",             3, 0x0002 },
    { "link",           3, 0x0004 },    /* K2.0: PC (CDJ-850 LINK) */
    { "pc",             3, 0x0004 },
};

/*
 * Tempo ADC noise. In USB mode the unpacker (0x0C0C6804) clears the panel
 * event unless w1, w6 bit 0x20 or w7..w9 changed, except on every third
 * event (counter 0x0CD484F0), so the encoder push (w6 0x0100) only reaches
 * the key build if the panel keeps producing events while it is held. The
 * TXI1 ISR's change test (0x0C0E5B86) compares bytes 6 and 8, the tempo
 * slider and centre ADC low bytes, on bits 0x0C only: room for a real ADC's
 * noise, which is what keeps events coming on the unit. Adding 4 to both
 * words on every other transaction does that without moving the slider
 * against its centre. Stepping only every third transaction let a push
 * shorter than about 100 ms fall between the events MAIN keeps.
 */
static void cdj350_adc_noise(uint8_t f[PANEL_FRAME_LEN])
{
    static uint32_t count;

    if (count++ & 1) {
        uint16_t tempo = (uint16_t)((f[5] << 8 | f[6]) + 4);
        uint16_t centre = (uint16_t)((f[7] << 8 | f[8]) + 4);

        f[5] = (uint8_t)(tempo >> 8);
        f[6] = (uint8_t)tempo;
        f[7] = (uint8_t)(centre >> 8);
        f[8] = (uint8_t)centre;
    }
}

/*
 * The source keys USB, DISC and PC (frame 2 byte 6 bits 0x01, 0x02, 0x04):
 * MAIN acts on one only after it has read the bit set for 1000 ms (USB's
 * countdown is 0x0CD48560) and drops the press if the bit clears first, so a
 * 200 ms press does nothing, while the operating instructions select a source
 * with a plain press. The panel reports each press as a pulse long enough
 * for that.
 */
#define SOURCE_KEYS     0x07
#define SOURCE_PULSE_MS 1200

static void cdj350_stretch_source_keys(uint8_t *keys, uint64_t now_ms)
{
    static uint8_t held;
    static uint64_t until[3];
    unsigned i;

    for (i = 0; i < 3; i++) {
        uint8_t bit = 1u << i;

        if ((*keys & bit) && !(held & bit)) {
            until[i] = now_ms + SOURCE_PULSE_MS;
        }
        if (now_ms < until[i]) {
            *keys |= bit;
        }
    }
    held = *keys & SOURCE_KEYS;
}

/* MAIN's TXI1 ISR (0x0C0E59B2) checks frame 2 as the 8-bit end-around-carry
 * sum of bytes 0..6 in byte 7 and keeps bytes 1..6 (button words 1..3); it
 * checks no type byte in either frame. */
static void cdj350_build_rx2(uint8_t f[PANEL_FRAME_LEN], uint64_t now_ms)
{
    cdj850_panel_peer_fill_rx2(f, 6, now_ms);
    cdj350_stretch_source_keys(&f[6], now_ms);
    f[7] = cdj850_panel_sum8ec(f, 7);
}

static Cdj350Display fl_state;

static void cdj350_end_transaction(const uint8_t tx[][PANEL_FRAME_LEN],
                                   unsigned frames, uint64_t ms)
{
    (void)frames;
    if (cdj350_display_page(tx) == 4 && cdj350_indicator_valid(tx)) {
        cdj_pnl_stateout(tx[1], PANEL_FRAME_LEN);
    }
    if (!cdj350_display_feed(&fl_state, tx)) {
        return;
    }
    if (!cdj350_display_page(tx)) {
        const char *row1 = fl_state.rows[0];
        const char *row2 = fl_state.rows[1];

        vfd_note_panel_text(0, row1, row2, "");
        info_report("cdj350-panel: text [%s] [%s] (%" PRIu64 " ms)",
                    row1, row2, ms);
    }
    vfd_note_display_changed();
}

static void cdj350_reset_readouts(uint64_t ns)
{
    (void)ns;
    memset(&fl_state, 0, sizeof(fl_state));
    vfd_reset_panel_text();
}

static void cdj350_render(struct FlCanvas *canvas, void *state)
{
    cdj350_fl_render(canvas, state);
}

static int cdj350_display_post_load(void *opaque, int version_id)
{
    (void)opaque;
    (void)version_id;
    vfd_note_display_changed();
    return 0;
}

static const VMStateDescription vmstate_cdj350_display = {
    .name = "cdj350-vfd",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = cdj350_display_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_BUFFER_UNSAFE(rows, Cdj350Display, 0, sizeof(fl_state.rows)),
        VMSTATE_BUFFER_UNSAFE(segments, Cdj350Display, 0,
                              sizeof(fl_state.segments)),
        VMSTATE_END_OF_LIST()
    }
};

static const VfdDisplay cdj350_fl = {
    .width = CDJ350_FL_WIDTH,
    .height = CDJ350_FL_HEIGHT,
    .render = cdj350_render,
    .state = &fl_state,
    .vmstate = &vmstate_cdj350_display,
};

const CdjPanelDesc cdj350_panel = {
    .title = "CDJ-350",
    .buttons = panel_buttons,
    .n_buttons = sizeof(panel_buttons) / sizeof(panel_buttons[0]),
    .build_rx1_post = cdj350_adc_noise,
    .build_rx2 = cdj350_build_rx2,
    .end_transaction = cdj350_end_transaction,
    .reset_readouts = cdj350_reset_readouts,
    .display = &cdj350_fl,
};

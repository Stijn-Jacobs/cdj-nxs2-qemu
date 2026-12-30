/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj.h"
#include "cdj_getenv.h"
#include "cdj_pnl_link.h"
#include "cdj_pnl_touch.h"
/*
 * SCIF2 (0xFFE20000): the front-panel MCU link, with the panel modelled as the
 * peer. Keys, jog, touch and the browse encoder reach MAIN this way. The
 * register protocol, the DMA-fed frame exchange and the key-schedule /
 * key-socket plumbing are common/cdj_pnl_link.c (shared with the CDJ-2000 and
 * CDJ-2000NXS, whose panel is the same protocol at a shorter frame length
 * and with no touch screen); the touch screen is common/cdj_pnl_touch.c.
 * This file is what is specific to the NXS2 -- the DSP-transport model
 * reacting to specific keys and the reject counter in the exit report.
 *
 * Firmware tasks PnlCom_SndTASK (0x0844F3C4) and PnlCom_RcvTASK (0x0844C990),
 * task table at 0x080EA78C. MAIN initiates a full-duplex 40-byte exchange over
 * DMA, set up by 0x083EAEC2(mode=1, rx=0xA9000000, tx=0xA9000028, len=0x28):
 *
 *   FIFO resets, then
 *   ch2 (tx): SAR=0xA9000028  DAR=0xFFE2000C (SCFTDR2)  TCR=0x28  CHCR=0x40001800
 *   ch1 (rx): SAR=0xFFE20014 (SCFRDR2)  DAR=0xA9000000  TCR=0x28  CHCR=0x40004800
 *   DMAOR |= 1, then CHCR_2 DE, then CHCR_1 DE, then SCSCR2 |= REIE|RE|TE.
 *
 * cdj_dmac_run() runs synchronously on the CHCR DE store and tx is armed
 * before rx, so the 40th SCFTDR2 write builds the reply before the rx channel
 * reads it. The panel only ever answers; it never sends unsolicited frames.
 *
 * Frame (validator 0x0844CA24..0x0844CA8A, builder 0x0844F740):
 *   [0x00..0x25] payload, [0x26] checksum, [0x27] sync = 0x8F.
 * A bad frame takes the reject path at 0x0844CBA8, which bumps a counter
 * (saturating at 0x50) and waits for the next one.
 *
 * Keys are active high (0x0844D8D6). The DIRECTION lever is not: the decoder
 * takes 0x11/0x04 as REV and 0x11/0x08 as SLIP REV while they are clear
 * (0x0844D5C2, 0x0844D5D6), so both are set at FWD. With them clear at rest
 * MAIN holds the lever at SLIP REV (0x084425A8): the REV lamp blinks from the
 * load on and a slip reverse never ends. The key socket still names the
 * position: a press or hold puts the lever there.
 *
 * The other non-key payload bytes of the idle frame are a guess.
 */
#define CDJ_PNL_FRAME       0x28    /* whole frame, both directions          */
#define CDJ_PNL_PAYLOAD     0x26    /* bytes covered by the checksum         */
QEMU_BUILD_BUG_ON(CDJ_STATEOUT_PNL_FRAME != CDJ_PNL_FRAME);
#define CDJ_PNL_SYNC        0x8F
#define CDJ_PNL_LEVER       0x0C    /* byte 0x11, inverted in build_last     */

/*
 * A PLAY press requested by the decoder model so the transport follows the
 * cue key (see cdj_dsp_engine_key()). Delayed 60 ms so it never shares a
 * report with the cue press.
 */
static void cdj_pnl_inject_play(CdjPnlLinkState *s, int64_t now)
{
    cdj_pnl_link_press(s, cdj_dsp_eng.play_off, (uint8_t)cdj_dsp_eng.play_mask,
                       now + 60, 120);
    info_report("cue key: PLAY toggle injected for %" PRId64 " ms", now + 60);
}

/* Everything this board keeps beyond the common panel state. The touch
 * screen is off unless CDJ_TOUCH is set; on this deck the firmware's touch
 * filter is 0x0844F016 and its calibration 0x084C37E4. */
typedef struct CdjNxsPanelExtra {
    CdjPnlTouch touch;
} CdjNxsPanelExtra;

static void cdj_pnl_on_frame(CdjPnlLinkState *s, void *extra, const uint8_t *frame)
{
    cdj_stateout_panel(frame);
}

static void cdj_pnl_poll(CdjPnlLinkState *s, void *extra, int64_t now)
{
    if (cdj_dsp_engine_key_poll(now)) {
        cdj_pnl_inject_play(s, now);
    }
}

static void cdj_pnl_build_last(CdjPnlLinkState *s, void *extra, uint8_t *rx,
                               int64_t now)
{
    CdjNxsPanelExtra *e = extra;

    rx[0x11] ^= CDJ_PNL_LEVER;
    cdj_pnl_touch_apply(&e->touch, rx, now);
}

/* Touch first: its x would fail the key offset range check. */
static bool cdj_pnl_drain_extra(CdjPnlLinkState *s, void *extra, const char *msg,
                                int64_t now)
{
    CdjNxsPanelExtra *e = extra;

    return cdj_pnl_touch_drain(&e->touch, msg, now);
}

static void cdj_pnl_key_down(CdjPnlLinkState *s, void *extra, unsigned off,
                             unsigned mask, unsigned dur_ms, bool held,
                             int64_t now)
{
    if (!cdj_dsp_key_armed && cdj_dsp.key_off == (int)off
        && cdj_dsp.key_val == (int)mask) {
        cdj_dsp_key_armed = true;
        info_report("dsp: panel key 0x%02x:0x%02x down at %" PRId64
                    " ms, frame %" PRIu64 " -- replies now carry id %u",
                    off, mask, now, cdj_dsp.frames, cdj_dsp.reply_id);
    }
    /* CUE and PLAY also go to the decoder model, which owns the play
     * position. */
    if (cdj_dsp_engine_key(off, mask, dur_ms, held, now)) {
        cdj_pnl_inject_play(s, now);
    }
}

static void cdj_pnl_key_up(CdjPnlLinkState *s, void *extra, unsigned off,
                           unsigned mask, int64_t now)
{
    if (cdj_dsp_engine_key_up(off, mask, now)) {
        cdj_pnl_inject_play(s, now);
    }
}

static void cdj_pnl_summary(CdjPnlLinkState *s, void *extra)
{
    CdjNxsPanelExtra *e = extra;
    uint8_t err[8];

    /* 0x0B06C77C: the reject path's saturating error counter.
     * 0x0B06C774 / 0x0B06C778: calibrated touch X / Y. */
    physical_memory_read(0x0B06C778, err, sizeof(err));
    info_report("panel: PnlCom reject errors=%u (last touch y=%u)",
                (unsigned)(err[4] | (err[5] << 8) | (err[6] << 16) | (err[7] << 24)),
                (unsigned)(err[0] | (err[1] << 8)));
    cdj_pnl_touch_summary(&e->touch);
}

/*
 * Jog: position counter in bytes 8-9 and pulse period in bytes 10-11, both
 * big-endian (slots +0x1A0 and +0x1A4 of the Player's copy at 0x0B056C90);
 * JogMov is 0x0F/0x80 (slot +0x1AC) and JogRoundFwd 0x0F/0x40.
 */
static const CdjPnlLinkJog cdj_pnl_jog = {
    .pos_off = 0x08, .per_off = 0x0A, .bits_off = 0x0F,
    .mov = 0x80, .fwd = 0x40,
};

void cdj_pnl_init(MemoryRegion *sysmem, hwaddr addr)
{
    static const CdjPnlLinkHooks hooks = {
        .on_frame = cdj_pnl_on_frame,
        .poll = cdj_pnl_poll,
        .build_last = cdj_pnl_build_last,
        .drain_extra = cdj_pnl_drain_extra,
        .key_down = cdj_pnl_key_down,
        .key_up = cdj_pnl_key_up,
        .summary = cdj_pnl_summary,
        .jog = &cdj_pnl_jog,
        /* The tempo slider's bytes are decoded at 0x0844D44C; 0x0844646A
         * skips the conversion while the centre is 0. */
        .tempo_centre = true,
    };
    CdjNxsPanelExtra *e = cdj_pnl_link_init(sysmem, addr, "sh7724.scif2-panel",
                                           CDJ_PNL_FRAME, CDJ_PNL_SYNC, &hooks,
                                           sizeof(*e));

    cdj_pnl_touch_init(&e->touch, false);
}

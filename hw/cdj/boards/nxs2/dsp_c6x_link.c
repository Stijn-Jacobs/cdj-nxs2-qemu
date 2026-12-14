/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj.h"
/*
 * CDJ_C6X: the DSP's end of MAIN's DMA1 link. Channel 3 ships to the FPGA's
 * uPP, channels 4 and 5 carry the MSIOF0 exchange; dsp_c6x.c runs the chip.
 */

/* Every word MAIN's DMA1 ch3 put on CS6, forwarded by the FPGA into uPP. The
 * FPGA takes it at once; MAIN does not wait on this path. */
void cdj_c6x_upp_ship(uint32_t sar, uint32_t bytes)
{
    CdjC6x *c = &cdj_c6x;
    g_autofree uint8_t *buf = NULL;

    if (!bytes || bytes > 1 * MiB) {
        return;
    }
    buf = g_malloc(bytes);
    physical_memory_read(A7ADDR(sar), buf, bytes);
    /*
     * Delivered at DMA completion, not queued behind the DSP thread: MAIN's
     * next request (the 0x40/0x18 record arm) must not reach a DSP that has
     * not seen the data, or it answers busy and parks for good at 0x800744FA.
     * Taking run_lock waits out the current chunk; MAIN's frames are then held
     * back for ship_hold_ns of DSP time so the uPP ISR runs first.
     */
    if (c->ship_async && c->soc) {
        qemu_mutex_lock(&c->link_lock);
        g_queue_push_tail(c->upp_in, g_byte_array_new_take(g_steal_pointer(&buf),
                                                           bytes));
        c->ship_pending++;
        qemu_mutex_unlock(&c->link_lock);
        c->upp_bytes += bytes;
        c->upp_ships++;
        return;
    }
    {
        int64_t w0 = get_clock();

        qemu_mutex_lock(&c->run_lock);
        c->ship_wait_ns += get_clock() - w0;
    }
    if (c->soc) {
        size_t q = c6655_soc_upp_rx(c->soc, buf, bytes);

        if (q > c->upp_peak_queue) {
            c->upp_peak_queue = q;
        }
        qemu_mutex_lock(&c->link_lock);
        c->tx_hold_until_ns = c6655_soc_now_ns(c->soc) + c->ship_hold_ns;
        qemu_mutex_unlock(&c->link_lock);
        if (c->upp_ships >= 87 && c->ship_logged < 120) {
            c->ship_logged++;
            info_report("c6x: ship %" PRIu64 " landed %u B at %" PRId64 " ms "
                        "(DSP time %.3f s, lag %.1f ms, queued %zu, dropped %zu)",
                        c->upp_ships, bytes, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL),
                        c6655_soc_now_ns(c->soc) / 1e9,
                        (qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - c->epoch_ns -
                         (int64_t)c6655_soc_now_ns(c->soc)) / 1e6, q,
                        c6655_soc_upp_dropped(c->soc));
        }
    } else {
        qemu_mutex_lock(&c->link_lock);
        g_queue_push_tail(c->upp_in, g_byte_array_new_take(g_steal_pointer(&buf),
                                                           bytes));
        qemu_mutex_unlock(&c->link_lock);
    }
    qemu_mutex_unlock(&c->run_lock);
    c->upp_bytes += bytes;
    c->upp_ships++;
}

/*
 * CDJ_C6X_RX_PACE engages only once the link is up: the boot exchange is
 * timing-sensitive and the beat position only matters during playback. Runs
 * on the vCPU thread, rx_goodframes' only writer.
 */
bool cdj_c6x_pacing(CdjC6x *c)
{
    return c->rx_pace && c->rx_goodframes >= C6X_PACE_AFTER_FRAMES;
}

/*
 * 0 when the first `want` queued words may go to MAIN at virtual time `virt`,
 * else the virtual time they may. The last word decides, because MAIN's
 * transfer completes on it. Caller holds link_lock and has checked
 * rx_len >= want >= 1. epoch_ns never slips in sync mode.
 */
static int64_t cdj_c6x_rx_hold_until(CdjC6x *c, uint32_t want, int64_t virt)
{
    int64_t due;

    if (!cdj_c6x_pacing(c)) {
        return 0;
    }
    due = c->epoch_ns +
          (int64_t)c->rx_stamp[(c->rx_head + want - 1) % C6X_RXQ] -
          (int64_t)c->rx_pace_grain_ns;
    return due > virt ? due : 0;
}

/* A ch5 transfer MAIN armed on MSIOF0's receive FIFO. True when it completed. */
bool cdj_c6x_link_rx(CdjDma1State *s, unsigned ch, uint32_t dar,
                            unsigned dm, uint32_t count, uint32_t *dar_out)
{
    CdjC6x *c = &cdj_c6x;

    uint16_t first = 0, last = 0;
    uint16_t fr[64];
    /* Read only when pacing, so the default path is untouched. */
    int64_t virt = c->rx_pace ? qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) : 0;
    int64_t hold;

    c->dma = s;
    c->rx_ch = ch;
    qemu_mutex_lock(&c->link_lock);
    if (c->rx_len < count) {
        c->rx_want = count;
        qemu_mutex_unlock(&c->link_lock);
        return false;
    }
    hold = cdj_c6x_rx_hold_until(c, count, virt);
    if (hold) {
        c->rx_want = count;
        c->rx_held++;
        qemu_mutex_unlock(&c->link_lock);
        timer_mod(c->rx_timer, hold);
        return false;
    }
    if (cdj_c6x_pacing(c) && count > 1) {
        int64_t late = virt - c->epoch_ns -
                       (int64_t)c->rx_stamp[(c->rx_head + count - 1) % C6X_RXQ];

        if (late > 1000000) {
            c->rx_late++;
        }
        if (late > 0 && (uint64_t)late > c->rx_late_max_ns) {
            c->rx_late_max_ns = late;
        }
    }
    for (uint32_t i = 0; i < count; i++) {
        uint16_t w = c->rxq[c->rx_head];
        uint8_t le[2] = { w & 0xFF, w >> 8 };

        if (i < 64) {
            fr[i] = w;
        }
        if (!i) {
            first = w;
        }
        if (i == 1 && count > 1) {
            c->rx_kind[(w & 0xFF) & 0x3F]++;
        }
        last = w;
        if (w == 0xAACC) {
            c->rx_aacc++;
        }
        c->rx_head = (c->rx_head + 1) % C6X_RXQ;
        c->rx_len--;
        physical_memory_write(A7ADDR(dar), le, 2);
        if (dm == 1) {
            dar += 2;
        }
    }
    if (count == 1) {
        c->rx_arm1++;
    } else {
        c->rx_armn++;
        if (first == 0x5533 && last == 0xAACC) {
            c->rx_goodframes++;
        }
        /* The DSP's answer to a lane-A 0x0AF0 read: region 2 of the frame,
         * after the kind's status vector. */
        if (first == 0x5533 && count >= 8 && count <= 64) {
            static const unsigned vec[7] = { 0, 32, 42, 52, 38, 4, 20 };
            unsigned kind = fr[1] & 0x3F, len2 = fr[1] >> 8;
            unsigned r = 2 + (kind < 7 ? vec[kind] : 0);

            /* id-1 p[10] is the DSP->MAIN event word (DSP 0x008FFFE8); the
             * handler latches the first non-zero one and fires event flag 1. */
            /* id-1 p[2]/p[3] fill 0x0994416C/0x09944170 (DSP idx 0x154/0x158),
             * whose sum *(0x09944220) the manager's play loop waits on.
             * Logged on change. */
            if (kind == 1 && count > 5 &&
                (fr[4] != c->id1_p23[0] || fr[5] != c->id1_p23[1])) {
                c->id1_p23[0] = fr[4];
                c->id1_p23[1] = fr[5];
                if (c->id1_p23_logged++ < 40) {
                    info_report("c6x: id1 p[2] 0x%04x p[3] 0x%04x at %" PRId64 " ms",
                                fr[4], fr[5], qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL));
                }
            }
            if (kind == 1 && count > 12 && fr[12]) {
                c->id1_p10_nonzero++;
                if (c->id1_p10_nonzero <= 20) {
                    info_report("c6x: id1 p[10] = 0x%04x at %" PRId64 " ms (#%" PRIu64
                                ")", fr[12], qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL),
                                c->id1_p10_nonzero);
                }
            }
            /* Every RPC reply after a watched read: kind, tag and length, to
             * show a client parked on a tag that never comes back. */
            if ((c->watch_tag & 0x80000000u) && len2 >= 4 && r + len2 <= count &&
                c->watch_logged < 60) {
                c->watch_logged++;
                info_report("c6x: after-watch reply kind %u tag 0x%04x len2 %u "
                            "val 0x%08x at %" PRId64 " ms%s", kind, fr[r + 1], len2,
                            fr[r + 2] | (uint32_t)fr[r + 3] << 16,
                            qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL),
                            fr[r + 1] == (c->watch_tag & 0xFFFF) ? "  <-- the watched tag" : "");
            }
            if ((kind == 4 || kind == 5) && c->rx_kind[kind] <= 10) {
                GString *g = g_string_new("");

                for (unsigned k = 2; k < MIN(count, 2u + vec[kind] + 12); k++) {
                    g_string_append_printf(g, " %04x", fr[k]);
                }
                info_report("c6x: reply id%u #%" PRIu64 " at %" PRId64 " ms "
                            "(len2 %u):%s", kind, c->rx_kind[kind],
                            qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL), len2, g->str);
                g_string_free(g, true);
            }
            if (kind && kind < 7 && len2 >= 4 && r + len2 <= count) {
                for (unsigned k = 0; k < 16; k++) {
                    if (c->arm_tag[k] && (c->arm_tag[k] & 0xFFFF) == fr[r + 1]) {
                        info_report("c6x: arm reply %" PRId64 " ms tag 0x%04x -> "
                                    "0x%08x (%s)",
                                    qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL), fr[r + 1],
                                    fr[r + 2] | (uint32_t)fr[r + 3] << 16,
                                    fr[r + 2] ? "BUSY" : "armed");
                        c->arm_tag[k] = 0;
                    }
                }
                for (unsigned k = 0; k < 16; k++) {
                    uint32_t t = c->lane_a_read_tag[k];

                    if ((t & 0x80000000u) && (t & 0xFFFF) == fr[r + 1]) {
                        unsigned ai = (t >> 16) & 0x7FFF;
                        unsigned o = r + 2 + 2 * ai;
                        uint32_t v = o + 1 < r + len2
                                     ? fr[o] | (uint32_t)fr[o + 1] << 16 : 0;
                        uint8_t *gate = cdj_c6x_ram(0x008BCCE8, 1);

                        info_report("c6x: laneA %" PRId64 " ms tag 0x%04x reply "
                                    "0x0AF0 -> 0x%08x  (DSP b14+1656 = 0x%02x)",
                                    qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL),
                                    fr[r + 1], v, gate ? *gate : 0);
                        c->lane_a_read_tag[k] = 0;
                    }
                }
            }
        }
        if (c->rx_armn <= 6) {
            info_report("c6x: MAIN read a %u-word frame: first 0x%04x last 0x%04x "
                        "at %" PRId64 " ms", count, first, last,
                        qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL));
        }
    }
    c->rx_want = 0;
    qemu_mutex_unlock(&c->link_lock);
    *dar_out = dar;
    return true;
}

/*
 * Lane A: every write to 0x0AF0/0x0AF4/0x0B18 (and neighbours) and every read
 * of 0x0AF0, in order, with the DSP-side gate byte at b14+1656 (0x008BCCE8)
 * that lane-A commands are checked against. Payload: [type][tag][u32 args].
 */
static bool cdj_c6x_lane_a(uint32_t idx)
{
    return idx == 0x0AF0 || idx == 0x0AF4 || idx == 0x0B18 || idx == 0x0B1C ||
           idx == 0x0B74 || idx == 0x0AFC || idx == 0x0B08 || idx == 0x0B0C ||
           (idx >= 0x0B84 && idx <= 0x0B8C) || (idx >= 0x0AB0 && idx <= 0x0AD4);
}

static void cdj_c6x_log_lane_a(const uint16_t *w, unsigned n)
{
    static unsigned logged;
    const uint16_t *pl;
    unsigned len, type, tag, nargs, i;
    uint32_t a[32];
    uint8_t *gate = cdj_c6x_ram(0x008BCCE8, 1);
    int64_t ms = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);

    if (n < 4 || w[0] != 0x5533 || logged >= 20000) {
        return;
    }
    len = w[1] >> 8;
    pl = w + 2 + ((w[1] & 0xFF) ? 8 : 0);
    if (pl + len > w + n || len < 2) {
        return;
    }
    type = pl[0];
    tag = pl[1];
    nargs = MIN((len - 2) / 2, (unsigned)ARRAY_SIZE(a));
    for (i = 0; i < nargs; i++) {
        a[i] = pl[2 + 2 * i] | (uint32_t)pl[3 + 2 * i] << 16;
    }
    /* Every list request, whole, so what MAIN polls is visible too. */
    if (type >= 2 && type <= 10 && logged < 20000) {
        GString *g = g_string_new("");

        for (i = 0; i < nargs; i++) {
            g_string_append_printf(g, " %x", a[i]);
        }
        logged++;
        info_report("c6x: req %" PRId64 " ms tag 0x%04x type %u args:%s", ms,
                    tag, type, g->str);
        g_string_free(g, true);
    }
#define LANE_A_LOG(what, idx, val)                                            \
    do {                                                                      \
        logged++;                                                             \
        info_report("c6x: laneA %" PRId64 " ms tag 0x%04x type %u %s 0x%04x = "\
                    "0x%08x  (DSP b14+1656 = 0x%02x)", ms, tag, type, what,   \
                    (idx), (val), gate ? *gate : 0);                          \
    } while (0)
    switch (type) {
    case 2:
        for (i = 0; i + 1 < nargs; i += 2) {
            if (cdj_c6x_lane_a(a[i])) {
                LANE_A_LOG("write", a[i], a[i + 1]);
            }
        }
        break;
    case 3:
        for (i = 1; i < nargs; i++) {
            if (nargs && cdj_c6x_lane_a(a[0] + 4 * (i - 1))) {
                LANE_A_LOG("write", a[0] + 4 * (i - 1), a[i]);
            }
        }
        break;
    case 10:
        for (i = 0; i + 1 < nargs;) {
            uint32_t idx = a[i], cnt = a[i + 1];

            for (uint32_t k = 0; k < cnt && i + 2 + k < nargs; k++) {
                if (cdj_c6x_lane_a(idx + 4 * k)) {
                    LANE_A_LOG("write", idx + 4 * k, a[i + 2 + k]);
                }
            }
            i += 2 + cnt;
        }
        break;
    case 6:
    case 12:
        cdj_c6x.arm_tag[cdj_c6x.arm_n++ % 16] = tag | 0x80000000u;
        break;
    case 4:
        /* The manager's load handler parks after reading idx 0x377E0 (the
         * DSP's top-of-L2 output-enable word); trace the reply tag. */
        for (i = 0; i < nargs; i++) {
            if (a[i] >= 0x30000) {
                cdj_c6x.watch_tag = tag | 0x80000000u;
                cdj_c6x.watch_logged = 0;
                info_report("c6x: watch read idx 0x%x tag 0x%04x at %" PRId64 " ms",
                            a[i], tag, ms);
            }
        }
        for (i = 0; i < nargs; i++) {
            if (a[i] == 0x0AF0 || a[i] == 0x0B1C || a[i] == 0x0B14) {
                LANE_A_LOG("read ", a[i], 0);
                cdj_c6x.lane_a_read_tag[cdj_c6x.lane_a_read_n++ % 16] =
                    tag | (i << 16) | 0x80000000u;
            }
        }
        break;
    default:
        break;
    }
#undef LANE_A_LOG
}

/* A ch4 transfer MAIN pointed at MSIOF0's transmit FIFO: one frame. */
bool cdj_c6x_link_tx(CdjDma1State *s, unsigned ch, uint32_t sar,
                            unsigned sm, uint32_t count, uint32_t *sar_out)
{
    CdjC6x *c = &cdj_c6x;
    unsigned slot;

    c->dma = s;
    c->tx_ch = ch;
    qemu_mutex_lock(&c->link_lock);
    if (c->tx_count >= C6X_TXFRAMES) {
        c->tx_waiting = true;
        qemu_mutex_unlock(&c->link_lock);
        return false;
    }
    slot = (c->tx_head + c->tx_count) % C6X_TXFRAMES;
    c->txf_len[slot] = MIN(count, (uint32_t)C6X_TXWORDS);
    for (uint32_t i = 0; i < count; i++) {
        uint8_t le[2];

        physical_memory_read(A7ADDR(sar), le, 2);
        if (i < C6X_TXWORDS) {
            c->txf[slot][i] = le[0] | le[1] << 8;
        }
        if (sm == 1) {
            sar += 2;
        }
    }
    if (c->txf_len[slot]) {
        cdj_c6x_log_lane_a(c->txf[slot], c->txf_len[slot]);
        c->tx_count++;
        c->tx_frames++;
        if (c->tx_frames <= 40 || c->tx_frames % 500 == 0) {
            GString *g = g_string_new("");

            for (unsigned i = 0; i < MIN(c->txf_len[slot], 16u); i++) {
                g_string_append_printf(g, " %04x", c->txf[slot][i]);
            }
            info_report("c6x: MAIN frame %" PRIu64 " (%u hw) at %" PRId64 " ms:%s",
                        c->tx_frames, c->txf_len[slot],
                        qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL), g->str);
            g_string_free(g, true);
        }
    }
    c->tx_waiting = false;
    qemu_mutex_unlock(&c->link_lock);
    *sar_out = sar;
    return true;
}

/* A transfer MAIN is waiting on may now be able to finish. */
void cdj_c6x_link_kick(void)
{
    CdjC6x *c = &cdj_c6x;

    bool rx, tx;
    int64_t hold = 0;

    if (!c->dma) {
        return;
    }
    qemu_mutex_lock(&c->link_lock);
    rx = c->rx_want && c->rx_len >= c->rx_want;
    if (rx && c->rx_pace) {
        hold = cdj_c6x_rx_hold_until(c, c->rx_want,
                                     qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
        rx = !hold;
    }
    tx = c->tx_waiting && c->tx_count < C6X_TXFRAMES;
    qemu_mutex_unlock(&c->link_lock);
    if (hold) {
        timer_mod(c->rx_timer, hold);
    }
    if (rx && c->dma->pending[c->rx_ch]) {
        cdj_dma1_run(c->dma, c->rx_ch);
    }
    if (tx && c->dma->pending[c->tx_ch]) {
        cdj_dma1_run(c->dma, c->tx_ch);
    }
}

void cdj_c6x_kick_bh(void *opaque)
{
    cdj_c6x_link_kick();
}

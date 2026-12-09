/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The display board's DMAC, which carries the SPI link to MAIN. */
#include "sh7269gui.h"
#ifdef __EMSCRIPTEN__
#include "web_display.h"
#endif


/*
 * DMAC at 0xFFFE1000. The link to MAIN is two channels on RSPI channel 1:
 *
 *   ch4:  SAR=0x3c27c000  DAR=0xE800E804  TCR=0x400  CHCR=0x30001810
 *   ch5:  SAR=0xE800E804  DAR=0x3c27b000  TCR=0x400  CHCR=0x30004810
 *
 * 0xE800E804 is SPDR; ch4 transmits and ch5 receives, 1024 longwords (4 KB)
 * each way. DMARS2 selects RSPI1 (0x55 transmit, 0x56 receive).
 *
 * Register map (manual 11.3): channel n at +n*0x10 as SAR/DAR/TCR/CHCR, reload
 * set at +0x100+n*0x10, DMAOR at +0x200, DMARS0-7 at +0x300+n*4.
 * CHCR: DE(0) enable, TE(1) transfer end, IE(2) interrupt on TE, TS(4:3) unit
 * size, SM(13:12)/DM(15:14) address mode (0 fixed, 1 increment).
 *
 * The request handshake is not modelled: an enabled channel runs to
 * completion at once, except on the link. There the RSPI is the master, and
 * both channels end when it has clocked their words (rspi_xfer_ns); the
 * receive also waits for MAIN's data.
 */
#define SH7269_DMAC_BASE    0xFFFE1000
#define SH7269_DMAC_SIZE    0x400
#define SH7269_DMAC_CHANS   16
/* DEI0..DEI15 are vectors 108..168 in steps of 4 (manual table 7.4). */
#define SH7269_DEI_VECTOR(ch)  (108 + (ch) * 4)

typedef struct {
    MemoryRegion iomem;
    SuperHCPU *cpu;
    uint32_t sar[SH7269_DMAC_CHANS];
    uint32_t dar[SH7269_DMAC_CHANS];
    uint32_t tcr[SH7269_DMAC_CHANS];
    uint32_t chcr[SH7269_DMAC_CHANS];
    uint32_t rsar[SH7269_DMAC_CHANS];
    uint32_t rdar[SH7269_DMAC_CHANS];
    uint32_t rtcr[SH7269_DMAC_CHANS];
    uint16_t dmaor;
    uint16_t dmars[8];
    bool pending[SH7269_DMAC_CHANS];   /* link transfers still in flight */
    QEMUTimer *retry;
    /* When the last word of each link transfer is off the wire (virtual ns),
     * and the timer that ends them. */
    int64_t wire_end[SH7269_DMAC_CHANS];
    QEMUTimer *wire;
    /* Link receive counters. */
    unsigned rx_arm;                   /* receives programmed */
    unsigned rx_done;                  /* receives that completed */
    unsigned rx_defer;                 /* receives short of data */
    unsigned rx_idle;                  /* idle frames fed to a starved receive */
    uint64_t rx_bytes;                 /* bytes drained from the link */
    unsigned rx_bucket[60];            /* completions per 1 s */
    unsigned blit_count;               /* frame-sized mem-to-mem transfers */
    uint64_t blit_bytes;
    unsigned blit_bucket[60];          /* ... per 1 s: the draw rate itself */
    uint32_t blit_pc[8];               /* which guest code asks for them */
    unsigned blit_pc_n[8];
    uint32_t blit_pr[8];               /* ...and who called it */
    unsigned blit_pr_n[8];
    uint32_t blit_up[8][8];            /* ...and the frames above that */
    int64_t blit_last_ns;              /* for the gap histogram */
    unsigned blit_gap[64];             /* gaps between blits, 1 ms bins */
    unsigned blit_up_n[8];
    int64_t rx_last_arm_ms;
    int64_t rx_last_done_ms;
    /* Guest PCs that arm the link receive, with counts and last time. */
    uint32_t rx_pc[8];
    unsigned rx_pc_n[8];
    int64_t rx_pc_last[8];
    /* Last short read of the link receive; defer_partial counts short reads
     * with a non-empty queue. */
    uint32_t defer_have, defer_need;
    uint32_t defer_partial, defer_maxhave;
    int64_t defer_ms;
    int64_t defer_start_ms;  /* stamped ONCE, when a deferral begins */
    uint32_t arm_chcr[SH7269_DMAC_CHANS];  /* CHCR as it was at arm time */
    int64_t stall_ms;   /* last 'retry does nothing' report */
    unsigned tx_run;    /* link transmit transfers executed      */
    int64_t tx_last_ms;
    Notifier exit;
} Sh7269Dmac;

static const unsigned dmac_unit[4] = { 1, 2, 4, 16 };

/* RSPI SPDR (0xE800E800 + 0x04): a channel fixed on it is the link to MAIN. */
#define SH7269_RSPI_SPDR    0xE800E804

static void dmac_run(Sh7269Dmac *s, unsigned ch);

/* Re-attempt link channels that could not end when they were enabled. */
static void dmac_retry(void *opaque)
{
    Sh7269Dmac *s = opaque;
    unsigned ch;
    bool still = false;

    for (ch = 0; ch < SH7269_DMAC_CHANS; ch++) {
        if (s->pending[ch]) {
            uint32_t before = s->rx_defer;
            /* Read before the attempt: a transfer whose wire time ends
             * between the attempt and a later reading made no mistake. */
            int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

            dmac_run(s, ch);
            /* Retry made no progress: report the channel once a second. */
            if (s->pending[ch] && s->rx_defer == before) {
                if (now >= s->wire_end[ch] &&
                    now - s->stall_ms * 1000000LL > 1000000000LL) {
                    s->stall_ms = now / 1000000;
                    info_report("dmac: ch%u retry does nothing -- chcr=0x%08x"
                                " sar=0x%08x dar=0x%08x tcr=%u queue=%u",
                                ch, s->chcr[ch], s->sar[ch], s->dar[ch],
                                s->tcr[ch], spilink.rx ? spilink.rx->len : 0);
                }
            }
        }
        still |= s->pending[ch];
    }
    if (still) {
        timer_mod(s->retry, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000000);
    }
}

static void dmac_run(Sh7269Dmac *s, unsigned ch)
{
    uint32_t chcr = s->chcr[ch];
    unsigned unit = dmac_unit[(chcr >> 3) & 3];
    unsigned sm = (chcr >> 12) & 3;
    unsigned dm = (chcr >> 14) & 3;
    uint32_t sar = s->sar[ch], dar = s->dar[ch];
    uint32_t count = s->tcr[ch];
    CPUState *cs = CPU(s->cpu);
    uint8_t buf[16];
    uint32_t moved = 0;

    /*
     * Manual figure 11.2: a transfer starts only with TE (and NMIF/AE) clear
     * and DE and DME set. The firmware rewrites CHCR with TE still set.
     *
     * A deferred receive was already accepted, so it may finish even if the
     * guest has since cleared DE, and it keeps the IE it was armed with (the
     * guest clears IE in its teardown). Otherwise the completion handler at
     * 0x0E500934 never runs and the link stops. CDJ_GUI_DMA_FINISH=0 restores
     * the strict gate. A transmit on the wire never gets here with DE clear:
     * dmac_write drops it.
     */
    {
        const char *fin = getenv("CDJ_GUI_DMA_FINISH");

        if (s->pending[ch] && !(fin && !strcmp(fin, "0"))
            && (s->dmaor & 1) && !(chcr & 2)) {
            chcr |= 1u;                 /* treat the in-flight transfer as armed */
            chcr |= (s->arm_chcr[ch] & 4u);
        }
    }

    if (!(chcr & 1) || (chcr & 2) || !(s->dmaor & 1)) {
        /* A channel that cannot run is no longer in flight. */
        s->pending[ch] = false;
        return;
    }

    /* Transmit half of the link: send the payload down the chardev. Without a
     * link it falls through to a plain copy. */
    if (spilink.present && dar == SH7269_RSPI_SPDR && dm == 0) {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        if (s->pending[ch]) {
            /* Sent when it was armed, and SAR already stands past it. */
            moved = count;
        } else {
            g_autofree uint8_t *out = g_malloc(count * unit);

            /* The link task re-arms the receive (0x0E50094C) only once both
             * ends have completed, so transmit completions matter too. */
            s->tx_run++;
            s->tx_last_ms = now / 1000000;

            while (moved < count) {
                address_space_read(cs->as, sar, MEMTXATTRS_UNSPECIFIED,
                                   out + moved * unit, unit);
                if (sm == 1) {
                    sar += unit;
                } else if (sm == 2) {
                    sar -= unit;
                }
                moved++;
            }
            /* qemu_chr_fe_write_all can block the vCPU thread; log slow
             * calls. */
            {
                int64_t t0 = g_get_monotonic_time();
                int64_t took;

                qemu_chr_fe_write_all(&spilink.chr, out, moved * unit);
                took = g_get_monotonic_time() - t0;
                if (took > 1000) {
                    info_report("dmac: link TX write blocked %" PRId64 " us at"
                                " %" PRId64 " ms", took, now / 1000000);
                }
            }
            s->sar[ch] = sar;
            s->arm_chcr[ch] = chcr;
            s->wire_end[ch] = now + rspi_xfer_ns(count);
        }
        /* MAIN has the words already; TE and DEI wait until the RSPI would
         * have clocked the last of them out. */
        if (now < s->wire_end[ch]) {
            s->pending[ch] = true;
            timer_mod_anticipate_ns(s->wire, s->wire_end[ch]);
            return;
        }
        s->pending[ch] = false;
        goto done;
    }

    /*
     * Receive half of the link. The bytes only exist once MAIN has sent them,
     * so if the queue is short, leave the channel pending and retry.
     */
    if (spilink.present && sar == SH7269_RSPI_SPDR && sm == 0) {
        uint32_t need = count * unit;

        if (!s->pending[ch]) {
            int64_t ams = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000;
            uint32_t pc = s->cpu ? (uint32_t)s->cpu->env.pc : 0;
            unsigned k;

            s->rx_arm++;
            s->rx_last_arm_ms = ams;
            s->arm_chcr[ch] = chcr;
            s->defer_start_ms = 0;
            s->wire_end[ch] = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                              rspi_xfer_ns(count);
            for (k = 0; k < ARRAY_SIZE(s->rx_pc); k++) {
                if (s->rx_pc_n[k] && s->rx_pc[k] != pc) {
                    continue;
                }
                s->rx_pc[k] = pc;
                s->rx_pc_n[k]++;
                s->rx_pc_last[k] = ams;
                break;
            }
        }
#ifdef __EMSCRIPTEN__
        /*
         * The recording holds exactly what each receive got natively, so take
         * the next `need` bytes whole: the firmware sees the recorded stream
         * in order at whatever speed it runs here. A heartbeat taken this way
         * is what CDJ_GUI_LINK_IDLE_MS repeats while the recording is held
         * back.
         */
        if (!qemu_chr_fe_backend_connected(&spilink.chr) && !spilink.rx->len) {
            g_byte_array_set_size(spilink.rx, need);
            if (cdj_wasm_link_take(spilink.rx->data, need)) {
                if (need == SPILINK_FRAME && spilink_is_heartbeat(spilink.rx->data)) {
                    memcpy(spilink.last_hb, spilink.rx->data, need);
                    spilink.have_hb = true;
                }
            } else {
                g_byte_array_set_size(spilink.rx, 0);
            }
        }
#endif
        if (spilink.rx->len < need) {
            if (getenv("CDJ_GUI_DMA_DEBUG") && !s->pending[ch]) {
                info_report("dmac: ch%u rx deferred, have %u of %u bytes",
                            ch, spilink.rx->len, need);
            }
            s->rx_defer++;
            s->defer_have = spilink.rx->len;
            s->defer_need = need;
            s->defer_ms = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000;
            if (spilink.rx->len) {
                s->defer_partial++;
                if (spilink.rx->len > s->defer_maxhave) {
                    s->defer_maxhave = spilink.rx->len;
                }
            }
            if (!s->pending[ch]) {
                s->defer_start_ms = s->defer_ms;
                s->arm_chcr[ch] = chcr;   /* remember IE/DE as armed */
            }
            s->pending[ch] = true;
            /*
             * After CDJ_GUI_LINK_IDLE_MS of starvation, feed one frame. Only
             * into an empty queue: padding a partial frame would misalign the
             * 4096-byte grid. One frame per threshold.
             */
            if (spilink_idle_ms() && !spilink.rx->len &&
                s->defer_ms - s->defer_start_ms >= spilink_idle_ms()) {
                guint at = spilink.rx->len;

                g_byte_array_set_size(spilink.rx, at + need);
                /* Prefer the newest real heartbeat, a valid deck state, over
                 * a zero frame the guest would reject. */
                if (spilink.have_hb && need == SPILINK_FRAME) {
                    memcpy(spilink.rx->data + at, spilink.last_hb, need);
                } else {
                    memset(spilink.rx->data + at, 0, need);
                }
                spilink_hash_sync();
                s->rx_idle++;
                s->defer_start_ms = s->defer_ms;
            }
            timer_mod(s->retry,
                      qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000000);
            return;
        }

        /* The data is here, but the RSPI clocks it in as it clocks the
         * transmit out, and that takes as long. The link task sets DE on
         * this channel and on the transmit two instructions apart
         * (0x0E50094C, 0x0E500954), so each end counts from its own arm. */
        if (qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) < s->wire_end[ch]) {
            s->pending[ch] = true;
            timer_mod_anticipate_ns(s->wire, s->wire_end[ch]);
            return;
        }

        /* Log deferrals that took over 100 ms to satisfy. */
        if (s->pending[ch] && s->defer_start_ms) {
            int64_t nowms = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000;

            if (nowms - s->defer_start_ms > 100) {
                info_report("dmac: ch%u deferred rx satisfied after %" PRId64
                            " ms (deferred at %" PRId64 " ms, queue now %u,"
                            " needed %u)", ch, nowms - s->defer_start_ms,
                            s->defer_start_ms,
                            spilink.rx->len, need);
            }
        }
        /* Log where non-zero content starts at the queue front, when it
         * changes, with the destination address. */
        {
            uint32_t i, nz = 0, first = 0xFFFFFFFF;

            for (i = 0; i < need && i < spilink.rx->len; i++) {
                if (spilink.rx->data[i]) {
                    if (first == 0xFFFFFFFF) {
                        first = i;
                    }
                    nz++;
                }
            }
            if (nz) {
                static uint32_t last_first = 0xFFFFFFFE, last_nz;

                if (first != last_first || nz != last_nz) {
                    last_first = first;
                    last_nz = nz;
                    info_report("dmac: ch%u QUEUE FRONT first non-zero at "
                                "+0x%03x, %u of %u bytes non-zero, dar=0x%08x",
                                ch, first, nz, need, dar);
                }
            }
        }
        while (count--) {
            address_space_write(cs->as, dar, MEMTXATTRS_UNSPECIFIED,
                                spilink.rx->data + moved * unit, unit);
            if (dm == 1) {
                dar += unit;
            } else if (dm == 2) {
                dar -= unit;
            }
            moved++;
        }
        spilink_rxdump(spilink.rx->data, need);
        g_byte_array_remove_range(spilink.rx, 0, need);
        spilink_consume_hashes(need);
        /* Room has appeared: once can_receive has returned 0 the chardev
         * stops reading until accept_input is called. */
        qemu_chr_fe_accept_input(&spilink.chr);
        s->pending[ch] = false;
        {
            int64_t ms = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000;
            unsigned b = (unsigned)(ms / 1000);

            s->rx_done++;
            s->rx_bytes += need;
            s->rx_last_done_ms = ms;
            if (b < ARRAY_SIZE(s->rx_bucket)) {
                s->rx_bucket[b]++;
            }
        }
        goto done;
    }

    /*
     * Memory-to-memory with incrementing destination: copy in 64 KB chunks
     * (a fixed source is a fill, read once). Per-unit address_space calls were
     * the hottest path. Fixed or decrementing destinations are peripheral
     * registers and keep the per-unit loop below.
     */
    if (count && dm == 1 && (sm == 1 || sm == 0)) {
        uint64_t total = (uint64_t)count * unit;
        uint32_t chunk_max = 64 * KiB;
        uint8_t *big = g_malloc(MIN(total, chunk_max));

        /* Frame blit census: transfers of at least a quarter of an 800x480x2
         * frame, per second, with gaps and the calling code. */
        if (total >= 800 * 480 * 2 / 4) {
            int64_t b = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000000;
            uint32_t pc = s->cpu ? (uint32_t)s->cpu->env.pc : 0;
            unsigned j;

            s->blit_count++;
            s->blit_bytes += total;
            /* Gap between blits, 1 ms bins; bin 0 is within one picture. */
            {
                int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

                if (s->blit_last_ns) {
                    uint64_t ms = (uint64_t)(now - s->blit_last_ns) / 1000000;

                    if (ms >= ARRAY_SIZE(s->blit_gap)) {
                        ms = ARRAY_SIZE(s->blit_gap) - 1;
                    }
                    s->blit_gap[ms]++;
                }
                s->blit_last_ns = now;
            }
            if (b >= 0 && b < (int64_t)ARRAY_SIZE(s->blit_bucket)) {
                s->blit_bucket[b]++;
            }
            /* env.pc is the last translated block's PC, not the exact one. */
            for (j = 0; j < ARRAY_SIZE(s->blit_pc); j++) {
                if (s->blit_pc[j] == pc || !s->blit_pc_n[j]) {
                    s->blit_pc[j] = pc;
                    s->blit_pc_n[j]++;
                    break;
                }
            }
            /* The PC is the shared DMA-start routine (0x0E50FBE4); PR names
             * its caller. */
            if (s->cpu) {
                uint32_t pr = (uint32_t)s->cpu->env.pr;

                for (j = 0; j < ARRAY_SIZE(s->blit_pr); j++) {
                    if (s->blit_pr[j] == pr || !s->blit_pr_n[j]) {
                        s->blit_pr[j] = pr;
                        s->blit_pr_n[j]++;
                        break;
                    }
                }
            }
            /* Every 64th blit, scan the top of the guest stack for words that
             * look like code: return addresses pushed with sts.l pr. */
            if (s->cpu && (s->blit_count & 63) == 0) {
                uint32_t sp = (uint32_t)s->cpu->env.gregs[15];
                uint8_t buf[512];
                uint32_t chain[8] = { 0, 0, 0, 0, 0, 0, 0, 0 };
                unsigned found = 0, w;

                physical_memory_read(sp, buf, sizeof(buf));
                for (w = 0; w < sizeof(buf) / 4 && found < 8; w++) {
                    uint32_t v = ldl_be_p(buf + w * 4);

                    if (v >= 0x0E500000 && v < 0x0E600000) {
                        chain[found++] = v;
                    }
                }
                for (j = 0; j < ARRAY_SIZE(s->blit_up); j++) {
                    unsigned c;

                    if (s->blit_up_n[j] && (s->blit_up[j][0] != chain[0] ||
                                            s->blit_up[j][3] != chain[3] ||
                                            s->blit_up[j][7] != chain[7])) {
                        continue;
                    }
                    for (c = 0; c < 8; c++) {
                        s->blit_up[j][c] = chain[c];
                    }
                    s->blit_up_n[j]++;
                    break;
                }
            }
        }

        if (sm == 0) {
            uint32_t i, n = (uint32_t)MIN(total, chunk_max);

            address_space_read(cs->as, sar, MEMTXATTRS_UNSPECIFIED, buf, unit);
            for (i = 0; i < n; i += unit) {
                memcpy(big + i, buf, unit);
            }
        }
        while (total) {
            uint32_t n = (uint32_t)MIN(total, chunk_max);

            if (sm == 1) {
                address_space_read(cs->as, sar, MEMTXATTRS_UNSPECIFIED, big, n);
                sar += n;
            }
            address_space_write(cs->as, dar, MEMTXATTRS_UNSPECIFIED, big, n);
            dar += n;
            total -= n;
        }
        g_free(big);
        moved = count;
        count = 0;
    }
    while (count--) {
        address_space_read(cs->as, sar, MEMTXATTRS_UNSPECIFIED, buf, unit);
        address_space_write(cs->as, dar, MEMTXATTRS_UNSPECIFIED, buf, unit);
        if (sm == 1) {
            sar += unit;
        } else if (sm == 2) {
            sar -= unit;
        }
        if (dm == 1) {
            dar += unit;
        } else if (dm == 2) {
            dar -= unit;
        }
        moved++;
    }

done:

    if (moved &&
        s->dar[ch] >= SH7269_LCD_BASE &&
        s->dar[ch] < SH7269_LCD_BASE + SH7269_LCD_SIZE) {
        lcd_mark_dirty();
    }

    s->sar[ch] = sar;
    s->dar[ch] = dar;
    s->tcr[ch] = 0;
    s->chcr[ch] = (chcr & ~1u) | 2u;           /* DE clear, TE set */

    /* Reload at DMATCR = 0 (manual figure 11.2): CHCR bit 29 RLDSAR, bit 28
     * RLDDAR; RDMATCR is reloaded with either. */
    if (chcr & (1u << 29)) {
        s->sar[ch] = s->rsar[ch];
        s->tcr[ch] = s->rtcr[ch];
    }
    if (chcr & (1u << 28)) {
        s->dar[ch] = s->rdar[ch];
        s->tcr[ch] = s->rtcr[ch];
    }

    /*
     * Frame-sized transfers (ch6 is 48000 x 16 = 800x480 RGB565): log when the
     * frame first has content and optionally dump it (CDJ_GUI_FB_DUMP=<file>).
     * CDJ_GUI_FRAME_SCAN=0 skips the scan; scripts grep its log line, so it
     * defaults on.
     */
    static int frame_scan = -1;

    if (frame_scan < 0) {
        const char *e = getenv("CDJ_GUI_FRAME_SCAN");

        frame_scan = !e || strcmp(e, "0") != 0;
    }
    if (frame_scan && moved * unit >= 0x10000) {
        const char *dump = getenv("CDJ_GUI_FB_DUMP");

        uint32_t base = (sm == 1) ? sar - moved * unit : sar;
        g_autofree uint8_t *px = g_malloc(moved * unit);
        uint32_t i, nz = 0;

        address_space_read(cs->as, base, MEMTXATTRS_UNSPECIFIED,
                           px, moved * unit);
        for (i = 0; i < moved * unit; i++) {
            if (px[i]) {
                nz++;
            }
        }

        /* Log only non-blank frames, when the count changes. */
        if (nz) {
            static uint32_t last_nz;

            if (nz != last_nz) {
                last_nz = nz;
                info_report("dmac: FRAME HAS CONTENT -- %u of %u bytes "
                            "non-zero (%.2f%%)", nz, moved * unit,
                            100.0 * nz / (moved * unit));
            }
        }

        if (dump && nz) {
            FILE *fp = fopen(dump, "wb");

            if (fp) {
                fwrite(px, 1, moved * unit, fp);
                fclose(fp);
            }
        }
    }

    if (getenv("CDJ_GUI_DMA_DEBUG")) {
        /*
         * Start and end addresses (a CPU watchpoint cannot see DMA writes),
         * plus the PC and PR of the code that set DE. The DMA buffers are
         * heap allocations, not literals.
         */
        info_report("dmac: ch%u %08x -> %08x  (end %08x -> %08x)  "
                    "moved %u x %u bytes  pc=%08x "
                    "pr=%08x at %" PRId64 " ms%s", ch,
                    sm == 1 ? sar - moved * unit
                            : (sm == 2 ? sar + moved * unit : sar),
                    dm == 1 ? dar - moved * unit
                            : (dm == 2 ? dar + moved * unit : dar),
                    sar, dar, moved, unit,
                    current_cpu ? SUPERH_CPU(current_cpu)->env.pc : 0,
                    current_cpu ? (uint32_t)SUPERH_CPU(current_cpu)->env.pr : 0,
                    qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000,
                    (chcr & 4) ? ", DEI" : "");

        /* Head of the payload; a receive's SAR is SPDR, so use DAR there. */
        if (moved) {
            bool rx = (sm == 0 && sar == SH7269_RSPI_SPDR);
            /* Use the local sar/dar: s->sar/s->dar may already hold the
             * reload values for the next transfer. */
            uint32_t base = rx
                ? (dm == 1 ? dar - moved * unit
                           : (dm == 2 ? dar + moved * unit : dar))
                : (sm == 1 ? sar - moved * unit
                           : (sm == 2 ? sar + moved * unit : sar));
            char line[3 * 32 + 1];
            uint8_t peek[32];
            unsigned i;

            address_space_read(cs->as, base, MEMTXATTRS_UNSPECIFIED,
                               peek, sizeof(peek));
            for (i = 0; i < sizeof(peek); i++) {
                snprintf(line + i * 3, 4, "%02x ", peek[i]);
            }
            info_report("dmac: ch%u %s head: %s", ch, rx ? "rx" : "tx", line);

            /* First non-zero offset over the whole 4 KB link frame, logged
             * when it changes; shows a misaligned frame grid. */
            if (moved * unit == 0x1000) {
                g_autofree uint8_t *full = g_malloc(moved * unit);
                uint32_t i, nz = 0, first = 0xFFFFFFFF;

                address_space_read(cs->as, base, MEMTXATTRS_UNSPECIFIED,
                                   full, moved * unit);
                for (i = 0; i < moved * unit; i++) {
                    if (full[i]) {
                        if (first == 0xFFFFFFFF) {
                            first = i;
                        }
                        nz++;
                    }
                }
                if (nz) {
                    static uint32_t last_first[16], last_nz[16];

                    if (first != last_first[ch & 15] ||
                        nz != last_nz[ch & 15]) {
                        last_first[ch & 15] = first;
                        last_nz[ch & 15] = nz;
                        info_report("dmac: ch%u %s PAYLOAD first non-zero at "
                                    "+0x%03x, %u of %u bytes non-zero",
                                    ch, rx ? "rx" : "tx", first, nz,
                                    moved * unit);
                    }
                }
            }
        }
    }

    if (chcr & 4) {                            /* IE */
        /*
         * CDJ_GUI_DEI_PRIO=<level> (default 3). The DEI level is a guess, not
         * read from the DMAC's IPR; VLINE runs at level 5 and can outrank it.
         */
        static int dei_prio = -1;

        if (dei_prio < 0) {
            const char *e = getenv("CDJ_GUI_DEI_PRIO");

            dei_prio = e ? atoi(e) : 3;
        }
        sh2a_raise(s->cpu, SH7269_DEI_VECTOR(ch), dei_prio);
    }
}

static uint64_t dmac_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Dmac *s = opaque;
    uint32_t v = 0;
    unsigned shift;

    if (off < 0x100) {
        unsigned ch = off / 0x10, reg = (off % 0x10) & ~3u;
        const uint32_t *bank[4] = { s->sar, s->dar, s->tcr, s->chcr };
        v = bank[reg / 4][ch];
        shift = (3 - (off & 3)) * 8;
    } else if (off < 0x200) {
        unsigned ch = (off - 0x100) / 0x10, reg = ((off - 0x100) % 0x10) & ~3u;
        const uint32_t *bank[4] = { s->rsar, s->rdar, s->rtcr, s->rtcr };
        v = bank[reg / 4][ch];
        shift = (3 - (off & 3)) * 8;
    } else if (off >= 0x200 && off < 0x204) {
        v = s->dmaor;
        shift = (1 - (off & 1)) * 8;
    } else if (off >= 0x300 && off < 0x320) {
        v = s->dmars[(off - 0x300) / 4];
        shift = (1 - (off & 1)) * 8;
    } else {
        return 0;
    }

    /* Big-endian byte lanes: a byte read of CHCR+3 is its low byte. */
    if (size == 4) {
        return v;
    }
    return (v >> shift) & ((1u << (size * 8)) - 1);
}

static void dmac_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Dmac *s = opaque;
    uint32_t *slot = NULL;
    bool half = false;
    unsigned ch = 0;
    bool is_chcr = false;

    if (off < 0x100) {
        unsigned reg = (off % 0x10) & ~3u;
        uint32_t *bank[4];

        ch = off / 0x10;
        bank[0] = s->sar; bank[1] = s->dar;
        bank[2] = s->tcr; bank[3] = s->chcr;
        slot = &bank[reg / 4][ch];
        is_chcr = (reg == 0xc);
    } else if (off < 0x200) {
        unsigned reg = ((off - 0x100) % 0x10) & ~3u;
        uint32_t *bank[4];

        ch = (off - 0x100) / 0x10;
        bank[0] = s->rsar; bank[1] = s->rdar;
        bank[2] = s->rtcr; bank[3] = s->rtcr;
        slot = &bank[reg / 4][ch];
    } else if (off >= 0x200 && off < 0x204) {
        half = true;
    } else if (off >= 0x300 && off < 0x320) {
        half = true;
    } else {
        return;
    }

    if (half) {
        uint16_t *p = (off < 0x300) ? &s->dmaor : &s->dmars[(off - 0x300) / 4];

        if (size >= 2) {
            *p = val;
        } else {
            unsigned shift = (1 - (off & 1)) * 8;
            *p = (*p & ~(0xffu << shift)) | ((val & 0xff) << shift);
        }
        return;
    }

    if (size == 4) {
        *slot = val;
    } else {
        /* Big-endian placement for any access width; the link driver uses
         * mov.w read-modify-writes (0x0E5008D0 onwards). */
        unsigned shift = (4 - (off & 3) - size) * 8;
        uint32_t mask = (size >= 4 ? 0xffffffffu
                                   : ((1u << (size * 8)) - 1)) << shift;

        /* TE is cleared by writing back 0, which plain storage handles. */
        *slot = (*slot & ~mask) | ((val << shift) & mask);
    }

    if (getenv("CDJ_GUI_DMA_TRACE")) {
        info_report("dmac: write +0x%03x size %u = 0x%08x  pc=0x%08x",
                    (unsigned)off, size, (uint32_t)val,
                    current_cpu ? (uint32_t)cpu_env(current_cpu)->pc : 0);
    }

    if (is_chcr) {
        /* Log who writes ch5 CHCR with DE clear (stops the link receive). */
        if (ch == 5 && !(*slot & 1) && getenv("CDJ_GUI_DMA_TRACE")) {
            info_report("dmac: ch5 CHCR <- 0x%08x (DE clear) from pc 0x%08x"
                        " at %" PRId64 " ms",
                        (uint32_t)val,
                        current_cpu ? (uint32_t)cpu_env(current_cpu)->pc : 0,
                        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000);
        }
        if (*slot & 1) {
            dmac_run(s, ch);
        } else if (s->pending[ch] && s->dar[ch] == SH7269_RSPI_SPDR) {
            /*
             * Clearing DE stops a transmit that is still on the wire, as it
             * does on MAIN: no TE, no DEI, and the next arm sends its own
             * buffer. The link task clears DE on an unfinished channel only
             * in its timeout path (0x0E5008DC, 1000 ticks without both
             * ends), which also clears IE and TE and goes back to waiting
             * without arming again, so it expects no completion from it.
             */
            s->pending[ch] = false;
        }
    }
}

static const MemoryRegionOps dmac_ops = {
    .read = dmac_read,
    .write = dmac_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void dmac_dump(Notifier *n, void *unused)
{
    Sh7269Dmac *s = container_of(n, Sh7269Dmac, exit);
    char line[60 * 8 + 1];
    unsigned k, p = 0;

    if (!s->rx_arm && !s->rx_done) {
        return;
    }
    info_report("dmac: link rx armed=%u done=%u deferred=%u bytes=%" PRIu64
                " last_arm=%" PRId64 " ms last_done=%" PRId64 " ms",
                s->rx_arm, s->rx_done, s->rx_defer, s->rx_bytes,
                s->rx_last_arm_ms, s->rx_last_done_ms);
    info_report("dmac: link rx evictions dedup=%u dupcap=%u fresh=%u fifo=%u "
                "window=%u frames",
                spilink.dedup_dropped, spilink.dupcap_dropped,
                spilink.fresh_dropped, spilink.fifo_dropped,
                spilink.rx ? spilink.rx->len / SPILINK_FRAME : 0);
    for (k = 0; k < ARRAY_SIZE(s->rx_bucket); k++) {
        p += snprintf(line + p, sizeof(line) - p, "%u ", s->rx_bucket[k]);
    }
    info_report("dmac: link rx completions per 1 s: %s", line);
    {
        char bl[60 * 5 + 1];
        int q = 0;
        unsigned z;

        for (z = 0; z < ARRAY_SIZE(s->blit_bucket); z++) {
            q += snprintf(bl + q, sizeof(bl) - q, "%u ", s->blit_bucket[z]);
        }
        info_report("dmac: FRAME BLITS total=%u bytes=%" PRIu64, s->blit_count,
                    s->blit_bytes);
        for (z = 0; z < ARRAY_SIZE(s->blit_pc); z++) {
            if (s->blit_pc_n[z]) {
                info_report("dmac: FRAME BLITS from pc 0x%08x: %u",
                            s->blit_pc[z], s->blit_pc_n[z]);
            }
        }
        for (z = 0; z < ARRAY_SIZE(s->blit_pr); z++) {
            if (s->blit_pr_n[z]) {
                info_report("dmac: FRAME BLITS called from pr 0x%08x: %u",
                            s->blit_pr[z], s->blit_pr_n[z]);
            }
        }
        for (z = 0; z < ARRAY_SIZE(s->blit_up); z++) {
            if (s->blit_up_n[z]) {
                info_report("dmac: FRAME BLITS stack %u: 0x%08x 0x%08x 0x%08x"
                            " 0x%08x 0x%08x 0x%08x 0x%08x 0x%08x",
                            s->blit_up_n[z],
                            s->blit_up[z][0], s->blit_up[z][1],
                            s->blit_up[z][2], s->blit_up[z][3],
                            s->blit_up[z][4], s->blit_up[z][5],
                            s->blit_up[z][6], s->blit_up[z][7]);
            }
        }
        info_report("dmac: FRAME BLITS per 1 s: %s", bl);
        {
            char gl[64 * 8 + 1];
            int r = 0;
            unsigned y;

            for (y = 0; y < ARRAY_SIZE(s->blit_gap); y++) {
                if (s->blit_gap[y]) {
                    r += snprintf(gl + r, sizeof(gl) - r, "%u:%u ", y,
                                  s->blit_gap[y]);
                }
            }
            info_report("dmac: FRAME BLIT gaps (ms:count): %s", gl);
        }
    }
    info_report("dmac: link TX ran=%u last=%" PRId64 " ms",
                s->tx_run, s->tx_last_ms);
    {
        char il[60 * 8 + 1];
        int q = 0;
        unsigned z;

        for (z = 0; z < ARRAY_SIZE(spilink.rx_in_bucket); z++) {
            q += snprintf(il + q, sizeof(il) - q, "%u ",
                          spilink.rx_in_bucket[z] / SPILINK_FRAME);
        }
        info_report("dmac: link ARRIVALS per 1 s (frames): %s", il);
        q = 0;
        for (z = 0; z < ARRAY_SIZE(spilink.poll_bucket); z++) {
            q += snprintf(il + q, sizeof(il) - q, "%u ",
                          spilink.poll_bucket[z]);
        }
        info_report("dmac: link POLLS per 1 s: %s", il);
        gui_wall_report("ARRIVAL", spilink.rx_wall,
                        ARRAY_SIZE(spilink.rx_wall));
        gui_wall_report("poll", spilink.poll_wall,
                        ARRAY_SIZE(spilink.poll_wall));
    }
    info_report("dmac: link rx queue left=%u bytes, irq acks refused=%u",
                spilink.rx ? spilink.rx->len : 0, sh2a_irq.stolen);
    if (s->rx_idle) {
        info_report("dmac: link rx idle frames fed=%u (CDJ_GUI_LINK_IDLE_MS=%"
                    PRId64 ")", s->rx_idle, spilink_idle_ms());
    }
    if (s->rx_defer) {
        info_report("dmac: short reads=%u of which partial=%u (max have=%u);"
                    " last at %" PRId64 " ms had %u of %u",
                    s->rx_defer, s->defer_partial, s->defer_maxhave,
                    s->defer_ms, s->defer_have, s->defer_need);
    }
    for (k = 0; k < ARRAY_SIZE(s->rx_pc); k++) {
        if (s->rx_pc_n[k]) {
            info_report("dmac: link rx armed from pc 0x%08x  %u times,"
                        " last at %" PRId64 " ms",
                        s->rx_pc[k], s->rx_pc_n[k], s->rx_pc_last[k]);
        }
    }
}

/* A version 1 state has no transfer on the wire. What it does not carry
 * would otherwise stay as the running machine had it. */
static int dmac_pre_load(void *opaque)
{
    Sh7269Dmac *s = opaque;

    memset(s->wire_end, 0, sizeof(s->wire_end));
    timer_del(s->wire);
    return 0;
}

static const VMStateDescription vmstate_dmac = {
    .name = "sh7269-dmac",
    .version_id = 2,
    .minimum_version_id = 1,
    .pre_load = dmac_pre_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(sar, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(dar, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(tcr, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(chcr, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rsar, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rdar, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rtcr, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_UINT16(dmaor, Sh7269Dmac),
        VMSTATE_UINT16_ARRAY(dmars, Sh7269Dmac, 8),
        VMSTATE_BOOL_ARRAY(pending, Sh7269Dmac, SH7269_DMAC_CHANS),
        VMSTATE_TIMER_PTR(retry, Sh7269Dmac),
        VMSTATE_UINT32(defer_have, Sh7269Dmac),
        VMSTATE_UINT32(defer_need, Sh7269Dmac),
        VMSTATE_INT64(defer_start_ms, Sh7269Dmac),
        VMSTATE_UINT32_ARRAY(arm_chcr, Sh7269Dmac, SH7269_DMAC_CHANS),
        /* A transfer on the wire when the state was saved ends on time after
         * the restore. */
        VMSTATE_INT64_ARRAY_V(wire_end, Sh7269Dmac, SH7269_DMAC_CHANS, 2),
        VMSTATE_TIMER_PTR_V(wire, Sh7269Dmac, 2),
        VMSTATE_END_OF_LIST()
    }
};

void dmac_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Sh7269Dmac *s = g_new0(Sh7269Dmac, 1);

    s->cpu = cpu;
    s->retry = timer_new_ns(QEMU_CLOCK_VIRTUAL, dmac_retry, s);
    s->wire = timer_new_ns(QEMU_CLOCK_VIRTUAL, dmac_retry, s);
    vmstate_register_any(NULL, &vmstate_dmac, s);
    s->exit.notify = dmac_dump;
    qemu_add_exit_notifier(&s->exit);
    memory_region_init_io(&s->iomem, NULL, &dmac_ops, s, "sh7269.dmac",
                          SH7269_DMAC_SIZE);
    memory_region_add_subregion(sysmem, SH7269_DMAC_BASE, &s->iomem);
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "dsp56300_core.h"
#ifndef DSP_TEST_COMMON
#include "exec/icount.h"
#include "system/reset.h"
#include "system/system.h"
#endif

/* Saved as one buffer: the fields from _first to _last, in struct order. */
#define DSP_VMSTATE_SPAN(_state, _first, _last)                                \
    VMSTATE_BUFFER_UNSAFE(_first, _state, 0,                                   \
                          offsetof(_state, _last) + sizeof_field(_state, _last) \
                          - offsetof(_state, _first))


static Dsp56300 *dsp;

/*
 * The DSP's tuning knobs are CDJ_DSP56K_<name>. The CDJ-850 and CDJ-350 took
 * them as CDJ850_DSP_<name> first, and that spelling is still read.
 */
static const char *dsp_getenv(const char *name)
{
    char var[48];
    const char *v;

    snprintf(var, sizeof(var), "CDJ_DSP56K_%s", name);
    v = getenv(var);
    if (!v) {
        snprintf(var, sizeof(var), "CDJ850_DSP_%s", name);
        v = getenv(var);
    }
    return v;
}

/*
 * The serial slots run in bursts, one tick at a time. Two things matter:
 * - Frames are counted from the virtual clock, so a late tick catches up
 *   instead of losing audio time (a fixed 44/45 frames per tick produced
 *   only ~31k frames per virtual second whenever ticks ran late).
 * - The tick is short. The DSP holds one 84-frame block request in flight:
 *   MAIN can only answer between bursts, and a block is 90 serial words.
 *   With 1 ms bursts (88 slots) a block always spanned two bursts, so the
 *   DSP got exactly 500 blocks/s = 42000 frames/s and underran; 0.5 ms
 *   bursts complete a request in about 1.5 ms, inside the 1.9 ms a block
 *   lasts.
 */
/*
 * The ESAI frame clock. At normal tempo MAIN sends speed word $080000, with
 * which the program puts out one frame per input frame (step X:$1F << 4,
 * $800000 = 1), and MAIN's blocks are the track's 44.1 kHz frames. A DSP
 * that falls behind is played up to 4 % flat by the host resampler, which
 * is what 422.5 Hz for a 440 Hz track was.
 */
#define DSP_AUDIO_RATE     44100u
#define DSP_AUDIO_TICK_NS  500000
#define DSP_AUDIO_MAX      4410u        /* catch-up cap after a stall */
#define DSP_WORKER_CHUNK   22u          /* ~500 us per lock acquisition */

static inline void dsp_host_lock(Dsp56300 *d)
{
#ifndef DSP_TEST_COMMON
    if (d->threaded) {
        qatomic_inc(&d->host_waiting);
        qemu_mutex_lock(&d->lock);
        qatomic_dec(&d->host_waiting);
    }
#else
    (void)d;
#endif
}

static inline void dsp_host_unlock(Dsp56300 *d)
{
#ifndef DSP_TEST_COMMON
    if (d->threaded) {
        qemu_mutex_unlock(&d->lock);
    }
#else
    (void)d;
#endif
}

static void dsp_run_slot(Dsp56300 *d)
{
    uint32_t rcr = d->x_io[XIO_ESAI_RCR];
    uint32_t tcr = d->x_io[XIO_ESAI_TCR];
    unsigned budget = d->slot_budget;

    d->tfs_slot = !d->tfs_slot;
    qatomic_set(&d->slots, d->slots + 1);
    /* A TX interrupt that came due inside a REP or under an interrupt mask
     * stays requested and is taken at the first instruction boundary that
     * allows it. */
    while (d->esai_tx_irq && budget && step_one(d)) {
        budget--;
        if (dsp_esai_irq_ready(d)) {
            d->esai_tx_irq = false;
            if (d->x_io[XIO_ESAI_TCR] & (1u << 22)) {
                dsp_fire_irq(d, 0x0038u);
            }
        }
    }
    dsp_run_cycles(d, budget);

    /* ESAI RX0 / RX1 from SSI0 / SSI1. With RIE set the word waits
     * in the FIFO until the interrupt can be taken: a dropped RX
     * interrupt loses a word, and the DSP's block receiver counts
     * exactly 84 words per block (LFSR at P:$3CD..$3DF) before it
     * clears RIE and can request the next block. */
    if ((rcr & 1) && (!(rcr & (1u << 22)) || dsp_esai_irq_ready(d))) {
        uint32_t w0 = 0, w1 = 0, w2 = 0, w3 = 0;
        bool have = false;
        bool rx_valid = true;
        bool need1 = (rcr & 2u) != 0;
#ifndef DSP_TEST_COMMON
        bool notify_ssi = false;
#endif

#ifndef DSP_TEST_COMMON
        if (d->threaded) {
            qemu_mutex_lock(&d->rx_lock);
        }
#endif
        if (d->ssi_rx[0].count > 0 && (!need1 || d->ssi_rx[1].count > 0)) {
            fifo_pop(&d->ssi_rx[0], &w0);
            if (need1) {
                fifo_pop(&d->ssi_rx[1], &w1);
            }
            if ((rcr & 4u) && d->ssi_rx[2].count > 0) {
                fifo_pop(&d->ssi_rx[2], &w2);
            }
            if ((rcr & 8u) && d->ssi_rx[3].count > 0) {
                fifo_pop(&d->ssi_rx[3], &w3);
            }
            have = true;
#ifndef DSP_TEST_COMMON
            if (d->threaded && d->ssi_rx[0].count < 384 &&
                (!need1 || d->ssi_rx[1].count < 384)) {
                notify_ssi = true;
            }
#endif
        } else if (d->ops.esai1_rx0_valid && d->dspdreq_pin &&
                   (rcr & (1u << 22))) {
            /*
             * When the DSP deasserts DSPDREQ while REIE is still armed, the
             * board stops feeding PCM and drops VALID, so the ESAI RX ISR can
             * discard the dummy slot and clear REIE cleanly.
             */
            have = true;
            rx_valid = false;
        }
#ifndef DSP_TEST_COMMON
        if (d->threaded) {
            qemu_mutex_unlock(&d->rx_lock);
            if (notify_ssi && d->ops.notify_rx_space) {
                d->ops.notify_rx_space(d->ops.opaque);
            }
        }
#endif
        if (have) {
            d->x_io[XIO_ESAI_RX0] = w0;
            d->x_io[XIO_ESAI_RX1] = w1;
            d->x_io[XIO_ESAI_RX2] = w2;
            d->x_io[XIO_ESAI_RX3] = w3;
            if (d->ops.esai1_rx0_valid && (d->y_io[YIO_ESAI1_RCR] & 1u)) {
                d->y_io[YIO_ESAI1_RX0] = rx_valid ? 0xFFFFFFu : 0u;
            }
            d->esai_rx_pending = rcr & 0xF;
            d->x_io[XIO_ESAI_SAISR] &= ~SAISR_RFS;
            if (d->tfs_slot) {
                d->x_io[XIO_ESAI_SAISR] |= SAISR_RFS;
            }
            d->x_io[XIO_ESAI_SAISR] |= SAISR_RDF;
            if (rcr & (1u << 22)) { /* RIE */
                dsp_fire_irq(d, 0x0030u);
            }
        }
    }

    /* ESAI TX0 -> host audio */
    if (tcr & 1) {
        /* Shift the holding register, then request the next slot. */
        if (d->esai_tx_written && d->audio_sink) {
            int16_t sample = sext24(d->x_io[XIO_ESAI_TX0]) >> 8;
            if (d->tfs_slot) {
                d->left_sample = sample;
                d->have_left = true;
            } else if (d->have_left) {
                cdj_host_audio_put(d->audio_sink, d->left_sample, sample);
                d->have_left = false;
            }
        } else if (d->tfs_slot) {
            d->have_left = false;
        }
        d->esai_tx_written = false;
        if (tcr & (1u << 22)) { /* TIE */
            if (dsp_esai_irq_ready(d)) {
                dsp_fire_irq(d, 0x0038u);
            } else {
                d->esai_tx_irq = true;
            }
        }
    }
}

static void dsp_debug_tick(Dsp56300 *d, int64_t now)
{
    /* Main instructions are interleaved with the serial slots above. */
    if (d->audio_tick == 6000 && d->debug_enabled) {
        unsigned k;

        for (k = 0x30; k < 0x40; k += 2) {
            info_report("%s: P:%02x = %06x %06x", dsp_label(d), k,
                        d->p[k], d->p[k + 1]);
        }
        for (k = 0xB0; k < 0xBA; k++) {
            info_report("%s: X:FFFF%02X = %06x", dsp_label(d), k,
                        d->x_io[IO_OFF(0xFFFF00u + k)]);
        }
        info_report("%s: IPRC=%06x IPRP=%06x SR=%06x OMR=%06x "
                    "VBA=%06x", dsp_label(d), d->x_io[IO_OFF(0xFFFFFF)],
                    d->x_io[IO_OFF(0xFFFFFE)], d->sr, d->omr, d->vba);
    }
    if (now >= d->debug_next_ns && d->debug_enabled) {
        uint64_t rx_words;

        /* Every 500 ms of virtual time (ticks are clock-based now). */
        d->debug_next_ns = now + 500000000LL;
#ifndef DSP_TEST_COMMON
        if (d->threaded) {
            qemu_mutex_lock(&d->rx_lock);
            rx_words = d->esai_rx_words;
            qemu_mutex_unlock(&d->rx_lock);
        } else {
            rx_words = d->esai_rx_words;
        }
#else
        rx_words = d->esai_rx_words;
#endif
        info_report("%s: %" PRId64 " ms tick=%u P:%06x TCR=0x%06x RCR=0x%06x "
                    "Y0=0x%06x Y20=0x%06x Y22=0x%06x X0C=0x%06x X0D=0x%06x "
                    "X1E=0x%06x X1F=0x%06x X38=0x%06x PF10=%u",
                    dsp_label(d), now / 1000000, d->audio_tick, d->pc,
                    d->x_io[XIO_ESAI_TCR], d->x_io[XIO_ESAI_RCR], d->y[0],
                    d->y[0x20], d->y[0x22], d->x[0x0c], d->x[0x0d],
                    d->x[0x1e], d->x[0x1f], d->x[0x38],
                    (io_read_y(d, 0xFFFFF5) >> 10) & 1);
        info_report("%s: ESAI RX=%" PRIu64 " TX0=%" PRIu64
                    " nonzero=%" PRIu64 " peak=0x%06x",
                    dsp_label(d), rx_words, d->esai_tx_words,
                    d->esai_tx_nonzero, d->esai_tx_peak);
        d->esai_tx_peak = 0;
    }
}

static void dsp_audio_tick(void *opaque)
{
    Dsp56300 *d = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    uint64_t acc = (uint64_t)(now > d->audio_last_ns ? now - d->audio_last_ns : 0) *
                   DSP_AUDIO_RATE + d->audio_frac;
    unsigned frames = acc / 1000000000ULL;
    unsigned i;

    d->audio_frac = acc % 1000000000ULL;
    d->audio_last_ns = now;
    if (frames > DSP_AUDIO_MAX) {
        frames = DSP_AUDIO_MAX;
    }
    d->audio_tick++;

    if (d->boot_state == BOOT_RUN && !d->halted) {
        for (i = 0; i < frames * 2; i++) {
            dsp_run_slot(d);
        }
        dsp_debug_tick(d, now);
    }

    timer_mod(d->audio_timer, now + DSP_AUDIO_TICK_NS);
}

#ifndef DSP_TEST_COMMON
static int64_t dsp_thread_cpu_ns(void)
{
#ifdef CLOCK_THREAD_CPUTIME_ID
    struct timespec ts;

    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) == 0) {
        return ts.tv_sec * NANOSECONDS_PER_SECOND + ts.tv_nsec;
    }
#endif
    return -1;
}

/*
 * One $CDJ_DSP_RTSTAT line: how much DSP time the worker ran per second of
 * virtual time, the frames it had to give up (DSP_AUDIO_MAX), how much of the
 * wall clock it was busy, its own CPU time per frame and the share of
 * instructions the idle-pass skip saved. Below 44100 frames/s with the worker
 * busy near 100 % the host is too slow for the DSP, whatever the buffering.
 */
static void dsp_rtstat(Dsp56300 *d, int64_t now, int64_t wall0, int64_t wall)
{
    int64_t cpu;

    d->rt_busy_ns += wall - wall0;
    if (now < d->rt_next_ns) {
        return;
    }
    cpu = dsp_thread_cpu_ns();
    if (d->rt_next_ns) {
        double vs = (now - d->rt_virt0) / 1e9;
        double ws = (wall - d->rt_wall0) / 1e9;
        double insns = 2.0 * d->slot_budget * (d->rt_frames ? d->rt_frames : 1);

        info_report("%s realtime: %.0f frames/s of %u, %" PRIu64 " lost "
                    "behind the clock, busy %.0f %% of %.2f s wall per "
                    "%.2f s virtual, cpu %.1f us/frame, idle skip %.1f %%",
                    dsp_label(d), d->rt_frames / vs, DSP_AUDIO_RATE,
                    d->rt_lost, 100.0 * d->rt_busy_ns / 1e9 / ws, ws, vs,
                    cpu >= 0 && d->rt_cpu0 >= 0 && d->rt_frames
                    ? (cpu - d->rt_cpu0) / 1000.0 / d->rt_frames : 0.0,
                    100.0 * d->rt_skipped / insns);
    }
    d->rt_next_ns = now + 5 * NANOSECONDS_PER_SECOND;
    d->rt_virt0 = now;
    d->rt_wall0 = wall;
    d->rt_cpu0 = cpu;
    d->rt_frames = d->rt_lost = d->rt_busy_ns = d->rt_skipped = 0;
}

static void *dsp_worker_thread(void *opaque)
{
    Dsp56300 *d = opaque;

    while (qatomic_read(&d->running)) {
        if (qatomic_read(&d->paused) || qatomic_read(&d->host_waiting)) {
            g_usleep(qatomic_read(&d->paused) ? 1000 : 0);
            continue;
        }

        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        qemu_mutex_lock(&d->lock);
        if (!qatomic_read(&d->running)) {
            qemu_mutex_unlock(&d->lock);
            break;
        }
        if (d->boot_state != BOOT_RUN || d->halted) {
            d->audio_last_ns = now;
            d->audio_frac = 0;
            qemu_mutex_unlock(&d->lock);
            g_usleep(500);
            continue;
        }

        uint64_t acc = (uint64_t)(now > d->audio_last_ns ?
                                  now - d->audio_last_ns : 0) *
                       DSP_AUDIO_RATE + d->audio_frac;
        unsigned frames = acc / 1000000000ULL;

        if (frames == 0) {
            qemu_mutex_unlock(&d->lock);
            g_usleep(100);
            continue;
        }
        if (frames > DSP_AUDIO_MAX) {
            d->rt_lost += frames - DSP_AUDIO_MAX;
            frames = DSP_AUDIO_MAX;
            acc = (uint64_t)frames * 1000000000ULL + (acc % 1000000000ULL);
        }

        int64_t wall0 = d->rtstat ? get_clock_realtime() : 0;
        unsigned chunk = frames < DSP_WORKER_CHUNK ? frames : DSP_WORKER_CHUNK;
        unsigned done_frames = 0;

        for (unsigned f = 0; f < chunk; f++) {
            if (qatomic_read(&d->host_waiting) || !qatomic_read(&d->running)) {
                break;
            }
            dsp_run_slot(d);
            dsp_run_slot(d);
            done_frames++;
        }
        if (done_frames == frames) {
            d->audio_last_ns = now;
            d->audio_frac = acc % 1000000000ULL;
        } else if (done_frames > 0) {
            uint64_t rem = acc - (uint64_t)done_frames * 1000000000ULL;

            d->audio_last_ns = now - (int64_t)(rem / DSP_AUDIO_RATE);
            d->audio_frac = rem % DSP_AUDIO_RATE;
        }
        if (done_frames > 0) {
            d->audio_tick++;
            dsp_debug_tick(d, now);
        }
        if (d->rtstat) {
            d->rt_frames += done_frames;
            dsp_rtstat(d, now, wall0, get_clock_realtime());
        }
        qemu_mutex_unlock(&d->lock);
    }
    return NULL;
}

static void dsp_vm_state_cb(void *opaque, bool running, RunState state)
{
    Dsp56300 *d = opaque;

    (void)state;
    qatomic_set(&d->paused, !running);
    if (!running && d->threaded) {
        /* Wait until the worker exits any in-flight slot before savevm. */
        qemu_mutex_lock(&d->lock);
        qemu_mutex_unlock(&d->lock);
    }
}

static int dsp_post_load(void *opaque, int version_id)
{
    Dsp56300 *d = opaque;

    (void)version_id;
    dsp_clear_icache(d);
    return 0;
}

static bool dsp_has_timer(void *opaque, int version_id)
{
    Dsp56300 *d = opaque;

    (void)version_id;
    return d->audio_timer != NULL;
}

/*
 * Version 2: ssi_rx grew from two FIFOs to four, which lengthens the span
 * saved first, so a version 1 snapshot (CDJ-850/350) is refused rather than
 * read at the wrong offsets. The name is shared by the boards; each board
 * is its own QEMU binary, so they never register it together.
 */
static const VMStateDescription vmstate_dsp56300 = {
    .name = "cdj-dsp56300",
    .version_id = 2,
    .minimum_version_id = 2,
    .post_load = dsp_post_load,
    .fields = (const VMStateField[]) {
        DSP_VMSTATE_SPAN(Dsp56300, a, ssi_rx),
        VMSTATE_TIMER_PTR_TEST(audio_timer, Dsp56300, dsp_has_timer),
        DSP_VMSTATE_SPAN(Dsp56300, audio_tick, shi_tx_logged),
        VMSTATE_BOOL(dspdreq_pin, Dsp56300),
        VMSTATE_UINT32(main_pfdr, Dsp56300),
        VMSTATE_UINT8_ARRAY(irq7_q, Dsp56300, 32),
        VMSTATE_UINT32(irq7_head, Dsp56300),
        VMSTATE_UINT32(irq7_tail, Dsp56300),
        VMSTATE_UINT32(irq7_count, Dsp56300),
        VMSTATE_UINT32_ARRAY(p, Dsp56300, DSP_PRAM_SIZE),
        VMSTATE_UINT32_ARRAY(x, Dsp56300, DSP_DRAM_SIZE),
        VMSTATE_UINT32_ARRAY(y, Dsp56300, DSP_DRAM_SIZE),
        VMSTATE_UINT32_ARRAY(x_io, Dsp56300, DSP_IO_SIZE),
        VMSTATE_UINT32_ARRAY(y_io, Dsp56300, DSP_IO_SIZE),
        VMSTATE_END_OF_LIST()
    }
};

static void dsp_exit_cb(Notifier *n, void *data)
{
    Dsp56300 *d = container_of(n, Dsp56300, exit);

    (void)data;
    qatomic_set(&d->running, false);
    qemu_thread_join(&d->thread);
}

static void dsp56300_reset(void *opaque)
{
    Dsp56300 *d = opaque;
    unsigned i;

    dsp_host_lock(d);
    if (d->threaded) {
        qemu_mutex_lock(&d->rx_lock);
    }
    memset(d->ssi_rx, 0, sizeof(d->ssi_rx));
    d->esai_rx_words = 0;
    if (d->threaded) {
        qemu_mutex_unlock(&d->rx_lock);
        qemu_mutex_lock(&d->irq_lock);
    }
    memset(d->irq7_q, 0, sizeof(d->irq7_q));
    d->irq7_head = d->irq7_tail = d->irq7_count = 0;
    if (d->threaded) {
        qemu_mutex_unlock(&d->irq_lock);
    }

    memset(&d->a, 0, offsetof(Dsp56300, ssi_rx) - offsetof(Dsp56300, a));
    d->audio_tick = 0;
    d->audio_last_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    d->audio_frac = 0;
    d->debug_next_ns = 0;
    d->left_sample = 0;
    d->have_left = false;
    d->tfs_slot = false;
    d->esai_tx_written = false;
    d->esai_tx_irq = false;
    d->esai_rx_pending = 0;
    d->unimp_logged = 0;
    d->esai_tx_words = 0;
    d->esai_tx_nonzero = 0;
    d->esai_tx_peak = 0;
    d->shi_last_tx = 0;
    d->shi_tx_logged = 0;
    qatomic_set(&d->main_pfdr, 0);

    memset(d->p, 0, sizeof(d->p));
    dsp_clear_icache(d);
    memset(d->x, 0, sizeof(d->x));
    memset(d->y, 0, sizeof(d->y));
    memset(d->x_io, 0, sizeof(d->x_io));
    memset(d->y_io, 0, sizeof(d->y_io));

    for (i = 0; i < 8; i++) {
        d->m[i] = DSP_MASK24;
    }
    d->sr = 0x0300u; /* I1:I0 = 3 at reset */
    d->omr = 0x05u;  /* Boot mode 5 (SHI slave SPI) */
    d->pc = DSP_BOOT_ROM;
    d->halted = true;
    d->boot_state = BOOT_COUNT;
    d->dspdreq_pin = dsp_get_dspdreq(d);

    if (d->audio_timer) {
        timer_mod(d->audio_timer, d->audio_last_ns + DSP_AUDIO_TICK_NS);
    }
    dsp_host_unlock(d);
}

/* For a board that resets the DSP (DSPRST) without a machine reset. */
void dsp56300_hw_reset(void)
{
    if (dsp) {
        dsp56300_reset(dsp);
    }
}
#endif

void dsp56300_shi_tx(uint8_t byte)
{
    Dsp56300 *d = dsp;
    uint32_t w;

    if (!d) {
        return;
    }
    dsp_host_lock(d);
    /* Finish instructions after a bootstrap GPIO edge before the next word. */
    dsp_run_cycles(d, 64);
    d->shi_acc = (d->shi_acc << 8) | byte;
    if (++d->shi_nbytes < 3) {
        dsp_host_unlock(d);
        return;
    }
    w = d->shi_acc & DSP_MASK24;
    d->shi_acc = 0;
    d->shi_nbytes = 0;

    if (d->boot_state != BOOT_RUN) {
        switch (d->boot_state) {
        case BOOT_COUNT:
            if (w > 0x10000u) {
                break;
            }
            d->boot_count = d->boot_left = w;
            d->boot_state = BOOT_ADDR;
            break;
        case BOOT_ADDR:
            d->boot_addr = d->boot_entry = w;
            if (d->boot_left == 0) {
                d->boot_state = BOOT_RUN;
                d->pc = d->boot_entry;
                d->halted = false;
                dsp_run_cycles(d, 200000);
            } else {
                d->boot_state = BOOT_DATA;
            }
            break;
        case BOOT_DATA:
            mem_write_p(d, d->boot_addr++, w);
            if (--d->boot_left == 0) {
                d->boot_segs++;
                if (dsp_trace_enabled(d)) {
                    info_report("%s: dsp56371 exec segment %u: %u words "
                                "@P:%06x (%" PRIu64 " ms)", dsp_label(d),
                                d->boot_segs, d->boot_count, d->boot_entry,
                                dsp_vms(d));
                }
                d->boot_state = BOOT_RUN;
                d->pc = d->boot_entry;
                d->halted = false;
                dsp_run_cycles(d, 200000);
            }
            break;
        default:
            break;
        }
        dsp_host_unlock(d);
        return;
    }

    if (d->debug_enabled) {
        /* Log transitions: MAIN repeats 2-word frames every few ms, so a
         * word differing from the one two positions back is a change. */
        static uint32_t shi_prev[2] = { 0xFFFFFFFFu, 0xFFFFFFFFu };
        static unsigned shi_pos;

        if (shi_prev[shi_pos & 1] != w) {
            info_report("%s: SHI RX 0x%06x (was 0x%06x, %" PRIu64
                        " ms)", dsp_label(d), w, shi_prev[shi_pos & 1],
                        dsp_vms(d));
            shi_prev[shi_pos & 1] = w;
        }
        shi_pos++;
    }
    fifo_push(&d->shi_rx, w);
    dsp_run_cycles(d, 4000);
    dsp_host_unlock(d);
}

uint8_t dsp56300_shi_rx(void)
{
    Dsp56300 *d = dsp;
    uint8_t b;

    if (!d) {
        return 0;
    }
    dsp_host_lock(d);
    if (d->shi_tx_bytes_left == 0) {
        if (!fifo_pop(&d->shi_tx, &d->shi_tx_word)) {
            dsp_host_unlock(d);
            return 0;
        }
        d->shi_tx_bytes_left = 3;
    }
    d->shi_tx_bytes_left--;
    b = (uint8_t)((d->shi_tx_word >> (d->shi_tx_bytes_left * 8)) & 0xFFu);
    dsp_host_unlock(d);
    return b;
}

void dsp56300_shi_cs(bool active)
{
    Dsp56300 *d = dsp;

    if (!d) {
        return;
    }
    if (!active) {
        dsp_host_lock(d);
        d->shi_nbytes = 0;
        d->shi_acc = 0;
        dsp_host_unlock(d);
    }
}

void dsp56300_set_pf(uint16_t pfdrh, uint16_t pfdrl)
{
    Dsp56300 *d = dsp;

    if (!d) {
        return;
    }
#ifdef DSP_TEST_COMMON
    d->main_pfdr = ((uint32_t)pfdrh << 16) | pfdrl;
#else
    qatomic_set(&d->main_pfdr, ((uint32_t)pfdrh << 16) | pfdrl);
#endif
}

void dsp56300_esai_rx_push_quad(uint8_t mask, uint32_t w0, uint32_t w1,
                                uint32_t w2, uint32_t w3)
{
    Dsp56300 *d = dsp;
    const uint32_t words[4] = { w0, w1, w2, w3 };

    mask &= 0x0Fu;
    if (!d || !mask) {
        return;
    }
#ifndef DSP_TEST_COMMON
    if (d->threaded) {
        qemu_mutex_lock(&d->rx_lock);
    }
#endif
    for (unsigned i = 0; i < 4; i++) {
        if (mask & (1u << i)) {
            d->esai_rx_words++;
            fifo_push(&d->ssi_rx[i], words[i]);
        }
    }
#ifndef DSP_TEST_COMMON
    if (d->threaded) {
        qemu_mutex_unlock(&d->rx_lock);
    }
#endif
}

void dsp56300_esai_rx_push_pair(bool has0, uint32_t w0, bool has1, uint32_t w1)
{
    dsp56300_esai_rx_push_quad((has0 ? 1u : 0u) | (has1 ? 2u : 0u),
                               w0, w1, 0, 0);
}

void dsp56300_esai_rx_push(unsigned ch, uint32_t word24)
{
    if (ch >= 4) {
        return;
    }
    dsp56300_esai_rx_push_quad((uint8_t)(1u << ch), word24, word24,
                               word24, word24);
}

unsigned dsp56300_esai_rx_count(unsigned ch)
{
    Dsp56300 *d = dsp;
    unsigned count;

    if (!d || ch >= 4) {
        return 0;
    }
#ifndef DSP_TEST_COMMON
    if (d->threaded) {
        qemu_mutex_lock(&d->rx_lock);
        count = d->ssi_rx[ch].count;
        qemu_mutex_unlock(&d->rx_lock);
        return count;
    }
#endif
    return d->ssi_rx[ch].count;
}

void dsp56300_init_ops(const Dsp56300BoardOps *ops)
{
    CdjHostAudioCfg audio_cfg = {
        .env = "CDJ_DSP_AUDIO",
        .voice = ops->voice ? ops->voice : "cdj-dsp-esai0",
        .label = "dsp56371",
        .source = "ESAI0",
        .rate = DSP_AUDIO_RATE,
    };
    Dsp56300 *d = g_new0(Dsp56300, 1);
    unsigned i;

    d->ops = *ops;
    for (i = 0; i < 8; i++) {
        d->m[i] = DSP_MASK24;
    }
    d->sr = 0x0300u; /* I1:I0 = 3 at reset */
    d->omr = 0x05u;  /* Boot mode 5 (SHI slave SPI) */
    d->pc = DSP_BOOT_ROM;
    d->halted = true;
    d->boot_state = BOOT_COUNT;
    d->dspdreq_pin = dsp_get_dspdreq(d);

    {
        const char *e = dsp_getenv("IPS");
        unsigned budget = ops->slot_budget ? ops->slot_budget : 1024;

        d->slot_budget = e && atoi(e) > 0 ? (unsigned)atoi(e) : budget;
    }
    {
        const char *e = dsp_getenv("IDLE_PC");

        d->idle_pc = e ? (uint32_t)strtoul(e, NULL, 0) : ops->default_idle_pc;
    }
    d->debug_enabled = dsp_getenv("DEBUG") != NULL;
    d->rtstat = getenv("CDJ_DSP_RTSTAT") != NULL;
    {
        const char *e = dsp_getenv("PLAY_PF");

        if (e) {
            d->play_pf_override = true;
            d->play_pf_bit = (unsigned)atoi(e);
        }
    }
    d->audio_sink = cdj_host_audio_open(&audio_cfg);
    d->audio_last_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    dsp = d;

#ifndef DSP_TEST_COMMON
    qemu_mutex_init(&d->lock);
    qemu_mutex_init(&d->rx_lock);
    qemu_mutex_init(&d->irq_lock);
    qemu_register_reset(dsp56300_reset, d);
    vmstate_register_any(NULL, &vmstate_dsp56300, d);
    d->threaded = !icount_enabled();
    if (d->threaded) {
        d->irq_bh = qemu_bh_new(dsp_irq_bh, d);
        d->running = true;
        d->paused = !runstate_is_running();
        d->vmstate = qemu_add_vm_change_state_handler(dsp_vm_state_cb, d);
        d->exit.notify = dsp_exit_cb;
        qemu_add_exit_notifier(&d->exit);
        qemu_thread_create(&d->thread, dsp_label(d), dsp_worker_thread, d,
                           QEMU_THREAD_JOINABLE);
        return;
    }
#endif
    d->audio_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dsp_audio_tick, d);
    timer_mod(d->audio_timer, d->audio_last_ns + DSP_AUDIO_TICK_NS);
}

double dsp56300_instructions(void)
{
    return dsp ? (double)qatomic_read(&dsp->slots) * dsp->slot_budget : 0;
}

bool dsp56300_running(void)
{
    return dsp && dsp->boot_state == BOOT_RUN;
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS1 Xilinx XC3S50 FPGA (IC106) at 0xC0000000.
 *
 * Bridges the Panel MCU (IC1100 PEG482A8) SPI link, audio FIFO, and servo DAC:
 *   +0x0000  FIFO control: 0x0001 reset audio FIFO, 0x0002 reset TX, 0x0004 RX
 *   +0x0002  Audio IRQ mask / status + direction flag (bit 2)
 *   +0x0004  Audio FIFO write (16/32-bit stereo PCM)
 *   +0x0006  Audio FIFO free space (capacity 0x7FF)
 *   +0x0008  Panel TX FIFO (16-bit writes, 57 words = 114 bytes per frame)
 *   +0x000A  Panel RX FIFO (16-bit reads, 10 words at boot / 12 words runtime)
 *   +0x000E  Audio IRQ W1C clear (bits 1:0)
 *   +0x0012  Audio/CD config/threshold
 *   +0x0014  Audio playhead tag input (block * 3 + subblock, 0..0x1C1F)
 *   +0x0016  CD servo XY DAC ((x << 8) | y)
 *   +0x0018  CD servo / spindle control
 *   +0x001A  Current audio playhead tag (block * 3 + subblock)
 *   +0x001C  Current audio playhead tag (block * 3 + subblock)
 *   +0x001E  FPGA version register (0x0100 = v1.00)
 */
#include "fpga.h"
#include "cdj_getenv.h"
#include "cdj_panelkeys.h"
#include "cdj_unimp_log.h"
#include "cdj_pnl_stateout.h"
#include "dsp56300.h"
#include "mcf5249.h"
#include "hw/core/qdev-properties.h"
#include "qapi/error.h"
#include "qemu/error-report.h"
#include "qemu/log.h"
#include "qemu/timer.h"

/*
 * The panel link's packets: MAIN reads rx_words 16-bit words from +0x000A and
 * writes tx_words to +0x0008. The CDJ-400's are 12 and 57; they are
 * properties of the device (the board takes them from -M) and these are the
 * most a board can set.
 */
#define FPGA_RX_WORDS        12
#define FPGA_TX_WORDS        57
#define FPGA_MAX_KEY_EVENTS  32
#define FPGA_TX_BYTES        (FPGA_TX_WORDS * 2)
#define FPGA_LIVE_PRESS_MAX  32
#define FPGA_HOLD_DEFAULT_MS 120
#define FPGA_REL_MIN_MS      25
#define FPGA_TEMPO_CENTRE    0x8000

#define FPGA_AUDIO_CAPACITY      0x7ff
#define FPGA_AUDIO_REFILL_SPACE  0x621
#define FPGA_AUDIO_RATE          44100
#define FPGA_AUDIO_IRQ_MASK      0x0001
#define FPGA_AUDIO_IRQ_REFILL    0x4000

typedef struct CDJ400KeyEvent {
    char name[16];
    int64_t start_ms;
    int64_t end_ms;
    uint16_t w6;
    uint16_t w7;
    uint16_t w8;
    uint8_t b18;
    bool active;
} CDJ400KeyEvent;

typedef struct CDJ400KeyDef {
    const char *name;
    uint16_t w6;
    uint16_t w7;
    uint16_t w8;
    uint8_t b18;
} CDJ400KeyDef;

static const CDJ400KeyDef cdj400_key_defs[] = {
    { "select",      0x0100, 0x0000, 0x0000, 0x00 },
    { "usb",         0x0000, 0x0001, 0x0000, 0x00 },
    { "cd",          0x0000, 0x0002, 0x0000, 0x00 },
    { "track_prev",  0x0000, 0x0004, 0x0000, 0x00 },
    { "track_next",  0x0000, 0x0008, 0x0000, 0x00 },
    { "search_fwd",  0x0000, 0x0010, 0x0000, 0x00 },
    { "search_rev",  0x0000, 0x0020, 0x0000, 0x00 },
    { "loop_div_left",  0x0000, 0x0100, 0x0000, 0x00 },
    { "loop_div_right", 0x0000, 0x0200, 0x0000, 0x00 },
    /* Old names, which were wrong, kept as aliases. */
    { "folder_prev", 0x0000, 0x0004, 0x0000, 0x00 },
    { "folder_next", 0x0000, 0x0008, 0x0000, 0x00 },
    { "reloop",      0x0000, 0x0400, 0x0000, 0x00 },
    { "loop_out",    0x0000, 0x0800, 0x0000, 0x00 },
    { "loop_in",     0x0000, 0x1000, 0x0000, 0x00 },
    { "play",        0x0000, 0x2000, 0x0000, 0x00 },
    { "cue",         0x0000, 0x4000, 0x0000, 0x00 },
    { "rev",         0x0000, 0x8000, 0x0000, 0x00 },
    { "call",        0x0000, 0x0000, 0x0001, 0x00 },
    { "memory",      0x0000, 0x0000, 0x0002, 0x00 },
    { "eject",       0x0000, 0x0000, 0x0004, 0x00 },
    { "back",        0x0000, 0x0000, 0x0008, 0x00 },
    { "hold",        0x0000, 0x0000, 0x0000, 0x01 },
    { "wah",         0x0000, 0x0000, 0x0000, 0x02 },
    { "roll",        0x0000, 0x0000, 0x0000, 0x04 },
    { "jet",         0x0000, 0x0000, 0x0000, 0x08 },
    { "text",        0x0000, 0x0000, 0x0000, 0x10 },
    { "time",        0x0000, 0x0000, 0x0000, 0x20 },
    { "jog_touch",  0x2000, 0x0000, 0x0000, 0x00 },
    { "mt",          0x0000, 0x0000, 0x0100, 0x00 },
    { "tempo",       0x0000, 0x0000, 0x0200, 0x00 },
    { "vinyl",       0x0000, 0x0000, 0x0400, 0x00 },
};

/* One press injected over CDJ_PANEL_KEYSOCK: pkt[off] |= mask. */
typedef struct CDJ400LivePress {
    uint8_t off;
    uint8_t mask;
    bool held;
    int64_t at_ms;
    int64_t dur_ms;
} CDJ400LivePress;

struct CDJ400FPGAState {
    SysBusDevice parent_obj;
    bool log_tx;                /* CDJ400_FPGA_LOG: print each new panel frame */
    uint32_t rx_words;          /* packet sizes of this deck's panel link */
    uint32_t tx_words;
    bool trace;                 /* CDJ400_FPGA_TRACE: print every access */
    bool last_write;            /* the access trace's previous line */
    hwaddr last_off;
    uint64_t last_val;
    uint64_t trace_seq;
    uint64_t trace_repeats;
    MemoryRegion iomem;
    DeviceState *soc;

    uint16_t ctrl;
    uint16_t rx_buf[FPGA_RX_WORDS];
    unsigned rx_idx;
    uint64_t rx_frames;

    CDJ400KeyEvent key_events[FPGA_MAX_KEY_EVENTS];
    unsigned num_key_events;

    int key_fd;
    CDJ400LivePress live_press[FPGA_LIVE_PRESS_MAX];
    unsigned live_press_n;
    uint8_t lvl[12];            /* RX pkt[0..11] analog words, big-endian */

    uint16_t tx_buf[64];
    uint16_t last_tx[FPGA_TX_WORDS];
    unsigned tx_idx;
    uint64_t tx_frames;

    uint16_t regs[32];
    uint32_t unimp_logs;

    QEMUTimer *audio_timer;
    uint32_t audio_fifo[FPGA_AUDIO_CAPACITY];
    uint16_t audio_tag_fifo[FPGA_AUDIO_CAPACITY];
    unsigned audio_head;
    unsigned audio_count;
    uint64_t audio_fraction;
    int64_t audio_last_ns;
    bool audio_half_full;
    uint16_t audio_half;
    uint16_t audio_status;
    uint16_t audio_write_tag;
    uint16_t audio_play_tag;
    uint64_t audio_frames_sent;

    /*
     * A loader carriage whose position sensor is a GPIO input: the drive word
     * at +0x18 moves it, and after car_ms the sensor changes. Writing car_fall
     * takes the input low, car_rise takes it high, anything else stops it.
     */
    QEMUTimer *car_timer;
    unsigned car_bit;           /* GPIO input bit, 64 = no carriage */
    unsigned car_ms;
    unsigned car_fall;
    unsigned car_rise;
    bool car_target;
};

static void fpga_audio_update_irq(CDJ400FPGAState *s)
{
    bool asserted = s->audio_status && !(s->regs[1] & FPGA_AUDIO_IRQ_MASK);

    mcf5249_soc_set_gpio2(s->soc, !asserted);
}

static void fpga_audio_reset_fifo(CDJ400FPGAState *s)
{
    s->audio_head = 0;
    s->audio_count = 0;
    s->audio_half_full = false;
    s->audio_status = 0;
    s->audio_write_tag = 0;
    s->audio_play_tag = 0;
    fpga_audio_update_irq(s);
}

static void fpga_audio_write(CDJ400FPGAState *s, uint16_t sample)
{
    unsigned tail;

    if (!s->audio_half_full) {
        s->audio_half = sample;
        s->audio_half_full = true;
        return;
    }

    s->audio_half_full = false;
    if (s->audio_count == FPGA_AUDIO_CAPACITY) {
        return;
    }
    tail = (s->audio_head + s->audio_count) % FPGA_AUDIO_CAPACITY;
    s->audio_fifo[tail] = ((uint32_t)s->audio_half << 16) | sample;
    s->audio_tag_fifo[tail] = s->audio_write_tag;
    s->audio_count++;
}

static void fpga_audio_tick(void *opaque)
{
    CDJ400FPGAState *s = opaque;
    const uint64_t pair_period = NANOSECONDS_PER_SECOND / 2;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    /*
     * IC105 (DSP56371) drives DSPDREQ low while its internal audio ring
     * needs frames from IC106 (FPGA), and holds it high when full or paused.
     */
    if (mcf5249_soc_get_dsp_dreq(s->soc)) {
        s->audio_last_ns = now;
        s->audio_fraction = 0;
    } else {
        uint64_t samples = (uint64_t)MAX(now - s->audio_last_ns, 0) *
                           FPGA_AUDIO_RATE + s->audio_fraction;
        unsigned rx_cnt = dsp56300_esai_rx_count(0);
        unsigned rx_space = rx_cnt < 96 ? 96 - rx_cnt : 0;
        unsigned pairs = MIN(samples / pair_period, s->audio_count / 2);

        pairs = MIN(pairs, rx_space);
        s->audio_last_ns = now;
        s->audio_fraction = samples % pair_period;

        /* Each ESAI transfer carries two consecutive stereo PCM frames. */
        for (unsigned i = 0; i < pairs; i++) {
            unsigned next = (s->audio_head + 1) % FPGA_AUDIO_CAPACITY;
            uint32_t first = s->audio_fifo[s->audio_head];
            uint32_t second = s->audio_fifo[next];

            s->audio_play_tag = s->audio_tag_fifo[next];
            s->audio_head = (next + 1) % FPGA_AUDIO_CAPACITY;
            dsp56300_esai_rx_push_quad(0x0f, (first >> 16) << 8,
                                       (first & 0xffff) << 8,
                                       (second >> 16) << 8,
                                       (second & 0xffff) << 8);
        }
        s->audio_count -= pairs * 2;
        s->audio_frames_sent += pairs * 2;
    }

    /* FPGADREQ requests a refill as space becomes available. */
    if (!(s->regs[1] & FPGA_AUDIO_IRQ_MASK) &&
        FPGA_AUDIO_CAPACITY - s->audio_count >= FPGA_AUDIO_REFILL_SPACE) {
        s->audio_status |= FPGA_AUDIO_IRQ_REFILL;
        fpga_audio_update_irq(s);
    }
    timer_mod(s->audio_timer, now + SCALE_MS);
}

static uint8_t panel_checksum(const uint8_t *buf, int len)
{
    uint16_t sum = 0;
    for (int i = 0; i < len; i++) {
        sum += buf[i];
        if (sum & 0xff00) {
            sum = (sum & 0xff) + 1;
        }
    }
    return sum & 0xff;
}

static bool parse_key_mask(const char *key, CDJ400KeyEvent *ev)
{
    unsigned long val;

    for (size_t i = 0; i < ARRAY_SIZE(cdj400_key_defs); i++) {
        if (strcmp(key, cdj400_key_defs[i].name) == 0) {
            ev->w6 = cdj400_key_defs[i].w6;
            ev->w7 = cdj400_key_defs[i].w7;
            ev->w8 = cdj400_key_defs[i].w8;
            ev->b18 = cdj400_key_defs[i].b18;
            return true;
        }
    }
    if (strncmp(key, "w6:", 3) == 0) {
        val = strtoul(key + 3, NULL, 0);
        ev->w6 = val & 0xffff;
        return true;
    }
    if (strncmp(key, "w7:", 3) == 0) {
        val = strtoul(key + 3, NULL, 0);
        ev->w7 = val & 0xffff;
        return true;
    }
    if (strncmp(key, "w8:", 3) == 0) {
        val = strtoul(key + 3, NULL, 0);
        ev->w8 = val & 0xffff;
        return true;
    }
    if (strncmp(key, "b18:", 4) == 0) {
        val = strtoul(key + 4, NULL, 0);
        ev->b18 = val & 0xff;
        return true;
    }
    return false;
}

static void fpga_parse_key_events(CDJ400FPGAState *s)
{
    const char *env = getenv("CDJ400_KEYS");
    const char *p;

    s->num_key_events = 0;
    if (!env || !*env) {
        return;
    }

    p = env;
    while (*p && s->num_key_events < FPGA_MAX_KEY_EVENTS) {
        const char *comma = strchr(p, ',');
        size_t len = comma ? (size_t)(comma - p) : strlen(p);
        char tok[64];
        char *at, *colon;
        int64_t start_ms, dur_ms;
        CDJ400KeyEvent ev = { 0 };

        if (len > 0 && len < sizeof(tok)) {
            memcpy(tok, p, len);
            tok[len] = '\0';
            at = strchr(tok, '@');
            if (at) {
                *at++ = '\0';
                colon = strchr(at, ':');
                if (colon) {
                    *colon++ = '\0';
                    dur_ms = strtoll(colon, NULL, 0);
                } else {
                    dur_ms = 200;
                }
                start_ms = strtoll(at, NULL, 0);
                if (dur_ms > 0 && parse_key_mask(tok, &ev)) {
                    snprintf(ev.name, sizeof(ev.name), "%s", tok);
                    ev.start_ms = start_ms;
                    ev.end_ms = start_ms + dur_ms;
                    ev.active = false;
                    s->key_events[s->num_key_events++] = ev;
                } else {
                    warn_report("cdj400.fpga: ignoring unknown/invalid key spec '%s'",
                                tok);
                }
            }
        }
        p = comma ? comma + 1 : p + len;
    }
}

static void fpga_eval_runtime_keys(CDJ400FPGAState *s, uint16_t *w6,
                                   uint16_t *w7, uint16_t *w8, uint8_t *b18)
{
    int64_t now_ms = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / SCALE_MS;

    for (unsigned i = 0; i < s->num_key_events; i++) {
        CDJ400KeyEvent *ev = &s->key_events[i];
        bool pressed = (now_ms >= ev->start_ms && now_ms < ev->end_ms);

        if (pressed != ev->active) {
            ev->active = pressed;
            info_report("cdj400.fpga: key %s %s at %" PRId64 "ms",
                        ev->name, pressed ? "pressed" : "released", now_ms);
        }
        if (pressed) {
            *w6 |= ev->w6;
            *w7 |= ev->w7;
            *w8 |= ev->w8;
            *b18 |= ev->b18;
        }
    }
}

static void fpga_live_prune(CDJ400FPGAState *s, int64_t now_ms)
{
    unsigned i, keep = 0;

    for (i = 0; i < s->live_press_n; i++) {
        const CDJ400LivePress *p = &s->live_press[i];

        if (p->held || now_ms < p->at_ms + p->dur_ms) {
            s->live_press[keep++] = *p;
        }
    }
    s->live_press_n = keep;
}

static void fpga_lvl_add16(CDJ400FPGAState *s, unsigned off, int delta)
{
    uint16_t v = ((uint16_t)s->lvl[off] << 8) | s->lvl[off + 1];

    v = (uint16_t)(v + delta);
    s->lvl[off] = v >> 8;
    s->lvl[off + 1] = v & 0xff;
}

/* <off>:<val>:<dur_ms>[:<op>], the wire format of cdj_panelkeys.h. */
static void fpga_feed_key(CDJ400FPGAState *s, const char *msg, int64_t now_ms)
{
    char op[16] = "or";
    unsigned off, dur;
    int val;

    if (!msg || sscanf(msg, "%i:%i:%u:%15s", &off, &val, &dur, op) < 3) {
        return;
    }
    if (!strcmp(op, "rot")) {
        if (off == 2 || off == 3) {
            fpga_lvl_add16(s, 2, val);
        } else if (off == 8 || off == 9) {
            fpga_lvl_add16(s, 8, val);
        }
        return;
    }
    if (!strcmp(op, "lvl")) {
        if (off >= 2 && off <= 11) {
            s->lvl[off] = (uint8_t)val;
        }
        return;
    }
    if (off < 12 || off > 18) {
        return;
    }
    if (!strcmp(op, "rel")) {
        for (unsigned i = 0; i < s->live_press_n; i++) {
            CDJ400LivePress *p = &s->live_press[i];

            if (p->held && p->off == off && p->mask == (uint8_t)val) {
                int64_t held = MAX(now_ms - p->at_ms, 0);

                p->held = false;
                p->dur_ms = MAX(held, FPGA_REL_MIN_MS);
            }
        }
        return;
    }
    fpga_live_prune(s, now_ms);
    if (s->live_press_n < FPGA_LIVE_PRESS_MAX) {
        s->live_press[s->live_press_n++] = (CDJ400LivePress) {
            .off = off,
            .mask = (uint8_t)val,
            .held = !strcmp(op, "hold"),
            .at_ms = now_ms,
            .dur_ms = dur ? dur : FPGA_HOLD_DEFAULT_MS,
        };
    }
}

static void fpga_drain_keys(CDJ400FPGAState *s, int64_t now_ms)
{
    char msg[64];
    ssize_t n;

    if (s->key_fd < 0) {
        return;
    }
    while ((n = recv(s->key_fd, msg, sizeof(msg) - 1, 0)) > 0) {
        msg[n] = '\0';
        fpga_feed_key(s, msg, now_ms);
    }
}

static void fpga_build_rx_packet(CDJ400FPGAState *s)
{
    uint8_t pkt[FPGA_RX_WORDS * 2] = { 0 };
    uint16_t w6 = 0;
    uint16_t w7 = 0;
    uint16_t w8 = 0;
    uint8_t b18 = 0;

    /* Display MCU version v1.00 */
    pkt[0] = 0x01;
    pkt[1] = 0x00;

    memcpy(pkt + 2, s->lvl + 2, 10);

    if (s->rx_frames > 0) {
        int64_t now_ms = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / SCALE_MS;

        fpga_eval_runtime_keys(s, &w6, &w7, &w8, &b18);
        fpga_drain_keys(s, now_ms);
        fpga_live_prune(s, now_ms);
    }

    pkt[12] = w6 >> 8;
    pkt[13] = w6 & 0xff;
    pkt[14] = w7 >> 8;
    pkt[15] = w7 & 0xff;
    pkt[16] = w8 >> 8;
    pkt[17] = w8 & 0xff;
    pkt[18] = b18;
    for (unsigned i = 0; i < s->live_press_n; i++) {
        pkt[s->live_press[i].off] |= s->live_press[i].mask;
    }
    pkt[19] = panel_checksum(pkt, 19);

    /* Runtime RX trailer checked in panel_rx_4a000 */
    pkt[20] = 0xf1;
    pkt[21] = 0x64;
    pkt[22] = 0x76;
    pkt[23] = 0x00;

    for (int i = 0; i < s->rx_words; i++) {
        s->rx_buf[i] = ((uint16_t)pkt[i * 2] << 8) | pkt[i * 2 + 1];
    }
    s->rx_idx = 0;
    s->rx_frames++;
}

static void fpga_tx_bytes(const CDJ400FPGAState *s, uint8_t *bytes)
{
    for (int i = 0; i < s->tx_words; i++) {
        bytes[i * 2] = (s->tx_buf[i] >> 8) & 0xff;
        bytes[i * 2 + 1] = s->tx_buf[i] & 0xff;
    }
}

static void fpga_log_tx_frame(CDJ400FPGAState *s)
{
    char ascii[128];
    char hex[FPGA_TX_BYTES * 3 + 1];
    int n = 0;
    uint8_t bytes[FPGA_TX_BYTES];
    int len = s->tx_words * 2;

    fpga_tx_bytes(s, bytes);

    for (int i = 0; i < len && n < (int)sizeof(ascii) - 1; i++) {
        uint8_t c = bytes[i];
        ascii[n++] = (c >= 0x20 && c < 0x7f) ? (char)c : '.';
    }
    ascii[n] = '\0';

    for (int i = 0; i < len; i++) {
        snprintf(hex + i * 3, 4, " %02x", bytes[i]);
    }
    info_report("cdj400.fpga: tx_frame #%" PRIu64 " ascii=\"%s\" hex:%s",
                s->tx_frames, ascii, hex);
}

/*
 * The access trace: one line per access in the order the firmware makes them,
 * a run of the same access (a status poll) folded into one line and a count.
 */
static void fpga_trace(CDJ400FPGAState *s, bool write, hwaddr off,
                       unsigned size, uint64_t val)
{
    if (s->trace_seq && s->last_write == write && s->last_off == off &&
        s->last_val == val) {
        s->trace_repeats++;
        return;
    }
    if (s->trace_repeats) {
        info_report("cdj400.fpga: ... repeated %" PRIu64 " more",
                    s->trace_repeats);
        s->trace_repeats = 0;
    }
    s->trace_seq++;
    s->last_write = write;
    s->last_off = off;
    s->last_val = val;
    info_report("cdj400.fpga: #%" PRIu64 " %c +0x%04" HWADDR_PRIx
                " size=%u val=0x%" PRIx64,
                s->trace_seq, write ? 'W' : 'R', off, size, val);
}

static uint64_t fpga_read_reg(CDJ400FPGAState *s, hwaddr off, unsigned size)
{
    switch (off) {
    case 0x0000:
        return s->ctrl;
    case 0x0002:
        return s->regs[1] | s->audio_status;
    case 0x0006:
        return FPGA_AUDIO_CAPACITY - s->audio_count;
    case 0x000a:
        if (s->rx_idx < s->rx_words) {
            return s->rx_buf[s->rx_idx++];
        }
        return 0;
    case 0x0012:
    case 0x0016:
    case 0x0018:
        return s->regs[off >> 1];
    case 0x0014:
        return s->audio_write_tag;
    case 0x001a:
    case 0x001c:
        return s->audio_play_tag;
    case 0x001e:
        return 0x0100; /* FPGA v1.00 */
    default:
        cdj_log_unimp("cdj400.fpga", &s->unimp_logs, 64, false, off, 0, size);
        if (off < 0x40) {
            return s->regs[off >> 1];
        }
        return 0;
    }
}

static uint64_t cdj400_fpga_read(void *opaque, hwaddr off, unsigned size)
{
    CDJ400FPGAState *s = opaque;
    uint64_t val = fpga_read_reg(s, off, size);

    if (s->trace) {
        fpga_trace(s, false, off, size, val);
    }
    return val;
}

static void fpga_carriage_arrive(void *opaque)
{
    CDJ400FPGAState *s = opaque;

    mcf5249_soc_set_gpio_input(s->soc, s->car_bit, s->car_target);
}

static void fpga_carriage_drive(CDJ400FPGAState *s, uint16_t word)
{
    if (s->car_bit >= 64) {
        return;
    }
    if (word == s->car_fall || word == s->car_rise) {
        s->car_target = word == s->car_rise;
        timer_mod(s->car_timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) +
                  s->car_ms);
    } else {
        timer_del(s->car_timer);
    }
}

static void fpga_write_reg(CDJ400FPGAState *s, hwaddr off, uint64_t val,
                           unsigned size)
{
    switch (off) {
    case 0x0000:
        s->ctrl = val & 0xffff;
        if (val & 0x0001) {
            fpga_audio_reset_fifo(s);
        }
        if (val & 0x0004) {
            fpga_build_rx_packet(s);
        }
        if (val & 0x0002) {
            s->tx_idx = 0;
        }
        break;
    case 0x0002:
        s->regs[1] = val & 0x3fff;
        fpga_audio_update_irq(s);
        break;
    case 0x0004:
        if (size == 4) {
            fpga_audio_write(s, val >> 16);
        }
        if (size == 2 || size == 4) {
            fpga_audio_write(s, val);
        }
        break;
    case 0x0008:
        if (s->tx_idx < ARRAY_SIZE(s->tx_buf)) {
            s->tx_buf[s->tx_idx++] = val & 0xffff;
            if (s->tx_idx == s->tx_words) {
                uint8_t frame[FPGA_TX_BYTES];

                s->tx_frames++;
                fpga_tx_bytes(s, frame);
                cdj_pnl_stateout(frame, sizeof(frame));
                if (s->tx_frames == 1 ||
                    memcmp(s->last_tx, s->tx_buf, sizeof(s->last_tx)) != 0) {
                    memcpy(s->last_tx, s->tx_buf, sizeof(s->last_tx));
                    if (s->log_tx) {
                        fpga_log_tx_frame(s);
                    }
                }
            }
        }
        break;
    case 0x000e:
        s->audio_status &= ~((val & 3) << 14);
        fpga_audio_update_irq(s);
        break;
    case 0x0018:
        s->regs[off >> 1] = val & 0xffff;
        fpga_carriage_drive(s, val & 0xffff);
        break;
    case 0x0012:
    case 0x0016:
        s->regs[off >> 1] = val & 0xffff;
        break;
    case 0x0014:
        s->audio_write_tag = val & 0xffff;
        s->regs[off >> 1] = s->audio_write_tag;
        break;
    default:
        if (off < 0x40) {
            s->regs[off >> 1] = val & 0xffff;
        }
        cdj_log_unimp("cdj400.fpga", &s->unimp_logs, 64, true, off, val, size);
        break;
    }
}

static void cdj400_fpga_write(void *opaque, hwaddr off, uint64_t val,
                              unsigned size)
{
    CDJ400FPGAState *s = opaque;

    if (s->trace) {
        fpga_trace(s, true, off, size, val);
    }
    fpga_write_reg(s, off, val, size);
}

static const MemoryRegionOps cdj400_fpga_ops = {
    .read = cdj400_fpga_read,
    .write = cdj400_fpga_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static void cdj400_fpga_reset(DeviceState *dev)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);

    s->ctrl = 0;
    s->rx_idx = 0;
    s->rx_frames = 0;
    s->tx_idx = 0;
    s->tx_frames = 0;
    s->unimp_logs = 0;
    memset(s->rx_buf, 0, sizeof(s->rx_buf));
    memset(s->tx_buf, 0, sizeof(s->tx_buf));
    memset(s->last_tx, 0, sizeof(s->last_tx));
    memset(s->regs, 0, sizeof(s->regs));
    memset(s->audio_tag_fifo, 0, sizeof(s->audio_tag_fifo));
    memset(s->lvl, 0, sizeof(s->lvl));
    s->live_press_n = 0;
    /* w2 wiper and w3 centre reference: tempo 0.00 % (w3 == 0 blanks it). */
    s->lvl[4] = s->lvl[6] = FPGA_TEMPO_CENTRE >> 8;
    s->regs[1] = FPGA_AUDIO_IRQ_MASK;
    s->audio_fraction = 0;
    s->audio_last_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    s->audio_frames_sent = 0;
    fpga_audio_reset_fifo(s);
    fpga_parse_key_events(s);
    timer_mod(s->audio_timer, s->audio_last_ns + SCALE_MS);
}

static void cdj400_fpga_realize(DeviceState *dev, Error **errp)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);

    if (s->rx_words > FPGA_RX_WORDS || s->tx_words > FPGA_TX_WORDS) {
        error_setg(errp, "cdj400.fpga: at most %d RX and %d TX words",
                   FPGA_RX_WORDS, FPGA_TX_WORDS);
        return;
    }
    memory_region_init_io(&s->iomem, OBJECT(s), &cdj400_fpga_ops, s,
                          "cdj400.fpga", CDJ400_FPGA_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    s->log_tx = getenv("CDJ400_FPGA_LOG") != NULL;
    s->trace = getenv("CDJ400_FPGA_TRACE") != NULL;
    s->key_fd = cdj_panelkey_bind(getenv(CDJ_PANELKEY_ENV));
    s->audio_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, fpga_audio_tick, s);
    s->car_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, fpga_carriage_arrive, s);
}

static const Property cdj400_fpga_props[] = {
    DEFINE_PROP_UINT32("rx-words", CDJ400FPGAState, rx_words, FPGA_RX_WORDS),
    DEFINE_PROP_UINT32("tx-words", CDJ400FPGAState, tx_words, FPGA_TX_WORDS),
    DEFINE_PROP_UINT32("carriage-bit", CDJ400FPGAState, car_bit, 64),
    DEFINE_PROP_UINT32("carriage-ms", CDJ400FPGAState, car_ms, 0),
    DEFINE_PROP_UINT32("carriage-fall", CDJ400FPGAState, car_fall, 0),
    DEFINE_PROP_UINT32("carriage-rise", CDJ400FPGAState, car_rise, 0),
};

static void cdj400_fpga_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    device_class_set_props(dc, cdj400_fpga_props);
    dc->realize = cdj400_fpga_realize;
    device_class_set_legacy_reset(dc, cdj400_fpga_reset);
}

static const TypeInfo cdj400_fpga_info = {
    .name = TYPE_CDJ400_FPGA,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CDJ400FPGAState),
    .class_init = cdj400_fpga_class_init,
};

static void cdj400_fpga_register_types(void)
{
    type_register_static(&cdj400_fpga_info);
}

type_init(cdj400_fpga_register_types)

DeviceState *cdj400_fpga_init(MemoryRegion *sysmem, DeviceState *soc,
                              hwaddr base, unsigned rx_words,
                              unsigned tx_words, const CDJ400Carriage *car)
{
    DeviceState *dev = qdev_new(TYPE_CDJ400_FPGA);
    SysBusDevice *s = SYS_BUS_DEVICE(dev);

    qdev_prop_set_uint32(dev, "rx-words", rx_words);
    qdev_prop_set_uint32(dev, "tx-words", tx_words);
    qdev_prop_set_uint32(dev, "carriage-bit", car->bit);
    qdev_prop_set_uint32(dev, "carriage-ms", car->ms);
    qdev_prop_set_uint32(dev, "carriage-fall", car->fall);
    qdev_prop_set_uint32(dev, "carriage-rise", car->rise);
    CDJ400_FPGA(dev)->soc = soc;
    sysbus_realize_and_unref(s, &error_fatal);
    memory_region_add_subregion(sysmem, base,
                                sysbus_mmio_get_region(s, 0));
    return dev;
}

void cdj400_fpga_exit_report(DeviceState *dev)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);
    info_report("cdj400.fpga: rx_frames=%" PRIu64 " tx_frames=%" PRIu64
                " audio_frames=%" PRIu64 " unimp_logs=%u",
                s->rx_frames, s->tx_frames, s->audio_frames_sent, s->unimp_logs);
}

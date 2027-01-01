/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * alsa: the player's audio on the virtual machine. Row args:
 *
 *   pcm=<name>         the player's output PCM, a null PCM (alsa-lib's own
 *                      "null", or one in the overlay's asound.conf)
 *   tap=<pcm>          channels 0-1 of every write to it are copied to this
 *                      PCM, opened in the same sample format with 100 ms of
 *                      buffer
 *   mix=[<o>:]<c>,...  optional: the stereo pairs starting at channel c of
 *                      output o are summed into the tap instead, clipped at
 *                      full scale, for a player that writes each deck to its
 *                      own pair or its own PCM for a hardware mixer. Output o
 *                      is the o-th PCM named pcm= that the player writes to,
 *                      0 when left out. <c>/<d> is a pair whose right side
 *                      is channel d and not c+1. Pairs past the first
 *                      output's channels are left out, so a 2-channel output
 *                      on the same row is copied as without it
 *   fader=<level>,...  optional: a gain on each mix= pair in turn (on channels
 *                      0-1 without mix=), from a 10-bit control in a sub-MCU
 *                      frame, for a player whose hardware mixer applies its
 *                      channel faders after it: 1023 is unity, 0 silence
 *   master=<level>     optional: a gain on the whole tap, on the faders' law
 *   eq=<hi>/<mid>/<low>,...  optional: a 3-band EQ on each mix= pair in turn,
 *                      before its fader, each band a <level>: 512 is flat,
 *                      1023 +6 dB, 0 -26 dB (a high shelf full by 13 kHz, a
 *                      peak at 1 kHz, a low shelf full by 70 Hz)
 *   xfader=<level>:<side>,...  optional: the crossfader, and each mix= pair's
 *                      side of it in turn: A (left), B (right) or T (through,
 *                      also for a pair left out). A side is at unity from its
 *                      own end to the centre and closes towards the far end
 *                      on the faders' law
 *   trim=<level>,...   optional: a gain on each mix= pair in turn, unity at
 *                      512, +9 dB at 1023 and the faders' law below the centre
 *   color=<level>,...  optional: each mix= pair's COLOR knob, for the SOUND
 *                      COLOR FX after its EQ
 *   color_fx=<unit>:<byte>:<mask>:<bit>  optional: the SOUND COLOR FX
 *                      buttons, the bits of mask in that byte of the unit's
 *                      frame. A press selects its effect and a second press
 *                      releases it; bit is FILTER, the one effect played: a
 *                      low-pass left of the COLOR knob's centre, a high-pass
 *                      right of it
 *   color_parameter=<level>  optional: the FILTER's resonance, Q 0.7 at 0 to
 *                      4 at 1023 (1.5 without it)
 *                      fader= to color_parameter= are an imitation, a
 *                      stop-gap: on the unit the mixer's DSP program computes
 *                      them, and they go once that program runs here. A player
 *                      that mixes in its own software reads its knobs from
 *                      the panel frames and needs none of them.
 *   min_period=<n>     optional: period size requests below n frames are
 *                      raised to n
 *   rate=<Hz>          optional: the rate every rate request is set to
 *   card=<id>[,<id>]   optional: the player opens its own sound cards by name,
 *                      hw:<id>,<device>; every device of them is opened as pcm=
 *                      instead, with the access the player asks for made
 *                      interleaved (it asks for non-interleaved and moves
 *                      interleaved buffers, which its card's driver lets
 *                      through), and the card's control device lists the card
 *                      (a numeric id no real card has is added to the scan,
 *                      with one device) and answers the PCM info query asked
 *                      before each open; a mixer
 *                      control element read or written on it is not found
 *   hw_as=<id>:<pcm>:<n>[,...]  optional: the player's hw:<id>[,<device>] of a
 *                      card the VM numbers the same (its own sound card is
 *                      card 0) is opened as <pcm>, held to n channels: the
 *                      player reads that card's capture before its first
 *                      callback, and the VM's card has no host input, so
 *                      the read fails and the player drops its whole device
 *   link=1             optional: two PCMs opened for card= or hw_as= link as
 *                      one card's devices do (snd_pcm_link succeeds; on null
 *                      PCMs it is not implemented, and a player that checks
 *                      it drops its device)
 *   max_channels=<n>   optional: the most channels the player is told a PCM
 *                      has (a null PCM has no limit, and the player sizes its
 *                      channel lists by it)
 *   dsp=<port>         optional: the mixer's own DSP program mixes instead,
 *                      in an emulator on the host at the far end of this
 *                      virtio-serial port: the mix= pairs go there as they
 *                      are, each in its own place by its position in mix=,
 *                      whichever output it is on (up to four, 8 little-endian
 *                      32-bit samples a frame, full scale), and the tap plays
 *                      the main out it sends back (2 such samples a frame,
 *                      then 2 more for each headphones= or booth= that is
 *                      dsp and plays, in their order, and 2 for
 *                      capture=dsp).
 *                      The model's pcmin= (players/<id>/model.conf) names the DSP
 *                      lanes those places reach. fader= to
 *                      color_parameter= and vu= are left out then. Without
 *                      the port the row mixes as above
 *
 *   headphones=, booth=  optional: the player's other outputs, each on a
 *                      sound card of its own when it is asked for: alsa_side.c
 *   capture=dsp        optional: what the player reads from its card:
 *                      alsa_capture.c
 *
 * A <level> is <unit>:<top>:<low>:<shift>, read live from the frame the
 * framelink row of that unit serves: (byte top << 2) | (byte low >> shift & 3).
 * While no link of the unit is open the gain is unity, so a single-deck player
 * on the same row is copied byte for byte.
 *
 * What the card or the DSP's port does not take at once waits, and the outputs
 * play a little faster until nothing does: alsa_queue.c.
 *
 * Writes are paced to wall-clock time at the configured rate, because the
 * null PCM takes audio as fast as it comes and the player's transport clock
 * follows its audio device. Only the first PCM named pcm= that the player
 * writes to is paced, and without mix= only it is tapped: a player that
 * writes each period to two outputs in turn would otherwise run at half
 * speed.
 *
 * The hw_params calls are looked up at ALSA_0.9.0rc4, the version the
 * players link: the unversioned name can bind libasound's older by-value
 * ALSA_0.9 functions, which take and return the value instead of a pointer.
 *
 * Without an alsa row every call goes straight to libasound.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "alsa_capture.h"
#include "alsa_queue.h"
#include "alsa_side.h"

#define HW_PARAMS_VERSION "ALSA_0.9.0rc4"
#define ACCESS_RW_INTERLEAVED 3
#define ACCESS_RW_NONINTERLEAVED 4
#define PCM_NONBLOCK 1
#define FORMAT_S16_LE 2
#define FORMAT_S24_LE 6
#define FORMAT_S32_LE 10
#define FORMAT_FLOAT_LE 14
#define TAP_SAMPLE_MAX 8
#define TAP_CHUNK 1024
#define TAP_STALL 0.3
#define TAP_PAIRS_MAX 8
#define TAP_OUTPUTS_MAX 4
#define TAP_HELD 8192

static void *hw_params_fn(const char *sym)
{
    return dlvsym(RTLD_DEFAULT, sym, HW_PARAMS_VERSION);
}

static const StandinRow *alsa_row(void)
{
    static const StandinRow *row;
    static int looked;

    if (!looked) {
        row = standin_row("alsa");
        looked = 1;
    }
    return row;
}

static unsigned pcm_rate = 44100;

int snd_pcm_hw_params_set_rate_near(void *pcm, void *params, unsigned *val, int *dir)
{
    static int (*real)(void *, void *, unsigned *, int *);
    const StandinRow *row = alsa_row();
    unsigned long forced = row ? standin_arg_ul(row, "rate", 0) : 0;
    int ret;

    if (!real) {
        real = dlvsym(RTLD_NEXT, "snd_pcm_hw_params_set_rate_near", HW_PARAMS_VERSION);
    }
    if (forced && val && *val != forced) {
        standin_log("standin rate %u set to %lu\n", *val, forced);
        *val = forced;
    }
    ret = real(pcm, params, val, dir);
    if (row && ret == 0 && val && *val) {
        pcm_rate = *val;
        standin_log("standin rate %u Hz\n", pcm_rate);
    }
    return ret;
}

int snd_pcm_hw_params_set_period_size_near(void *pcm, void *params, unsigned long *val, int *dir)
{
    static int (*real)(void *, void *, unsigned long *, int *);
    const StandinRow *row = alsa_row();
    unsigned long min = row ? standin_arg_ul(row, "min_period", 0) : 0;

    if (!real) {
        real = dlvsym(RTLD_NEXT, "snd_pcm_hw_params_set_period_size_near", HW_PARAMS_VERSION);
    }
    if (val && *val < min) {
        standin_log("standin period %lu raised to %lu\n", *val, min);
        *val = min;
    }
    return real(pcm, params, val, dir);
}

static double now(void)
{
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

static void pace(long frames)
{
    static double start, report, slept;
    static uint64_t total;
    static unsigned long calls, written;
    double t = now(), due;

    if (frames <= 0) {
        return;
    }
    /* Start over after a stall so a late writer is not made to catch up. */
    if (!start || t - (start + (double)total / pcm_rate) > 0.5) {
        start = t;
        total = 0;
    }
    total += frames;
    due = start + (double)total / pcm_rate;
    if (due > t) {
        usleep((useconds_t)((due - t) * 1e6));
        slept += due - t;
    }
    calls++;
    written += frames;
    if (t - report >= 10) {
        if (report) {
            standin_log("standin pcm %u Hz: %.2f s audio in %.2f s, slept %.2f s, %lu writes\n",
                        pcm_rate, (double)written / pcm_rate, t - report, slept, calls);
        }
        report = t;
        written = 0;
        slept = 0;
        calls = 0;
    }
}

/* Every PCM named pcm= that the player writes to, in the order of its first write. */
static void *outputs[TAP_OUTPUTS_MAX];
static unsigned output_channels[TAP_OUTPUTS_MAX];

static int output_index(const StandinRow *row, void *pcm)
{
    static const char *(*name)(void *);
    char out[64];
    int i;

    for (i = 0; i < TAP_OUTPUTS_MAX && outputs[i]; i++) {
        if (outputs[i] == pcm) {
            return i;
        }
    }
    if (!name) {
        name = dlsym(RTLD_DEFAULT, "snd_pcm_name");
    }
    if (i == TAP_OUTPUTS_MAX || !standin_arg(row, "pcm", out, sizeof(out)) || strcmp(name(pcm), out)) {
        return -1;
    }
    outputs[i] = pcm;
    return i;
}

int standin_pcm_layout(void *pcm, unsigned *channels)
{
    int (*params_malloc)(void **) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_malloc");
    void (*params_free)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_free");
    int (*params_current)(void *, void *) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_current");
    int (*get_format)(void *, int *) = hw_params_fn("snd_pcm_hw_params_get_format");
    int (*get_channels)(void *, unsigned *) = hw_params_fn("snd_pcm_hw_params_get_channels");
    void *params;
    int format = -1;

    if (params_malloc(&params) == 0) {
        params_current(pcm, params);
        get_format(params, &format);
        get_channels(params, channels);
        params_free(params);
    }
    return format;
}

static long (*tap_writei)(void *, const void *, unsigned long);
static void *tap_pcm;
static int tap_off, tap_format, tap_width, tap_put_width;
static unsigned tap_bytes;

/* dsp=: the port, and the main out's bytes read but not yet a whole frame. */
#define DSP_DECKS 4
#define DSP_FRAME (2 * DSP_DECKS * sizeof(int32_t))
static int dsp_fd = -1;
static uint8_t dsp_in[(4 + 2 * STANDIN_SIDES_MAX) * sizeof(int32_t) * TAP_CHUNK];
static size_t dsp_have, dsp_back;       /* and the bytes of a frame that comes back */
static size_t dsp_capture;      /* where in it the captured pair is, 0 without one */
static int dsp_answers;
static long dsp_ahead;          /* frames taken from it over those sent to it */
static Queue dsp_queue = { "to the mixer's DSP", 500, DSP_FRAME };

/* The tap's frames its card has not taken: half a second of them, after which the player itself gives up catching up
 * (pace), and what comes while a card that stopped is found out and restarted (TAP_STALL). tap_waits is 0 for a sample
 * format they cannot be played faster in. */
static Queue tap_queue = { "tap", 1000 };
static CatchUp tap_catch;
static int tap_waits;

typedef struct {
    int unit, top, low, shift;
} TapLevel;

/* One EQ band: its control, the reading its coefficients were made for, and
 * per side the biquad's last two inputs and outputs. */
typedef struct {
    TapLevel level;
    int read;
    double b0, b1, b2, a1, a2;
    double z[2][4];
} TapBand;

enum { EQ_HI, EQ_MID, EQ_LOW, EQ_BANDS };

/* The row's mix= pairs: [<output>:]<left>[/<right>]; channels 0-1 of the first output without it. */
static struct {
    unsigned output, channel[2];
    TapLevel fader, trim;
    TapBand eq[EQ_BANDS], color;
    char side;
    double gain;
} tap_pair[TAP_PAIRS_MAX] = { { .channel = { 0, 1 }, .fader.unit = -1, .trim.unit = -1,
                                .eq = { { .level.unit = -1 }, { .level.unit = -1 }, { .level.unit = -1 } },
                                .color.level.unit = -1, .gain = 1 } };
static unsigned tap_pairs = 1;
static TapLevel tap_master = { .unit = -1 }, tap_xfader = { .unit = -1 }, tap_color_parameter = { .unit = -1 };
static double tap_master_gain = 1;

/* The SOUND COLOR FX buttons, the last state of their byte, and the selected one's bit (-1 for none). */
static struct {
    int unit, at, mask, filter, held, selected;
} tap_color_fx = { .unit = -1, .selected = -1 };

/* Each pair's samples of the block being tapped, after its EQ and gain:
 * [frame][pair][side]. */
static double *pair_block;
static long pair_block_frames;

/* The level meters: a deck number to publish each output-0 pair's post-fader
 * level under, and one for the summed master. vu=<tag>:<deck,...>:<master>. */
static char vu_tag[16];
static int vu_pair_deck[TAP_PAIRS_MAX];
static int vu_master_deck = -1;

static TapLevel level_parse(const char *s)
{
    TapLevel l = { .unit = -1 };

    if (sscanf(s, "%i:%i:%i:%i", &l.unit, &l.top, &l.low, &l.shift) != 4) {
        l.unit = -1;
    }
    return l;
}

/* A level's reading, or -1 while its unit's link is not open. */
static int level_read(const TapLevel *l)
{
    int top = l->unit < 0 ? -1 : standin_frame_byte(l->unit, l->top);
    int low = top < 0 ? -1 : standin_frame_byte(l->unit, l->low);

    return low < 0 ? -1 : top << 2 | (low >> l->shift & 3);
}

/* A fader's gain from its travel in steps of 1023: the square law below. */
static double travel_gain(int d)
{
    return d < 4 ? 0 : (d / 1023.0) * (d / 1023.0);
}

/* A crossfader side's gain: unity from its own end to the centre, then the
 * faders' law over the far half. */
static double side_gain(char side, int v)
{
    int d = side == 'A' ? 1023 - v : v;

    if (v < 0 || (side != 'A' && side != 'B')) {
        return 1;
    }
    return d >= 511 ? 1 : d < 4 ? 0 : travel_gain(2 * d);
}

/*
 * An EQ band's coefficients for reading v: the cookbook shelves (slope 1) and
 * peak (Q 0.7). The corners put the full cut or boost at 13 kHz and 70 Hz, the
 * frequencies the mixers' EQ ranges are given at, with under 1 dB of it at
 * 1 kHz; 0 dB is an exact pass-through.
 */
static void band_set(TapBand *b, int band, int v)
{
    static const double corner[EQ_BANDS] = { 4000, 1000, 250 };
    double db = v < 0 ? 0 : v >= 512 ? 6.0 * (v - 512) / 511 : -26.0 * (512 - v) / 512;
    double a = pow(10, db / 40), w = 2 * M_PI * corner[band] / pcm_rate, c = cos(w), s = sin(w), a0;

    b->read = v;
    if (band == EQ_MID) {
        double al = s / (2 * 0.7);

        a0 = 1 + al / a;
        b->b0 = (1 + al * a) / a0;
        b->b1 = b->a1 = -2 * c / a0;
        b->b2 = (1 - al * a) / a0;
        b->a2 = (1 - al / a) / a0;
        return;
    }
    double k = sqrt(2 * a) * s, h = band == EQ_HI ? 1 : -1;

    a0 = (a + 1) - h * (a - 1) * c + k;
    b->b0 = a * ((a + 1) + h * (a - 1) * c + k) / a0;
    b->b1 = -2 * h * a * ((a - 1) + h * (a + 1) * c) / a0;
    b->b2 = a * ((a + 1) + h * (a - 1) * c - k) / a0;
    b->a1 = 2 * h * ((a - 1) - h * (a + 1) * c) / a0;
    b->a2 = ((a + 1) - h * (a - 1) * c - k) / a0;
}

/* TRIM's gain: unity at the centre, +9 dB at full turn, the faders' law to silence below. */
static double trim_gain(int v)
{
    return v < 0 ? 1 : v >= 512 ? pow(10, 9.0 * (v - 512) / 511 / 20) : (v / 512.0) * (v / 512.0);
}

/* A press of a SOUND COLOR FX button selects its effect, or releases it if it was the one selected. */
static void color_select(void)
{
    int now = tap_color_fx.unit < 0 ? -1 : standin_frame_byte(tap_color_fx.unit, tap_color_fx.at), pressed;

    if (now < 0) {
        return;
    }
    pressed = now & ~tap_color_fx.held & tap_color_fx.mask;
    tap_color_fx.held = now;
    for (int bit = 0; bit < 8; bit++) {
        if (pressed >> bit & 1) {
            tap_color_fx.selected = tap_color_fx.selected == bit ? -1 : bit;
        }
    }
}

/*
 * FILTER on a COLOR knob at v, with resonance from PARAMETER at q: the
 * cookbook low-pass, its corner swept down from 20 kHz to 50 Hz over the left
 * half of the knob, or high-pass, swept up from 20 Hz to 10 kHz over the right
 * half, both on a log scale. The centre detent is a few steps wide, and there,
 * or with FILTER not selected, the channel passes through.
 */
static void filter_set(TapBand *b, int key, int v, int q)
{
    double t = fabs(v - 512.0) / 511, hz, w, c, s, al, a0;
    int on = key >= 0 && v >= 0 && fabs(v - 512.0) > 12;

    b->read = key;
    if (!on) {
        *b = (TapBand){ .level = b->level, .read = key, .b0 = 1 };
        return;
    }
    hz =v < 512 ? 20000 * pow(50 / 20000.0, t) : 20 * pow(10000 / 20.0, t);
    hz = hz < 0.45 * pcm_rate ? hz : 0.45 * pcm_rate;
    w = 2 * M_PI * hz / pcm_rate;
    c = cos(w);
    s = sin(w);
    al = s / (2 * (q < 0 ? 1.5 : 0.7 + 3.3 * q / 1023));
    a0 = 1 + al;
    b->b0 = b->b2 = (v < 512 ? 1 - c : 1 + c) / 2 / a0;
    b->b1 = (v < 512 ? 1 - c : -(1 + c)) / a0;
    b->a1 = -2 * c / a0;
    b->a2 = (1 - al) / a0;
}

static double band_run(TapBand *b, unsigned side, double x)
{
    double *z = b->z[side], y = b->b0 * x + b->b1 * z[0] + b->b2 * z[1] - b->a1 * z[2] - b->a2 * z[3];

    z[1] = z[0];
    z[0] = x;
    z[3] = z[2];
    z[2] = y;
    return y;
}

/*
 * The faders' law is a square of their travel, close to the middle channel
 * fader curve of Pioneer's mixers: -12 dB at half travel, -24 dB at a quarter,
 * silence at the bottom. MASTER LEVEL follows the same law with unity at its
 * centre, where the idle frame leaves it, so the tap plays as loud as it did
 * before the faders were applied, and full turn is +12 dB. A fader whose top
 * byte is 0 is closed, whatever its low bits read, as a DJ mixer's fader cuts
 * at the bottom of its travel: a controller that sets only the top byte
 * leaves the idle low bits behind.
 */
static void tap_gains(void)
{
    int v, x = level_read(&tap_xfader), q = level_read(&tap_color_parameter), key, filtering;

    color_select();
    filtering = tap_color_fx.selected >= 0 && tap_color_fx.selected == tap_color_fx.filter;
    for (unsigned p = 0; p < tap_pairs; p++) {
        v = level_read(&tap_pair[p].fader);
        tap_pair[p].gain = (v < 0 ? 1 : travel_gain(v)) * side_gain(tap_pair[p].side, x) *
                           trim_gain(level_read(&tap_pair[p].trim));
        for (int b = 0; b < EQ_BANDS; b++) {
            v = level_read(&tap_pair[p].eq[b].level);
            if (tap_pair[p].eq[b].level.unit >= 0 && v != tap_pair[p].eq[b].read) {
                band_set(&tap_pair[p].eq[b], b, v);
            }
        }
        v = level_read(&tap_pair[p].color.level);
        key = filtering && v >= 0 ? v << 11 | (q & 0x7ff) : -1;
        if (tap_pair[p].color.level.unit >= 0 && key != tap_pair[p].color.read) {
            filter_set(&tap_pair[p].color, key, v, q);
        }
    }
    v = level_read(&tap_master);
    tap_master_gain = v < 0 ? 1 : travel_gain(v);
}

static int tap_gained(void)
{
    int gained = tap_master.unit >= 0 || tap_xfader.unit >= 0;

    for (unsigned p = 0; p < tap_pairs; p++) {
        gained |= tap_pair[p].fader.unit >= 0 || tap_pair[p].eq[0].level.unit >= 0 || tap_pair[p].trim.unit >= 0 ||
                  tap_pair[p].color.level.unit >= 0;
    }
    return gained;
}

/* The next item of a comma list, moving the list past it. */
static const char *list_next(const char **list)
{
    const char *item = *list;

    *list += strcspn(*list, ",");
    *list += **list == ',';
    return item;
}

/* The row's per-pair lists, each moved past an item as a pair takes it. */
typedef struct {
    const char *fader, *eq, *side, *trim, *color;
} PairLists;

/* Pair p's fader, EQ bands (<hi>/<mid>/<low>), crossfader side, trim and COLOR, each the next item of its list. */
static void pair_levels(unsigned p, PairLists *l)
{
    char bands[128];
    const char *b = bands, *item = list_next(&l->eq);

    tap_pair[p].fader = level_parse(list_next(&l->fader));
    tap_pair[p].trim = level_parse(list_next(&l->trim));
    tap_pair[p].color = (TapBand){ .level = level_parse(list_next(&l->color)), .read = -2 };
    snprintf(bands, sizeof(bands), "%.*s", (int)strcspn(item, ","), item);
    for (int i = 0; i < EQ_BANDS; i++) {
        tap_pair[p].eq[i] = (TapBand){ .level = level_parse(b), .read = -2 };
        b += strcspn(b, "/");
        b += *b == '/';
    }
    tap_pair[p].side = *list_next(&l->side);
}

static void tap_mix(const StandinRow *row)
{
    char list[64], faders[128], eqs[320], trims[128], colors[128], xfader[64], master[32], param[32], fx[32], *end;
    PairLists l = { faders, eqs, "", trims, colors };

    if (!standin_arg(row, "fader", faders, sizeof(faders))) {
        faders[0] = 0;
    }
    if (!standin_arg(row, "eq", eqs, sizeof(eqs))) {
        eqs[0] = 0;
    }
    if (!standin_arg(row, "trim", trims, sizeof(trims))) {
        trims[0] = 0;
    }
    if (!standin_arg(row, "color", colors, sizeof(colors))) {
        colors[0] = 0;
    }
    if (standin_arg(row, "master", master, sizeof(master))) {
        tap_master = level_parse(master);
    }
    if (standin_arg(row, "color_parameter", param, sizeof(param))) {
        tap_color_parameter = level_parse(param);
    }
    if (standin_arg(row, "color_fx", fx, sizeof(fx)) &&
        sscanf(fx, "%i:%i:%i:%i", &tap_color_fx.unit, &tap_color_fx.at, &tap_color_fx.mask, &tap_color_fx.filter) != 4) {
        tap_color_fx.unit = -1;
    }
    if (standin_arg(row, "xfader", xfader, sizeof(xfader))) {
        tap_xfader = level_parse(xfader);
        l.side = xfader;
        for (int i = 0; i < 4; i++) {
            l.side += strcspn(l.side, ":");
            l.side += *l.side == ':';
        }
    }
    if (!standin_arg(row, "mix", list, sizeof(list))) {
        pair_levels(0, &l);
        return;
    }
    tap_pairs = 0;
    for (const char *c = list; *c && tap_pairs < TAP_PAIRS_MAX; c = end + (*end == ',')) {
        unsigned long output = 0, channel = strtoul(c, &end, 0), right;

        if (end == c) {
            break;
        }
        pair_levels(tap_pairs, &l);
        if (*end == ':') {
            output = channel;
            c = end + 1;
            channel = strtoul(c, &end, 0);
        }
        right = *end == '/' ? strtoul(end + 1, &end, 0) : channel + 1;
        if (output < TAP_OUTPUTS_MAX && (output > 0 || (channel < output_channels[0] && right < output_channels[0]))) {
            tap_pair[tap_pairs].output = output;
            tap_pair[tap_pairs].channel[0] = channel;
            tap_pair[tap_pairs].channel[1] = right;
            tap_pair[tap_pairs++].gain = 1;
        }
    }
}

static void tap_vu(const StandinRow *row)
{
    char vu[64], *end;
    const char *p;

    if (!standin_arg(row, "vu", vu, sizeof(vu))) {
        return;
    }
    p = vu + strcspn(vu, ":");
    snprintf(vu_tag, sizeof(vu_tag), "%.*s", (int)(p - vu), vu);
    p += *p == ':';
    for (unsigned i = 0; i < tap_pairs && *p && *p != ':'; i++) {
        vu_pair_deck[i] = (int)strtol(p, &end, 0);
        p = end + (*end == ',');
    }
    p += strcspn(p, ":");
    if (*p == ':') {
        vu_master_deck = (int)strtol(p + 1, NULL, 0);
    }
}

static void tap_queue_open(void)
{
    tap_waits = tap_format == FORMAT_S16_LE || tap_format == FORMAT_S24_LE || tap_format == FORMAT_S32_LE ||
                tap_format == FORMAT_FLOAT_LE;
    tap_queue.frame = 2 * tap_bytes;
    tap_queue.rate = pcm_rate;
    standin_catch_init();
}

static void dsp_open(const StandinRow *row, int fd)
{
    dsp_fd = fd;
    dsp_queue.rate = pcm_rate;
    dsp_back = (2 + 2 * standin_side_dsp_outputs(row)) * sizeof(int32_t);
    dsp_capture = 0;
    if (standin_capture_dsp(row)) {
        dsp_capture = dsp_back;
        dsp_back += 2 * sizeof(int32_t);
    }
}

static int tap_open(const StandinRow *row, void *pcm)
{
    int (*physical_width)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_physical_width");
    int (*format_width)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_width");
    int (*format_signed)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_signed");
    int (*format_little)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_little_endian");
    int (*pcm_open)(void **, const char *, int, int) = dlsym(RTLD_DEFAULT, "snd_pcm_open");
    int (*set_params)(void *, int, int, unsigned, unsigned, int, unsigned) =
        dlsym(RTLD_DEFAULT, "snd_pcm_set_params");
    char dev[64], port[64];
    int format, err;

    tap_off = 1;
    if (!standin_arg(row, "tap", dev, sizeof(dev))) {
        return -1;
    }
    format = standin_pcm_layout(pcm, &output_channels[0]);
    tap_bytes = format >= 0 ? physical_width(format) / 8 : 0;
    if (tap_bytes < 1 || tap_bytes > TAP_SAMPLE_MAX || output_channels[0] < 2) {
        standin_log("standin tap: the output is format %d, %u channels; 2 or more channels of up to %d bytes needed\n",
                    format, output_channels[0], TAP_SAMPLE_MAX);
        return -1;
    }
    tap_mix(row);
    if (standin_arg(row, "dsp", port, sizeof(port))) {
        dsp_open(row, open(port, O_RDWR | O_NONBLOCK | O_CLOEXEC));
        standin_log("standin tap: the mixer's DSP on %s%s\n", port, dsp_fd < 0 ? ", which does not open" : "");
    }
    if (dsp_fd < 0) {
        tap_vu(row);
    }
    tap_format = format;
    tap_width = format_width(format);
    /* virtio-snd takes no 24-bit format: the tap widens the samples itself,
     * which costs the audio thread less than alsa-lib's plug doing it. */
    tap_put_width = format == FORMAT_S24_LE ? 32 : tap_width;
    if ((tap_pairs > 1 || tap_gained()) && format != FORMAT_FLOAT_LE &&
        (format_signed(format) != 1 || format_little(format) != 1)) {
        standin_log("standin tap: format %d cannot be mixed\n", format);
        return -1;
    }
    tap_queue_open();
    err = pcm_open(&tap_pcm, dev, 0, PCM_NONBLOCK);
    if (!err) {
        err = set_params(tap_pcm, tap_put_width == tap_width ? format : FORMAT_S32_LE, ACCESS_RW_INTERLEAVED, 2,
                         pcm_rate, 1, 100000);
    }
    standin_log("standin tap: %u channels of format %d, %u pairs -> %s at %u Hz: %d\n", output_channels[0], format,
                tap_pairs, dev, pcm_rate, err);
    if (err) {
        return -1;
    }
    tap_writei = dlsym(RTLD_NEXT, "snd_pcm_writei");
    tap_off = 0;
    return 0;
}

/* buf is the interleaved block, or for writen the array of channel buffers. */
static const uint8_t *sample_at(const void *buf, int interleaved, unsigned channels, long frame, unsigned channel)
{
    if (interleaved) {
        return (const uint8_t *)buf + ((size_t)frame * channels + channel) * tap_bytes;
    }
    return ((const uint8_t *const *)buf)[channel] + (size_t)frame * tap_bytes;
}

/* A signed little-endian integer sample. */
static int64_t sample_int(const uint8_t *p)
{
    int64_t v = 0;

    for (unsigned i = tap_bytes; i--;) {
        v = v << 8 | p[i];
    }
    return (int64_t)((uint64_t)v << (64 - tap_width)) >> (64 - tap_width);
}

/* A sample as a fraction of full scale. */
static double sample_get(const uint8_t *p)
{
    float f;

    if (tap_format == FORMAT_FLOAT_LE) {
        memcpy(&f, p, sizeof(f));
        return f;
    }
    return (double)sample_int(p) / ((int64_t)1 << (tap_width - 1));
}

/* An integer sample of the tap, clipped at full scale. */
static void sample_put_int(uint8_t *p, int64_t v)
{
    int64_t full = (int64_t)1 << (tap_put_width - 1);

    v = v >= full ? full - 1 : v < -full ? -full : v;
    for (unsigned b = 0; b < tap_bytes; b++, v >>= 8) {
        p[b] = (uint8_t)v;
    }
}

static void sample_put(uint8_t *p, double v)
{
    float f;

    v = v > 1 ? 1 : v < -1 ? -1 : v;
    if (tap_format == FORMAT_FLOAT_LE) {
        f = (float)v;
        memcpy(p, &f, sizeof(f));
        return;
    }
    sample_put_int(p, (int64_t)(v * ((int64_t)1 << (tap_put_width - 1))));
}

/* A sample as the mixer's DSP takes and gives it, 32 bits at full scale. The
 * integer formats are shifted: through a double each costs an emulated CPU
 * several times as much, in the thread that must keep up with the sound. */
static int32_t sample_get32(const uint8_t *p)
{
    uint32_t s = 0;

    if (tap_format == FORMAT_FLOAT_LE) {
        double v = sample_get(p) * 0x1p31;

        return v >= INT32_MAX ? INT32_MAX : v <= INT32_MIN ? INT32_MIN : (int32_t)v;
    }
    memcpy(&s, p, tap_bytes);
    return (int32_t)(s << (32 - tap_width));
}

static void sample_put32(uint8_t *p, int32_t v)
{
    if (tap_format == FORMAT_FLOAT_LE) {
        sample_put(p, v * 0x1p-31);
        return;
    }
    v >>= 32 - tap_put_width;
    memcpy(p, &v, tap_bytes);
}

/* Whether pair p is of output o, on channels the output has. */
static int pair_of(unsigned p, unsigned o)
{
    return tap_pair[p].output == o && tap_pair[p].channel[0] < output_channels[o] &&
           tap_pair[p].channel[1] < output_channels[o];
}

static int mixed(unsigned o)
{
    for (unsigned p = 0; p < tap_pairs; p++) {
        if (tap_pair[p].output == o) {
            return 1;
        }
    }
    return 0;
}

/*
 * Output o's pairs over a block, each frame once, into pair_block: the EQ
 * keeps state from frame to frame, so the meters, the held share and the tap
 * all read the block from there. 0 if it could not be held.
 */
static int pairs_run(unsigned o, const void *buf, int interleaved, long frames)
{
    if (frames > pair_block_frames) {
        double *grown = realloc(pair_block, (size_t)frames * TAP_PAIRS_MAX * 2 * sizeof(*grown));

        if (!grown) {
            standin_log("standin tap: no memory for %ld frames, tap stopped\n", frames);
            tap_off = 1;
            return 0;
        }
        pair_block = grown;
        pair_block_frames = frames;
    }
    for (unsigned p = 0; p < tap_pairs; p++) {
        if (!pair_of(p, o)) {
            continue;
        }
        for (long i = 0; i < frames; i++) {
            for (unsigned side = 0; side < 2; side++) {
                double x = sample_get(sample_at(buf, interleaved, output_channels[o], i, tap_pair[p].channel[side]));

                for (int b = 0; b < EQ_BANDS && tap_pair[p].eq[b].level.unit >= 0; b++) {
                    x = band_run(&tap_pair[p].eq[b], side, x);
                }
                if (tap_pair[p].color.level.unit >= 0) {
                    x = band_run(&tap_pair[p].color, side, x);
                }
                pair_block[(i * TAP_PAIRS_MAX + p) * 2 + side] = tap_pair[p].gain * x;
            }
        }
    }
    return 1;
}

/* One side of one frame of output o in pair_block, summed over its pairs. */
static double pairs_sum(unsigned o, long frame, unsigned side)
{
    double sum = 0;

    for (unsigned p = 0; p < tap_pairs; p++) {
        if (pair_of(p, o)) {
            sum += pair_block[(frame * TAP_PAIRS_MAX + p) * 2 + side];
        }
    }
    return sum;
}

/* This block's peak level per output-0 pair (post fader) and the summed master
 * (post master), each 0-1: the channel meters and the L/R master meters. */
static void vu_levels(long frames, double *pair_peak, double *ml, double *mr)
{
    *ml = *mr = 0;
    for (unsigned p = 0; p < tap_pairs; p++) {
        pair_peak[p] = 0;
    }
    for (long i = 0; i < frames; i++) {
        double l = fabs(tap_master_gain * pairs_sum(0, i, 0));
        double r = fabs(tap_master_gain * pairs_sum(0, i, 1));

        *ml = l > *ml ? (l > 1 ? 1 : l) : *ml;
        *mr = r > *mr ? (r > 1 ? 1 : r) : *mr;
        for (unsigned p = 0; p < tap_pairs; p++) {
            if (pair_of(p, 0)) {
                double a = fabs(pair_block[(i * TAP_PAIRS_MAX + p) * 2]);
                double b = fabs(pair_block[(i * TAP_PAIRS_MAX + p) * 2 + 1]);
                double m = a > b ? a : b;

                pair_peak[p] = m > pair_peak[p] ? (m > 1 ? 1 : m) : pair_peak[p];
            }
        }
    }
}

/* The meters follow the peak with a slow fall, the ballistics of a hardware VU,
 * and are published a few dozen times a second. */
static void vu_post(long frames)
{
    static double env[TAP_PAIRS_MAX], env_ml, env_mr, posted;
    double peak[TAP_PAIRS_MAX], ml, mr, decay, t;
    char line[48];

    if (!vu_tag[0] || frames <= 0 || !pcm_rate) {
        return;
    }
    vu_levels(frames, peak, &ml, &mr);
    decay = exp(-((double)frames / pcm_rate) / 0.3);
    for (unsigned p = 0; p < tap_pairs; p++) {
        env[p] = peak[p] > env[p] * decay ? peak[p] : env[p] * decay;
    }
    env_ml = ml > env_ml * decay ? ml : env_ml * decay;
    env_mr = mr > env_mr * decay ? mr : env_mr * decay;
    t = now();
    if (t - posted < 0.045) {
        return;
    }
    posted = t;
    for (unsigned p = 0; p < tap_pairs; p++) {
        if (vu_pair_deck[p] > 0) {
            snprintf(line, sizeof(line), "%s%d state vu %d %d\n", vu_tag, vu_pair_deck[p],
                     (int)(env[p] * 1000), (int)(env[p] * 1000));
            standin_panel_post(line);
        }
    }
    if (vu_master_deck > 0) {
        snprintf(line, sizeof(line), "%s%d state vu %d %d\n", vu_tag, vu_master_deck,
                 (int)(env_ml * 1000), (int)(env_mr * 1000));
        standin_panel_post(line);
    }
}

/*
 * The later outputs' share of the tap, kept until the first output's next
 * write takes it; when that one stops, only the latest TAP_HELD frames are
 * kept. The pairs are summed in the first of these, or with dsp= each has the
 * one of its place in the DSP's frame.
 */
typedef struct {
    double s[2 * TAP_HELD];
    long frames;
} Held;

static Held held[DSP_DECKS];

static void held_take(Held *h, long frames)
{
    memmove(h->s, h->s + 2 * frames, (h->frames - frames) * 2 * sizeof(*h->s));
    h->frames -= frames;
}

/* Room for the last of a block's frames: the first one that is kept. */
static long held_room(Held *h, long frames)
{
    long keep = frames < TAP_HELD ? frames : TAP_HELD, drop = h->frames + keep - TAP_HELD;

    if (drop > 0) {
        held_take(h, drop);
    }
    return frames - keep;
}

static void hold(unsigned o, long frames)
{
    for (long i = held_room(&held[0], frames); i < frames; i++, held[0].frames++) {
        held[0].s[2 * held[0].frames] = pairs_sum(o, i, 0);
        held[0].s[2 * held[0].frames + 1] = pairs_sum(o, i, 1);
    }
}

/* Whether the tap is the first output's one pair as it is, with nothing to mix or shape. */
static int tap_copied(void)
{
    return tap_pairs == 1 && tap_pair[0].output == 0 && tap_pair[0].gain == 1 && tap_master_gain == 1 &&
           tap_pair[0].eq[0].level.unit < 0 && tap_pair[0].color.level.unit < 0;
}

/*
 * Whether the tap is the plain sum of integer pairs of the first output. That
 * sum is taken in integers: the arm stand-in has the soft-float ABI, so each
 * operation on a double is a call, on the audio thread, per sample.
 */
static int tap_summed(void)
{
    if (tap_format == FORMAT_FLOAT_LE || tap_master_gain != 1) {
        return 0;
    }
    for (unsigned p = 0; p < tap_pairs; p++) {
        if (tap_pair[p].output != 0 || tap_pair[p].gain != 1 || tap_pair[p].eq[0].level.unit >= 0 ||
            tap_pair[p].color.level.unit >= 0) {
            return 0;
        }
    }
    return 1;
}

static void tap_sum(uint8_t *out, const void *buf, int interleaved, long first, long n)
{
    for (long i = 0; i < n; i++) {
        for (unsigned side = 0; side < 2; side++) {
            int64_t sum = 0;

            for (unsigned p = 0; p < tap_pairs; p++) {
                sum += sample_int(sample_at(buf, interleaved, output_channels[0], first + i,
                                            tap_pair[p].channel[side]));
            }
            sample_put_int(out + (2 * i + side) * tap_bytes, sum * ((int64_t)1 << (tap_put_width - tap_width)));
        }
    }
}

/* n frames of the tap's two channels, from the first output's frame first on. */
static void tap_fill(uint8_t *out, const void *buf, int interleaved, long first, long n)
{
    long taken = n < held[0].frames ? n : held[0].frames;
    int copy = tap_copied();
    uint32_t v;

    if (copy && interleaved && output_channels[0] == 2) {
        const uint8_t *in = (const uint8_t *)buf + first * 2 * tap_bytes;

        if (tap_put_width == tap_width) {
            memcpy(out, in, n * 2 * tap_bytes);
            return;
        }
        for (long k = 0; k < 2 * n; k++) {
            memcpy(&v, in + 4 * k, 4);
            v <<= tap_put_width - tap_width;
            memcpy(out + 4 * k, &v, 4);
        }
        return;
    }
    if (!copy && tap_summed()) {
        tap_sum(out, buf, interleaved, first, n);
        return;
    }
    for (long i = 0; i < n; i++) {
        for (unsigned side = 0; side < 2; side++) {
            uint8_t *to = out + (2 * i + side) * tap_bytes;

            if (copy) {
                memcpy(to, sample_at(buf, interleaved, output_channels[0], first + i, tap_pair[0].channel[side]),
                       tap_bytes);
                if (tap_put_width != tap_width) {
                    memcpy(&v, to, 4);
                    v <<= tap_put_width - tap_width;
                    memcpy(to, &v, 4);
                }
                continue;
            }
            sample_put(to, tap_master_gain *
                               (pairs_sum(0, first + i, side) + (i < taken ? held[0].s[2 * i + side] : 0)));
        }
    }
    held_take(&held[0], taken);
}

/*
 * The tap's frames are gathered to TAP_CHUNK before they are written, because
 * a write to the virtual sound card costs the guest much the same at any
 * size: at the XDJ-RX3's own 64-frame block, one write per block kept it off
 * real time (7.4-9.2 s of audio per 10 s, 9.4-10.3 with no tap at all).
 */
static uint8_t staged[2 * TAP_SAMPLE_MAX * TAP_CHUNK];
static long staged_frames;

/*
 * The virtual sound card can stop for good with its buffer full. Its driver
 * gives the position played to as an offset into the buffer, so when the host
 * plays the whole buffer between two reads of it (a busy host, or one that
 * was asleep), the offset is the same as before: ALSA sees a full buffer of
 * which nothing is played, refuses every frame and reports no underrun. Only
 * a restart ends that; a working card takes frames again within its 0.1 s.
 */
static double refused_since;

static void tap_refused(void)
{
    int (*drop)(void *), (*prepare)(void *);
    double t = now();

    if (!refused_since) {
        refused_since = t;
    }
    if (t - refused_since < TAP_STALL) {
        return;
    }
    drop = dlsym(RTLD_DEFAULT, "snd_pcm_drop");
    prepare = dlsym(RTLD_DEFAULT, "snd_pcm_prepare");
    drop(tap_pcm);
    standin_log("standin tap: the sound card took nothing for %.1f s, restarted: %d\n", t - refused_since,
                prepare(tap_pcm));
    refused_since = 0;
}

/* The staged frames as the queue takes them: faster while some wait. */
static long tap_catch_up(uint8_t *out)
{
    static int32_t in[2 * TAP_CHUNK], sped[2 * CATCH_OUT];
    unsigned shift = 32 - 8 * tap_bytes;
    long n;

    for (long i = 0; i < 2 * staged_frames; i++) {
        uint32_t v = 0;

        memcpy(&v, staged + i * tap_bytes, tap_bytes);
        in[i] = (int32_t)(v << shift);
    }
    n = standin_catch_up(&tap_catch, standin_catching, tap_format == FORMAT_FLOAT_LE, in, staged_frames, sped);
    for (long i = 0; i < 2 * n; i++) {
        int32_t v = sped[i] >> shift;

        memcpy(out + i * tap_bytes, &v, tap_bytes);
    }
    return n;
}

static void tap_flush(void)
{
    static int (*recover)(void *, int, int);
    static uint8_t sped[2 * 4 * CATCH_OUT];
    long ret;

    if (!recover) {
        recover = dlsym(RTLD_DEFAULT, "snd_pcm_recover");
    }
    if (tap_waits) {
        ret = tap_catch_up(sped);
        standin_queue_put(&tap_queue, sped, ret);
    } else {
        standin_queue_put(&tap_queue, staged, staged_frames);
    }
    staged_frames = 0;
    while (tap_queue.have) {
        ret = tap_writei(tap_pcm, standin_queue_head(&tap_queue), standin_queue_frames(&tap_queue));
        if (ret == -EAGAIN) {
            tap_refused();
            break;
        }
        refused_since = 0;
        if (ret < 0 && recover(tap_pcm, ret, 1) < 0) {
            standin_log("standin tap: write error %ld, tap stopped\n", ret);
            tap_off = 1;
            break;
        }
        standin_queue_take(&tap_queue, (ret > 0 ? ret : 0) * tap_queue.frame);
    }
    if (!tap_waits || tap_off) {
        tap_queue.lost += standin_queue_frames(&tap_queue);
        standin_queue_drop(&tap_queue);
    }
    standin_catching = tap_queue.have > 0;
    standin_side_follow(tap_pcm, standin_queue_frames(&tap_queue));
}

/* A later output's pairs, as they are, for the DSP's frames of the first output's next write. */
static void dsp_hold(unsigned o, const void *buf, int interleaved, long frames)
{
    for (unsigned p = 0; p < tap_pairs && p < DSP_DECKS; p++) {
        Held *h = &held[p];

        if (!pair_of(p, o)) {
            continue;
        }
        for (long i = held_room(h, frames); i < frames; i++, h->frames++) {
            for (unsigned side = 0; side < 2; side++) {
                h->s[2 * h->frames + side] = 0x1p-31 *
                    sample_get32(sample_at(buf, interleaved, output_channels[o], i, tap_pair[p].channel[side]));
            }
        }
    }
}

/* The decks' frames on their way to the mixer's DSP. A write to its port, like
 * one to the sound card, costs much the same at any size, so they are gathered
 * to DSP_CHUNK, which is 6 ms of sound. */
#define DSP_CHUNK 256
static int32_t dsp_out[DSP_CHUNK][2 * DSP_DECKS];
static long dsp_staged;

/*
 * The DSP sends a frame back for each it gets, and while it gets none it runs
 * on and sends silence, faster than real time. That silence would only make
 * the player late, so it is left out where more frames came back than went
 * there, by more than the sound that can still be in the program itself.
 */
#define DSP_AHEAD 1024

static int dsp_made_up(const uint8_t *frame)
{
    int32_t v;

    if (dsp_ahead < DSP_AHEAD) {
        return 0;
    }
    /* All of its outputs: a cue is heard in the headphones while the master is silent. */
    for (size_t at = 0; at < dsp_back; at += sizeof(v)) {
        memcpy(&v, frame + at, sizeof(v));
        if (abs(v >> 16) > 1) {
            /* Sound again: counted anew from here. */
            dsp_ahead = 0;
            return 0;
        }
    }
    return 1;
}

/* What the port does not take waits, once the DSP has begun to answer: from
 * before that it would only make the player late. */
static void dsp_flush(void)
{
    long waiting;
    ssize_t n;

    standin_queue_put(&dsp_queue, dsp_out, dsp_staged);
    dsp_staged = 0;
    waiting = standin_queue_frames(&dsp_queue);
    while (dsp_queue.have && (n = write(dsp_fd, standin_queue_head(&dsp_queue), dsp_queue.have)) > 0) {
        standin_queue_take(&dsp_queue, n);
    }
    dsp_ahead -= waiting - standin_queue_frames(&dsp_queue);
    /* A frame the DSP's side dropped never comes back: counted against what
     * comes later it would leave the made-up silence in for good. */
    if (dsp_ahead < -DSP_CHUNK) {
        dsp_ahead = -DSP_CHUNK;
    }
    if (!dsp_answers) {
        standin_queue_drop(&dsp_queue);
        dsp_ahead = 0;
    }
}

/* Frames of the DSP's: its main out into the tap, the other outputs to their
 * cards, a chunk of the tap at a time so that they catch up in the same ones. */
static void dsp_play(const uint8_t *frames, long n)
{
    int32_t v;

    if (dsp_capture) {
        standin_capture_put(frames + dsp_capture, dsp_back, n);
    }
    while (n > 0 && !tap_off) {
        long room = TAP_CHUNK - staged_frames;
        long chunk = n < room ? n : room;

        standin_side_dsp_write(frames, chunk, pcm_rate);
        for (long i = 0; i < chunk; i++) {
            for (unsigned side = 0; side < 2; side++) {
                memcpy(&v, frames + dsp_back * i + 4 * side, 4);
                sample_put32(staged + (2 * (staged_frames + i) + side) * tap_bytes, v);
            }
        }
        staged_frames += chunk;
        frames += dsp_back * chunk;
        n -= chunk;
        if (staged_frames == TAP_CHUNK) {
            tap_flush();
        }
    }
}

/* The decks out to the mixer's DSP, and what it sent back so far to the sound cards. */
static void dsp_tap(const void *buf, int interleaved, long frames)
{
    long done = 0;
    ssize_t n;

    while (done < frames) {
        int32_t (*decks)[2 * DSP_DECKS] = dsp_out + dsp_staged;
        long room = DSP_CHUNK - dsp_staged;
        long chunk = frames - done < room ? frames - done : room;

        memset(decks, 0, chunk * DSP_FRAME);
        for (unsigned p = 0; p < tap_pairs && p < DSP_DECKS; p++) {
            int first = pair_of(p, 0);
            long ready = first || held[p].frames > chunk ? chunk : held[p].frames;

            for (long i = 0; i < ready; i++) {
                for (unsigned side = 0; side < 2; side++) {
                    decks[i][2 * p + side] = first
                        ? sample_get32(sample_at(buf, interleaved, output_channels[0], done + i,
                                                 tap_pair[p].channel[side]))
                        : (int32_t)(held[p].s[2 * i + side] * 0x1p31);
                }
            }
            if (!first) {
                held_take(&held[p], ready);
            }
        }
        done += chunk;
        dsp_staged += chunk;
        if (dsp_staged == DSP_CHUNK) {
            dsp_flush();
        }
    }
    while ((n = read(dsp_fd, dsp_in + dsp_have, dsp_back * TAP_CHUNK - dsp_have)) > 0) {
        long whole, kept = 0;

        dsp_answers = 1;
        dsp_have += n;
        whole = dsp_have / dsp_back;
        for (long i = 0; i < whole; i++) {
            if (dsp_made_up(dsp_in + dsp_back * i)) {
                dsp_play(dsp_in + dsp_back * kept, i - kept);
                kept = i + 1;
            } else {
                dsp_ahead++;
            }
        }
        dsp_play(dsp_in + dsp_back * kept, whole - kept);
        memmove(dsp_in, dsp_in + dsp_back * whole, dsp_have - dsp_back * whole);
        dsp_have -= dsp_back * whole;
    }
}

static void tap(const StandinRow *row, unsigned o, void *pcm, const void *buf, int interleaved, long frames)
{
    long done = 0;

    if (o > 0) {
        if (!tap_pcm || tap_off || frames <= 0 || !mixed(o)) {
            return;
        }
        if (!output_channels[o] && standin_pcm_layout(pcm, &output_channels[o]) != tap_format) {
            output_channels[o] = 0;
        }
        if (dsp_fd >= 0) {
            dsp_hold(o, buf, interleaved, frames);
            return;
        }
        tap_gains();
        if (pairs_run(o, buf, interleaved, frames)) {
            hold(o, frames);
        }
        return;
    }
    if (tap_off || frames <= 0 || (!tap_pcm && tap_open(row, pcm))) {
        return;
    }
    if (dsp_fd >= 0) {
        dsp_tap(buf, interleaved, frames);
        return;
    }
    tap_gains();
    if (((!tap_copied() && !tap_summed()) || vu_tag[0]) && !pairs_run(0, buf, interleaved, frames)) {
        return;
    }
    vu_post(frames);
    while (done < frames && !tap_off) {
        long n = frames - done < TAP_CHUNK - staged_frames ? frames - done : TAP_CHUNK - staged_frames;

        tap_fill(staged + 2 * staged_frames * tap_bytes, buf, interleaved, done, n);
        staged_frames += n;
        done += n;
        if (staged_frames == TAP_CHUNK) {
            tap_flush();
        }
    }
}

static void tap_report(void)
{
    static double reported;
    double t = now();

    if (!tap_pcm || tap_off || t - reported < 10) {
        return;
    }
    if (reported) {
        standin_log("standin tap: %ld frames in the card, %ld wait for it, %lu lost; %ld wait for the DSP, %lu lost\n",
                    standin_card_queued(tap_pcm), standin_queue_frames(&tap_queue), tap_queue.lost,
                    standin_queue_frames(&dsp_queue), dsp_queue.lost);
    }
    reported = t;
}

unsigned standin_blocks;

static void output_write(void *pcm, const void *buf, int interleaved, long frames)
{
    const StandinRow *row = alsa_row();
    int o = row ? output_index(row, pcm) : -1;

    standin_side_write(pcm, buf, interleaved, frames, pcm_rate);
    if (o < 0) {
        return;
    }
    tap(row, o, pcm, buf, interleaved, frames);
    if (o == 0) {
        __atomic_add_fetch(&standin_blocks, 1, __ATOMIC_RELAXED);
        tap_report();
        pace(frames);
    }
}

long snd_pcm_writei(void *pcm, const void *buf, unsigned long size)
{
    static long (*real)(void *, const void *, unsigned long);
    long ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_writei");
    }
    ret = real(pcm, buf, size);
    output_write(pcm, buf, 1, ret);
    return ret;
}

long snd_pcm_writen(void *pcm, void **bufs, unsigned long size)
{
    static long (*real)(void *, void **, unsigned long);
    long ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_writen");
    }
    ret = real(pcm, bufs, size);
    output_write(pcm, bufs, 0, ret);
    return ret;
}

/* The card id in hw:<id>[,<device>] or in the hint form hw:CARD=<id>[,DEV=<device>]. */
static const char *card_name_id(const char *name)
{
    name += 3;
    return strncmp(name, "CARD=", 5) ? name : name + 5;
}

/* hw:<id> or hw:<id>,<device>, for one of the row's card=<id>[,<id>...]. */
static int on_card(const StandinRow *row, const char *name)
{
    char cards[96];
    const char *id, *want;
    size_t n;

    if (!row || !name || strncmp(name, "hw:", 3) || !standin_arg(row, "card", cards, sizeof(cards))) {
        return 0;
    }
    want = card_name_id(name);
    for (id = cards; *id; id += n + (id[n] == ',')) {
        n = strcspn(id, ",");
        if (!strncmp(want, id, n) && (want[n] == 0 || want[n] == ',')) {
            return 1;
        }
    }
    return 0;
}

/*
 * hw:<id> or hw:<id>,<device> for one of the row's hw_as=<id>:<pcm>:<n>: the
 * PCM it is opened as goes to out, and its channel count is returned (0 for
 * any other name).
 */
static unsigned hw_as(const StandinRow *row, const char *name, char *out, size_t len)
{
    char list[96];
    const char *entry, *want;
    size_t n, id;

    if (!row || !name || strncmp(name, "hw:", 3) || !standin_arg(row, "hw_as", list, sizeof(list))) {
        return 0;
    }
    want = card_name_id(name);
    for (entry = list; *entry; entry += n + (entry[n] == ',')) {
        char pcm[64];
        unsigned channels;

        n = strcspn(entry, ",");
        id = strcspn(entry, ":");
        if (id < n && !strncmp(want, entry, id) && (want[id] == 0 || want[id] == ',')
            && sscanf(entry + id + 1, "%63[^:,]:%u", pcm, &channels) == 2 && channels) {
            snprintf(out, len, "%s", pcm);
            return channels;
        }
    }
    return 0;
}

/* The PCMs opened for card= or hw_as=, with the channel count each is held to (0 for any). */
#define STOOD_IN_OPEN 8

static struct {
    void *pcm;
    unsigned channels;
} stood_in[STOOD_IN_OPEN];

static int stood_in_slot(const void *pcm)
{
    for (int i = 0; pcm && i < STOOD_IN_OPEN; i++) {
        if (stood_in[i].pcm == pcm) {
            return i;
        }
    }
    return -1;
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    static int (*real)(void **, const char *, int, int);
    const StandinRow *row = alsa_row();
    const char *asked = name;
    char out[64];
    unsigned channels = 0;
    int ret, stood = 0;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_open");
    }
    if (on_card(row, name) && standin_arg(row, "pcm", out, sizeof(out))) {
        standin_log("standin %s %s opened as %s\n", name, stream ? "capture" : "playback", out);
        name = out;
        stood = 1;
    } else if ((channels = hw_as(row, name, out, sizeof(out)))) {
        standin_log("standin %s %s opened as %s, %u channels\n", name, stream ? "capture" : "playback", out,
                    channels);
        name = out;
        stood = 1;
    }
    ret = real(pcm, name, stream, mode);
    for (int i = 0; stood && ret == 0 && i < STOOD_IN_OPEN; i++) {
        if (!stood_in[i].pcm) {
            stood_in[i].pcm = *pcm;
            stood_in[i].channels = channels;
            break;
        }
    }
    if (stood && ret == 0 && !stream) {
        standin_side_opened(row, asked, *pcm);
    }
    return ret;
}

/* A PCM opened through hw_as= offers only its channel count. */
int snd_pcm_hw_params_any(void *pcm, void *params)
{
    static int (*real)(void *, void *);
    static int (*set_channels)(void *, void *, unsigned);
    int ret, slot;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_hw_params_any");
        set_channels = dlsym(RTLD_NEXT, "snd_pcm_hw_params_set_channels");
    }
    ret = real(pcm, params);
    slot = stood_in_slot(pcm);
    if (ret >= 0 && slot >= 0 && stood_in[slot].channels) {
        set_channels(pcm, params, stood_in[slot].channels);
    }
    return ret;
}

int snd_pcm_close(void *pcm)
{
    static int (*real)(void *);
    int slot = stood_in_slot(pcm);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_close");
    }
    if (slot >= 0) {
        stood_in[slot].pcm = NULL;
        standin_side_closed(pcm);
    }
    return real(pcm);
}

int snd_pcm_link(void *pcm1, void *pcm2)
{
    static int (*real)(void *, void *);
    static int logged;
    const StandinRow *row = alsa_row();
    int ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_link");
    }
    ret = real(pcm1, pcm2);
    if (ret == -ENOSYS && row && standin_arg_ul(row, "link", 0) && stood_in_slot(pcm1) >= 0
        && stood_in_slot(pcm2) >= 0) {
        if (!logged++) {
            standin_log("standin: the stood-in card's PCMs are linked\n");
        }
        ret = 0;
    }
    return ret;
}

int snd_pcm_hw_params_set_access(void *pcm, void *params, int access)
{
    static int (*real)(void *, void *, int);
    char card[32];

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_hw_params_set_access");
    }
    if (access == ACCESS_RW_NONINTERLEAVED && alsa_row() && standin_arg(alsa_row(), "card", card, sizeof(card))) {
        access = ACCESS_RW_INTERLEAVED;
    }
    return real(pcm, params, access);
}

int snd_pcm_hw_params_get_channels_max(const void *params, unsigned *val)
{
    static int (*real)(const void *, unsigned *);
    const StandinRow *row = alsa_row();
    unsigned long max = row ? standin_arg_ul(row, "max_channels", 0) : 0;
    int ret;

    if (!real) {
        real = dlvsym(RTLD_NEXT, "snd_pcm_hw_params_get_channels_max", HW_PARAMS_VERSION);
    }
    ret = real(params, val);
    if (ret == 0 && max && *val > max) {
        *val = max;
    }
    return ret;
}

/*
 * The stood-in card's control device: a handle from a small pool, answering
 * the card enumeration and the PCM info query, then closed.
 */
#define CARD_CTLS 8
#define CARD_INFO_SIZE 376

struct card_ctl_slot {
    char used;
    char id[16];
};

static struct card_ctl_slot card_ctl[CARD_CTLS];

static int is_card_ctl(const void *ctl)
{
    const char *p = ctl;

    return p >= (const char *)card_ctl && p < (const char *)(card_ctl + CARD_CTLS);
}

int snd_ctl_open(void **ctl, const char *name, int mode)
{
    static int (*real)(void **, const char *, int);
    int i;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_open");
    }
    if (on_card(alsa_row(), name)) {
        for (i = 0; i < CARD_CTLS; i++) {
            if (!card_ctl[i].used) {
                const char *id = card_name_id(name);
                size_t n = strcspn(id, ",");

                card_ctl[i].used = 1;
                snprintf(card_ctl[i].id, sizeof(card_ctl[i].id), "%.*s", (int)n, id);
                *ctl = &card_ctl[i];
                return 0;
            }
        }
        return -ENOMEM;
    }
    return real(ctl, name, mode);
}

int snd_ctl_pcm_info(void *ctl, void *info)
{
    static int (*real)(void *, void *);
    char *out = info;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_pcm_info");
    }
    if (!is_card_ctl(ctl)) {
        return real(ctl, info);
    }
    /* the kernel's snd_pcm_info: the player's own device and stream stay as it set them */
    memset(out + 12, 0, 196);
    *(int *)(out + 12) = atoi(((struct card_ctl_slot *)ctl)->id);
    snprintf(out + 16, 64, "Virtual");
    snprintf(out + 80, 80, "Virtual device");
    *(unsigned *)(out + 200) = 1;
    *(unsigned *)(out + 204) = 1;
    return 0;
}

int snd_ctl_close(void *ctl)
{
    static int (*real)(void *);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_close");
    }
    if (is_card_ctl(ctl)) {
        ((struct card_ctl_slot *)ctl)->used = 0;
        return 0;
    }
    return real(ctl);
}

/* The stood-in card has one device, number 0. */
int snd_ctl_pcm_next_device(void *ctl, int *device)
{
    static int (*real)(void *, int *);

    if (!is_card_ctl(ctl)) {
        if (!real) {
            real = dlsym(RTLD_NEXT, "snd_ctl_pcm_next_device");
        }
        return real(ctl, device);
    }
    *device = *device < 0 ? 0 : -1;
    return 0;
}

/* A stood-in card's id is its number, so the player's hw:<id>,<device> is the name it can open. */
int snd_ctl_card_info(void *ctl, void *info)
{
    static int (*real)(void *, void *);
    char *out = info;
    const char *id;

    if (!is_card_ctl(ctl)) {
        if (!real) {
            real = dlsym(RTLD_NEXT, "snd_ctl_card_info");
        }
        return real(ctl, info);
    }
    id = ((struct card_ctl_slot *)ctl)->id;
    memset(out, 0, CARD_INFO_SIZE);
    *(int *)out = atoi(id);
    snprintf(out + 8, 16, "%s", id);
    snprintf(out + 40, 32, "Virtual card %s", id);
    return 0;
}

/*
 * The cards the player's scan walks are the real ones plus the row's numeric
 * card=<n> ids that no real card has.
 */
int snd_card_next(int *card)
{
    static int (*real)(int *);
    const StandinRow *row = alsa_row();
    char cards[96];
    const char *id;
    int prev = *card, next, best = -1, ret, n;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_card_next");
    }
    do {
        ret = real(card);
    } while (ret == 0 && *card > 0 && *card <= standin_side_cards(row));
    next = *card;
    if (ret < 0 || !row || !standin_arg(row, "card", cards, sizeof(cards))) {
        return ret;
    }
    for (id = cards; *id; id += strcspn(id, ",") + (id[strcspn(id, ",")] == ',')) {
        char *end;

        n = (int)strtol(id, &end, 10);
        if (end != id && (*end == ',' || *end == 0) && n > prev && (best < 0 || n < best)) {
            best = n;
        }
    }
    if (best >= 0 && (next < 0 || best < next)) {
        *card = best;
    }
    return ret;
}

/*
 * The device list a player builds from snd_device_name_hint("pcm") gets one
 * hw:CARD=<id>,DEV=0 entry for each numeric card=<n> of the row, in the
 * description form libasound gives a real card, so the card is offered like one.
 */
int snd_device_name_hint(int card, const char *iface, void ***hints)
{
    static int (*real)(int, const char *, void ***);
    const StandinRow *row = alsa_row();
    char cards[96];
    char **list, **out;
    const char *id;
    size_t have = 0, extra = 0, i, n;
    int ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_device_name_hint");
    }
    ret = real(card, iface, hints);
    if (ret || !row || !iface || strcmp(iface, "pcm") || !standin_arg(row, "card", cards, sizeof(cards))) {
        return ret;
    }
    list = (char **)*hints;
    for (i = 0; list[i]; i++) {
        /* The side outputs' own cards are left out, as in the scan. */
        if (standin_side_cards(row) && strstr(list[i], "CARD=SoundCard_")) {
            free(list[i]);
        } else {
            list[have++] = list[i];
        }
    }
    for (id = cards; *id; id += n + (id[n] == ',')) {
        n = strcspn(id, ",");
        extra += isdigit((unsigned char)*id) != 0;
    }
    out = malloc((have + extra + 1) * sizeof(*out));
    if (!out) {
        return ret;
    }
    memcpy(out, list, have * sizeof(*out));
    for (id = cards, i = have; *id; id += n + (id[n] == ',')) {
        char hint[160];

        n = strcspn(id, ",");
        if (!isdigit((unsigned char)*id)) {
            continue;
        }
        snprintf(hint, sizeof(hint),
                 "NAMEhw:CARD=%.*s,DEV=0|DESCVirtual card %.*s, Virtual\nDirect hardware device without any conversions",
                 (int)n, id, (int)n, id);
        out[i++] = strdup(hint);
    }
    out[i] = NULL;
    free(list);
    *hints = (void **)out;
    return ret;
}

/* The stood-in card has no mixer elements: the player's pitch control is optional and gives up on this. */
int snd_ctl_elem_read(void *ctl, void *value)
{
    static int (*real)(void *, void *);

    if (is_card_ctl(ctl)) {
        return -ENOENT;
    }
    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_elem_read");
    }
    return real(ctl, value);
}

int snd_ctl_elem_write(void *ctl, void *value)
{
    static int (*real)(void *, void *);

    if (is_card_ctl(ctl)) {
        return -ENOENT;
    }
    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_elem_write");
    }
    return real(ctl, value);
}

/*
 * The player keeps using its ALSA sequencer handle after snd_seq_open()
 * failed (there is no sequencer device to open). Calls on a NULL handle
 * report no device instead of crashing; a real handle goes to libasound.
 */
#define SEQ_WRAP(fn, on_null)                                                   \
    long fn(void *seq, long a, long b, long c, long d, long e)                 \
    {                                                                           \
        static long (*real)(void *, long, long, long, long, long);             \
        if (!seq) {                                                             \
            return on_null;                                                     \
        }                                                                       \
        if (!real) {                                                            \
            real = dlsym(RTLD_NEXT, #fn);                                       \
        }                                                                       \
        return real(seq, a, b, c, d, e);                                        \
    }

SEQ_WRAP(snd_seq_nonblock, -ENODEV)
SEQ_WRAP(snd_seq_client_id, -ENODEV)
SEQ_WRAP(snd_seq_close, -ENODEV)
SEQ_WRAP(snd_seq_connect_from, -ENODEV)
SEQ_WRAP(snd_seq_connect_to, -ENODEV)
SEQ_WRAP(snd_seq_create_simple_port, -ENODEV)
SEQ_WRAP(snd_seq_delete_simple_port, -ENODEV)
SEQ_WRAP(snd_seq_event_input, -ENODEV)
SEQ_WRAP(snd_seq_event_input_pending, -ENODEV)
SEQ_WRAP(snd_seq_event_output_direct, -ENODEV)
SEQ_WRAP(snd_seq_poll_descriptors, -ENODEV)
SEQ_WRAP(snd_seq_poll_descriptors_count, 0)
SEQ_WRAP(snd_seq_query_next_client, -ENODEV)
SEQ_WRAP(snd_seq_query_next_port, -ENODEV)
SEQ_WRAP(snd_seq_set_client_name, -ENODEV)
SEQ_WRAP(snd_seq_system_info, -ENODEV)

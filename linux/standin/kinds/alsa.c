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
 *                      0 when left out. Pairs past the first output's
 *                      channels are left out, so a 2-channel output on the
 *                      same row is copied as without it
 *   fader=<level>,...  optional: a gain on each mix= pair in turn (on channels
 *                      0-1 without mix=), from a 10-bit control in a sub-MCU
 *                      frame, for a player whose hardware mixer applies its
 *                      channel faders after it: 1023 is unity, 0 silence
 *   master=<level>     optional: a gain on the whole tap, unity at 512
 *   min_period=<n>     optional: period size requests below n frames are
 *                      raised to n
 *   rate=<Hz>          optional: the rate every rate request is set to
 *   card=<id>[,<id>]   optional: the player opens its own sound cards by name,
 *                      hw:<id>,<device>; every device of them is opened as pcm=
 *                      instead, with the access the player asks for made
 *                      interleaved (it asks for non-interleaved and moves
 *                      interleaved buffers, which its card's driver lets
 *                      through), and the card's control device only answers
 *                      the PCM info query asked before each open
 *   max_channels=<n>   optional: the most channels the player is told a PCM
 *                      has (a null PCM has no limit, and the player sizes its
 *                      channel lists by it)
 *
 * A <level> is <unit>:<top>:<low>:<shift>, read live from the frame the
 * framelink row of that unit serves: (byte top << 2) | (byte low >> shift & 3).
 * While no link of the unit is open the gain is unity, so a single-deck player
 * on the same row is copied byte for byte.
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
#include <dlfcn.h>
#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "../standin.h"

#define HW_PARAMS_VERSION "ALSA_0.9.0rc4"
#define ACCESS_RW_INTERLEAVED 3
#define ACCESS_RW_NONINTERLEAVED 4
#define PCM_NONBLOCK 1
#define FORMAT_FLOAT_LE 14
#define TAP_SAMPLE_MAX 8
#define TAP_CHUNK 256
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
    const char *(*name)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_name");
    char out[64];
    int i;

    for (i = 0; i < TAP_OUTPUTS_MAX && outputs[i]; i++) {
        if (outputs[i] == pcm) {
            return i;
        }
    }
    if (i == TAP_OUTPUTS_MAX || !standin_arg(row, "pcm", out, sizeof(out)) || strcmp(name(pcm), out)) {
        return -1;
    }
    outputs[i] = pcm;
    return i;
}

static int pcm_layout(void *pcm, unsigned *channels)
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
static int tap_off, tap_format, tap_width;
static unsigned tap_bytes;

typedef struct {
    int unit, top, low, shift;
} TapLevel;

/* The row's mix= pairs: [<output>:]<first channel>; channels 0-1 of the first output without it. */
static struct {
    unsigned output, channel;
    TapLevel fader;
    double gain;
} tap_pair[TAP_PAIRS_MAX] = { { .fader.unit = -1, .gain = 1 } };
static unsigned tap_pairs = 1;
static TapLevel tap_master = { .unit = -1 };
static double tap_master_gain = 1;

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
    int v;

    for (unsigned p = 0; p < tap_pairs; p++) {
        v = level_read(&tap_pair[p].fader);
        tap_pair[p].gain = v < 0 ? 1 : v < 4 ? 0 : (v / 1023.0) * (v / 1023.0);
    }
    v = level_read(&tap_master);
    tap_master_gain = v < 0 ? 1 : (v / 512.0) * (v / 512.0);
}

static int tap_gained(void)
{
    int gained = tap_master.unit >= 0;

    for (unsigned p = 0; p < tap_pairs; p++) {
        gained |= tap_pair[p].fader.unit >= 0;
    }
    return gained;
}

static void tap_mix(const StandinRow *row)
{
    char list[64], faders[128], master[32], *end;
    const char *fader = faders;

    if (!standin_arg(row, "fader", faders, sizeof(faders))) {
        faders[0] = 0;
    }
    if (standin_arg(row, "master", master, sizeof(master))) {
        tap_master = level_parse(master);
    }
    if (!standin_arg(row, "mix", list, sizeof(list))) {
        tap_pair[0].fader = level_parse(fader);
        return;
    }
    tap_pairs = 0;
    for (const char *c = list; *c && tap_pairs < TAP_PAIRS_MAX; c = end + (*end == ',')) {
        unsigned long output = 0, channel = strtoul(c, &end, 0);
        TapLevel level = level_parse(fader);

        if (end == c) {
            break;
        }
        fader += strcspn(fader, ",");
        fader += *fader == ',';
        if (*end == ':') {
            output = channel;
            c = end + 1;
            channel = strtoul(c, &end, 0);
        }
        if (output < TAP_OUTPUTS_MAX && (output > 0 || channel + 1 < output_channels[0])) {
            tap_pair[tap_pairs].output = output;
            tap_pair[tap_pairs].channel = channel;
            tap_pair[tap_pairs].fader = level;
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

static int tap_open(const StandinRow *row, void *pcm)
{
    int (*physical_width)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_physical_width");
    int (*format_width)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_width");
    int (*format_signed)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_signed");
    int (*format_little)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_little_endian");
    int (*pcm_open)(void **, const char *, int, int) = dlsym(RTLD_DEFAULT, "snd_pcm_open");
    int (*set_params)(void *, int, int, unsigned, unsigned, int, unsigned) =
        dlsym(RTLD_DEFAULT, "snd_pcm_set_params");
    char dev[64];
    int format, err;

    tap_off = 1;
    if (!standin_arg(row, "tap", dev, sizeof(dev))) {
        return -1;
    }
    format = pcm_layout(pcm, &output_channels[0]);
    tap_bytes = format >= 0 ? physical_width(format) / 8 : 0;
    if (tap_bytes < 1 || tap_bytes > TAP_SAMPLE_MAX || output_channels[0] < 2) {
        standin_log("standin tap: the output is format %d, %u channels; 2 or more channels of up to %d bytes needed\n",
                    format, output_channels[0], TAP_SAMPLE_MAX);
        return -1;
    }
    tap_mix(row);
    tap_vu(row);
    tap_format = format;
    tap_width = format_width(format);
    if ((tap_pairs > 1 || tap_gained()) && format != FORMAT_FLOAT_LE &&
        (format_signed(format) != 1 || format_little(format) != 1)) {
        standin_log("standin tap: format %d cannot be mixed\n", format);
        return -1;
    }
    err = pcm_open(&tap_pcm, dev, 0, PCM_NONBLOCK);
    if (!err) {
        err = set_params(tap_pcm, format, ACCESS_RW_INTERLEAVED, 2, pcm_rate, 1, 100000);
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

/* A sample as a fraction of full scale: float, or a signed little-endian integer. */
static double sample_get(const uint8_t *p)
{
    int64_t v = 0;
    float f;

    if (tap_format == FORMAT_FLOAT_LE) {
        memcpy(&f, p, sizeof(f));
        return f;
    }
    for (unsigned i = tap_bytes; i--;) {
        v = v << 8 | p[i];
    }
    v = (int64_t)((uint64_t)v << (64 - tap_width)) >> (64 - tap_width);
    return (double)v / ((int64_t)1 << (tap_width - 1));
}

static void sample_put(uint8_t *p, double v)
{
    int64_t full = (int64_t)1 << (tap_width - 1), i;
    float f;

    v = v > 1 ? 1 : v < -1 ? -1 : v;
    if (tap_format == FORMAT_FLOAT_LE) {
        f = (float)v;
        memcpy(p, &f, sizeof(f));
        return;
    }
    i = (int64_t)(v * full);
    i = i < full ? i : full - 1;
    for (unsigned b = 0; b < tap_bytes; b++, i >>= 8) {
        p[b] = (uint8_t)i;
    }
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

/* One side of one frame of output o, summed over its pairs. */
static double pairs_sum(unsigned o, const void *buf, int interleaved, long frame, unsigned side)
{
    double sum = 0;

    for (unsigned p = 0; p < tap_pairs; p++) {
        if (tap_pair[p].output == o && tap_pair[p].channel + 1 < output_channels[o]) {
            sum += tap_pair[p].gain *
                   sample_get(sample_at(buf, interleaved, output_channels[o], frame, tap_pair[p].channel + side));
        }
    }
    return sum;
}

/* This block's peak level per output-0 pair (post fader) and the summed master
 * (post master), each 0-1: the channel meters and the L/R master meters. */
static void vu_levels(const void *buf, int interleaved, long frames, double *pair_peak, double *ml, double *mr)
{
    *ml = *mr = 0;
    for (unsigned p = 0; p < tap_pairs; p++) {
        pair_peak[p] = 0;
    }
    for (long i = 0; i < frames; i++) {
        double l = fabs(tap_master_gain * pairs_sum(0, buf, interleaved, i, 0));
        double r = fabs(tap_master_gain * pairs_sum(0, buf, interleaved, i, 1));

        *ml = l > *ml ? (l > 1 ? 1 : l) : *ml;
        *mr = r > *mr ? (r > 1 ? 1 : r) : *mr;
        for (unsigned p = 0; p < tap_pairs; p++) {
            if (tap_pair[p].output == 0 && tap_pair[p].channel + 1 < output_channels[0]) {
                double a = fabs(sample_get(sample_at(buf, interleaved, output_channels[0], i, tap_pair[p].channel)));
                double b = fabs(sample_get(sample_at(buf, interleaved, output_channels[0], i, tap_pair[p].channel + 1)));
                double m = tap_pair[p].gain * (a > b ? a : b);

                pair_peak[p] = m > pair_peak[p] ? (m > 1 ? 1 : m) : pair_peak[p];
            }
        }
    }
}

/* The meters follow the peak with a slow fall, the ballistics of a hardware VU,
 * and are published a few dozen times a second. */
static void vu_post(const void *buf, int interleaved, long frames)
{
    static double env[TAP_PAIRS_MAX], env_ml, env_mr, posted;
    double peak[TAP_PAIRS_MAX], ml, mr, decay, t;
    char line[48];

    if (!vu_tag[0] || frames <= 0 || !pcm_rate) {
        return;
    }
    vu_levels(buf, interleaved, frames, peak, &ml, &mr);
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
 * The later outputs' share of the tap, summed until the first output's next
 * write takes it; when that one stops, only the latest TAP_HELD frames are kept.
 */
static double held[2 * TAP_HELD];
static long held_frames;

static void hold(unsigned o, const void *buf, int interleaved, long frames)
{
    long keep = frames < TAP_HELD ? frames : TAP_HELD, drop = held_frames + keep - TAP_HELD;

    if (drop > 0) {
        memmove(held, held + 2 * drop, (held_frames - drop) * 2 * sizeof(*held));
        held_frames -= drop;
    }
    for (long i = frames - keep; i < frames; i++, held_frames++) {
        held[2 * held_frames] = pairs_sum(o, buf, interleaved, i, 0);
        held[2 * held_frames + 1] = pairs_sum(o, buf, interleaved, i, 1);
    }
}

/* n frames of the tap's two channels, from the first output's frame first on. */
static void tap_fill(uint8_t *out, const void *buf, int interleaved, long first, long n)
{
    long taken = n < held_frames ? n : held_frames;
    int copy = tap_pairs == 1 && tap_pair[0].output == 0 && tap_pair[0].gain == 1 && tap_master_gain == 1;

    for (long i = 0; i < n; i++) {
        for (unsigned side = 0; side < 2; side++) {
            uint8_t *to = out + (2 * i + side) * tap_bytes;

            if (copy) {
                memcpy(to, sample_at(buf, interleaved, output_channels[0], first + i, tap_pair[0].channel + side),
                       tap_bytes);
                continue;
            }
            sample_put(to, tap_master_gain *
                               (pairs_sum(0, buf, interleaved, first + i, side) + (i < taken ? held[2 * i + side] : 0)));
        }
    }
    memmove(held, held + 2 * taken, (held_frames - taken) * 2 * sizeof(*held));
    held_frames -= taken;
}

static void tap(const StandinRow *row, unsigned o, void *pcm, const void *buf, int interleaved, long frames)
{
    int (*recover)(void *, int, int) = dlsym(RTLD_DEFAULT, "snd_pcm_recover");
    uint8_t out[2 * TAP_SAMPLE_MAX * TAP_CHUNK];
    long done = 0;

    if (o > 0) {
        if (!tap_pcm || tap_off || frames <= 0 || !mixed(o)) {
            return;
        }
        if (!output_channels[o] && pcm_layout(pcm, &output_channels[o]) != tap_format) {
            output_channels[o] = 0;
        }
        tap_gains();
        hold(o, buf, interleaved, frames);
        return;
    }
    if (tap_off || frames <= 0 || (!tap_pcm && tap_open(row, pcm))) {
        return;
    }
    tap_gains();
    vu_post(buf, interleaved, frames);
    while (done < frames) {
        long n = frames - done < TAP_CHUNK ? frames - done : TAP_CHUNK, ret;

        tap_fill(out, buf, interleaved, done, n);
        ret = tap_writei(tap_pcm, out, n);
        if (ret == -EAGAIN) {
            break;
        }
        if (ret < 0 && recover(tap_pcm, ret, 1) < 0) {
            standin_log("standin tap: write error %ld, tap stopped\n", ret);
            tap_off = 1;
            return;
        }
        done += ret > 0 ? ret : 0;
    }
}

static void output_write(void *pcm, const void *buf, int interleaved, long frames)
{
    const StandinRow *row = alsa_row();
    int o = row ? output_index(row, pcm) : -1;

    if (o < 0) {
        return;
    }
    tap(row, o, pcm, buf, interleaved, frames);
    if (o == 0) {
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

/* hw:<id> or hw:<id>,<device>, for one of the row's card=<id>[,<id>...]. */
static int on_card(const StandinRow *row, const char *name)
{
    char cards[96];
    const char *id;
    size_t n;

    if (!row || !name || strncmp(name, "hw:", 3) || !standin_arg(row, "card", cards, sizeof(cards))) {
        return 0;
    }
    for (id = cards; *id; id += n + (id[n] == ',')) {
        n = strcspn(id, ",");
        if (!strncmp(name + 3, id, n) && (name[3 + n] == 0 || name[3 + n] == ',')) {
            return 1;
        }
    }
    return 0;
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    static int (*real)(void **, const char *, int, int);
    const StandinRow *row = alsa_row();
    char out[64];

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_open");
    }
    if (on_card(row, name) && standin_arg(row, "pcm", out, sizeof(out))) {
        standin_log("standin %s %s opened as %s\n", name, stream ? "capture" : "playback", out);
        name = out;
    }
    return real(pcm, name, stream, mode);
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

/* The stood-in card's control device: a handle that is only ever asked for PCM info, then closed. */
static char card_ctl;

int snd_ctl_open(void **ctl, const char *name, int mode)
{
    static int (*real)(void **, const char *, int);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_open");
    }
    if (on_card(alsa_row(), name)) {
        *ctl = &card_ctl;
        return 0;
    }
    return real(ctl, name, mode);
}

int snd_ctl_pcm_info(void *ctl, void *info)
{
    static int (*real)(void *, void *);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_pcm_info");
    }
    return ctl == &card_ctl ? 0 : real(ctl, info);
}

int snd_ctl_close(void *ctl)
{
    static int (*real)(void *);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_ctl_close");
    }
    return ctl == &card_ctl ? 0 : real(ctl);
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

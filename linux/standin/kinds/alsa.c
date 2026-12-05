/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * alsa: the player's audio on the virtual machine. Row args:
 *
 *   pcm=<name>         the player's output PCM, a null PCM (alsa-lib's own
 *                      "null", or one in the overlay's asound.conf)
 *   tap=<pcm>          channels 0-1 of every write to it are copied to this
 *                      PCM, opened in the same sample format with 100 ms of
 *                      buffer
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
 * Writes are paced to wall-clock time at the configured rate, because the
 * null PCM takes audio as fast as it comes and the player's transport clock
 * follows its audio device. Only the first PCM named pcm= that the player
 * writes to is paced and tapped: a player that writes each period to two
 * outputs in turn would otherwise run at half speed.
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
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "../standin.h"

#define HW_PARAMS_VERSION "ALSA_0.9.0rc4"
#define ACCESS_RW_INTERLEAVED 3
#define ACCESS_RW_NONINTERLEAVED 4
#define PCM_NONBLOCK 1
#define TAP_SAMPLE_MAX 8
#define TAP_CHUNK 256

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

/* The PCM paced and tapped: the first one named pcm= that the player writes to. */
static int is_output(const StandinRow *row, void *pcm)
{
    static void *output;
    const char *(*name)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_name");
    char out[64];

    if (!output && standin_arg(row, "pcm", out, sizeof(out)) && !strcmp(name(pcm), out)) {
        output = pcm;
    }
    return pcm == output;
}

static long (*tap_writei)(void *, const void *, unsigned long);
static void *tap_pcm;
static int tap_off;
static unsigned tap_channels, tap_bytes;

static int tap_open(const StandinRow *row, void *pcm)
{
    int (*params_malloc)(void **) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_malloc");
    void (*params_free)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_free");
    int (*params_current)(void *, void *) = dlsym(RTLD_DEFAULT, "snd_pcm_hw_params_current");
    int (*get_format)(void *, int *) = hw_params_fn("snd_pcm_hw_params_get_format");
    int (*get_channels)(void *, unsigned *) = hw_params_fn("snd_pcm_hw_params_get_channels");
    int (*physical_width)(int) = dlsym(RTLD_DEFAULT, "snd_pcm_format_physical_width");
    int (*pcm_open)(void **, const char *, int, int) = dlsym(RTLD_DEFAULT, "snd_pcm_open");
    int (*set_params)(void *, int, int, unsigned, unsigned, int, unsigned) =
        dlsym(RTLD_DEFAULT, "snd_pcm_set_params");
    char dev[64];
    void *params;
    int format = -1, err;

    tap_off = 1;
    if (!standin_arg(row, "tap", dev, sizeof(dev))) {
        return -1;
    }
    if (params_malloc(&params) == 0) {
        params_current(pcm, params);
        get_format(params, &format);
        get_channels(params, &tap_channels);
        params_free(params);
    }
    tap_bytes = format >= 0 ? physical_width(format) / 8 : 0;
    if (tap_bytes < 1 || tap_bytes > TAP_SAMPLE_MAX || tap_channels < 2) {
        standin_log("standin tap: the output is format %d, %u channels; 2 or more channels of up to %d bytes needed\n",
                    format, tap_channels, TAP_SAMPLE_MAX);
        return -1;
    }
    err = pcm_open(&tap_pcm, dev, 0, PCM_NONBLOCK);
    if (!err) {
        err = set_params(tap_pcm, format, ACCESS_RW_INTERLEAVED, 2, pcm_rate, 1, 100000);
    }
    standin_log("standin tap: %u channels of format %d -> %s at %u Hz: %d\n", tap_channels, format, dev, pcm_rate,
                err);
    if (err) {
        return -1;
    }
    tap_writei = dlsym(RTLD_NEXT, "snd_pcm_writei");
    tap_off = 0;
    return 0;
}

/* buf is the interleaved block, or for writen the array of channel buffers. */
static void tap(const StandinRow *row, void *pcm, const void *buf, int interleaved, long frames)
{
    int (*recover)(void *, int, int) = dlsym(RTLD_DEFAULT, "snd_pcm_recover");
    const uint8_t *left, *right;
    size_t stride;
    uint8_t out[2 * TAP_SAMPLE_MAX * TAP_CHUNK];
    long done = 0;

    if (tap_off || frames <= 0 || (!tap_pcm && tap_open(row, pcm))) {
        return;
    }
    if (interleaved) {
        left = buf;
        right = left + tap_bytes;
        stride = tap_channels * tap_bytes;
    } else {
        left = ((const uint8_t *const *)buf)[0];
        right = ((const uint8_t *const *)buf)[1];
        stride = tap_bytes;
    }
    while (done < frames) {
        long n = frames - done < TAP_CHUNK ? frames - done : TAP_CHUNK, ret;

        for (long i = 0; i < n; i++) {
            memcpy(out + 2 * i * tap_bytes, left + (done + i) * stride, tap_bytes);
            memcpy(out + (2 * i + 1) * tap_bytes, right + (done + i) * stride, tap_bytes);
        }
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

long snd_pcm_writei(void *pcm, const void *buf, unsigned long size)
{
    static long (*real)(void *, const void *, unsigned long);
    const StandinRow *row = alsa_row();
    long ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_writei");
    }
    ret = real(pcm, buf, size);
    if (row && is_output(row, pcm)) {
        tap(row, pcm, buf, 1, ret);
        pace(ret);
    }
    return ret;
}

long snd_pcm_writen(void *pcm, void **bufs, unsigned long size)
{
    static long (*real)(void *, void **, unsigned long);
    const StandinRow *row = alsa_row();
    long ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_writen");
    }
    ret = real(pcm, bufs, size);
    if (row && is_output(row, pcm)) {
        tap(row, pcm, bufs, 0, ret);
        pace(ret);
    }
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

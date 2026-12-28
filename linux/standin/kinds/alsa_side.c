/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The player's outputs beside its master, each on a sound card of its own.
 * Args of the alsa row, one per output, named by its role:
 *
 *   headphones=[<card>],<device>[:<channel>]
 *   booth=[<card>],<device>[:<channel>]
 *
 * the stereo pair from that channel (0) on of the player's hw:<card>,<device>,
 * on any of the row's cards when <card> is left out. headphones=dsp, booth=dsp
 * is a pair of the mixer's DSP program (alsa.c's dsp=), which sends it after the
 * master's; without the program that output is silent. The outputs that play are
 * those CDJ_OUTPUTS names (a comma list, on the kernel command line), the
 * first on the VM's second sound card, SoundCard_1, the next on SoundCard_2.
 * Without it nothing here runs.
 *
 * The player's audio thread only puts its frames in a ring, and drops them
 * when that is full. A thread per output takes them to the card, so a card
 * that is slow or gone, whose driver can hold a call for a second, costs the
 * player and the master nothing.
 *
 * What a card does not take at once waits, as the tap's does, and while the tap
 * catches up (alsa_queue.c) all outputs play faster with it.
 *
 * Every card plays by its host device's clock. The tap leads: a side output
 * stretches or shrinks a chunk by one frame in 1024, which is not heard, to
 * keep as much queued as the tap has. What that cannot make up for in time, a
 * start or a card that stood still, is made up for in one step of silence or
 * of dropped frames.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "alsa_queue.h"
#include "alsa_side.h"

#define SIDE_CHUNK 1024
#define SIDE_RING 32768         /* frames, a power of two */
#define SIDE_LATENCY_US 100000  /* the tap's */
#define SIDE_WAIT_MS 1200       /* over what the tap lets wait: it is as late as the tap */
#define SIDE_NEAR 256           /* this far from the tap's queue a chunk is left as it is */
#define SIDE_FAR 2048           /* past this it takes a step */
#define SIDE_SMOOTH 32          /* chunks: the queues are read to a period, 1100 frames */
#define SIDE_STALL 0.3
#define SIDE_RETRY 1.0          /* the first wait for a card that takes nothing, doubled up to: */
#define SIDE_RETRY_MAX 60.0

#define FORMAT_S16_LE 2
#define FORMAT_S24_LE 6
#define FORMAT_S32_LE 10
#define FORMAT_FLOAT_LE 14
#define ACCESS_RW_INTERLEAVED 3
#define PCM_NONBLOCK 1

typedef struct {
    char role[16], card[32], want_card[32];
    int want_device;
    unsigned channel;
    int from_dsp;

    /* the player's side of it */
    void *pcm;
    int looked, format;
    unsigned channels, rate, posted;

    int32_t ring[2 * SIDE_RING];        /* S16 is widened, a float is its bits */
    unsigned in, out;                   /* frames ever put in and taken out */
    sem_t chunk;
    pthread_t thread;
    int started;
    uint8_t faster[SIDE_RING / SIDE_CHUNK];     /* whether the tap plays that chunk faster */

    /* the thread's */
    void *out_pcm;
    int is_float, off, level;
    long size;                          /* the card's buffer */
    Queue wait;                         /* frames it did not take yet */
    CatchUp catch;
    long taken;                         /* frames it took since its last start */
    double ahead, refused_since, retry_at, retry_wait;
} Side;

static Side sides[STANDIN_SIDES_MAX];
static int nsides = -1;
static long tap_size, tap_queued = -1;

static double side_now(void)
{
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

static int dsp_outputs(void)
{
    int n = 0;

    for (int i = 0; i < nsides; i++) {
        n += sides[i].from_dsp;
    }
    return n;
}

/* A role's arg, [<card>],<device>[:<channel>] or dsp. */
static int side_parse(Side *s, const char *arg)
{
    size_t n = strcspn(arg, ",");

    s->from_dsp = !strcmp(arg, "dsp");
    if (s->from_dsp) {
        /* The master's pair comes first. */
        s->channel = 2 * dsp_outputs() + 2;
        return 1;
    }
    s->channel = 0;
    snprintf(s->want_card, sizeof(s->want_card), "%.*s", (int)n, arg);
    return arg[n] == ',' && sscanf(arg + n + 1, "%d:%u", &s->want_device, &s->channel) >= 1;
}

static void sides_look(const StandinRow *row)
{
    const char *roles = getenv("CDJ_OUTPUTS");
    char arg[64];
    int card = 0;

    nsides = 0;
    while (roles && *roles && nsides < STANDIN_SIDES_MAX) {
        Side *s = &sides[nsides];
        size_t n = strcspn(roles, ",");

        snprintf(s->role, sizeof(s->role), "%.*s", (int)n, roles);
        roles += n + (roles[n] == ',');
        snprintf(s->card, sizeof(s->card), "plughw:SoundCard_%d,0", ++card);
        if (standin_arg(row, s->role, arg, sizeof(arg)) && side_parse(s, arg)) {
            nsides++;
        } else {
            standin_log("standin %s: this player has no such output\n", s->role);
        }
    }
}

int standin_side_cards(const StandinRow *row)
{
    if (row && nsides < 0) {
        sides_look(row);
    }
    return row ? nsides : 0;
}

int standin_side_dsp_outputs(const StandinRow *row)
{
    return standin_side_cards(row) ? dsp_outputs() : 0;
}

/* hw:<card>[,<device>], or the hint form hw:CARD=<card>[,DEV=<device>]. */
static int side_named(const Side *s, const char *name)
{
    const char *card = name + 3, *device;
    size_t n;

    card += strncmp(card, "CARD=", 5) ? 0 : 5;
    n = strcspn(card, ",");
    device = card[n] ? card + n + 1 : "0";
    device += strncmp(device, "DEV=", 4) ? 0 : 4;
    return atoi(device) == s->want_device &&
           (!s->want_card[0] || (strlen(s->want_card) == n && !strncmp(card, s->want_card, n)));
}

void standin_side_opened(const StandinRow *row, const char *name, void *pcm)
{
    int n = standin_side_cards(row);

    for (int i = 0; i < n; i++) {
        if (!sides[i].from_dsp && !strncmp(name, "hw:", 3) && side_named(&sides[i], name)) {
            sides[i].looked = 0;
            sides[i].pcm = pcm;
        }
    }
}

void standin_side_closed(void *pcm)
{
    for (int i = 0; i < nsides; i++) {
        if (sides[i].pcm == pcm) {
            sides[i].pcm = NULL;
        }
    }
}

/* What the card has yet to play, or -1 when it ran out. */
static long queued(void *pcm, long size)
{
    static long (*avail)(void *);
    long free;

    if (!avail) {
        avail = dlsym(RTLD_DEFAULT, "snd_pcm_avail_update");
    }
    free = avail(pcm);
    return free < 0 ? -1 : free > size ? 0 : size - free;
}

static long buffer_size(void *pcm)
{
    int (*get)(void *, unsigned long *, unsigned long *) = dlsym(RTLD_DEFAULT, "snd_pcm_get_params");
    unsigned long buffer = 0, period = 0;

    return get(pcm, &buffer, &period) ? 0 : (long)buffer;
}

long standin_card_queued(void *pcm)
{
    return queued(pcm, buffer_size(pcm));
}

void standin_side_follow(void *tap, long waiting)
{
    long q;

    if (nsides <= 0) {
        return;
    }
    if (!tap_size) {
        tap_size = buffer_size(tap);
    }
    q = queued(tap, tap_size);
    __atomic_store_n(&tap_queued, (q < 0 ? 0 : q) + waiting, __ATOMIC_RELAXED);
}

static int side_open(Side *s)
{
    int (*open)(void **, const char *, int, int) = dlsym(RTLD_NEXT, "snd_pcm_open");
    int (*set_params)(void *, int, int, unsigned, unsigned, int, unsigned) = dlsym(RTLD_DEFAULT, "snd_pcm_set_params");
    int err = open(&s->out_pcm, s->card, 0, PCM_NONBLOCK);

    if (!err) {
        err = set_params(s->out_pcm, s->is_float ? FORMAT_FLOAT_LE : FORMAT_S32_LE, ACCESS_RW_INTERLEAVED, 2, s->rate,
                         1, SIDE_LATENCY_US);
    }
    standin_log("standin %s: channels %u-%u of format %d -> %s at %u Hz: %d\n", s->role, s->channel, s->channel + 1,
                s->format, s->card, s->rate, err);
    s->size = err ? 0 : buffer_size(s->out_pcm);
    s->level = 0;
    return err || !s->size;
}

/* Frames to the card, after those that wait: as many as it takes at once. */
static void side_put(Side *s, const int32_t *frames, long n)
{
    static long (*writei)(void *, const void *, unsigned long);
    static int (*recover)(void *, int, int);
    long done = 0, ret;

    if (!writei) {
        writei = dlsym(RTLD_NEXT, "snd_pcm_writei");
        recover = dlsym(RTLD_DEFAULT, "snd_pcm_recover");
    }
    standin_queue_put(&s->wait, frames, n);
    while (s->wait.have) {
        ret = writei(s->out_pcm, standin_queue_head(&s->wait), standin_queue_frames(&s->wait));
        if (ret == -EAGAIN) {
            break;
        }
        if (ret < 0) {
            s->level = 0;
            if (recover(s->out_pcm, ret, 1) < 0) {
                standin_log("standin %s: write error %ld, stopped\n", s->role, ret);
                s->off = 1;
                return;
            }
            continue;
        }
        standin_queue_take(&s->wait, ret * s->wait.frame);
        done += ret;
    }
    if (done) {
        s->refused_since = 0;
        s->taken += done;
    } else if (!s->refused_since) {
        s->refused_since = side_now();
    }
    if (s->taken > 2 * s->size) {
        /* It plays: more than its buffer holds went in. */
        s->retry_wait = 0;
    }
}

/*
 * A card that takes nothing is started again (see alsa.c on the virtual card
 * that stops for good), at once the first time. One whose host device is gone
 * fills up again after every start, so each next one waits twice as long.
 */
static void side_refused(Side *s, double t)
{
    if (!s->retry_wait) {
        standin_log("standin %s: the sound card takes nothing, restarted\n", s->role);
    }
    s->retry_at = t + s->retry_wait;
    s->retry_wait = s->retry_wait ? 2 * s->retry_wait : SIDE_RETRY;
    s->retry_wait = s->retry_wait > SIDE_RETRY_MAX ? SIDE_RETRY_MAX : s->retry_wait;
    s->refused_since = 0;
    standin_queue_drop(&s->wait);
}

static void side_restart(Side *s)
{
    int (*drop)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_drop");
    int (*prepare)(void *) = dlsym(RTLD_DEFAULT, "snd_pcm_prepare");

    drop(s->out_pcm);
    prepare(s->out_pcm);
    s->retry_at = 0;
    s->taken = 0;
    s->level = 0;
}

static int32_t between(const Side *s, int32_t a, int32_t b, uint32_t part)
{
    float x, y;

    if (!s->is_float) {
        return a + (int32_t)(((int64_t)b - a) * part >> 16);
    }
    memcpy(&x, &a, 4);
    memcpy(&y, &b, 4);
    x += (y - x) * (part / 65536.0f);
    memcpy(&a, &x, 4);
    return a;
}

/* A chunk of `len` frames played over n. */
static void stretch(const Side *s, int32_t *out, const int32_t *in, long len, long n)
{
    uint64_t step = ((uint64_t)(len - 1) << 16) / (n - 1);

    for (long i = 0; i < n; i++) {
        uint64_t at = i * step;
        const int32_t *p = in + 2 * (at >> 16);

        for (int side = 0; side < 2; side++) {
            out[2 * i + side] = between(s, p[side], p[side + 2], at & 0xffff);
        }
    }
}

static void silence(Side *s, long n)
{
    static const int32_t none[2 * SIDE_CHUNK];

    for (; n > 0; n -= SIDE_CHUNK) {
        side_put(s, none, n < SIDE_CHUNK ? n : SIDE_CHUNK);
    }
}

/* Frames on their way to the card: in the ring, and refused by it so far. */
static long side_waiting(const Side *s)
{
    return __atomic_load_n(&s->in, __ATOMIC_ACQUIRE) - s->out + standin_queue_frames(&s->wait);
}

/* The next chunk of the ring, which holds one, to the card. */
static void side_turn(Side *s)
{
    int32_t chunk[2 * SIDE_CHUNK], in[2 * (CATCH_OUT + 1)], out[2 * (CATCH_OUT + 1)];
    unsigned at = s->out % SIDE_RING, first = SIDE_RING - at < SIDE_CHUNK ? SIDE_RING - at : SIDE_CHUNK;
    long len, n, have, lead;
    int faster = s->faster[s->out / SIDE_CHUNK % (SIDE_RING / SIDE_CHUNK)];
    double t;

    memcpy(chunk, s->ring + 2 * at, first * 2 * sizeof(*in));
    memcpy(chunk + 2 * first, s->ring, (SIDE_CHUNK - first) * 2 * sizeof(*in));
    len = standin_catch_up(&s->catch, faster, s->is_float, chunk, SIDE_CHUNK, in);
    /* stretch() looks one frame past the last. */
    memcpy(in + 2 * len, in + 2 * (len - 1), 2 * sizeof(*in));
    __atomic_store_n(&s->out, s->out + SIDE_CHUNK, __ATOMIC_RELEASE);
    if (s->off) {
        return;
    }
    if (!s->out_pcm && side_open(s)) {
        s->off = 1;
        return;
    }
    if (s->retry_at) {
        if (side_now() < s->retry_at) {
            return;
        }
        side_restart(s);
    }

    lead = __atomic_load_n(&tap_queued, __ATOMIC_RELAXED);
    if (!s->level) {
        /* Just started, or ran out: up to the tap's queue in one go. */
        have = queued(s->out_pcm, s->size);
        silence(s, lead - (have < 0 ? 0 : have) - side_waiting(s) - SIDE_CHUNK);
        s->ahead = 0;
        s->level = 1;
    } else if (s->ahead > SIDE_FAR) {
        s->ahead -= SIDE_CHUNK;
        return;
    } else if (s->ahead < -SIDE_FAR) {
        silence(s, SIDE_CHUNK);
        s->ahead += SIDE_CHUNK;
    }
    n = len - (s->ahead > SIDE_NEAR) + (s->ahead < -SIDE_NEAR);
    if (n != len) {
        stretch(s, out, in, len, n);
    }
    side_put(s, n == len ? in : out, n);
    t = side_now();
    if (s->refused_since && t - s->refused_since > SIDE_STALL) {
        side_refused(s, t);
        return;
    }
    have = queued(s->out_pcm, s->size);
    if (lead >= 0 && have >= 0) {
        have += side_waiting(s);
        s->ahead += (have - lead - s->ahead) / SIDE_SMOOTH;
    }
}

static void *side_run(void *arg)
{
    Side *s = arg;

    for (;;) {
        while (sem_wait(&s->chunk)) {
        }
        side_turn(s);
    }
    return NULL;
}

/* The player's output, or the DSP's, at its first block: what comes, and the thread. */
static void side_start(Side *s, unsigned rate)
{
    s->looked = 1;
    s->channels = 0;
    if (s->from_dsp) {
        s->format = FORMAT_S32_LE;
        s->channels = 2 + 2 * dsp_outputs();
    } else {
        s->format = standin_pcm_layout(s->pcm, &s->channels);
    }
    s->is_float = s->format == FORMAT_FLOAT_LE;
    if (s->channel + 2 > s->channels || (s->format != FORMAT_S16_LE && s->format != FORMAT_S24_LE &&
                                         s->format != FORMAT_S32_LE && !s->is_float)) {
        standin_log("standin %s: nothing to play in format %d, %u channels\n", s->role, s->format, s->channels);
        s->channels = 0;
        return;
    }
    if (!s->started) {
        s->rate = rate;
        s->wait = (Queue){ .name = s->role, .limit_ms = SIDE_WAIT_MS, .frame = 2 * sizeof(int32_t), .rate = rate };
        sem_init(&s->chunk, 0, 0);
        s->started = !pthread_create(&s->thread, NULL, side_run, s);
    }
}

static void side_take(Side *s, const void *buf, int interleaved, long frames)
{
    unsigned bytes = s->format == FORMAT_S16_LE ? 2 : 4, in = s->in;
    unsigned room = SIDE_RING - (in - __atomic_load_n(&s->out, __ATOMIC_ACQUIRE));
    const uint8_t *p[2];
    size_t step = bytes;

    for (unsigned side = 0; side < 2; side++) {
        p[side] = interleaved ? (const uint8_t *)buf + (s->channel + side) * bytes
                              : ((const uint8_t *const *)buf)[s->channel + side];
    }
    if (interleaved) {
        step = s->channels * bytes;
    }
    for (long i = 0; i < frames && i < room; i++, in++) {
        for (unsigned side = 0; side < 2; side++) {
            uint32_t v = 0;

            /* 24-bit samples are the low three bytes of four. */
            memcpy(&v, p[side] + i * step, bytes);
            s->ring[2 * (in % SIDE_RING) + side] =
                (int32_t)(v << (s->format == FORMAT_S16_LE ? 16 : s->format == FORMAT_S24_LE ? 8 : 0));
        }
    }
    __atomic_store_n(&s->in, in, __ATOMIC_RELEASE);
}

static void side_write(Side *s, const void *buf, int interleaved, long frames, unsigned rate)
{
    if (!s->looked) {
        side_start(s, rate);
    }
    if (!s->started || !s->channels) {
        return;
    }
    side_take(s, buf, interleaved, frames);
    for (; s->in - s->posted >= SIDE_CHUNK; s->posted += SIDE_CHUNK) {
        s->faster[s->posted / SIDE_CHUNK % (SIDE_RING / SIDE_CHUNK)] = standin_catching;
        sem_post(&s->chunk);
    }
}

void standin_side_write(void *pcm, const void *buf, int interleaved, long frames, unsigned rate)
{
    for (int i = 0; i < nsides; i++) {
        if (!sides[i].from_dsp && sides[i].pcm == pcm && frames > 0) {
            side_write(&sides[i], buf, interleaved, frames, rate);
        }
    }
}

void standin_side_dsp_write(const void *frames, long n, unsigned rate)
{
    for (int i = 0; i < nsides; i++) {
        if (sides[i].from_dsp && n > 0) {
            side_write(&sides[i], frames, 1, n, rate);
        }
    }
}

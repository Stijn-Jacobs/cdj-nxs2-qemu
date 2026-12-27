/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Stand-in for libasound under standin_side: sound cards with a clock of
 * their own each, moved on by cards_play. A card starts once its buffer is
 * full, as snd_pcm_set_params has it, and has run out when it is empty.
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "standin_side.h"

FakeCard fake_cards[2];
int fake_absent;

void cards_play(double seconds)
{
    for (int i = 0; i < 2; i++) {
        FakeCard *c = &fake_cards[i];

        if (!c->running || c->stuck) {
            continue;
        }
        c->queue -= seconds * c->rate * (1 + c->ppm / 1e6);
        if (c->queue < 0) {
            c->queue = 0;
            c->running = 0;
            c->ran_out = 1;
            c->underruns++;
        }
    }
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    FakeCard *c = &fake_cards[!strncmp(name, "plughw:SoundCard_", 17)];

    if (fake_absent) {
        return -ENOENT;
    }
    snprintf(c->name, sizeof(c->name), "%s", name);
    *pcm = c;
    return 0;
}

int snd_pcm_set_params(void *pcm, int format, int access, unsigned channels, unsigned rate, int resample,
                       unsigned latency)
{
    FakeCard *c = pcm;

    c->format = format;
    c->rate = rate;
    c->size = (long)((double)rate * latency / 1e6);
    return 0;
}

int snd_pcm_get_params(void *pcm, unsigned long *buffer, unsigned long *period)
{
    *buffer = ((FakeCard *)pcm)->size;
    *period = *buffer / 4;
    return 0;
}

long snd_pcm_avail_update(void *pcm)
{
    FakeCard *c = pcm;

    return c->ran_out ? -EPIPE : c->size - (long)c->queue;
}

long snd_pcm_writei(void *pcm, const void *buf, unsigned long frames)
{
    FakeCard *c = pcm;
    long room = c->size - (long)c->queue, n = (long)frames < room ? (long)frames : room;

    if (c->ran_out) {
        return -EPIPE;
    }
    if (n <= 0) {
        return -EAGAIN;
    }
    for (long i = 0; i < 2 * n && c->heard < FAKE_HEARD; i++) {
        c->sound[c->heard++] = ((const int32_t *)buf)[i];
    }
    c->queue += n;
    c->running |= c->queue >= c->size - 1;
    return n;
}

int snd_pcm_drop(void *pcm)
{
    FakeCard *c = pcm;

    c->running = 0;
    c->queue = 0;
    return 0;
}

int snd_pcm_prepare(void *pcm)
{
    FakeCard *c = pcm;

    c->ran_out = 0;
    c->prepared++;
    return 0;
}

int snd_pcm_recover(void *pcm, int err, int silent)
{
    return snd_pcm_prepare(pcm);
}

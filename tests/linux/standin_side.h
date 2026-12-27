/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_SIDE_H
#define STANDIN_SIDE_H

#include <stdint.h>

#define FAKE_HEARD (1 << 24)     /* some 190 s of stereo */

/* A card of standin_side_real.c: 0 the tap's, 1 the side output's. */
typedef struct {
    char name[32];
    int format, running, ran_out, stuck, underruns, prepared;
    long size, heard;
    double rate, ppm, queue;
    int32_t sound[FAKE_HEARD];
} FakeCard;

extern FakeCard fake_cards[2];
extern int fake_absent;
void cards_play(double seconds);

int snd_pcm_open(void **pcm, const char *name, int stream, int mode);
int snd_pcm_set_params(void *pcm, int format, int access, unsigned channels, unsigned rate, int resample,
                       unsigned latency);
long snd_pcm_writei(void *pcm, const void *buf, unsigned long frames);
int snd_pcm_recover(void *pcm, int err, int silent);

#endif

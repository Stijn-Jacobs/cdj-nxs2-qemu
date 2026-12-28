/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_ALSA_SIDE_H
#define STANDIN_ALSA_SIDE_H

#include "../standin.h"

#define STANDIN_SIDES_MAX 2

/* From alsa.c: a PCM's sample format, and its channel count. */
int standin_pcm_layout(void *pcm, unsigned *channels);

/* A playback PCM the player opened by this name (hw:<card>,<device>), and one it closed. */
void standin_side_opened(const StandinRow *row, const char *name, void *pcm);
void standin_side_closed(void *pcm);
/* The outputs that play and come from the mixer's DSP (headphones=dsp): how many, and a
 * block of its frames, each the master's pair and then theirs, in their order. */
int standin_side_dsp_outputs(const StandinRow *row);
void standin_side_dsp_write(const void *frames, long n, unsigned rate);
/* A block the player wrote; buf as in alsa.c's sample_at. */
void standin_side_write(void *pcm, const void *buf, int interleaved, long frames, unsigned rate);
/* After each write to the tap: what it has queued, and what waits for its card,
 * is what the side outputs keep level with. */
void standin_side_follow(void *tap, long waiting);
/* What a card has yet to play, in frames, or -1 when it ran out. */
long standin_card_queued(void *pcm);
/* How many sound cards after the first are side outputs' and not the player's to see. */
int standin_side_cards(const StandinRow *row);

#endif

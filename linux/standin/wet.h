/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A block of a deck's sound with its effects, as a recording of a set keeps it,
 * and how much of it is not in the deck's own sound: the tail of an echo or a
 * reverb that works after the fader. Both are the player's float pairs.
 *
 * The player's audio thread only copies, and what goes into the sound only in
 * a tail and of one block in WET_LOOK. Another thread does the sums.
 */
#ifndef STANDIN_WET_H
#define STANDIN_WET_H

#include <stdint.h>
#include <string.h>

#define WET_FRAMES 64
#define WET_LOOK 8

enum { WET_REST, WET_WORKS, WET_TAIL };         /* no effect; one is on; it is off and may still be heard */

typedef struct {
    uint32_t frame;             /* its first */
    int filled, looks;
    float wet[2 * WET_FRAMES], dry[2 * WET_FRAMES];
} WetBlock;

/* at[0] is the sound, the others what goes into it. `whole` when the sound itself is wanted. */
static void wet_keep(WetBlock *b, uint32_t frame, const float *const at[], int count, int whole, int what)
{
    b->frame = frame;
    b->filled = 1;
    b->looks = what == WET_TAIL && frame / WET_FRAMES % WET_LOOK == 0;
    if (whole || b->looks) {
        memcpy(b->wet, at[0], sizeof(b->wet));
    }
    if (b->looks) {
        memcpy(b->dry, at[1], sizeof(b->dry));
        for (int k = 2; k < count; k++) {
            for (int i = 0; i < 2 * WET_FRAMES; i++) {
                b->dry[i] += at[k][i];
            }
        }
    }
}

/* The mean square of what is left of the sound when what goes into it, at the
 * level that fits it best, is taken away: the faders are such a level. -1 for a
 * block that was not looked at. */
static float wet_left(const WetBlock *b)
{
    double ww = 0, wd = 0, dd = 0, left;

    if (!b->looks) {
        return -1;
    }
    for (int i = 0; i < 2 * WET_FRAMES; i++) {
        ww += b->wet[i] * b->wet[i];
        wd += b->wet[i] * b->dry[i];
        dd += b->dry[i] * b->dry[i];
    }
    left = dd > 1e-12 ? ww - wd * wd / dd : ww;
    return left > 0 ? left / (2 * WET_FRAMES) : 0;
}

#endif

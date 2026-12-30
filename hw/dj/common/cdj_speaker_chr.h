/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * What a mixer sends to its speakers, from the program that has its sound
 * (the booth's hub): S16 stereo frames, little-endian, on a chardev, played
 * by the host's sound device as a player's own sound is (cdj_host_audio.h).
 */
#ifndef CDJ_SPEAKER_CHR_H
#define CDJ_SPEAKER_CHR_H

#include "chardev/char-fe.h"

/* At machine init. `rate` is the mixer's; the knob is CDJ_DSP_AUDIO, as for a
 * player, `source` what it plays, for the start-up line, and `audiodev` the id
 * of the -audiodev it plays on, NULL for the default one. Nothing happens
 * without a chardev, and without the knob its frames are thrown away. */
void cdj_speaker_chr_new(Chardev *chr, const char *label, unsigned rate,
                         const char *source, const char *audiodev);

#endif

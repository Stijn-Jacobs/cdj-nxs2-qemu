/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_ALSA_CAPTURE_H
#define STANDIN_ALSA_CAPTURE_H

#include <stddef.h>
#include <stdint.h>

#include "../standin.h"

/* Whether the row's capture comes from the mixer's DSP (capture=dsp). */
int standin_capture_dsp(const StandinRow *row);
/* n frames of the DSP's, stride bytes apart, whose first two 32-bit samples are the captured pair. */
void standin_capture_put(const uint8_t *frames, size_t stride, long n);

#endif

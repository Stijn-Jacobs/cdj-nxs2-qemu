/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_RECORD_H
#define STANDIN_RECORD_H

/* Once, with the first output: whether the host records this run. */
void standin_record_open(void);

/* A block of the master, stereo, each sample in so many bytes, the low bits of them counting. */
void standin_record_sound(const void *frames, long n, unsigned rate, unsigned bytes, unsigned bits, int is_float);

/* After each write of the first output, on the thread that made it: the
 * player's values, of the moment `ahead` frames past the last block. */
void standin_record_values(long ahead);

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/* libasound under standin_capture: a card that gives 7 on both channels of 32 bits. */
long snd_pcm_readi(void *pcm, void *buf, unsigned long size)
{
    for (unsigned long i = 0; i < 2 * size; i++) {
        ((int *)buf)[i] = 7;
    }
    return size;
}

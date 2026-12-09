/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * affinity: the player's thread CPU masks, left unapplied. Row args: none.
 *
 * The i.MX6 players pin nearly every thread (the GUI, the panel link, USB
 * mounting, the play engine, file reads) to CPU 0 and only the audio threads
 * to CPU 1, as a dual-core unit suits. Under the virtual machine one emulated
 * CPU runs far slower than the unit's, so with the masks kept the whole player
 * but its sound shares one virtual CPU while the others idle. A stop-gap for
 * an emulated CPU's speed, not something the unit does.
 */
#define _GNU_SOURCE
#include <pthread.h>
#include <sched.h>

#include "../standin.h"

int pthread_setaffinity_np(pthread_t thread, size_t size, const cpu_set_t *set)
{
    int (*real)(pthread_t, size_t, const cpu_set_t *) = standin_real("pthread_setaffinity_np");

    return standin_row("affinity") ? 0 : real(thread, size, set);
}

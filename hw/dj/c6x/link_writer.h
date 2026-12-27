/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Sends on a thread of its own, in the order they were given, whichever of
 * its sockets each is for. A send on Windows' loopback holds the caller for
 * some 25 us, and a master cued two thousand times a second takes two a cue:
 * the core would spend a tenth of its time in them. */
#ifndef LINK_WRITER_H
#define LINK_WRITER_H

#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

#include "host_sock.h"

#define LINK_WRITER_DEPTH 256           /* sends; a power of two */
#define LINK_WRITER_BYTES 320

typedef struct link_writer {
    struct { int fd; size_t len; uint8_t data[LINK_WRITER_BYTES]; } q[LINK_WRITER_DEPTH];
    unsigned put, got;                  /* sends given and done, ever */
    int asleep, failed, ending;
    const volatile sig_atomic_t *stop;  /* the run is asked to end */
    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t wake, room;
} link_writer;

static void *link_writer_run(void *opaque)
{
    link_writer *w = opaque;

    pthread_mutex_lock(&w->lock);
    while (!w->failed) {
        while (w->got == w->put && !w->ending) {
            w->asleep = 1;
            pthread_cond_wait(&w->wake, &w->lock);
            w->asleep = 0;
        }
        if (w->got == w->put)
            break;
        unsigned at = w->got % LINK_WRITER_DEPTH;
        pthread_mutex_unlock(&w->lock);

        const uint8_t *p = w->q[at].data;
        size_t left = w->q[at].len;
        int bad = 0;

        while (left && !bad) {
            ssize_t n = sock_send(w->q[at].fd, p, left);

            bad = n <= 0;
            if (!bad) {
                p += n;
                left -= n;
            }
        }
        pthread_mutex_lock(&w->lock);
        w->failed |= bad;
        w->got++;
        pthread_cond_signal(&w->room);
    }
    pthread_mutex_unlock(&w->lock);
    return NULL;
}

/* 0, or -1 when there is no thread to be had. */
static int link_writer_start(link_writer *w, const volatile sig_atomic_t *stop)
{
    pthread_mutex_init(&w->lock, NULL);
    pthread_cond_init(&w->wake, NULL);
    pthread_cond_init(&w->room, NULL);
    w->stop = stop;
    return pthread_create(&w->thread, NULL, link_writer_run, w) ? -1 : 0;
}

/* With the lock held: waits up to 100 ms for the thread to finish a send. */
static void link_writer_room(link_writer *w)
{
    struct timespec t;

    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_nsec += 100000000;
    if (t.tv_nsec >= 1000000000) {
        t.tv_sec++;
        t.tv_nsec -= 1000000000;
    }
    pthread_cond_timedwait(&w->room, &w->lock, &t);
}

/* Waits only while the peer has left LINK_WRITER_DEPTH sends unread. -1 when
 * the peer has gone, or the run is to end before there is room. */
static int link_writer_send(link_writer *w, int fd, const void *data, size_t len)
{
    int sent;

    pthread_mutex_lock(&w->lock);
    while (w->put - w->got == LINK_WRITER_DEPTH && !w->failed && !*w->stop)
        link_writer_room(w);
    sent = !w->failed && w->put - w->got < LINK_WRITER_DEPTH && len <= LINK_WRITER_BYTES;
    if (sent) {
        unsigned at = w->put % LINK_WRITER_DEPTH;

        w->q[at].fd = fd;
        w->q[at].len = len;
        memcpy(w->q[at].data, data, len);
        w->put++;
        if (w->asleep)
            pthread_cond_signal(&w->wake);
    }
    pthread_mutex_unlock(&w->lock);
    return sent ? 0 : -1;
}

/* What was given still goes out, for as long as the peer reads some of it
 * within a second; then the thread ends. Closes the n sockets. */
static void link_writer_stop(link_writer *w, const int *fds, int n)
{
    unsigned got;

    pthread_mutex_lock(&w->lock);
    w->ending = 1;
    pthread_cond_signal(&w->wake);
    do {
        got = w->got;
        for (int i = 0; i < 10 && w->got == got && got != w->put && !w->failed; i++)
            link_writer_room(w);
    } while (w->got != got);
    pthread_mutex_unlock(&w->lock);
    /* A send that nobody reads ends with its socket. */
    for (int i = 0; i < n; i++) {
        if (fds[i] >= 0) {
            shutdown(fds[i], SHUT_RDWR);
            sock_close(fds[i]);
        }
    }
    pthread_join(w->thread, NULL);
}

#endif

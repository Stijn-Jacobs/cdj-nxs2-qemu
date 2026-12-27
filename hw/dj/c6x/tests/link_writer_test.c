/* SPDX-License-Identifier: GPL-2.0-or-later */
/* link_writer.h over loopback: replies and edges come in the order they were
 * given, over a socket each and over one that carries both (between two
 * sockets TCP promises no order, so only the one shows it), the end sends what
 * was given, and neither it nor a send hangs on a peer that reads nothing. */
#include <stdio.h>
#include <stdlib.h>

#include "link_writer.h"

#define FRAMES 20000
#define REPLY 256

static volatile sig_atomic_t stop;

static void check(int ok, const char *what)
{
    if (!ok) {
        printf("FAIL: %s\n", what);
        exit(1);
    }
}

static double now(void)
{
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static void pair(int *a, int *b)
{
    struct sockaddr_in at = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    socklen_t len = sizeof(at);
    int s = socket(AF_INET, SOCK_STREAM, 0);

    check(!bind(s, (struct sockaddr *)&at, sizeof(at)) && !listen(s, 1) &&
          !getsockname(s, (struct sockaddr *)&at, &len), "listen");
    *a = socket(AF_INET, SOCK_STREAM, 0);
    check(!connect(*a, (struct sockaddr *)&at, sizeof(at)), "connect");
    *b = accept(s, NULL, NULL);
    check(*b >= 0, "accept");
    sock_close(s);
}

static void fill(uint8_t *reply, unsigned k)
{
    for (unsigned i = 0; i < REPLY; i++)
        reply[i] = k * 31 + i + (k >> 8);
}

static void take(int fd, uint8_t *data, size_t len)
{
    while (len) {
        ssize_t n = sock_recv(fd, data, len);

        check(n > 0, "all that was sent");
        data += n;
        len -= n;
    }
}

static void *reader(void *opaque)
{
    int *fd = opaque;
    uint8_t want[REPLY], got[REPLY], edge;

    for (unsigned k = 0; k < FRAMES; k++) {
        fill(want, k);
        take(fd[0], got, REPLY);
        check(!memcmp(got, want, REPLY), "the replies in order");
        take(fd[1], &edge, 1);
        check(edge == "01"[k & 1], "the edges in order");
    }
    check(sock_recv(fd[1], &edge, 1) <= 0, "nothing after the end");
    return NULL;
}

static void in_order(int sockets)
{
    link_writer *w = calloc(1, sizeof(*w));
    int ours[2], theirs[2];
    uint8_t reply[REPLY];
    pthread_t t;

    for (int i = 0; i < sockets; i++)
        pair(&ours[i], &theirs[i]);
    if (sockets == 1) {
        ours[1] = ours[0];
        theirs[1] = theirs[0];
    }
    check(!link_writer_start(w, &stop), "a thread");
    check(!pthread_create(&t, NULL, reader, theirs), "a reader");
    for (unsigned k = 0; k < FRAMES; k++) {
        fill(reply, k);
        check(!link_writer_send(w, ours[0], reply, REPLY) &&
              !link_writer_send(w, ours[1], &"01"[k & 1], 1), "a send");
    }
    link_writer_stop(w, ours, sockets);
    pthread_join(t, NULL);
    for (int i = 0; i < sockets; i++)
        sock_close(theirs[i]);
    free(w);
}

int main(void)
{
    static link_writer unread;
    int ours[1], theirs[1];
    uint8_t reply[REPLY] = { 0 };
    double from;

    sock_start();
    in_order(2);
    in_order(1);

    /* Nobody reads: the socket fills, then the queue; the asked-for end lets go. */
    pair(&ours[0], &theirs[0]);
    check(!link_writer_start(&unread, &stop), "a thread");
    for (from = now(); unread.put - unread.got < LINK_WRITER_DEPTH && now() - from < 20;)
        check(!link_writer_send(&unread, ours[0], reply, REPLY), "a send into the queue");
    stop = 1;
    from = now();
    while (!link_writer_send(&unread, ours[0], reply, REPLY))
        check(now() - from < 5, "a full queue refuses once the run is to end");
    link_writer_stop(&unread, ours, 1);
    check(now() - from < 5, "the end does not wait for a peer that reads nothing");
    printf("PASS: %d replies and edges in order; the end sends the rest and does not hang\n", FRAMES);
    return 0;
}

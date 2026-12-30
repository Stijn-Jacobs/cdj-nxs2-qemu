/* SPDX-License-Identifier: GPL-2.0-or-later */
/* pcm_rate: players at one sample rate for a mixer DSP at a higher one.
 *
 *   pcm_rate -in Hz -out Hz -lanes n -listen port -connect port
 *
 * It stands between what plays into c6747run and the runner's -pcmlink port, on
 * 127.0.0.1, with -pcmlink's frames: n little-endian 32-bit samples. What it is
 * sent goes on to the DSP at the DSP's rate; what the DSP sends comes back as it
 * is. A process of its own, so that no DSP's time pays for the filter.
 *
 * It listens at once, takes one connection, and tries the DSP's port until the
 * runner is there. When one side closes, the other gets what is still under way
 * and is closed too. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef _WIN32
#include <fcntl.h>
#endif
#include "host_sock.h"
#include "pcm_rate.h"

#define MAX_LANES       64
#define IN_FRAMES       1024    /* taken in one go */
#define RETRY_MS        50

/* Bytes on their way to a socket, sent as it takes them. */
typedef struct {
    uint8_t *buf;
    size_t at, have;
} pending;

static int would_block(void)
{
#ifdef _WIN32
    return WSAGetLastError() == WSAEWOULDBLOCK;
#else
    return errno == EAGAIN || errno == EINTR;
#endif
}

static void pause_ms(unsigned ms)
{
#ifdef _WIN32
    Sleep(ms);
#else
    poll(NULL, 0, ms);
#endif
}

static struct sockaddr_in here(unsigned port)
{
    return (struct sockaddr_in){ .sin_family = AF_INET, .sin_port = htons(port),
                                 .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
}

/* No delay on small writes, and no wait in a call: macOS takes no notice of
 * MSG_DONTWAIT in a send, so the sockets themselves are told. */
static void never_wait(int fd)
{
    int one = 1;

    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, (void *)&one, sizeof(one));
#ifdef _WIN32
    ioctlsocket(fd, FIONBIO, &(u_long){ 1 });
#else
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
#endif
}

static int listen_on(unsigned port)
{
    struct sockaddr_in a = here(port);
    int one = 1, s = socket(AF_INET, SOCK_STREAM, 0);

    if (s < 0 || setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (void *)&one, sizeof(one)) ||
        bind(s, (struct sockaddr *)&a, sizeof(a)) || listen(s, 1)) {
        perror("pcm_rate: -listen");
        return -1;
    }
    return s;
}

/* The runner's port, once it listens. A port nobody has yet can be given to the
 * very socket that asks for it, which is then connected to itself. */
static int connect_to(unsigned port)
{
    for (;;) {
        struct sockaddr_in a = here(port), own;
        socklen_t len = sizeof(own);
        int s = socket(AF_INET, SOCK_STREAM, 0);

        if (s < 0) {
            perror("pcm_rate: -connect");
            return -1;
        }
        if (!connect(s, (struct sockaddr *)&a, sizeof(a)) &&
            !getsockname(s, (struct sockaddr *)&own, &len) && own.sin_port != a.sin_port)
            return s;
        sock_close(s);
        pause_ms(RETRY_MS);
    }
}

/* Whether the socket is still good. */
static int send_some(int fd, pending *p)
{
    ssize_t n = sock_send(fd, p->buf + p->at, p->have - p->at);

    if (n < 0)
        return would_block();
    p->at += n;
    if (p->at == p->have)
        p->at = p->have = 0;
    return 1;
}

/* The whole frames of what came in, converted; the start of one that is still
 * coming stays. */
static size_t convert(pcm_rate *r, uint8_t *in, size_t have, pending *to)
{
    const size_t frame = 4 * r->lanes;
    size_t at = 0;
    int32_t s[MAX_LANES];

    for (; have - at >= frame; at += frame) {
        memcpy(s, in + at, frame);
        pcm_rate_in(r, s);
        while (!pcm_rate_due(r)) {
            pcm_rate_out(r, s);
            memcpy(to->buf + to->have, s, frame);
            to->have += frame;
        }
    }
    memmove(in, in + at, have - at);
    return have - at;
}

/* Until one side has closed and what it sent before has gone on. */
static void run(pcm_rate *r, int player, int dsp)
{
    const size_t in_size = 4 * r->lanes * IN_FRAMES;
    pending to_dsp = { malloc(in_size / r->down * r->up + in_size + 4 * r->lanes * r->up), 0, 0 };
    pending back = { malloc(in_size), 0, 0 };
    uint8_t *in = malloc(in_size);
    size_t have = 0;
    int player_open = 1, dsp_open = 1;

    while (to_dsp.buf && back.buf && in) {
        struct pollfd p[2] = { { .fd = player }, { .fd = dsp } };
        ssize_t n;

        if ((!player_open && !to_dsp.have) || (!dsp_open && !back.have))
            break;
        /* A side is read again once what it sent last is through. */
        p[0].events = (player_open && !to_dsp.have ? POLLIN : 0) | (back.have ? POLLOUT : 0);
        p[1].events = (dsp_open && !back.have ? POLLIN : 0) | (to_dsp.have ? POLLOUT : 0);
        if (poll(p, 2, -1) < 0) {
            if (would_block())
                continue;
            break;
        }
        if (player_open && !to_dsp.have && p[0].revents) {
            n = sock_recv(player, in + have, in_size - have);
            if (n > 0)
                have = convert(r, in, have + n, &to_dsp);
            else if (!n || !would_block())
                player_open = 0;
        }
        if (dsp_open && !back.have && p[1].revents) {
            n = sock_recv(dsp, back.buf, in_size);
            if (n > 0)
                back.have = n;
            else if (!n || !would_block())
                dsp_open = 0;
        }
        /* At once: a socket seldom has no room, and the poll is saved. */
        if ((to_dsp.have && !send_some(dsp, &to_dsp)) || (back.have && !send_some(player, &back)))
            break;
    }
    free(to_dsp.buf);
    free(back.buf);
    free(in);
}

int main(int argc, char **argv)
{
    unsigned in = 0, out = 0, lanes = 0, from = 0, to = 0;
    const struct { const char *name; unsigned *val; } opts[] = {
        { "-in", &in }, { "-out", &out }, { "-lanes", &lanes }, { "-listen", &from }, { "-connect", &to },
    };
    const int nopts = sizeof(opts) / sizeof(opts[0]);
    int bad = argc != 2 * nopts + 1, s, player, dsp;
    pcm_rate r;

    for (int i = 1; !bad && i < argc; i += 2) {
        int k = 0;

        while (k < nopts && strcmp(argv[i], opts[k].name))
            k++;
        if (k < nopts)
            *opts[k].val = strtoul(argv[i + 1], NULL, 10);
        else
            bad = 1;
    }
    if (bad || !lanes || lanes > MAX_LANES || !from || from > 65535 || !to || to > 65535 ||
        pcm_rate_init(&r, in, out, lanes)) {
        fprintf(stderr, "usage: pcm_rate -in Hz -out Hz -lanes n -listen port -connect port\n"
                "       (-out above -in, up to %d lanes)\n", MAX_LANES);
        return 2;
    }
    sock_start();
    s = listen_on(from);
    if (s < 0 || (dsp = connect_to(to)) < 0)
        return 1;
    player = accept(s, NULL, NULL);
    sock_close(s);
    if (player < 0) {
        perror("pcm_rate: accept");
        return 1;
    }
    never_wait(player);
    never_wait(dsp);
    run(&r, player, dsp);
    sock_close(player);
    sock_close(dsp);
    pcm_rate_free(&r);
    return 0;
}

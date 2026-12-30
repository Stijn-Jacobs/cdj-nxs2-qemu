/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The UHPI host of tests/c6747_hpishare.s, with the words of L2 shared as a
 * board's link has them (soc_hpishare.h): hpishare_host <port> <rounds>. Every word of
 * every answer is checked, so a flag seen before its block shows. "hold" as a
 * third argument leaves without a word, once it has opened the memory.
 */
#include <stdlib.h>
#include "host_sock.h"
#include "soc_hpishare.h"

static int fd;
static unsigned asked;

static void put(const void *p, size_t n)
{
    if (sock_send(fd, p, n) != (ssize_t)n)
        exit(3);
}

static void get(uint8_t *r)
{
    for (size_t n = 0; n < 4; ) {
        ssize_t got = sock_recv(fd, r + n, 4 - n);

        if (got <= 0)
            exit(4);
        n += got;
    }
}

/* A word of L2; the first of a block comes by the stream, HWOB clear. */
static uint32_t word(hpi_share *m, uint32_t off)
{
    uint32_t v, addr = 0x11800000u + off;
    const uint8_t ask[16] = { 1, 4, 1, 0, addr, addr >> 8, addr >> 16, addr >> 24, 0xE0, 0, 0, 0, 0xF0, 0, 0, 0 };
    uint8_t r[4];

    if (hpi_share_read(m, off, &v))
        return v;
    put(ask, sizeof(ask));
    v = 0;
    for (int half = 0; half < 2; ) {
        get(r);
        if (r[0] == 'R') {
            v = v << 16 | r[2] | r[3] << 8;
            half++;
        }
    }
    asked++;
    return v;
}

static void leave(hpi_share *m, uint32_t off, uint32_t v)
{
    while (!hpi_share_write(m, off, v)) {
    }
}

static double now(void)
{
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
    struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(atoi(argv[1])) };
    unsigned rounds = strtoul(argv[2], NULL, 0), wrong = 0;
    uint32_t id = 0, in, out;
    hpi_share *m;
    uint8_t r[4];
    double from, last;

    sock_start();
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    for (int k = 0; k < 100; k++) {
        fd = socket(AF_INET, SOCK_STREAM, 0);
        if (!connect(fd, (struct sockaddr *)&a, sizeof(a)))
            break;
        sock_close(fd);
        nanosleep(&(struct timespec){ 0, 100000000 }, NULL);
    }
    put("HPI1\1\1\3\0", 8);                             /* the hello, and version 3 */
    do {
        get(r);
        if (r[0] == 'M' && r[1] < 2)
            id |= (uint32_t)(r[2] | r[3] << 8) << 16 * r[1];
    } while (r[0] != 'M' || !r[1]);
    m = r[1] == 1 ? hpi_share_join(id) : NULL;
    put((uint8_t[]){ 1, 3, !!m, 0 }, 4);
    if (!m || m->magic != HPI_SHARE_MAGIC) {
        printf("not shared\n");
        return 1;
    }
    put("\0\2\0\0\x10\2\0\0", 8);                       /* DSPINT starts the program */
    for (from = now(); hpi_share_at(m, 0x1183F000) == HPI_SHARE_L2; )
        if (now() - from > 10) {
            printf("the core does not start\n");
            return 1;
        }
    if (argc > 3) {
        printf("id %08x\n", id);
        return 0;
    }
    in = hpi_share_at(m, 0x1183F000);
    out = hpi_share_at(m, 0x0083F400);                  /* the other view of L2 */
    from = last = now();
    for (unsigned n = 1; n <= rounds; n++) {
        while (word(m, in))
            if (now() - last > 10)
                goto stuck;
        for (unsigned w = 1; w < 8; w++)
            leave(m, in + 4 * w, n * 1000 + w);
        leave(m, in, n);
        while (word(m, out) != n)
            if (now() - last > 10)
                goto stuck;
        for (unsigned w = 1; w < 8; w++)
            wrong += word(m, out + 4 * w) != n * 1001 + w;
        leave(m, out, 0);
        last = now();
    }
    printf("%u rounds in %.2f s, %u words wrong, %u by the stream\n", rounds, last - from, wrong, asked);
    return wrong || asked > 2;
stuck:
    printf("no answer for 10 s\n");
    return 1;
}

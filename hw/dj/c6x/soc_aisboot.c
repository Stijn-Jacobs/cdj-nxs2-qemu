/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "soc_aisboot.h"

#include <poll.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum {
    OP_SECTION_LOAD  = 0x58535901,
    OP_REQUEST_CRC   = 0x58535902,
    OP_ENABLE_CRC    = 0x58535903,
    OP_DISABLE_CRC   = 0x58535904,
    OP_JUMP          = 0x58535905,
    OP_JUMP_CLOSE    = 0x58535906,
    OP_SET           = 0x58535907,
    OP_SECTION_FILL  = 0x5853590A,
    OP_FUNCTION_EXEC = 0x5853590D,
    OP_PING          = 0x5853590B,
};

#define SYNC_MASTER 0x5853
#define SYNC_SLAVE  0x5253
#define PING_REPLY  0x5253590B
#define PING_WORDS  2

enum { PIN_RESET = 0, PIN_READY = 0 };

/* What the ROM is waiting for next. */
enum { S_SYNC, S_PING, S_COUNT, S_ECHO, S_OPCODE, S_ARGS, S_DATA, S_DEAD };

#define IN_SIZE   (1 << 16)
#define MAX_REPLY 64

#define MISO_MAX 1024

struct aisboot {
    aisboot_ops ops;
    void *opaque;
    int fd, hello;
    FILE *log;
    uint8_t in[IN_SIZE];
    size_t nin;
    uint8_t out[255];           /* the bytes answering one record */
    int ready, ready_want;      /* the level last sent, -1 for never, and the one due */
    int booted;

    int state;
    uint8_t word[4];
    unsigned have, need;        /* bytes of the item so far, and in all */
    unsigned echo_left, echo_count;
    uint32_t op;
    uint32_t args[8];
    unsigned nargs, want_args;
    uint8_t *data;              /* a section's bytes */
    uint32_t data_len, data_got;
    uint8_t reply[MAX_REPLY];
    unsigned nreply, reply_at;
    uint32_t crc;               /* CRC-32 of the bytes since the last request */
    uint64_t crc_bytes;
    int crc_on;
    uint32_t *want_crc;         /* the CRCs an image holds, in request order */
    unsigned nwant, nreq;
    int spi_half;               /* the first byte of a word after the boot, else -1 */
    uint8_t miso[MISO_MAX];     /* the words the program has ready to shift out */
    unsigned miso_head, miso_len;
};

aisboot *aisboot_new(const aisboot_ops *ops, void *opaque, int fd, FILE *log)
{
    aisboot *a = calloc(1, sizeof(*a));

    a->ops = *ops;
    a->opaque = opaque;
    a->fd = fd;
    a->log = log;
    a->ready = a->ready_want = -1;
    a->state = S_SYNC;
    a->need = 2;
    a->spi_half = -1;
    return a;
}

static void say(aisboot *a, const char *fmt, ...) __attribute__((format(printf, 2, 3)));

static void say(aisboot *a, const char *fmt, ...)
{
    va_list ap;

    if (!a->log)
        return;
    va_start(ap, fmt);
    vfprintf(a->log, fmt, ap);
    va_end(ap);
    fputc('\n', a->log);
}

void aisboot_close(aisboot *a)
{
    if (a->log)
        fclose(a->log);
    close(a->fd);
    free(a->data);
    free(a->want_crc);
    free(a);
}

int aisboot_booted(const aisboot *a)
{
    return a->booted;
}

static void send_all(aisboot *a, const uint8_t *buf, size_t len)
{
    while (len) {
        ssize_t n = write(a->fd, buf, len);

        if (n <= 0) {
            shutdown(a->fd, SHUT_RDWR);
            return;
        }
        buf += n;
        len -= n;
    }
}

/* The ready line's level is sent once the record that changed it has been
 * answered, so that the master reads the answer first. */
static void send_ready(aisboot *a, int level)
{
    a->ready_want = level;
}

static void flush_ready(aisboot *a)
{
    const uint8_t rec[3] = { 'P', PIN_READY, a->ready_want };

    if (a->ready == a->ready_want)
        return;
    a->ready = a->ready_want;
    send_all(a, rec, sizeof(rec));
}

/* A 32-bit value as the bytes the master clocks: two 16-bit words, the low
 * half first, each most significant byte first. */
static void queue_word(aisboot *a, uint32_t v)
{
    const uint8_t b[4] = { v >> 8, v, v >> 24, v >> 16 };

    for (unsigned i = 0; i < 4 && a->nreply < MAX_REPLY; i++)
        a->reply[a->nreply++] = b[i];
}

static uint32_t unqueue_word(const uint8_t *b)
{
    return (uint32_t)b[2] << 24 | b[3] << 16 | b[0] << 8 | b[1];
}

static void restart(aisboot *a)
{
    a->state = S_SYNC;
    a->need = 2;
    a->have = 0;
    a->nreply = a->reply_at = 0;
    a->booted = 0;
    a->spi_half = -1;
    a->miso_len = 0;
    free(a->data);
    a->data = NULL;
    a->crc = 0;
    a->crc_bytes = 0;
    a->crc_on = 0;
    a->nreq = 0;
}

/* TI's reference CRC (the bootloader's application note, appendix C): the
 * reflected CRC-32 of the IEEE polynomial, the register inverted around
 * every update so that chained calls equal one call over the whole. */
static uint32_t crc_update(uint32_t crc, const uint8_t *p, size_t n)
{
    crc = ~crc;
    while (n--) {
        crc ^= *p++;
        for (int i = 0; i < 8; i++)
            crc = crc & 1 ? crc >> 1 ^ 0xEDB88320 : crc >> 1;
    }
    return ~crc;
}

void aisboot_set_crcs(aisboot *a, const uint8_t *image, size_t len)
{
    size_t p = 4;

    free(a->want_crc);
    a->want_crc = NULL;
    a->nwant = 0;
    while (p + 4 <= len) {
        uint32_t op = image[p] | image[p + 1] << 8 | image[p + 2] << 16 | (uint32_t)image[p + 3] << 24;
        size_t skip;

        p += 4;
        if (p + 8 > len && op != OP_ENABLE_CRC && op != OP_DISABLE_CRC)
            break;
        switch (op) {
        case OP_ENABLE_CRC: case OP_DISABLE_CRC: skip = 0; break;
        case OP_REQUEST_CRC:
            a->want_crc = realloc(a->want_crc, (a->nwant + 1) * sizeof(*a->want_crc));
            a->want_crc[a->nwant++] = image[p] | image[p + 1] << 8 | image[p + 2] << 16 | (uint32_t)image[p + 3] << 24;
            skip = 8;
            break;
        case OP_SECTION_LOAD: {
            size_t size = image[p + 4] | image[p + 5] << 8 | image[p + 6] << 16 | (size_t)image[p + 7] << 24;

            skip = 8 + ((size + 3) & ~(size_t)3);
            break;
        }
        case OP_SECTION_FILL: case OP_SET: skip = 16; break;
        case OP_FUNCTION_EXEC: skip = 4 + 4 * (image[p + 2] | image[p + 3] << 8); break;
        default: return;
        }
        p += skip;
    }
}

static void command_done(aisboot *a, c66x_ais_cmd *c)
{
    c66x_ais one = { .ncmds = 1 };

    one.cmds[0] = *c;
    if (a->ops.command(a->opaque, &one)) {
        say(a, "command 0x%08x failed; boot stops", a->op);
        a->state = S_DEAD;
        return;
    }
    a->state = S_OPCODE;
    a->need = 4;
}

/* An opcode's operands are all in. */
static void operands_done(aisboot *a)
{
    c66x_ais_cmd c = { 0 };

    switch (a->op) {
    case OP_SECTION_LOAD:
        c.kind = C66X_AIS_LOAD;
        c.addr = a->args[0];
        c.size = a->args[1];
        c.data = a->data;
        say(a, "load 0x%08x 0x%x", c.addr, c.size);
        break;
    case OP_SECTION_FILL:
        c.kind = C66X_AIS_FILL;
        c.addr = a->args[0];
        c.size = a->args[1];
        c.arg[0] = a->args[2];
        c.arg[1] = a->args[3];
        c.nargs = 2;
        say(a, "fill 0x%08x 0x%x", c.addr, c.size);
        break;
    case OP_SET:
        c.kind = C66X_AIS_SET;
        c.arg[0] = a->args[0];
        c.addr = a->args[1];
        c.arg[1] = a->args[2];
        c.arg[2] = a->args[3];
        c.nargs = 3;
        say(a, "set 0x%08x = 0x%x", c.addr, c.arg[1]);
        break;
    case OP_FUNCTION_EXEC:
        c.kind = C66X_AIS_EXEC;
        c.addr = a->args[0] & 0xFFFF;
        c.nargs = a->args[0] >> 16;
        memcpy(c.arg, a->args + 1, c.nargs * sizeof(c.arg[0]));
        say(a, "exec %u", c.addr);
        break;
    default:                    /* the jumps */
        say(a, "%s 0x%08x", a->op == OP_JUMP ? "jump" : "jumpclose", a->args[0]);
        a->booted = 1;
        a->state = S_OPCODE;
        a->need = 4;
        a->ops.start(a->opaque, a->args[0]);
        send_ready(a, 1);
        return;
    }
    command_done(a, &c);
    free(a->data);
    a->data = NULL;
}

/* A word of the stream; the ROM's answer to it is queued. */
static void item(aisboot *a)
{
    uint32_t v = a->need == 2 ? (uint32_t)(a->word[0] << 8 | a->word[1]) : unqueue_word(a->word);

    switch (a->state) {
    case S_SYNC:
        if (v != SYNC_MASTER)
            break;
        a->reply[a->nreply++] = SYNC_SLAVE >> 8;
        a->reply[a->nreply++] = SYNC_SLAVE & 0xFF;
        a->state = S_PING;
        a->need = 4;
        return;
    case S_PING:
        if (v != OP_PING)
            break;
        queue_word(a, PING_REPLY);
        a->state = S_COUNT;
        return;
    case S_COUNT:
        queue_word(a, v);
        a->echo_left = a->echo_count = v;
        a->state = v ? S_ECHO : S_OPCODE;
        return;
    case S_ECHO:
        queue_word(a, v);
        if (!--a->echo_left)
            a->state = S_OPCODE;
        return;
    case S_OPCODE:
        a->op = v;
        queue_word(a, (v & 0x00FFFFFF) | 0x52000000);
        a->nargs = 0;
        switch (v) {
        case OP_SECTION_LOAD:   a->want_args = 2; break;
        case OP_SECTION_FILL:
        case OP_SET:            a->want_args = 4; break;
        case OP_FUNCTION_EXEC:  a->want_args = 1; break;
        case OP_JUMP:
        case OP_JUMP_CLOSE:     a->want_args = 1; break;
        case OP_REQUEST_CRC:
            if (a->nreq < a->nwant)
                queue_word(a, a->want_crc[a->nreq]);
            else
                queue_word(a, a->crc);
            say(a, "request crc %u: 0x%08x over %llu bytes", a->nreq, a->crc,
                (unsigned long long)a->crc_bytes);
            a->nreq++;
            a->crc = 0;
            a->crc_bytes = 0;
            return;
        case OP_ENABLE_CRC:
        case OP_DISABLE_CRC:
            a->crc_on = v == OP_ENABLE_CRC;
            say(a, "%s crc", a->crc_on ? "enable" : "disable");
            return;
        default:
            say(a, "unknown opcode 0x%08x; boot stops", v);
            a->state = S_DEAD;
            return;
        }
        a->state = S_ARGS;
        return;
    case S_ARGS:
        a->args[a->nargs++] = v;
        if (a->op == OP_FUNCTION_EXEC && a->nargs == 1) {
            if ((v >> 16) > 7) {
                say(a, "exec with %u arguments; boot stops", v >> 16);
                a->state = S_DEAD;
                return;
            }
            a->want_args = 1 + (v >> 16);
        }
        if (a->nargs < a->want_args)
            return;
        if (a->op == OP_SECTION_LOAD && a->args[1]) {
            a->data_len = (a->args[1] + 3) & ~3u;
            a->data = malloc(a->data_len);
            a->data_got = 0;
            a->state = S_DATA;
            return;
        }
        operands_done(a);
        return;
    case S_DATA:
        for (unsigned i = 0; i < 4; i++)
            a->data[a->data_got + i] = (uint8_t[4]){ v, v >> 8, v >> 16, v >> 24 }[i];
        a->data_got += 4;
        if (a->data_got == a->data_len)
            operands_done(a);
        return;
    default:
        return;
    }
    say(a, "out of sync at 0x%08x; boot stops", v);
    a->state = S_DEAD;
}

/* One byte the master clocked. The byte it gets back is the one the ROM had
 * queued before this one arrived. */
static uint8_t clock_byte(aisboot *a, uint8_t b)
{
    uint8_t back = 0;

    /* The core runs: the bytes are the program's SPI, in 16-bit words, and
     * what it has loaded to shift out answers them, 0 when nothing is. */
    if (a->booted && a->ops.spi) {
        if (a->miso_len) {
            back = a->miso[a->miso_head++ % MISO_MAX];
            a->miso_len--;
        }
        if (a->spi_half < 0) {
            a->spi_half = b;
        } else {
            a->ops.spi(a->opaque, a->spi_half << 8 | b);
            a->spi_half = -1;
        }
        return back;
    }

    /* While the ROM has a reply to give, what the master clocks in is the
     * filler of a read. */
    if (a->reply_at < a->nreply) {
        back = a->reply[a->reply_at++];
        if (a->reply_at == a->nreply)
            a->reply_at = a->nreply = 0;
        return back;
    }
    if (a->state == S_DEAD)
        return 0;
    a->word[a->have++] = b;
    if (a->have < a->need)
        return back;
    a->have = 0;
    if (a->crc_on && a->state >= S_OPCODE) {
        uint32_t v = unqueue_word(a->word);
        const uint8_t le[4] = { v, v >> 8, v >> 16, v >> 24 };

        /* The request and disable opcodes close the span they check. */
        if (!(a->state == S_OPCODE && (v == OP_REQUEST_CRC || v == OP_DISABLE_CRC))) {
            a->crc = crc_update(a->crc, le, 4);
            a->crc_bytes += 4;
        }
    }
    item(a);
    return back;
}

void aisboot_spi_reply(aisboot *a, uint16_t word)
{
    if (a->miso_len + 2 > MISO_MAX)
        return;
    a->miso[(a->miso_head + a->miso_len++) % MISO_MAX] = word >> 8;
    a->miso[(a->miso_head + a->miso_len++) % MISO_MAX] = word;
}

void aisboot_pin(aisboot *a, unsigned pin, int level)
{
    const uint8_t rec[3] = { 'P', pin, !!level };

    send_all(a, rec, sizeof(rec));
}

static void pin(aisboot *a, int which, int level)
{
    if (which != PIN_RESET) {
        if (a->ops.pin)
            a->ops.pin(a->opaque, which, level);
        return;
    }
    say(a, "reset %d", level);
    a->ops.reset(a->opaque, level);
    if (!level) {
        restart(a);
        send_ready(a, 0);
    }
    flush_ready(a);
}

/* One record of the host's, or 0 while it is not all here. */
static size_t record(aisboot *a, const uint8_t *p, size_t len)
{
    if (p[0] == 'P') {
        if (len < 3)
            return 0;
        pin(a, p[1], p[2]);
        return 3;
    }
    if (p[0] == 'D') {
        unsigned n;

        if (len < 2 || len < 2u + (n = p[1]))
            return 0;
        for (unsigned i = 0; i < n; i++)
            a->out[i] = clock_byte(a, p[2 + i]);
        send_all(a, (const uint8_t[]){ 'D', n }, 2);
        send_all(a, a->out, n);
        flush_ready(a);
        return 2 + n;
    }
    a->state = S_DEAD;
    return len;
}

int aisboot_serve(aisboot *a, int timeout_ms)
{
    struct pollfd pfd = { .fd = a->fd, .events = POLLIN };
    ssize_t n;
    size_t at = 0;

    if (poll(&pfd, 1, timeout_ms) <= 0)
        return 0;
    n = read(a->fd, a->in + a->nin, IN_SIZE - a->nin);
    if (n <= 0)
        return -1;
    a->nin += n;
    if (!a->hello) {
        if (a->nin < 4)
            return 0;
        if (memcmp(a->in, "AIS1", 4)) {
            fprintf(stderr, "the AIS boot host does not say AIS1\n");
            return -1;
        }
        send_all(a, (const uint8_t *)"AIS1", 4);
        a->hello = 1;
        send_ready(a, 0);
        flush_ready(a);
        say(a, "hello");
        at = 4;
    }
    for (size_t len; at < a->nin && (len = record(a, a->in + at, a->nin - at)); )
        at += len;
    memmove(a->in, a->in + at, a->nin - at);
    a->nin -= at;
    return 0;
}

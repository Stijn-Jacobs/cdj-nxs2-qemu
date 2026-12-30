/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "soc_uhpi.h"
#include "host_sock.h"

#include <inttypes.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

#define HPIC_HWOB   (1u << 0)
#define HPIC_DSPINT (1u << 1)
#define HPIC_HINT   (1u << 2)
#define HPIC_HRDY   (1u << 3)
/* The host's own: two address registers instead of one, and which of them a
 * HPIA cycle means (set: HPIAR, for reads; clear: HPIAW, for writes). */
#define HPIC_DUALHPIA (1u << 9)
#define HPIC_HPIASEL  (1u << 11)
#define HPIC_HOST_BITS (HPIC_DUALHPIA | HPIC_HPIASEL)

/* What the host reads of the HPIC: bits 6 and 3 are fixed, HWOB is also in
 * HWOBSTAT (bit 8), HRDY is always set. */
#define HPIC_HOST_FIXED 0x48

#define HOST_PIN_RESET  0

enum { CYCLE, PIN, BURST, SYNC };
enum { HCNTL_HPIC, HCNTL_HPIA, HCNTL_HPID_INC, HCNTL_HPID };
enum { PIN_RESET = HOST_PIN_RESET, PIN_VERSION, PIN_SETTLE, PIN_JOINED, PIN_ADDRESS };

#define HPI_VERSION     3
#define HPI_VERSION_AHEAD 2     /* from which the host takes words ahead */
#define HPI_VERSION_SHARE 3     /* and L2 as shared memory */
/* Words offered after a read: the rest of its 256-byte block, 63 at most. */
#define READAHEAD_BLOCK 256

/* The longest record: a burst of 65535 half-words. */
#define IN_SIZE     (4 + 2 * 65535)

struct uhpi {
    uhpi_ops ops;
    void *opaque;
    int fd, hello;
    FILE *log;
    uint32_t hpic, hpiaw, hpiar, data;
    int fetched;                /* data holds the word a read cycle began */
    int readahead;              /* the host asked for version 2 */
    uint8_t ra_tag;             /* the read the host was last offered words after */
    uint32_t ra_next;           /* and the address after its word */
    int boot_rom;               /* HINT says the boot ROM waits for the host */
    uint16_t host_hpic;         /* what the host was last told */
    int hint_level;             /* the pin as the host was last told, -1 for never */
    uint8_t *in;
    size_t nin;
    const c66x_ais *script;
    uint8_t *seen[64];          /* per script section, a word's byte: written */
    unsigned bad, good;
    uint32_t bad_addr, bad_got, bad_want;
};

uhpi *uhpi_new(const uhpi_ops *ops, void *opaque, int fd, FILE *log)
{
    uhpi *h = calloc(1, sizeof(*h));

    h->ops = *ops;
    h->opaque = opaque;
    h->fd = fd;
    h->log = log;
    h->hint_level = -1;
    h->in = malloc(IN_SIZE);
    return h;
}

void uhpi_log(uhpi *h, const char *fmt, ...)
{
    va_list ap;

    if (!h->log)
        return;
    va_start(ap, fmt);
    vfprintf(h->log, fmt, ap);
    va_end(ap);
    fputc('\n', h->log);
}

void uhpi_close(uhpi *h)
{
    if (h->log)
        fclose(h->log);
    if (h->fd >= 0)
        sock_close(h->fd);
    for (unsigned i = 0; i < 64; i++)
        free(h->seen[i]);
    free(h->in);
    free(h);
}

static void send_bytes(uhpi *h, const uint8_t *rec)
{
    if (h->fd >= 0 && sock_send(h->fd, rec, 4) != 4)
        shutdown(h->fd, SHUT_RDWR);
}

static void send_record(uhpi *h, uint8_t tag, uint8_t a, uint16_t data);

/* Moves one address register, and with it the other one while the host has
 * them as a single HPIA. */
static void set_hpia(uhpi *h, int read, uint32_t addr)
{
    int dual = h->hpic & HPIC_DUALHPIA;

    if (read || !dual)
        h->hpiar = addr;
    if (!read || !dual)
        h->hpiaw = addr;
}

/* The words after the one a read of tag has just returned (HPIAR is already past
 * it), in the order the host's next reads give them. */
static void offer_readahead(uhpi *h, uint8_t tag)
{
    uint32_t word = (h->hpiar - 4) & ~3u;
    unsigned n = ((word | (READAHEAD_BLOCK - 1)) - word) / 4;
    uint8_t buf[4 * (1 + 2 * 63)];
    uint8_t *p = buf;

    if (!n || !h->ops.readable || !h->ops.readable(h->opaque, word + 4, 4 * n))
        n = 0;
    *p++ = 'N';
    *p++ = tag;
    *p++ = 2 * n;
    *p++ = 0;
    for (unsigned i = 1; i <= n; i++) {
        uint32_t v = h->ops.read(h->opaque, word + 4 * i);
        uint16_t first = h->hpic & HPIC_HWOB ? v : v >> 16;
        uint16_t second = h->hpic & HPIC_HWOB ? v >> 16 : v;

        *p++ = 'A'; *p++ = tag; *p++ = first; *p++ = first >> 8;
        *p++ = 'A'; *p++ = tag; *p++ = second; *p++ = second >> 8;
    }
    if (sock_send(h->fd, buf, p - buf) != p - buf)
        shutdown(h->fd, SHUT_RDWR);
    h->ra_tag = tag;
    h->ra_next = word + 4;
    if (n)
        uhpi_log(h, "readahead %08x %u", word + 4, n);
}

static void send_record(uhpi *h, uint8_t tag, uint8_t a, uint16_t data)
{
    const uint8_t rec[4] = { tag, a, data, data >> 8 };

    send_bytes(h, rec);
}

static uint16_t hpic_for_host(const uhpi *h)
{
    return HPIC_HOST_FIXED | (h->hpic & HPIC_HWOB ? 0x101 : 0) |
           (h->hpic & (HPIC_DSPINT | HPIC_HINT | HPIC_HOST_BITS));
}

/* Tells the host what changed in the HPIC, and of HINT as a pin. */
static void push_hpic(uhpi *h)
{
    uint16_t now = hpic_for_host(h);
    int hint = !(h->hpic & HPIC_HINT);

    if (now != h->host_hpic) {
        h->host_hpic = now;
        send_record(h, 'C', 0, now);
    }
    if (hint != h->hint_level) {
        if (h->hint_level >= 0)
            uhpi_log(h, "hint %d", !hint);
        h->hint_level = hint;
        send_record(h, 'P', 0, hint);
    }
}

static void verify_word(uhpi *h, uint32_t addr, uint32_t val);

static void word_write(uhpi *h, unsigned hcntl)
{
    uint32_t addr = h->hpiaw & ~3u;

    if (h->script)
        verify_word(h, addr, h->data);
    uhpi_log(h, "hpid%s w %08x %08x", hcntl == HCNTL_HPID_INC ? "+" : "", addr,
             h->data);
    h->ops.write(h->opaque, addr, h->data);
}

/* One half-word cycle. The most significant half-word comes first unless
 * HWOB is set. */
static uint16_t cycle(uhpi *h, unsigned hcntl, unsigned hhwil, int read,
                      uint16_t data)
{
    int ms = hhwil == (h->hpic & HPIC_HWOB);
    unsigned shift = ms ? 16 : 0;
    /* the address register this cycle is about */
    int rd = hcntl == HCNTL_HPIA && h->hpic & HPIC_DUALHPIA ? !!(h->hpic & HPIC_HPIASEL) : read;
    uint32_t hpia = rd ? h->hpiar : h->hpiaw;
    uint16_t out = 0;

    switch (hcntl) {
    case HCNTL_HPIC:
        if (read)
            return hpic_for_host(h);
        uhpi_log(h, "hpic w %04x", data);
        h->hpic = (h->hpic & ~(HPIC_HWOB | HPIC_HOST_BITS)) | (data & (HPIC_HWOB | HPIC_HOST_BITS));
        h->hpic &= ~(data & HPIC_HINT);
        if (data & HPIC_DSPINT) {
            int rising = !(h->hpic & HPIC_DSPINT);

            h->hpic |= HPIC_DSPINT;
            push_hpic(h);
            if (rising) {
                uhpi_log(h, "dspint 1");
                h->ops.dspint(h->opaque, 1);
            }
        }
        push_hpic(h);
        return 0;
    case HCNTL_HPIA:
        if (read)
            return hpia >> shift;
        hpia = (hpia & ~(0xFFFFu << shift)) | (uint32_t)data << shift;
        set_hpia(h, rd, hpia);
        if (hhwil)
            uhpi_log(h, "hpia w %08x", hpia);
        return 0;
    default:
        break;
    }
    if (read) {
        if (!hhwil || !h->fetched) {
            h->data = h->ops.read(h->opaque, hpia & ~3u);
            h->fetched = 1;
        }
        out = h->data >> shift;
    } else {
        h->data = (h->data & ~(0xFFFFu << shift)) | (uint32_t)data << shift;
    }
    if (hhwil) {
        if (read)
            uhpi_log(h, "hpid%s r %08x %08x", hcntl == HCNTL_HPID_INC ? "+" : "",
                     hpia & ~3u, h->data);
        else
            word_write(h, hcntl);
        h->fetched = 0;
        if (hcntl == HCNTL_HPID_INC)
            set_hpia(h, read, hpia + 4);
    }
    return out;
}

static void boot_ready(uhpi *h)
{
    if (h->boot_rom && h->hello) {
        h->hpic |= HPIC_HINT;
        push_hpic(h);
    }
}

void uhpi_boot_rom(uhpi *h)
{
    h->boot_rom = 1;
    boot_ready(h);
}

static void pin(uhpi *h, unsigned id, unsigned level)
{
    uhpi_log(h, "pin %u %u", id, level);
    if (id == HOST_PIN_RESET) {
        h->ops.reset(h->opaque, level);
        /* the reset clears HINT; the ROM sets it when it has started */
        if (!level) {
            h->hpic &= ~HPIC_HINT;
            push_hpic(h);
        } else {
            boot_ready(h);
        }
    }
}

/* Says where the host finds L2, for it to read and write itself. */
static void offer_memory(uhpi *h)
{
    uint32_t id = 0;
    int there = !h->log && h->ops.offer && h->ops.offer(h->opaque, &id);

    if (there)
        send_record(h, 'M', 0, id);
    send_record(h, 'M', there ? 1 : 2, id >> 16);
}

/* One record from the front of the input; returns its length, 0 when only
 * part of it has arrived. */
static size_t record(uhpi *h, const uint8_t *p, size_t avail)
{
    unsigned hcntl = p[0] >> 5 & 3, hhwil = p[0] >> 4 & 1;
    uint16_t data = p[1] | p[2] << 8;

    if (avail < 4)
        return 0;
    switch (p[0] & 3) {
    case CYCLE:
        if (p[0] & 0x80) {
            send_record(h, 'R', p[3], cycle(h, hcntl, hhwil, 1, 0));
            if (h->readahead && hhwil && hcntl == HCNTL_HPID_INC)
                offer_readahead(h, p[3]);
        } else
            cycle(h, hcntl, hhwil, 0, data);
        return 4;
    case PIN:
        if (p[1] == PIN_VERSION) {
            h->readahead = p[2] >= HPI_VERSION_AHEAD;
            send_record(h, 'V', 0, HPI_VERSION);
            if (p[2] >= HPI_VERSION_SHARE)
                offer_memory(h);
        } else if (p[1] == PIN_SETTLE) {
            /* the host served p[3] words itself after the read of tag p[2] */
            if (h->readahead && h->ra_next && p[2] == h->ra_tag) {
                set_hpia(h, 1, h->ra_next + 4 * p[3]);
                h->ra_next = 0;
                uhpi_log(h, "readahead served %u", p[3]);
            }
        } else if (p[1] == PIN_JOINED) {
            uhpi_log(h, "L2 shared %u", p[2]);
            if (h->ops.joined)
                h->ops.joined(h->opaque, p[2]);
        } else if (p[1] == PIN_ADDRESS) {
            uint32_t addr;

            if (avail < 8)
                return 0;
            addr = p[4] | p[5] << 8 | p[6] << 16 | (uint32_t)p[7] << 24;
            *(p[2] ? &h->hpiar : &h->hpiaw) = addr;
            uhpi_log(h, "hpia%c = %08x", p[2] ? 'r' : 'w', addr);
            return 8;
        } else {
            pin(h, p[1], p[2]);
        }
        return 4;
    case BURST:
        if (avail < 4 + 2 * (size_t)data)
            return 0;
        for (unsigned i = 0; i < data; i++)
            cycle(h, hcntl, hhwil ^ (i & 1), 0, p[4 + 2 * i] | p[5 + 2 * i] << 8);
        return 4 + 2 * (size_t)data;
    default:
        send_record(h, 'S', p[3], 0);
        return 4;
    }
}

/* The whole records of the input. */
static int apply(uhpi *h)
{
    size_t at = 0;

    if (!h->hello) {
        if (h->nin < 4)
            return 0;
        if (memcmp(h->in, "HPI1", 4)) {
            fprintf(stderr, "the HPI host does not say HPI1\n");
            return -1;
        }
        send_bytes(h, (const uint8_t *)"HPI1");
        h->hello = 1;
        h->host_hpic = hpic_for_host(h);
        send_record(h, 'C', 0, h->host_hpic);
        uhpi_log(h, "hello");
        boot_ready(h);
        at = 4;
    }
    for (size_t len; at < h->nin && (len = record(h, h->in + at, h->nin - at)); )
        at += len;
    memmove(h->in, h->in + at, h->nin - at);
    h->nin -= at;
    return 0;
}

int uhpi_serve(uhpi *h, int timeout_ms)
{
    ssize_t n = sock_recv_within(h->fd, h->in + h->nin, IN_SIZE - h->nin, timeout_ms);

    if (n == SOCK_NOTHING)
        return 0;
    if (n <= 0)
        return -1;
    if (h->ops.arrived)
        h->ops.arrived(h->opaque, h->in + h->nin, n);
    h->nin += n;
    return apply(h);
}

int uhpi_fd(const uhpi *h)
{
    return h->fd;
}

int uhpi_feed(uhpi *h, const uint8_t *bytes, size_t n)
{
    while (n) {
        size_t part = n < IN_SIZE - h->nin ? n : IN_SIZE - h->nin;

        memcpy(h->in + h->nin, bytes, part);
        h->nin += part;
        bytes += part;
        n -= part;
        if (apply(h) < 0)
            return -1;
    }
    return 0;
}

uint32_t uhpi_dsp_read(uhpi *h, uint32_t off)
{
    return off == UHPI_HPIC ? h->hpic | HPIC_HRDY : off == UHPI_HPIAR ? h->hpiar : h->hpiaw;
}

/* The DSP's own HPIC: a 1 in DSPINT clears it, a 1 in HINT sets it. */
void uhpi_dsp_write(uhpi *h, uint32_t val)
{
    int cleared = h->hpic & val & HPIC_DSPINT;

    h->hpic = (h->hpic & ~(val & HPIC_DSPINT)) | (val & HPIC_HINT);
    push_hpic(h);
    if (cleared) {
        uhpi_log(h, "dspint 0");
        h->ops.dspint(h->opaque, 0);
    }
}

void uhpi_verify(uhpi *h, const c66x_ais *ais)
{
    h->script = ais;
    for (unsigned i = 0; i < ais->ncmds; i++)
        if (ais->cmds[i].kind == C66X_AIS_LOAD || ais->cmds[i].kind == C66X_AIS_FILL)
            h->seen[i] = calloc(1, (ais->cmds[i].size + 3) / 4);
}

static uint32_t le32(const uint8_t *p, unsigned n)
{
    uint32_t v = 0;

    while (n--)
        v = v << 8 | p[n];
    return v;
}

/* Checks the word the host writes at addr against the script. */
static void verify_word(uhpi *h, uint32_t addr, uint32_t val)
{
    for (unsigned i = 0; i < h->script->ncmds; i++) {
        const c66x_ais_cmd *c = &h->script->cmds[i];
        uint32_t want, mask = 0xFFFFFFFFu;

        if (c->kind == C66X_AIS_SET && c->addr == addr) {
            want = c->arg[1];
            mask = 0xFFFFFFFFu >> (32 - (8u << (c->arg[0] & 3)));
        } else if ((c->kind == C66X_AIS_LOAD || c->kind == C66X_AIS_FILL) &&
                   addr - c->addr < c->size) {
            uint32_t off = addr - c->addr;
            unsigned n = c->size - off < 4 ? c->size - off : 4;

            want = c->kind == C66X_AIS_LOAD ? le32(c->data + off, n) : c->arg[1];
            mask = 0xFFFFFFFFu >> (32 - 8 * n);
            h->seen[i][off / 4] = 1;
        } else {
            continue;
        }
        if ((val ^ want) & mask) {
            if (!h->bad++) {
                h->bad_addr = addr;
                h->bad_got = val & mask;
                h->bad_want = want & mask;
            }
            return;
        }
        h->good++;
        return;
    }
}

unsigned uhpi_verify_report(const uhpi *h, uint32_t start)
{
    unsigned missing = 0;

    for (unsigned i = 0; i < h->script->ncmds; i++)
        for (unsigned w = 0; h->seen[i] && w < (h->script->cmds[i].size + 3) / 4; w++)
            missing += !h->seen[i][w];
    printf("hpi verify: %u words written as the script has them, %u differ, "
           "%u script words never written\n", h->good, h->bad, missing);
    if (h->bad)
        printf("hpi verify: first difference at 0x%08x: got 0x%08x, script 0x%08x\n",
               h->bad_addr, h->bad_got, h->bad_want);
    if (start && start != h->script->entry)
        printf("hpi verify: core started at 0x%08x, script jumps to 0x%08x\n",
               start, h->script->entry);
    return h->bad;
}

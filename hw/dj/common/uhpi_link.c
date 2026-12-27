/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A C674x DSP's UHPI as its host sees it (see uhpi_link.h): a 16-bit device
 * on the host's bus, which the firmware reaches with 32-bit accesses only.
 * Address bits A2 and A3 are HCNTL1 and HCNTL0, so
 *
 *   +0x00, +0x10  HPIC
 *   +0x08         HPIA (with HPIC bit 9 set, bit 11 picks HPIAR or HPIAW)
 *   +0x04, +0x14  HPID with autoincrement
 *   +0x0C, +0x1C  HPID without
 *
 * and the bus controller splits each 32-bit access into two half-word cycles,
 * A1 = 0 (HHWIL 0: the high half on a big-endian bus, the low half on a
 * little-endian one) and then A1 = 1.
 *
 * The cycles go to c6747run over the chardev in the hpi1 protocol
 * (c6x/soc_uhpi.h). Writes are posted. HPIC reads come from the last HPIC
 * the runner reported, with this side's own writes applied at once; only
 * HPID reads wait for the runner, with the BQL let go, so the main loop
 * keeps delivering the chardev.
 *
 * On a board that asks for it the posted writes gather here and go out
 * together: before the next read, at an HPIC write, when the buffer is full,
 * or as soon as the main loop runs.
 *
 * Each wait is a round trip to an interpreted DSP, and the firmware reads
 * its 256-byte blocks a word at a time, so a runner that speaks version 2
 * offers the rest of the block with the first read, and the reads after it
 * are served here, from the words as they were when that read was applied.
 * They are dropped before this side sends anything else, so a write by the
 * MCU is never read back stale; the DSP's own stores to the block are
 * excluded by the firmware's handshake (see soc_uhpi.h).
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/main-loop.h"
#include "qemu/thread.h"
#include "qapi/error.h"
#include "chardev/char-fe.h"
#include "system/runstate.h"
#include "uhpi_link.h"

#define HPI_WINDOW          0x20
#define HPI_READ_WAIT_MS    5000

#define HPIC_HWOB           0x0001
#define HPIC_DSPINT         0x0002
#define HPIC_HINT           0x0004
/* HPIASEL and DUALHPIA: the host's own */
#define HPIC_HOST_BITS      0x0a00

enum { HCNTL_HPIC, HCNTL_HPIA, HCNTL_HPID_INC, HCNTL_HPID };
enum { REC_CYCLE, REC_PIN };
enum { PIN_VERSION = 1, PIN_SETTLE };

#define HPI_VERSION         2
/* The runner offers at most 63 words after a read: two half-words each. */
#define RA_HALVES           126
/* Bytes of posted records gathered before they go out: 256 half-words */
#define OUT_MAX             1024

struct UhpiLink {
    MemoryRegion iomem, alias;
    CharFrontend chr;
    bool low_first;             /* HHWIL 0 carries the low half of a word */
    bool gather;
    uint8_t out[OUT_MAX];
    unsigned nout;
    QEMUBH *flush_bh;
    bool open;                  /* the runner answered the hello */
    uint8_t in[8];
    unsigned nin;
    unsigned hello_left;        /* bytes of "HPI1" still to come */
    uint16_t hpic;              /* the HPIC as the host reads it */
    qemu_irq hint;              /* the host pin HINT is on, or NULL */
    uint8_t tag;
    QemuMutex lock;
    QemuCond reply;
    uint16_t replies[2];
    unsigned nreplies;
    unsigned timeouts;
    /* The words offered after the last read of an autoincrementing HPID */
    bool ra_ok;                 /* the runner speaks version 2 */
    bool ra_live;               /* ra_halves may serve reads */
    uint8_t ra_tag;             /* the read they follow */
    int ra_n;                   /* half-words announced, -1 until then */
    unsigned ra_got, ra_pos;
    unsigned ra_served;         /* words served from them */
    uint16_t ra_halves[RA_HALVES];
};

static void link_flush(void *opaque)
{
    UhpiLink *s = opaque;

    if (s->nout) {
        qemu_chr_fe_write_all(&s->chr, s->out, s->nout);
        s->nout = 0;
    }
}

/* Queues records that go out in one send; whoever waits for an answer
 * flushes. */
static void link_queue(UhpiLink *s, const uint8_t *recs, unsigned len)
{
    if (!s->open) {
        return;
    }
    if (!s->gather) {
        qemu_chr_fe_write_all(&s->chr, recs, len);
        return;
    }
    if (s->nout + len > OUT_MAX) {
        link_flush(s);
    }
    if (!s->nout) {
        qemu_bh_schedule(s->flush_bh);
    }
    memcpy(s->out + s->nout, recs, len);
    s->nout += len;
    if (s->nout == OUT_MAX) {
        link_flush(s);
    }
}

static void link_send(UhpiLink *s, uint8_t b0, uint8_t b1, uint8_t b2,
                      uint8_t b3)
{
    const uint8_t rec[4] = { b0, b1, b2, b3 };

    link_queue(s, rec, sizeof(rec));
}

static uint32_t link_word(const UhpiLink *s, const uint16_t *halves)
{
    return s->low_first ? (uint32_t)halves[1] << 16 | halves[0]
                        : (uint32_t)halves[0] << 16 | halves[1];
}

static void link_cycle_write(UhpiLink *s, unsigned hcntl, unsigned hhwil,
                             uint16_t data)
{
    link_send(s, hcntl << 5 | hhwil << 4 | REC_CYCLE, data, data >> 8, 0);
}

/* Both cycles of a 32-bit write in one send: between two, the DSP could take
 * and clear the DSPINT of the first half and be interrupted by the second. */
static void link_word_write(UhpiLink *s, unsigned hcntl, uint32_t val)
{
    uint16_t first = s->low_first ? val : val >> 16;
    uint16_t second = s->low_first ? val >> 16 : val;
    const uint8_t recs[8] = {
        hcntl << 5 | REC_CYCLE, first, first >> 8, 0,
        hcntl << 5 | 1 << 4 | REC_CYCLE, second, second >> 8, 0,
    };

    link_queue(s, recs, sizeof(recs));
}

/* Stops serving offered words, and tells the runner how many were served so
 * its HPIA is where the MCU's would be. Before anything else goes to it. */
static void link_ra_settle(UhpiLink *s)
{
    unsigned served;

    qemu_mutex_lock(&s->lock);
    s->ra_live = false;
    served = s->ra_served;
    s->ra_served = 0;
    qemu_mutex_unlock(&s->lock);
    if (served) {
        link_send(s, REC_PIN, PIN_SETTLE, s->ra_tag, served);
    }
}

/* The HPIC rules the runner applies, so a write reads back at once. */
static void link_hpic_write(UhpiLink *s, uint16_t data)
{
    s->hpic = (s->hpic & ~(HPIC_HWOB | 0x100 | HPIC_HOST_BITS)) |
              (data & (HPIC_HWOB | HPIC_HOST_BITS)) |
              (data & HPIC_HWOB ? 0x100 : 0);
    s->hpic &= ~(data & HPIC_HINT);
    s->hpic |= data & HPIC_DSPINT;
}

/*
 * Whether a read may wait on for its answer. When QEMU ends, the main loop
 * waits for the CPU and delivers no more answers, so each word would take the
 * whole HPI_READ_WAIT_MS, and one LDM reads many.
 */
static bool link_may_wait(int64_t deadline)
{
    return qemu_clock_get_ms(QEMU_CLOCK_REALTIME) < deadline &&
           !runstate_check(RUN_STATE_SHUTDOWN);
}

/* Two read cycles of one word, answered in order. */
static uint32_t link_read_word(UhpiLink *s, unsigned hcntl)
{
    int64_t deadline = qemu_clock_get_ms(QEMU_CLOCK_REALTIME) +
                       HPI_READ_WAIT_MS;
    bool had_bql = bql_locked();
    uint32_t v = 0xffffffff;
    unsigned half;

    if (!s->open) {
        return v;
    }
    if (hcntl != HCNTL_HPID_INC || !s->ra_ok) {
        link_ra_settle(s);
    } else {
        qemu_mutex_lock(&s->lock);
        if (s->ra_live) {
            if (had_bql) {
                bql_unlock();
            }
            while (s->ra_live && s->ra_pos + 2 > s->ra_got &&
                   (s->ra_n < 0 || s->ra_pos < s->ra_n) &&
                   link_may_wait(deadline)) {
                qemu_cond_timedwait(&s->reply, &s->lock, 100);
            }
            if (had_bql) {
                qemu_mutex_unlock(&s->lock);
                bql_lock();
                qemu_mutex_lock(&s->lock);
            }
        }
        if (s->ra_live && s->ra_pos + 2 <= s->ra_got) {
            v = link_word(s, &s->ra_halves[s->ra_pos]);
            s->ra_pos += 2;
            s->ra_served++;
            qemu_mutex_unlock(&s->lock);
            return v;
        }
        qemu_mutex_unlock(&s->lock);
        link_ra_settle(s);
        qemu_mutex_lock(&s->lock);
        s->ra_tag = s->tag + 1;
        s->ra_live = true;
        s->ra_n = -1;
        s->ra_got = s->ra_pos = 0;
        qemu_mutex_unlock(&s->lock);
    }
    qemu_mutex_lock(&s->lock);
    s->nreplies = 0;
    qemu_mutex_unlock(&s->lock);
    for (half = 0; half < 2; half++) {
        link_send(s, 0x80 | hcntl << 5 | half << 4 | REC_CYCLE, 0, 0,
                  s->tag++);
    }
    link_flush(s);
    if (had_bql) {
        bql_unlock();
    }
    qemu_mutex_lock(&s->lock);
    while (s->nreplies < 2 && link_may_wait(deadline)) {
        qemu_cond_timedwait(&s->reply, &s->lock, 100);
    }
    if (s->nreplies == 2) {
        v = link_word(s, s->replies);
    } else if (!runstate_check(RUN_STATE_SHUTDOWN) && s->timeouts++ < 4) {
        warn_report("uhpi: no answer from the DSP host port in %u ms",
                    HPI_READ_WAIT_MS);
    }
    qemu_mutex_unlock(&s->lock);
    if (had_bql) {
        bql_lock();
    }
    return v;
}

static uint64_t uhpi_read(void *opaque, hwaddr off, unsigned size)
{
    UhpiLink *s = opaque;
    unsigned hcntl = (off >> 2 & 1) << 1 | (off >> 3 & 1);
    uint32_t v;

    if (hcntl == HCNTL_HPIC) {
        /* a host that polls it waits for what its writes bring about */
        link_flush(s);
        v = (uint32_t)s->hpic << 16 | s->hpic;
    } else if (hcntl == HCNTL_HPIA) {
        v = 0;
    } else {
        v = link_read_word(s, hcntl);
    }
    return size == 4 ? v : !(off & 2) == s->low_first ? v & 0xffff : v >> 16;
}

static void uhpi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    UhpiLink *s = opaque;
    unsigned hcntl = (off >> 2 & 1) << 1 | (off >> 3 & 1);

    link_ra_settle(s);
    if (size == 4) {
        if (hcntl == HCNTL_HPIC) {
            link_hpic_write(s, val);
        }
        link_word_write(s, hcntl, val);
    } else {
        if (hcntl == HCNTL_HPIC) {
            link_hpic_write(s, val);
        }
        link_cycle_write(s, hcntl, off >> 1 & 1, val);
    }
    if (hcntl == HCNTL_HPIC) {
        link_flush(s);
    }
}

#define UHPI_OPS(e) { .read = uhpi_read, .write = uhpi_write, .endianness = e, \
                      .valid = { .min_access_size = 2, .max_access_size = 4 } }
static const MemoryRegionOps uhpi_ops_be = UHPI_OPS(DEVICE_BIG_ENDIAN);
static const MemoryRegionOps uhpi_ops_le = UHPI_OPS(DEVICE_LITTLE_ENDIAN);

static void link_record(UhpiLink *s, const uint8_t *r)
{
    uint16_t data = r[2] | r[3] << 8;

    switch (r[0]) {
    case 'R':
        qemu_mutex_lock(&s->lock);
        if (s->nreplies < 2) {
            s->replies[s->nreplies++] = data;
        }
        qemu_cond_signal(&s->reply);
        qemu_mutex_unlock(&s->lock);
        break;
    case 'C':
        s->hpic = (data & ~HPIC_HOST_BITS) | (s->hpic & HPIC_HOST_BITS);
        /* the DSP touched its HPIC: whatever was offered may be out of date */
        qemu_mutex_lock(&s->lock);
        s->ra_live = false;
        qemu_mutex_unlock(&s->lock);
        break;
    case 'P':
        if (r[1] == 0) {
            qemu_set_irq(s->hint, data);
        }
        qemu_mutex_lock(&s->lock);
        s->ra_live = false;
        qemu_mutex_unlock(&s->lock);
        break;
    case 'V':
        s->ra_ok = data >= HPI_VERSION;
        break;
    case 'N':
    case 'A':
        qemu_mutex_lock(&s->lock);
        if (s->ra_live && r[1] == s->ra_tag) {
            if (r[0] == 'N') {
                s->ra_n = data <= RA_HALVES ? data : 0;
            } else if (s->ra_got < RA_HALVES) {
                s->ra_halves[s->ra_got++] = data;
            }
            qemu_cond_signal(&s->reply);
        }
        qemu_mutex_unlock(&s->lock);
        break;
    }
}

static int link_can_receive(void *opaque)
{
    return 4;
}

static void link_receive(void *opaque, const uint8_t *buf, int size)
{
    UhpiLink *s = opaque;
    int i;

    for (i = 0; i < size; i++) {
        if (s->hello_left) {
            if (buf[i] == "HPI1"[4 - s->hello_left] && !--s->hello_left) {
                s->open = true;
                info_report("uhpi: the DSP's host port is connected");
                link_send(s, REC_PIN, PIN_VERSION, HPI_VERSION, 0);
            }
            continue;
        }
        s->in[s->nin++] = buf[i];
        if (s->nin == 4) {
            link_record(s, s->in);
            s->nin = 0;
        }
    }
}

static void link_event(void *opaque, QEMUChrEvent event)
{
    UhpiLink *s = opaque;

    if (event == CHR_EVENT_OPENED) {
        s->hello_left = 4;
        s->nin = 0;
        qemu_chr_fe_write_all(&s->chr, (const uint8_t *)"HPI1", 4);
    } else if (event == CHR_EVENT_CLOSED) {
        s->open = false;
        qemu_set_irq(s->hint, 1);
        s->nout = 0;
        s->ra_ok = false;
        s->ra_live = false;
        s->ra_served = 0;
    }
}

static void link_reset_pin(void *opaque, int n, int level)
{
    UhpiLink *s = opaque;

    link_send(s, REC_PIN, 0, !!level, 0);
    link_flush(s);
}

qemu_irq uhpi_link_reset_pin(UhpiLink *s)
{
    return qemu_allocate_irq(link_reset_pin, s, 0);
}

void uhpi_link_connect_hint(UhpiLink *s, qemu_irq pin)
{
    s->hint = pin;
    qemu_set_irq(pin, 1);
}

UhpiLink *uhpi_link_init(MemoryRegion *sysmem, const UhpiConfig *cfg,
                         Chardev *chr)
{
    UhpiLink *s = g_new0(UhpiLink, 1);

    qemu_mutex_init(&s->lock);
    qemu_cond_init(&s->reply);
    s->flush_bh = qemu_bh_new(link_flush, s);
    s->low_first = !cfg->big_endian;
    s->gather = cfg->gather;
    s->hpic = 0x48;
    memory_region_init_io(&s->iomem, NULL,
                          cfg->big_endian ? &uhpi_ops_be : &uhpi_ops_le, s,
                          cfg->name, HPI_WINDOW);
    memory_region_add_subregion(sysmem, cfg->base, &s->iomem);
    if (cfg->alias) {
        g_autofree char *name = g_strdup_printf("%s-cached", cfg->name);

        memory_region_init_alias(&s->alias, NULL, name, &s->iomem, 0,
                                 HPI_WINDOW);
        memory_region_add_subregion(sysmem, cfg->alias, &s->alias);
    }
    if (chr) {
        qemu_chr_fe_init(&s->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&s->chr, link_can_receive, link_receive,
                                 link_event, NULL, s, NULL, true);
    }
    return s;
}

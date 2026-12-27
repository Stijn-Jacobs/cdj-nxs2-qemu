/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The chardev end of a DSP's SPI boot wire (see cdj_aisboot_chr.h). The
 * boot ROM is powered with the master and hears every byte, but the runner
 * may connect after the master has started: what the master sends before
 * then waits in pending and goes out behind the hello, because a lost
 * first word leaves the master polling for an answer that never comes.
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "qemu/main-loop.h"
#include "qemu/thread.h"
#include "cdj_aisboot_chr.h"

#define RECORD_MAX 255
#define PIN_READY  0
#define PIN_GPIO   16       /* pin 16 + n is DSP GPIO n */

struct AisbootChr {
    CharFrontend chr;
    qemu_irq ready;
    void (*reply)(void *opaque, const uint8_t *buf, unsigned len);
    void (*pin)(void *opaque, unsigned gpio, int level);
    void (*frame)(void *opaque, const uint8_t *words, unsigned n);
    void *opaque;
    bool up;
    unsigned hello_left;
    GByteArray *pending;
    uint8_t in[2 + 2 * RECORD_MAX];
    unsigned nin;
    QemuMutex lock;         /* with cond, wakes aisboot_chr_wait() */
    QemuCond cond;
    unsigned received;      /* how many times the runner has sent */
};

static void chr_write(AisbootChr *a, const uint8_t *buf, unsigned len)
{
    if (a->up) {
        qemu_chr_fe_write_all(&a->chr, buf, len);
    } else {
        g_byte_array_append(a->pending, buf, len);
    }
}

void aisboot_chr_send_pin(AisbootChr *a, unsigned gpio, int level)
{
    const uint8_t rec[3] = { 'P', PIN_GPIO + gpio, !!level };

    chr_write(a, rec, sizeof(rec));
}

void aisboot_chr_send(AisbootChr *a, const uint8_t *buf, unsigned len)
{
    uint8_t rec[2 + RECORD_MAX] = { 'D', len };

    /* one write: a header and its bytes sent apart wait for the ACK of the
     * first behind Nagle's delay */
    memcpy(rec + 2, buf, len);
    chr_write(a, rec, 2 + len);
}

void aisboot_chr_send_frame(AisbootChr *a, const uint8_t *words, unsigned n)
{
    uint8_t rec[2 + 2 * RECORD_MAX] = { 'F', n };

    memcpy(rec + 2, words, 2 * n);
    chr_write(a, rec, 2 + 2 * n);
}

void aisboot_chr_set_frame(AisbootChr *a, void (*frame)(void *opaque,
                                                        const uint8_t *words,
                                                        unsigned n))
{
    a->frame = frame;
}

static int chr_can_receive(void *opaque)
{
    AisbootChr *a = opaque;

    return sizeof(a->in) - a->nin;
}

/* The size of the record at the front of in[] when it is whole, else 0. */
static unsigned chr_record(AisbootChr *a)
{
    if (a->nin < 2) {
        return 0;
    }
    if (a->in[0] == 'P') {
        if (a->nin < 3) {
            return 0;
        }
        if (a->in[1] == PIN_READY) {
            qemu_set_irq(a->ready, a->in[2]);
        } else if (a->in[1] >= PIN_GPIO && a->pin) {
            a->pin(a->opaque, a->in[1] - PIN_GPIO, a->in[2]);
        }
        return 3;
    }
    if (a->in[0] == 'F') {
        if (a->nin < 2u + 2 * a->in[1]) {
            return 0;
        }
        if (a->frame) {
            a->frame(a->opaque, a->in + 2, a->in[1]);
        }
        return 2 + 2 * a->in[1];
    }
    if (a->nin < 2u + a->in[1]) {
        return 0;
    }
    a->reply(a->opaque, a->in + 2, a->in[1]);
    return 2 + a->in[1];
}

static void chr_receive(void *opaque, const uint8_t *buf, int size)
{
    AisbootChr *a = opaque;
    unsigned used;
    int i = 0;

    qemu_mutex_lock(&a->lock);
    a->received++;
    qemu_cond_broadcast(&a->cond);
    qemu_mutex_unlock(&a->lock);

    for (; i < size && a->hello_left; i++) {
        if (buf[i] == "AIS1"[4 - a->hello_left]) {
            a->hello_left--;
        }
    }
    memcpy(a->in + a->nin, buf + i, size - i);
    a->nin += size - i;
    while ((used = chr_record(a))) {
        memmove(a->in, a->in + used, a->nin - used);
        a->nin -= used;
    }
}

void aisboot_chr_wait(AisbootChr *a)
{
    unsigned seen;

    qemu_mutex_lock(&a->lock);
    seen = a->received;
    qemu_mutex_unlock(&a->lock);

    bql_unlock();
    qemu_mutex_lock(&a->lock);
    if (a->received == seen) {
        qemu_cond_timedwait(&a->cond, &a->lock, 5);
    }
    qemu_mutex_unlock(&a->lock);
    bql_lock();
}

static void chr_event(void *opaque, QEMUChrEvent event)
{
    AisbootChr *a = opaque;

    if (event == CHR_EVENT_OPENED) {
        a->up = true;
        a->hello_left = 4;
        a->nin = 0;
        qemu_chr_fe_write_all(&a->chr, (const uint8_t *)"AIS1", 4);
        qemu_chr_fe_write_all(&a->chr, a->pending->data, a->pending->len);
        g_byte_array_set_size(a->pending, 0);
    } else if (event == CHR_EVENT_CLOSED) {
        a->up = false;
    }
}

AisbootChr *aisboot_chr_new(Chardev *chr, qemu_irq ready,
                            void (*reply)(void *opaque, const uint8_t *buf,
                                          unsigned len),
                            void (*pin)(void *opaque, unsigned gpio, int level),
                            void *opaque)
{
    AisbootChr *a = g_new0(AisbootChr, 1);

    a->ready = ready;
    a->reply = reply;
    a->pin = pin;
    a->opaque = opaque;
    a->pending = g_byte_array_new();
    qemu_mutex_init(&a->lock);
    qemu_cond_init(&a->cond);
    qemu_chr_fe_init(&a->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&a->chr, chr_can_receive, chr_receive, chr_event,
                             NULL, a, NULL, true);
    return a;
}

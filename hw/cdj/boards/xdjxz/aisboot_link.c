/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The D810's SPI boot wire: SCIF7, a clocked synchronous master, carries the
 * AIS script (dsp_ini 0x1C008A9C, words sent at 0x1C0084B4 and answers
 * clocked in at 0x1C008552) to the DSP's boot ROM, which c6747run models
 * behind the chardev with id aisboot (c6x/soc_aisboot.h).
 *
 * That protocol frames the bytes: "AIS1" both ways, then 'D' n bytes for
 * what the master clocks and the ROM's one byte per byte back, and 'P' pin
 * level for the reset (pin 0, from the MCU) and the ready line (pin 0, from
 * the ROM). The SCIF shifts least significant bit first and the DSP's SPI
 * most significant bit first, so each byte is reversed on the way.
 *
 * The ready line is the MCU's "DSP ready" input: dsp_ini polls PC5 every
 * 1 ms after the boot (0x1C008B80).
 */
#include "sh7269.h"
#include "chardev/char.h"
#include "qemu/main-loop.h"
#include "xdjxz.h"

#define AISBOOT_RECORD_MAX  255

struct AisbootLink {
    CharFrontend chr;
    Sh7269Scif *scif;
    qemu_irq ready;
    QEMUBH *flush;
    bool open;
    unsigned hello_left;
    uint8_t out[AISBOOT_RECORD_MAX];
    unsigned nout;
    uint8_t in[2 + AISBOOT_RECORD_MAX];
    unsigned nin;
};

static uint8_t bit_reverse(uint8_t b)
{
    b = (b & 0xf0) >> 4 | (b & 0x0f) << 4;
    b = (b & 0xcc) >> 2 | (b & 0x33) << 2;
    return (b & 0xaa) >> 1 | (b & 0x55) << 1;
}

static void link_flush(void *opaque)
{
    AisbootLink *s = opaque;
    uint8_t hdr[2] = { 'D', s->nout };

    if (!s->nout) {
        return;
    }
    qemu_chr_fe_write_all(&s->chr, hdr, 2);
    qemu_chr_fe_write_all(&s->chr, s->out, s->nout);
    s->nout = 0;
}

/* Bytes the SCIF shifts out wait for the main loop, so a burst goes as one
 * record. */
static void link_send(void *opaque, uint8_t byte)
{
    AisbootLink *s = opaque;

    s->out[s->nout++] = bit_reverse(byte);
    if (s->nout == AISBOOT_RECORD_MAX) {
        link_flush(s);
    } else {
        qemu_bh_schedule(s->flush);
    }
}

static int link_can_receive(void *opaque)
{
    AisbootLink *s = opaque;

    return sizeof(s->in) - s->nin;
}

/* A whole record at the front of in[], or 0. */
static unsigned link_record(AisbootLink *s)
{
    unsigned i, n;

    if (s->nin < 2) {
        return 0;
    }
    if (s->in[0] == 'P') {
        if (s->nin < 3) {
            return 0;
        }
        qemu_set_irq(s->ready, s->in[2]);
        return 3;
    }
    n = s->in[1];
    if (s->nin < 2 + n) {
        return 0;
    }
    for (i = 0; i < n; i++) {
        s->in[2 + i] = bit_reverse(s->in[2 + i]);
    }
    sh7269_scif_receive(s->scif, s->in + 2, n);
    return 2 + n;
}

static void link_receive(void *opaque, const uint8_t *buf, int size)
{
    AisbootLink *s = opaque;
    unsigned used;
    int i = 0;

    for (; i < size && s->hello_left; i++) {
        if (buf[i] == "AIS1"[4 - s->hello_left] && !--s->hello_left) {
            s->open = true;
            info_report("aisboot: the D810's boot ROM is connected");
        }
    }
    memcpy(s->in + s->nin, buf + i, size - i);
    s->nin += size - i;
    while ((used = link_record(s))) {
        memmove(s->in, s->in + used, s->nin - used);
        s->nin -= used;
    }
}

static void link_event(void *opaque, QEMUChrEvent event)
{
    AisbootLink *s = opaque;

    if (event == CHR_EVENT_OPENED) {
        s->hello_left = 4;
        s->nin = 0;
        qemu_chr_fe_write_all(&s->chr, (const uint8_t *)"AIS1", 4);
    } else if (event == CHR_EVENT_CLOSED) {
        s->open = false;
    }
}

static void link_reset_pin(void *opaque, int n, int level)
{
    AisbootLink *s = opaque;
    uint8_t rec[3] = { 'P', 0, !!level };

    link_flush(s);
    qemu_chr_fe_write_all(&s->chr, rec, 3);
}

qemu_irq aisboot_link_reset_pin(AisbootLink *s)
{
    return qemu_allocate_irq(link_reset_pin, s, 0);
}

AisbootLink *aisboot_link_init(Sh7269Scif *scif, Chardev *chr, qemu_irq ready)
{
    AisbootLink *s = g_new0(AisbootLink, 1);
    Sh7269ScifPeer peer = { link_send, s };

    s->scif = scif;
    s->ready = ready;
    s->flush = qemu_bh_new(link_flush, s);
    qemu_chr_fe_init(&s->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&s->chr, link_can_receive, link_receive,
                             link_event, NULL, s, NULL, true);
    sh7269_scif_set_peer(scif, &peer);
    return s;
}

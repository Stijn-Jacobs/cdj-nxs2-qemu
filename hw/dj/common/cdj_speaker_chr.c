/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/bswap.h"
#include "cdj_host_audio.h"
#include "cdj_speaker_chr.h"

typedef struct CdjSpeaker {
    CharFrontend chr;
    CdjHostAudio *sink;
    uint8_t part[4];            /* a frame that came in pieces */
    unsigned n;
} CdjSpeaker;

static int speaker_can_receive(void *opaque)
{
    return 4096;
}

static void speaker_receive(void *opaque, const uint8_t *buf, int size)
{
    CdjSpeaker *s = opaque;

    for (int i = 0; i < size; i++) {
        s->part[s->n++] = buf[i];
        if (s->n == sizeof(s->part)) {
            s->n = 0;
            if (s->sink) {
                cdj_host_audio_put(s->sink, (int16_t)lduw_le_p(s->part),
                                   (int16_t)lduw_le_p(s->part + 2));
            }
        }
    }
}

static void speaker_event(void *opaque, QEMUChrEvent event)
{
    CdjSpeaker *s = opaque;

    if (event == CHR_EVENT_OPENED) {
        s->n = 0;
    }
}

void cdj_speaker_chr_new(Chardev *chr, const char *label, unsigned rate,
                         const char *source, const char *audiodev)
{
    CdjHostAudioCfg cfg = {
        .env = "CDJ_DSP_AUDIO", .voice = "cdj.mixer", .label = label,
        .source = source, .rate = rate, .audiodev = audiodev,
    };
    CdjSpeaker *s;

    if (!chr) {
        return;
    }
    s = g_new0(CdjSpeaker, 1);
    s->sink = cdj_host_audio_open(&cfg);
    qemu_chr_fe_init(&s->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&s->chr, speaker_can_receive, speaker_receive,
                             speaker_event, NULL, s, NULL, true);
}

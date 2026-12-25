/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "dsp_audio_out.h"
#include "cdj_host_audio.h"
#include "qemu/bswap.h"
#include "qemu/error-report.h"
#include "qemu/notify.h"
#include "qemu/thread.h"
#include "system/system.h"
/*
 * Host playback of the older decks' DSP output.
 *
 * CDJ_DSP_AUDIO=1[:<ring_ms>][:<prefill_ms>][:<maxlat_ms>]
 *   The DSP sends 44.1 kHz stereo to the DAC over McASP1 as I2S, two 32-bit
 *   slots per frame, each word a left-aligned 24-bit sample. The sink and its
 *   rate control are the NXS2's, in cdj_host_audio.c.
 *
 * CDJ_DSP_WAV=<file>
 *   Every frame the DSP sends the DAC, as a 16-bit stereo WAV, in the
 *   machine's own time: no host audio, no rate control, nothing muted. It
 *   works under TURBO and is flushed every 2048 frames, so a reader can take
 *   the tail of the file while the deck runs; the header's sizes are filled
 *   in at exit.
 */
#define DAC_MCASP       1
#define WAV_FLUSH       2048

static CdjHostAudio *sink;
static uint32_t left_word;
static bool have_left;
static FILE *wav;                /* frames come on the DSP thread, the close at exit */
static QemuMutex wav_lock;
static uint32_t wav_frames;
static Notifier wav_exit;

static void wav_header(uint32_t frames)
{
    uint32_t data = frames * 4;
    uint8_t h[44] = "RIFF....WAVEfmt \x10\0\0\0\1\0\2\0....\0\0\0\0\4\0\x10\0data....";

    stl_le_p(h + 4, 36 + data);
    stl_le_p(h + 24, 44100);
    stl_le_p(h + 28, 44100 * 4);
    stl_le_p(h + 40, data);
    if (fseek(wav, 0, SEEK_SET) == 0) {
        fwrite(h, 1, sizeof(h), wav);
    }
}

static void wav_close(Notifier *n, void *data)
{
    qemu_mutex_lock(&wav_lock);
    wav_header(wav_frames);
    fclose(wav);
    wav = NULL;
    qemu_mutex_unlock(&wav_lock);
}

static void wav_open(void)
{
    const char *path = getenv("CDJ_DSP_WAV");

    if (!path || !*path) {
        return;
    }
    wav = fopen(path, "wb");
    if (!wav) {
        error_report("dsp: cannot write %s", path);
        return;
    }
    qemu_mutex_init(&wav_lock);
    wav_header(0);
    wav_exit.notify = wav_close;
    qemu_add_exit_notifier(&wav_exit);
}

static void wav_put(uint32_t left, uint32_t right)
{
    int16_t f[2] = { (int32_t)left >> 16, (int32_t)right >> 16 };

    qemu_mutex_lock(&wav_lock);
    if (wav) {
        fwrite(f, sizeof(f), 1, wav);
        if (++wav_frames % WAV_FLUSH == 0) {
            fflush(wav);
        }
    }
    qemu_mutex_unlock(&wav_lock);
}

void cdj_dsp_audio_arm(void)
{
    static const CdjHostAudioCfg cfg = {
        .env = "CDJ_DSP_AUDIO", .voice = "cdj-dsp-mcasp1",
        .label = "dsp", .source = "McASP1",
        /* Paused, the DSP program keeps sending the McASP buffer it last
         * filled: 15288 frames (two 7644-frame halves) at deck speed 1.0, bit
         * for bit, on both chips. Right after the stop it first sends the
         * buffer from 17880 frames back. The XDJ-700 and XDJ-1000 loop 7644
         * frames instead, after one pass of the buffer from 8820 frames
         * back, also bit for bit. */
        .loop = { .period = 15288, .replay = 17880,
                  .period2 = 7644, .replay2 = 8820,
                  .lag_min = 12000, .lag_max = 24000 },
    };

    sink = cdj_host_audio_open(&cfg);
    wav_open();
}

void cdj_dsp_audio_frame(unsigned mcasp, uint32_t left, uint32_t right)
{
    if (mcasp != DAC_MCASP) {
        return;
    }
    if (sink) {
        cdj_host_audio_put(sink, (int32_t)left >> 16, (int32_t)right >> 16);
    }
    if (wav) {
        wav_put(left, right);
    }
}

void cdj_dsp_audio_word(unsigned mcasp, uint32_t word)
{
    if ((!sink && !wav) || mcasp != DAC_MCASP) {
        return;
    }
    if (!have_left) {
        left_word = word;
        have_left = true;
        return;
    }
    have_left = false;
    cdj_dsp_audio_frame(mcasp, left_word, word);
}

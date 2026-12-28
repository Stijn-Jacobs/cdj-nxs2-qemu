/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The alsa kind's tap on the host, for tests/linux/test_standin_alsa.py:
 *
 *   standin_alsa <format> <channels of output 0> <of output 1> <row args...>
 *
 * format is 2 (S16_LE), 6 (S24_LE), 10 (S32_LE) or 14 (FLOAT_LE). Each line
 * of stdin is the output it is written to, then one frame of its samples, as
 * integers or for 14 as floats. A frame of output 0 prints its two tap
 * samples the same way; a frame of a later output is held for the next one.
 * A line "f <unit> <byte> <value>" sets a byte of that unit's sub-MCU frame
 * instead, opening its link; no link is open at the start.
 *
 *   standin_alsa dsp <format> <channels of output 0> <of output 1> <row args...>
 *
 * the same with the mixer's DSP on: a frame of output 0 prints the eight
 * samples the DSP is sent, once they have gathered to a write or stdin ends;
 * its main out stays silent.
 *
 *   standin_alsa record <format> <channels of output 0> 0 <row args...>
 *
 * prints, for each frame of output 0, what a recording gets of it: the bytes
 * of a sample, how many of its bits count, whether it is a float, and the left
 * sample in hex, highest byte first.
 *
 *   standin_alsa back <row args...>
 *
 * stdin holds the frames the mixer's DSP sends back, a line each, which come in
 * pieces that end inside a frame; prints for each frame what the tap plays, then
 * what each output of CDJ_OUTPUTS does.
 *
 *   standin_alsa card <blocks>
 *
 * writes a block to a sound card every 20 ms and prints what the card did
 * with each: a it took the block, r it refused it. A letter of <blocks> per
 * block: a takes it, r refuses it, x has run out before it, s stops the card
 * with a full buffer, which then refuses every block until it is restarted.
 *
 *   standin_alsa scan <row args...>
 *
 * walks the sound cards the way a player's scan does: a line per card with
 * its id, name and devices, over the one real card 0 of standin_alsa_real.c.
 *
 *   standin_alsa hints <row args...>
 *
 * prints the device list a player gets from snd_device_name_hint("pcm"), one
 * hint per line (a newline inside a description shown as /), and for each
 * hw: name the card id its control device reports.
 *
 *   standin_alsa opens <name>[+<name>...] <row args...>
 *
 * opens each name in turn, asks for its hw params and closes it, printing a
 * line per name: the name libasound was given and the channels the params
 * are held to (any if none).
 *
 *   standin_alsa links <name> <name> <row args...>
 *
 * opens both names and prints what snd_pcm_link of the two returns.
 */
#include "../../linux/standin/kinds/alsa.c"
#include "../../linux/standin/kinds/alsa_side.c"
#include "../../linux/standin/kinds/alsa_queue.c"

/* Nothing records here, but for the record mode. */
static int recording;

void standin_record_open(void)
{
}

void standin_record_sound(const void *frames, long n, unsigned rate, unsigned bytes, unsigned bits, int is_float)
{
    if (recording) {
        printf("%u %u %d ", bytes, bits, is_float);
        for (unsigned i = bytes; i--; ) {
            printf("%02x", ((const uint8_t *)frames)[i]);
        }
        putchar('\n');
    }
}

void standin_record_values(long ahead)
{
}

#include <stdarg.h>
#include <stdio.h>
#include <sys/socket.h>

StandinRow standin_rows[STANDIN_MAX_ROWS];
int standin_nrows;

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

void standin_panel_post(const char *line)
{
    fputs(line, stdout);
}

static int frames[8][STANDIN_FRAME_MAX];

int standin_frame_byte(unsigned unit, unsigned at)
{
    return frames[unit][0] < 0 ? -1 : frames[unit][at];
}

static const StandinRow *scan_row;

const StandinRow *standin_row(const char *kind)
{
    return scan_row;
}

int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len)
{
    size_t klen = strlen(key);

    for (const char *p = row->args; *p; ) {
        size_t n = strcspn(p, " ");

        if (n > klen && !strncmp(p, key, klen) && p[klen] == '=') {
            snprintf(buf, len, "%.*s", (int)(n - klen - 1), p + klen + 1);
            return 1;
        }
        p += n;
        p += strspn(p, " ");
    }
    return 0;
}

unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt)
{
    char v[32];

    return standin_arg(row, key, v, sizeof(v)) ? strtoul(v, NULL, 0) : dflt;
}

static void put(uint8_t *p, const char *word)
{
    float f;
    long long v;

    if (tap_format == FORMAT_FLOAT_LE) {
        f = strtof(word, NULL);
        memcpy(p, &f, sizeof(f));
        return;
    }
    v = strtoll(word, NULL, 0);
    for (unsigned b = 0; b < tap_bytes; b++, v >>= 8) {
        p[b] = (uint8_t)v;
    }
}

static void print(const uint8_t *p)
{
    float f;
    int64_t v = 0;

    if (tap_format == FORMAT_FLOAT_LE) {
        memcpy(&f, p, sizeof(f));
        printf("%g", f);
        return;
    }
    for (unsigned i = tap_bytes; i--;) {
        v = v << 8 | p[i];
    }
    printf("%lld", (long long)((int64_t)((uint64_t)v << (64 - 8 * tap_bytes)) >> (64 - 8 * tap_bytes)));
}

static char card;
static int card_stopped, card_dropped;

/* A buffer of 4096 frames, always empty. */
int snd_pcm_get_params(void *pcm, unsigned long *buffer, unsigned long *period)
{
    *buffer = 4096;
    *period = 1024;
    return 0;
}

long snd_pcm_avail_update(void *pcm)
{
    return 4096;
}

static long card_writei(void *pcm, const void *buf, unsigned long frames)
{
    if (card == 'x') {
        card = 'a';
        return -EPIPE;
    }
    card_stopped |= card == 's';
    return card_stopped || card == 'r' ? -EAGAIN : (long)frames;
}

int snd_pcm_recover(void *pcm, int err, int silent)
{
    return 0;
}

int snd_pcm_drop(void *pcm)
{
    card_dropped = 1;
    return 0;
}

int snd_pcm_prepare(void *pcm)
{
    card_stopped &= !card_dropped;
    card_dropped = 0;
    return 0;
}

static long card_frames;

static long count_writei(void *pcm, const void *buf, unsigned long frames)
{
    card_frames += frames;
    return (long)frames;
}

/* The DSP's side of the link by steps: "s<n>" n frames of the decks go to it,
 * "a<n>:<v>[:<h>]" it answers n frames of the value v, and of h (or v) on the
 * outputs of CDJ_OUTPUTS, which the decks' next frames pick up. After each step:
 * the frames that reached the card, and those that reached each output. */
static int ahead_run(int steps, char **step)
{
    static StandinRow row = { .args = "headphones=dsp booth=dsp" };
    int32_t sent[2 * DSP_DECKS];
    uint8_t frame[2 * TAP_SAMPLE_MAX] = {0};
    int port[2];

    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, port)) {
        return 1;
    }
    dsp_open(&row, port[0]);
    for (int s = 0; s < nsides; s++) {
        sides[s].off = 1;       /* no card: only counted */
    }
    tap_writei = count_writei;
    tap_format = FORMAT_S32_LE;
    tap_bytes = 4;
    output_channels[0] = 2;
    tap_queue.rate = pcm_rate;
    tap_queue.frame = 8;
    for (int i = 0; i < steps; i++) {
        long n = atol(step[i] + 1);
        const char *value = strchr(step[i], ':');

        if (step[i][0] == 's') {
            for (long f = 0; f < n; f++) {
                dsp_tap(frame, 1, 1);
                while (recv(port[1], sent, sizeof(sent), MSG_DONTWAIT) > 0) {
                }
            }
        } else {
            static int32_t answer[6 * 8192];
            const char *other = strchr(value + 1, ':');
            long width = dsp_back / 4;

            for (long f = 0; f < width * n; f++) {
                answer[f] = atoi(f % width > 1 && other ? other + 1 : value + 1) * 65536;
            }
            if (send(port[1], answer, 4 * width * n, 0) != 4 * width * n) {
                return 1;
            }
        }
        printf("%ld", card_frames + staged_frames);
        for (int s = 0; s < nsides; s++) {
            printf(" %u", sides[s].in);
        }
        putchar('\n');
    }
    return 0;
}

static int card_run(const char *blocks)
{
    tap_writei = card_writei;
    tap_format = FORMAT_S16_LE;
    tap_bytes = 2;
    tap_queue_open();
    for (; *blocks; blocks++) {
        card = *blocks;
        staged_frames = TAP_CHUNK;
        tap_flush();
        putchar(card_stopped || card == 'r' ? 'r' : 'a');
        usleep(20000);
    }
    putchar('\n');
    return 0;
}

static int scan_run(int argc, char **argv)
{
    static StandinRow row;
    int card = -1;

    for (int i = 2; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    scan_row = &row;
    while (snd_card_next(&card) == 0 && card >= 0) {
        char name[16], info[CARD_INFO_SIZE];
        void *ctl;
        int device = -1;

        snprintf(name, sizeof(name), "hw:%d", card);
        if (snd_ctl_open(&ctl, name, 0) || snd_ctl_card_info(ctl, info)) {
            return 1;
        }
        printf("%d %s | %s |", card, info + 8, info + 40);
        while (snd_ctl_pcm_next_device(ctl, &device) == 0 && device >= 0) {
            printf(" %d", device);
        }
        putchar('\n');
        snd_ctl_close(ctl);
    }
    return 0;
}

static int hints_run(int argc, char **argv)
{
    static StandinRow row;
    void **hints;

    for (int i = 2; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    scan_row = &row;
    if (snd_device_name_hint(-1, "pcm", &hints)) {
        return 1;
    }
    for (char **h = (char **)hints; *h; h++) {
        char info[CARD_INFO_SIZE], name[64];
        void *ctl;

        for (char *c = *h; *c; c++) {
            putchar(*c == '\n' ? '/' : *c);
        }
        if (sscanf(*h, "NAME%63[^|]", name) == 1 && !strncmp(name, "hw:", 3)
            && !snd_ctl_open(&ctl, name, 0) && !snd_ctl_card_info(ctl, info)) {
            printf(" -> card %s", info + 8);
            snd_ctl_close(ctl);
        }
        putchar('\n');
    }
    return 0;
}

static int opens_run(int argc, char **argv)
{
    static StandinRow row;
    char names[256];

    for (int i = 3; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    scan_row = &row;
    snprintf(names, sizeof(names), "%s", argv[2]);
    for (char *name = strtok(names, "+"); name; name = strtok(NULL, "+")) {
        unsigned params;
        void *pcm;

        if (snd_pcm_open(&pcm, name, 1, 0) || snd_pcm_hw_params_any(pcm, &params) < 0) {
            return 1;
        }
        if (params) {
            printf("%s %u\n", (char *)pcm, params);
        } else {
            printf("%s any\n", (char *)pcm);
        }
        snd_pcm_close(pcm);
    }
    return 0;
}

static int links_run(int argc, char **argv)
{
    static StandinRow row;
    void *pcm1, *pcm2;

    for (int i = 4; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    scan_row = &row;
    if (snd_pcm_open(&pcm1, argv[2], 0, 0) || snd_pcm_open(&pcm2, argv[3], 1, 0)) {
        return 1;
    }
    printf("%d\n", snd_pcm_link(pcm1, pcm2));
    return 0;
}

static void dsp_print(int host)
{
    int32_t v[2 * DSP_DECKS];

    while (recv(host, v, sizeof(v), MSG_DONTWAIT) == sizeof(v)) {
        for (int i = 0; i < 2 * DSP_DECKS; i++) {
            printf("%d ", v[i]);
        }
        putchar('\n');
    }
}

static int back_run(int argc, char **argv)
{
    static StandinRow row;
    static uint8_t sent[64 * TAP_CHUNK];
    const int32_t quiet[2] = { 0, 0 };
    char line[256];
    size_t n = 0;
    int port[2];

    for (int i = 2; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    while (fgets(line, sizeof(line), stdin)) {
        for (char *word = strtok(line, " \n"); word; word = strtok(NULL, " \n"), n += 4) {
            int32_t v = atoi(word);

            memcpy(sent + n, &v, 4);
        }
    }
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, port)) {
        return 1;
    }
    tap_format = FORMAT_S32_LE;
    tap_width = tap_put_width = 32;
    tap_bytes = 4;
    output_channels[0] = 2;
    tap_mix(&row);
    dsp_open(&row, port[0]);
    for (size_t at = 0, piece; at < n; at += piece) {
        piece = n - at < 13 ? n - at : 13;
        if (write(port[1], sent + at, piece) != (ssize_t)piece) {
            return 1;
        }
        dsp_tap(quiet, 1, 1);
    }
    for (long i = 0; i < staged_frames; i++) {
        print(staged + 8 * i);
        putchar(' ');
        print(staged + 8 * i + 4);
        for (int s = 0; s < nsides && i < sides[s].in; s++) {
            printf(" %d %d", sides[s].ring[2 * i], sides[s].ring[2 * i + 1]);
        }
        putchar('\n');
    }
    return 0;
}

int main(int argc, char **argv)
{
    StandinRow row = {0};
    uint8_t frame[16 * TAP_SAMPLE_MAX], out[2 * TAP_SAMPLE_MAX];
    char line[1024];
    int vu_mode = argc > 1 && !strcmp(argv[1], "vu"), dsp_mode = argc > 1 && !strcmp(argv[1], "dsp");
    int port[2];

    if (argc > 1 && !strcmp(argv[1], "back")) {
        return back_run(argc, argv);
    }
    if (argc > 1 && !strcmp(argv[1], "scan")) {
        return scan_run(argc, argv);
    }
    if (argc > 1 && !strcmp(argv[1], "hints")) {
        return hints_run(argc, argv);
    }
    if (argc > 3 && !strcmp(argv[1], "links")) {
        return links_run(argc, argv);
    }
    if (argc > 2 && !strcmp(argv[1], "opens")) {
        return opens_run(argc, argv);
    }
    if (argc > 2 && !strcmp(argv[1], "ahead")) {
        return ahead_run(argc - 2, argv + 2);
    }
    if (argc > 2 && !strcmp(argv[1], "card")) {
        return card_run(argv[2]);
    }
    recording = argc > 1 && !strcmp(argv[1], "record");
    argv += vu_mode + dsp_mode + recording;
    argc -= vu_mode + dsp_mode + recording;
    if (dsp_mode) {
        if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, port)) {
            return 1;
        }
        dsp_open(&row, port[0]);
    }
    tap_format = atoi(argv[1]);
    output_channels[0] = atoi(argv[2]);
    output_channels[1] = atoi(argv[3]);
    tap_bytes = tap_format == 2 ? 2 : 4;
    tap_width = tap_format == 2 ? 16 : tap_format == 6 ? 24 : 32;
    tap_put_width = tap_format == FORMAT_S24_LE ? 32 : tap_width;
    for (int i = 4; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    for (int u = 0; u < 8; u++) {
        frames[u][0] = -1;
    }
    tap_mix(&row);
    tap_vu(&row);
    while (fgets(line, sizeof(line), stdin)) {
        unsigned o, unit;
        int at, val;
        char *word;

        if (line[0] == 'f') {
            sscanf(line + 1, "%u %i %i", &unit, &at, &val);
            if (frames[unit][0] < 0) {
                memset(frames[unit], 0, sizeof(frames[unit]));
            }
            frames[unit][at] = val;
            continue;
        }
        o = atoi(strtok(line, " \n"));
        word = strtok(NULL, " \n");

        for (unsigned c = 0; c < output_channels[o] && word; c++, word = strtok(NULL, " \n")) {
            put(frame + c * tap_bytes, word);
        }
        if (dsp_mode) {
            if (o > 0) {
                dsp_hold(o, frame, 1, 1);
            } else {
                dsp_tap(frame, 1, 1);
                dsp_print(port[1]);
            }
            continue;
        }
        tap_gains();
        pairs_run(o, frame, 1, 1);
        if (o > 0) {
            hold(o, 1);
            continue;
        }
        if (vu_mode) {
            double peak[TAP_PAIRS_MAX], ml, mr;

            vu_levels(1, peak, &ml, &mr);
            for (unsigned p = 0; p < tap_pairs; p++) {
                printf("%g ", peak[p]);
            }
            printf("%g %g\n", ml, mr);
            continue;
        }
        if (recording) {
            card = 'a';
            tap_writei = card_writei;
            tap_queue_open();
            tap_fill(staged, frame, 1, 0, 1);
            staged_frames = 1;
            tap_flush();
            continue;
        }
        tap_fill(out, frame, 1, 0, 1);
        print(out);
        putchar(' ');
        print(out + tap_bytes);
        putchar('\n');
    }
    if (dsp_mode) {
        dsp_flush();
        dsp_print(port[1]);
    }
    return 0;
}

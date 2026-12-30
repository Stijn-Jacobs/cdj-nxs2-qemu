/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mods/set_recorder/xdjrx3/preload.c in a small player, for
 * tests/mods/test_set_recorder_rx3.py:
 *
 *   setlog_player <folder> <blocks> <track mark at block> [cut|slow]
 *
 * records that many blocks of 64 frames into <folder>, as the XDJ-RX3 does: into
 * RECTMP.WAV, renamed to REC001.WAV, and REC002.WAV from the track mark on. With
 * "cut" the power goes before the last file has its name. Without it the number
 * of names whose WAV was synced after them is printed. With "slow" the stick
 * takes longer than it may for the log. The program the
 * library looks at is the file "program" in the current folder. Built without
 * PIE, so that every address fits the 32 bits it has on the player.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

static uintptr_t player_at(uint32_t address);
#define PROGRAM "program"
#define PROGRAM_SIZE 12
#define PROGRAM_CODE 3
#define PROGRAM_CODE_END 6
#define PROGRAM_CRC 0xcbf43926u         /* of "123456789", without the code in it */
#define AT(address) player_at(address)
#define dlsym(handle, name) next(handle, name)
static void *next(void *handle, const char *name);
/* The sync of the whole stick, the player's WAV with it. */
#define syscall(number, fd) stick_synced(number, fd)
static long stick_synced(long number, int fd);
#define fsync(fd) stick_kept(fd)
static int stick_kept(int fd);
#include "../../mods/set_recorder/xdjrx3/preload.c"

static int block, blocks_all, mark;
static int renamed, synced;
static uint8_t recorder_of[0x100], mixer_of[0x100], compressor_of[0x20], dj_of[0x20];
static uint8_t beatfx_of[0x100];
static uint8_t deck_of[2][0x100], owner_of[2][8], track_of[0x6a0], file_part[0x20];
static uint32_t decks_at[2];
static uint32_t dj_at, mixer_at;
static uint16_t table_of[4096];
static uint8_t inputs_of[6][0x200], master_of[0x80], colorfx_of[4], effect_of[0x40];
static uint32_t inputs_at[6];
static float dry[6][2 * 64], wet[6][2 * 64], master_wet[2 * 64];

#undef syscall
static long stick_synced(long number, int fd)
{
    synced += __atomic_exchange_n(&renamed, 0, __ATOMIC_ACQ_REL);
    return number == __NR_syncfs && fd >= 0 ? 0 : -1;
}

static int slow_stick;
static int stick_kept(int fd)
{
    if (slow_stick) {
        usleep((BUSY + 100) * 1000);
    }
    return fd < 0 ? -1 : 0;
}

static uint32_t low(const void *p)
{
    return (uint32_t)(uintptr_t)p;
}

static uint32_t bits(float f)
{
    uint32_t v;

    memcpy(&v, &f, sizeof(v));
    return v;
}

/* Deck 1 stands until block 1000, plays, is moved back at 3000 and stands again from 4000. Deck 2 stands. */
static int32_t position(uintptr_t of, uint32_t deck)
{
    int b = block < 4000 ? block : 4000;

    return deck ? 5000 : b <= 1000 ? 441 : 441 + 64 * (b - 1000) - (b >= 3000 ? 88200 : 0);
}

static uint32_t file_of(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return deck ? 0 : low("/media/usb2/sdb1/Contents/a.wav");
}

static uint32_t loaded(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return deck ? 0xff00 : 0xff01;
}

static uint32_t fader(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return bits(deck == 0 && block >= 2000 ? 0.5f : 1.0f);
}

/* TRIM of deck 1 is turned from block 1000 to 2000, a little with each. */
static uint32_t trim(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return bits(deck ? 0.25f : 0.25f + (block < 1000 ? 0 : block < 2000 ? block - 1000 : 1000) / 8192.0f);
}

static uint32_t level(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return bits(0.25f);
}

static uint32_t color_type(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return deck == 0 && block >= 1500 && block < 1800;
}

static uint32_t color_knob(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return bits(1.0f);
}

static uint32_t scratching(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return 0xff00 | (deck == 1 && block >= 2600 && block < 2700);
}

/* The EQ knobs of deck 1 are shut from block 1000, and an isolator's from 3000 to 4000. */
static uint32_t eq_mode(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return deck == 0 && block >= 3000 && block < 4000;
}

static uint32_t eq_knob(uintptr_t of, uint32_t deck, uint32_t band)
{
    return bits(deck == 0 && block >= 1000 ? 0.0f : 0.5f);
}

static uint32_t eq_value(uintptr_t of, uint32_t deck, uint32_t band)
{
    return bits(deck == 0 && block >= 1000 && !eq_mode(of, deck, 0) ? -26.375f : 0.0f);
}

/* The mixer: deck 1's samples are the frame's number at half, with a tail of
 * noise after the fader from block 1500 to 2000. */
static void sound_make(uint32_t frame)
{
    for (int i = 0; i < 2 * 64; i++) {
        float noise = block >= 1500 && block < 2000 ? ((i * 7919 + block * 31) % 200 - 100) / 3e4f : 0;

        dry[0][i] = (frame + i / 2) / 8388608.0f;
        wet[0][i] = dry[0][i] * 0.5f + noise;
        master_wet[i] = wet[0][i] + wet[1][i];
    }
}

static uint32_t nothing(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return 0;
}

static void times_of(uint32_t *room, uintptr_t of, uint32_t deck, uint32_t which)
{
    room[0x318 / 4] = which ? 1000 * which : (uint32_t)-1;
    room[0x324 / 4] = (uint32_t)-1;
}

static uintptr_t player_at(uint32_t address)
{
    switch (address) {
    case DJ:
    case PLAY:
        return (uintptr_t)&dj_at;
    case MIXER:
        return (uintptr_t)&mixer_at;
    case GET_POSITION:
        return (uintptr_t)position;
    case 0x45504:
        return (uintptr_t)file_of;
    case 0x4518c:
        return (uintptr_t)loaded;
    case 0x4c51c:
        return (uintptr_t)trim;
    case 0x4c744:
        return (uintptr_t)fader;
    case 0x4e37c:
        return (uintptr_t)color_type;
    case GET_EQ:
        return (uintptr_t)eq_value;
    case GET_EQ_KNOB:
        return (uintptr_t)eq_knob;
    case GET_EQ_MODE:
        return (uintptr_t)eq_mode;
    case 0x470ac:
        return (uintptr_t)scratching;
    case 0x4e4e4:
        return (uintptr_t)color_knob;
    case 0x89ab8:
        return (uintptr_t)level;
    case 0x48444:
    case 0x48678:
        return (uintptr_t)times_of;
    }
    return address >= 0x400000 ? (uintptr_t)table_of : (uintptr_t)nothing;
}

static long card_writei(void *pcm, const void *buffer, unsigned long size)
{
    usleep(50);
    return size;
}

#undef dlsym
/* The library asks the loader for the next snd_pcm_writei. */
static void *next(void *handle, const char *name)
{
    return !strcmp(name, "snd_pcm_writei") ? (void *)card_writei : dlsym(handle, name);
}

static FILE *wav_open(const char *path)
{
    static const uint32_t head[] = { 0x46464952, 36, 0x45564157, 0x20746d66, 16, 0x20001, 44100, 176400, 0x100004,
                                     0x61746164, 0 };
    FILE *f = fopen(path, "w+");

    fwrite(head, 1, sizeof(head), f);
    return f;
}

static void wav_close(FILE *f)
{
    uint32_t size = ftell(f) - 44, riff = size + 36;

    fseek(f, 4, SEEK_SET);
    fwrite(&riff, 4, 1, f);
    fseek(f, 40, SEEK_SET);
    fwrite(&size, 4, 1, f);
    fclose(f);
}

int main(int argc, char **argv)
{
    char temporary[300], name[300];
    uint32_t frame = 0;
    FILE *f;

    blocks_all = atoi(argv[2]);
    mark = atoi(argv[3]);
    slow_stick = argc > 4 && !strcmp(argv[4], "slow");
    dj_at = low(dj_of);
    mixer_at = low(mixer_of);
    *(uint32_t *)(dj_of + PLAY_DECKS) = low(decks_at);
    for (int i = 0; i < 2; i++) {
        decks_at[i] = low(deck_of[i]);
        *(uint32_t *)(deck_of[i] + DECK_OWNER) = low(owner_of[i]);
    }
    *(uint32_t *)(owner_of[0] + OWNER_TRACK) = low(track_of);
    *(uint32_t *)(track_of + TRACK_FILE) = low(file_part);
    *(uint32_t *)(file_part + FILE_LENGTH) = 60 * 44100 + 2;
    *(uint32_t *)(mixer_of + MIXER_WRITER) = low(recorder_of);
    *(uint32_t *)(mixer_of + MIXER_BEATFX) = low(beatfx_of);
    *(uint32_t *)(beatfx_of + BEATFX_CHANNEL) = 5;
    *(uint32_t *)(recorder_of + WRITER_COMPRESSOR) = low(compressor_of);
    *(uint32_t *)(mixer_of + MIXER_INPUTS) = low(inputs_at);
    *(uint32_t *)(mixer_of + MIXER_MASTER) = low(master_of);
    *(uint32_t *)(master_of + MASTER_WET) = low(master_wet);
    *(uint32_t *)colorfx_of = low(effect_of);
    for (int i = 0; i < 6; i++) {
        inputs_at[i] = low(inputs_of[i]);
        *(uint32_t *)(inputs_of[i] + CHANNEL_DRY) = low(dry[i]);
        *(uint32_t *)(inputs_of[i] + CHANNEL_WET) = low(wet[i]);
        *(uint32_t *)(inputs_of[i] + CHANNEL_COLORFX) = low(colorfx_of);
    }
    snprintf(temporary, sizeof(temporary), "%s/RECTMP.WAV", argv[1]);
    snprintf(name, sizeof(name), "%s/REC001.WAV", argv[1]);
    f = wav_open(temporary);
    snd_pcm_writei(NULL, NULL, 64);     /* not yet in the recording */
    recorder_of[WRITER_RUNS] = 1;
    for (block = 1; block <= blocks_all; block++) {
        /* For a moment the track's object is one that is gone. */
        *(uint32_t *)(owner_of[0] + OWNER_TRACK) = block > 4500 && block < 4600 ? 0x10 : low(track_of);
        *(uint32_t *)(beatfx_of + BEATFX_TYPE) = block >= 4000 && block < 4200 ? 5 : 0;
        sound_make(frame);
        for (int i = 0; i < 64; i++, frame++) {
            fwrite(&frame, 4, 1, f);
        }
        *(uint32_t *)(compressor_of + COMPRESSOR_AT) = frame % WRAP;
        snd_pcm_writei(NULL, NULL, 64);
        snd_pcm_writei(NULL, NULL, 64); /* the player's other output */
        if (block == 2650) {
            usleep(3 * TICK * 1000);    /* this move is shorter than a tick here, which no hand is */
        }
        if (block == mark) {
            wav_close(f);
            rename(temporary, name);
            __atomic_store_n(&renamed, 1, __ATOMIC_RELEASE);
            snprintf(name, sizeof(name), "%s/REC002.WAV", argv[1]);
            f = wav_open(temporary);
        }
    }
    usleep(100000);
    if (argc > 4 && !slow_stick) {
        usleep(1200000);
        wav_close(f);
        _exit(0);
    }
    recorder_of[WRITER_RUNS] = 0;
    wav_close(f);
    __atomic_store_n(&renamed, 1, __ATOMIC_RELEASE);
    rename(temporary, name);
    for (int i = 0; i < 200 && __atomic_load_n(&running, __ATOMIC_ACQUIRE); i++) {
        usleep(20000);
    }
    printf("%d\n", synced);
    return 0;
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mods/set_recorder/xdjxz/preload.c in a small player, for
 * tests/mods/test_set_recorder_xdjxz.py:
 *
 *   setlog_player_xdjxz <folder> <blocks>
 *
 * records that many blocks of 64 frames into <folder>, as the XDJ-XZ does. The
 * program the library looks its names up in is the file "program" in the current
 * folder, of PROGRAM_SIZE and PROGRAM_CRC, where a name has its place in the
 * library's list, from 1, for an address. Built without PIE, so that every address
 * fits the 32 bits it has on the player.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static uintptr_t player_at(uint32_t name);
#define PROGRAM "program"
#define PROGRAM_CODE 0
#define PROGRAM_CODE_END 0
#define AT(number) player_at(places[(number) - NAME(0)])
#define dlsym(handle, name) next(handle, name)
static void *next(void *handle, const char *name);
#include "../../mods/set_recorder/xdjxz/preload.c"

static int block;
static uint8_t play_of[0x40], input_of[0x20], recorder_of[0x100], compressor_of[0x20], dj_of[4];
static uint8_t objects_of[0x60], link_of[0x200], deck_of[2][0x100], owner_of[2][8], track_of[0x6b0], file_part[0x20];
static uint32_t decks_at[2], dj_at, play_at, objects_at;

static uint32_t low(const void *p)
{
    return (uint32_t)(uintptr_t)p;
}

/* Deck 1 plays from block 1000 on. */
static int32_t position(uintptr_t of, uint32_t deck)
{
    return deck || block <= 1000 ? 441 : 441 + 64 * (block - 1000);
}

static uint32_t file_of(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return deck ? 0 : low("/media/usb1/sda1/Contents/a.wav");
}

static uint32_t loaded(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return !deck;
}

static uint32_t switches_of(uintptr_t link)
{
    return link == (uintptr_t)link_of ? 0x00060000 : 0;         /* 2 for deck 1, 1 for deck 2 */
}

/* ECHO on channel 2, turned on half way. */
static uint32_t effect(uintptr_t link)
{
    return 1;
}

static uint32_t effect_on(uintptr_t link)
{
    return block > 1500;
}

static uint32_t effect_channel(uintptr_t link)
{
    return 1;
}

static uint32_t effect_ms(uintptr_t link)
{
    return 375;
}

static uint32_t nothing(uintptr_t of, uint32_t deck, uint32_t arg)
{
    return 0;
}

static void times_of(uint32_t *room, uintptr_t of, uint32_t deck, uint32_t which)
{
    room[0x318 / 4] = room[0x324 / 4] = (uint32_t)-1;
}

static uintptr_t player_at(uint32_t name)
{
    switch (name ? name - 1 + NAME(0) : 0) {
    case 0:
        abort();
    case DJ:
        return (uintptr_t)&dj_at;
    case PLAY:
        return (uintptr_t)&play_at;
    case UI_OBJECTS:
        return (uintptr_t)&objects_at;
    case GET_POSITION:
        return (uintptr_t)position;
    case GET_FILE:
        return (uintptr_t)file_of;
    case IS_LOADED:
        return (uintptr_t)loaded;
    case GET_LOOP:
    case GET_CUE:
        return (uintptr_t)times_of;
    case GET_SWITCHES:
        return (uintptr_t)switches_of;
    case FX_TYPE:
        return (uintptr_t)effect;
    case FX_ON:
        return (uintptr_t)effect_on;
    case FX_CHANNEL:
        return (uintptr_t)effect_channel;
    case FX_PARAMETER:
        return (uintptr_t)effect_ms;
    }
    return (uintptr_t)nothing;
}

static long card_writei(void *pcm, const void *buffer, unsigned long size)
{
    usleep(50);
    return size;
}

#undef dlsym
static void *next(void *handle, const char *name)
{
    return !strcmp(name, "snd_pcm_writei") ? (void *)card_writei : dlsym(handle, name);
}

/* A frame of the mixer's chip with the knob at `place` of its table. */
static void frame_put(unsigned word_at, unsigned place, unsigned value)
{
    uint16_t v = (place + 1) << 10 | value;

    memcpy(link_of + LINK_FRAME + word_at, &v, sizeof(v));
}

int main(int argc, char **argv)
{
    static const uint32_t head[] = { 0x46464952, 36, 0x45564157, 0x20746d66, 16, 0x20001, 44100, 176400, 0x100004,
                                     0x61746164, 0 };
    char temporary[300], name[300];
    uint32_t frame = 0;
    FILE *f;

    dj_at = low(dj_of);
    play_at = low(play_of);
    objects_at = low(objects_of);
    *(uint32_t *)(objects_of + UI_MIXER_LINK) = low(link_of);
    *(uint32_t *)(play_of + PLAY_DECKS) = low(decks_at);
    *(uint32_t *)(play_of + PLAY_INPUT) = low(input_of);
    *(uint32_t *)(input_of + INPUT_WRITER) = low(recorder_of);
    *(uint32_t *)(recorder_of + WRITER_COMPRESSOR) = low(compressor_of);
    for (int i = 0; i < 2; i++) {
        decks_at[i] = low(deck_of[i]);
        *(uint32_t *)(deck_of[i] + DECK_OWNER) = low(owner_of[i]);
    }
    *(uint32_t *)(owner_of[0] + OWNER_TRACK) = low(track_of);
    *(uint32_t *)(track_of + TRACK_FILE) = low(file_part);
    *(uint32_t *)(file_part + FILE_LENGTH) = 60 * 44100 + 2;
    snprintf(temporary, sizeof(temporary), "%s/RECTMP.WAV", argv[1]);
    snprintf(name, sizeof(name), "%s/REC001.WAV", argv[1]);
    f = fopen(temporary, "w+");
    fwrite(head, 1, sizeof(head), f);
    recorder_of[WRITER_RUNS] = 1;
    for (block = 1; block <= atoi(argv[2]); block++) {
        /* The fader of channel 1 is up, then half; that of channel 2 comes later and channel 3's is no deck's. */
        frame_put(0, 22, block < 2000 ? 1023 : 511);
        frame_put(20, block < 1500 ? 24 : 23, 0);
        /* FILTER, and channel 1's COLOR to the right; the crossfader in its middle. */
        frame_put(40, 47, block < 1000 ? 0 : 6);
        frame_put(48, block % 2 ? 16 : 26, block % 2 ? 1023 : 512);
        for (int i = 0; i < 64; i++, frame++) {
            fwrite(&frame, 4, 1, f);
        }
        *(uint32_t *)(compressor_of + COMPRESSOR_AT) = frame % WRAP;
        snd_pcm_writei(NULL, NULL, 64);
        snd_pcm_writei(NULL, NULL, 64); /* deck 2's output */
    }
    usleep(100000);
    recorder_of[WRITER_RUNS] = 0;
    fclose(f);
    rename(temporary, name);
    for (int i = 0; i < 200 && __atomic_load_n(&running, __ATOMIC_ACQUIRE); i++) {
        usleep(20000);
    }
    return 0;
}

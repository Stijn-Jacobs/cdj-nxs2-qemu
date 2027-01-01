/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The XDJ-XZ, 1.26, for the set recorder's library.
 *
 * Its mixer is not in the program but on a DSP, with a chip of its own that
 * reads the knobs. So the WAV is what the program reads back from its sound
 * card, there is no sound of a single deck with its effects, and the switches
 * and BEAT FX are what the mixer's chip tells the program. That chip sends the
 * knobs and faders only with the mod's routine in it (mixer_knobs.s): without,
 * the log has none, and not which SOUND COLOR FX is on.
 *
 * The program keeps its symbols, and every function and object is found by its
 * name. The places inside the objects are of 1.26, so the log is only written in
 * that program.
 */
#include <elf.h>
#include <sys/mman.h>

#define PLAYER "XDJ-XZ 1.26"

#ifndef PROGRAM
#define PROGRAM "/proc/self/exe"
#define PROGRAM_SIZE 7009456
#define PROGRAM_CODE 0x7f18             /* its .text, where a patch may have changed an instruction */
#define PROGRAM_CODE_END 0x3add4c
#define PROGRAM_CRC 0x3509850fu         /* of all the rest: its data, and the place and size of every function */
#endif

/* The names, by their numbers in the reads below. */
#define NAME(number) (16 + (number))    /* past PARAMETER, TRACK and SWITCH */
enum {
    DJ = NAME(0), PLAY, UI_OBJECTS, GET_POSITION, GET_FILE, IS_LOADED, GET_TEMPO, IS_KEYLOCK, IS_LOOPING, IS_SCRATCHING,
    IS_SPINNING, IS_CUE_SPINNING, GET_REVERSE, GET_LOOP, GET_CUE, GET_SWITCHES, FX_TYPE, FX_CHANNEL, FX_ON, FX_BEATS,
    FX_PARAMETER, FX_BPM10, FX_QUANTIZE, FADER_CURVE, XFADER_CURVE, EQ_CURVE, NAMES_END
};
#define DJ_IF "_ZNK8djengine10DjEngineIF"
#define ONE_DECK "ENS_15EnPlayerChannelE"
static const char *const place_names[] = {
    "_ZN8djengine10DjEngineIF18_singletonInstanceE",
    "_ZN10playengine10PlayEngine18_singletonInstanceE",
    "_ZN2ui15uiObjectManagerE",
    "_ZNK10playengine10PlayEngine18getPlayingPositionEN8djengine15EnPlayerChannelE",
    DJ_IF "11getFilePath" ONE_DECK,
    DJ_IF "8isLoaded" ONE_DECK,
    "_ZNK10playengine10PlayEngine8getTempoEN8djengine15EnPlayerChannelEb",
    DJ_IF "13isMasterTempo" ONE_DECK,
    DJ_IF "9isLooping" ONE_DECK,
    DJ_IF "15isJogScratching" ONE_DECK,
    DJ_IF "13isJogSpinning" ONE_DECK,
    DJ_IF "16isJogCueSpinning" ONE_DECK,
    DJ_IF "10getReverse" ONE_DECK,
    DJ_IF "18getCurrentLoopTime" ONE_DECK,
    DJ_IF "10getCueTimeENS_15EnPlayerChannelENS_9EnCueTypeE",
    "_ZN2ui11MixerCpuCom10getSwStateEv",
    "UiGetMixBeatFxType",
    "UiGetMixBeatFxCh",
    "UiGetMixBeatFxOn",
    "UiGetMixBeatFxBeats",
    "UiGetMixBeatFxParam",
    "UiGetMixBeatFxBpm10",
    "UiGetMixBeatFxQuantizeOn",
    "UiGetChFaderCurve",
    "UiGetCrossFaderCurve",
    "UiGetEqualizerCurve",
};
static uint32_t places[COUNT(place_names)];
#ifndef AT
#define AT(number) ((uintptr_t)places[(number) - NAME(0)])
#endif

#define PLAY_INPUT 0x18         /* its RecInput, what comes back from the sound card */
#define INPUT_WRITER 8          /* and the WavWriter of that */
#define UI_MIXER_LINK 0x50      /* the MixerCpuCom */
#define LINK_FRAME 0x17c        /* the last frame of the mixer's chip that came in whole */
#define FRAME_SIZE 56
#define TRACK_DECODED 0x69c     /* of the loaded track its two sources, and the length in samples in each */
#define TRACK_FILE 0x694

#define LINK 3                  /* the MixerCpuCom. The mixer's getters look for it themselves */
#define OWN 4                   /* no object: own_read() */
#define SIDE NAMES_END          /* the deck's switch of the crossfader, two bits from the 16th on */
#define KNOBS 18                /* the Reads that are one, of both decks and the mixer */
#define NOT_YET UINT32_MAX      /* a knob that has not come: no F32 of one */
#define CHANNEL_KNOB (NAMES_END + 1)    /* the knob at arg in the mixer chip's table, the first channel's of four in a row */
#define CHIP_KNOB (NAMES_END + 2)        /* a knob of no channel */
#define COLOR_TYPE (NAMES_END + 3)       /* what the routine sends as a knob more: 0 for none, 1 to 6 as the keys are */
#define FX_WORKING (NAMES_END + 4)       /* 0 while BEAT FX is off, else the effect as on SELECT, from 1 */

static const Read deck_reads[] = {
    { "file", STR, 0, 0, DJ, GET_FILE, 0 },
    { "loaded", U8, 0, 0, DJ, IS_LOADED, 0 },
    { "length_ms", I32, 0, 0, TRACK, 0, 0 },
    { "tempo", F32, KNOB, 0, PLAY, GET_TEMPO, 0 },
    { "keylock", U8, 0, 0, DJ, IS_KEYLOCK, 0 },
    { "looping", U8, 0, 0, DJ, IS_LOOPING, 0 },
    { "scratching", U8, 0, 0, DJ, IS_SCRATCHING, 0 },
    { "spinning", U8, 0, 0, DJ, IS_SPINNING, 0 },
    { "cue_spinning", U8, 0, 0, DJ, IS_CUE_SPINNING, 0 },
    { "reverse", U8, 0, 0, DJ, GET_REVERSE, 0 },
    { "loop_in_ms", I32, 0, OUT(0x318), DJ, GET_LOOP, 0 },
    { "loop_out_ms", I32, 0, OUT(0x324), DJ, GET_LOOP, 0 },
    { "cue_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 0 },
    { "hotcue1_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 1 },
    { "hotcue2_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 2 },
    { "hotcue3_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 3 },
    { "hotcue4_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 4 },
    { "hotcue5_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 5 },
    { "hotcue6_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 6 },
    { "hotcue7_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 7 },
    { "hotcue8_ms", I32, 1, OUT(0x318), DJ, GET_CUE, 8 },
    { "xfader_side", I32, 0, 0, OWN, SIDE, 0 },
    { "trim_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 0 },
    { "eq_high_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 4 },
    { "eq_mid_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 8 },
    { "eq_low_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 12 },
    { "color_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 16 },
    { "fader_knob", F32, KNOB, 0, OWN, CHANNEL_KNOB, 22 },
    { "color_type", I32, 0, 0, OWN, COLOR_TYPE, 47 },
};

static const Read mixer_reads[] = {
    { "xfader_knob", F32, KNOB, 0, OWN, CHIP_KNOB, 26 },
    { "color_parameter", F32, KNOB, 0, OWN, CHIP_KNOB, 20 },
    { "beatfx_level", F32, KNOB, 0, OWN, CHIP_KNOB, 33 },
    { "master_knob", F32, KNOB, 0, OWN, CHIP_KNOB, 34 },
    { "beatfx_type", I32, 0, 0, OWN, FX_WORKING, 0 },
    { "beatfx_channel", I32, 0, 0, LINK, FX_CHANNEL, 0 },
    { "beatfx_beats", I32, 0, 0, LINK, FX_BEATS, 0 },
    { "beatfx_ms", I32, 0, 0, LINK, FX_PARAMETER, 0 },         /* of REVERB and PITCH in percent */
    { "beatfx_quantize", I32, 0, 0, LINK, FX_QUANTIZE, 0 },
    { "beatfx_bpm10", I32, 0, 0, LINK, FX_BPM10, 0 },
    { "fader_curve", I32, 0, 0, LINK, FADER_CURVE, 0 },
    { "xfader_curve", I32, 0, 0, LINK, XFADER_CURVE, 0 },
    { "eq_curve", I32, 0, 0, LINK, EQ_CURVE, 0 },
};

static const Table tables[] = {};       /* they are in the mixer's DSP */

/* Where the frame has four words the mixer's chip has no use for. The mod's
 * routine puts a knob in each: its place in the chip's table, from 1, above its 10
 * bits. */
static const uint8_t knob_words[] = { 0, 20, 40, 48 };
#define KNOB_BITS 10
#define KNOB_CAME 0x8000
static uint16_t chip_knobs[1 << (16 - KNOB_BITS)];   /* from the player's audio thread */

static int copied(uintptr_t at, void *to, unsigned len);
static uint32_t word_tried(uintptr_t at);

static uintptr_t mixer_link(void)
{
    uintptr_t objects = word(AT(UI_OBJECTS));

    return objects ? word(objects + UI_MIXER_LINK) : 0;
}

static uintptr_t object(uint32_t place)
{
    return place == LINK ? mixer_link() : place == TRACK || place == OWN ? 0 : word(AT(place));
}

/* The player's recorder, 0 before it has one. */
static uintptr_t recorder(void)
{
    uintptr_t play = word(AT(PLAY)), input = play ? word(play + PLAY_INPUT) : 0;

    return input ? word(input + INPUT_WRITER) : 0;
}

/* The addresses of all the names, from the program's symbols. */
static int places_found(void)
{
    int fd = open(PROGRAM, O_RDONLY | O_CLOEXEC);
    const uint8_t *file = fd < 0 ? MAP_FAILED : mmap(NULL, PROGRAM_SIZE, PROT_READ, MAP_PRIVATE, fd, 0);
    const Elf32_Ehdr *head = (const void *)file;
    unsigned missing = COUNT(places);

    if (fd >= 0) {
        close(fd);
    }
    if (file == MAP_FAILED) {
        return 0;
    }
    for (unsigned s = 0; s < head->e_shnum; s++) {
        const Elf32_Shdr *sections = (const void *)(file + head->e_shoff), *table = &sections[s];
        const Elf32_Sym *symbols = (const void *)(file + table->sh_offset);

        for (unsigned i = 0; table->sh_type == SHT_SYMTAB && i < table->sh_size / sizeof(*symbols); i++) {
            const char *name = (const char *)file + sections[table->sh_link].sh_offset + symbols[i].st_name;

            for (unsigned p = 0; symbols[i].st_value && p < COUNT(places); p++) {
                if (!places[p] && !strcmp(name, place_names[p])) {
                    places[p] = symbols[i].st_value;
                    missing--;
                }
            }
        }
    }
    munmap((void *)file, PROGRAM_SIZE);
    return !missing;
}

/* Whether everything the audio thread is going to read is there. */
static int objects_tried(void)
{
    uint8_t frame[FRAME_SIZE];
    uintptr_t play = word_tried(AT(PLAY)), input = play ? word_tried(play + PLAY_INPUT) : 0;
    uintptr_t writer = input ? word_tried(input + INPUT_WRITER) : 0;
    uintptr_t compressor = writer ? word_tried(writer + WRITER_COMPRESSOR) : 0, objects = word_tried(AT(UI_OBJECTS));
    uintptr_t link = objects ? word_tried(objects + UI_MIXER_LINK) : 0;

    return word_tried(AT(DJ)) && compressor && copied(compressor + COMPRESSOR_AT, frame, 4) == 4 &&
           copied(writer + WRITER_RUNS, frame, 1) == 1 && link &&
           copied(link + LINK_FRAME, frame, sizeof(frame)) == sizeof(frame);
}

static void own_start(void)
{
    memset(chip_knobs, 0, sizeof(chip_knobs));
}

/* On the player's audio thread, with every block: the frames come at a slower pace. */
static void own_block(void)
{
    uintptr_t link = mixer_link();

    for (unsigned i = 0; link && i < COUNT(knob_words); i++) {
        uint16_t v = *(const volatile uint16_t *)(link + LINK_FRAME + knob_words[i]);

        if (v >> KNOB_BITS) {
            __atomic_store_n(&chip_knobs[(v >> KNOB_BITS) - 1], KNOB_CAME | (v & ((1 << KNOB_BITS) - 1)), __ATOMIC_RELAXED);
        }
    }
}

static uint32_t mixer_got(uint32_t getter, uintptr_t link)
{
    return ((uint32_t (*)(uintptr_t))AT(getter))(link);
}

/* 0 for a knob that has not come. */
static int own_read(const Read *r, unsigned deck, uint32_t *v)
{
    uintptr_t link;
    uint16_t knob;
    float travel;

    if (r->getter == SIDE || r->getter == FX_WORKING) {
        link = mixer_link();
        *v = !link ? 0 : r->getter == SIDE ? mixer_got(GET_SWITCHES, link) >> (16 + 2 * deck) & 3
                       : mixer_got(FX_ON, link) ? mixer_got(FX_TYPE, link) + 1 : 0;
        return link != 0;
    }
    knob = __atomic_load_n(&chip_knobs[r->arg + (r->getter == CHANNEL_KNOB ? deck : 0)], __ATOMIC_RELAXED);
    if (r->getter == COLOR_TYPE) {
        *v = knob & ~KNOB_CAME;
        return knob != 0;
    }
    travel = (knob & ~KNOB_CAME) / (float)((1 << KNOB_BITS) - 1);
    memcpy(v, &travel, sizeof(travel));
    return knob != 0;
}

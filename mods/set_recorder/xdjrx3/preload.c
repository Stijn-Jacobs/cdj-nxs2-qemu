/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * set_recorder: what the decks and the mixer of an XDJ-RX3 do while it records with
 * MASTER REC, in a file beside the player's own WAV: RECnnn.SET.
 *
 * A library that the loader puts in front of the C library and ALSA
 * (LD_PRELOAD) when it starts the player's program, rbp. It changes nothing in
 * the program. Four of its calls come by here and always go on to the real one:
 *
 *   fopen           of RECTMP.WAV for writing: the player starts a recording
 *   rename          of RECTMP.WAV to its name: a file of it is done, because the
 *                   recording stopped or because TRACK MARK or three hours
 *                   started a next one
 *   snd_pcm_writei  a block of sound is made: where the decks and the knobs are now
 *
 * Until the first recording there is no thread and no file. Then the program is
 * looked at once, and in any but v1.20 this stays silent for good. Every object
 * and buffer of the player's is tried at the start of a recording, before the
 * audio thread reads it. Whatever goes wrong with the log ends the log; the
 * player's recording does not know of it.
 *
 * The clock is the player's own count of the frames it has handed to its
 * recording, so frame n of the log is frame n of the WAV, and of all WAVs one
 * after the other when there are more.
 *
 * The file is Heads, little-endian, each with its bytes:
 *
 *   A   text: what the numbers of the others are (about())
 *   T   a table of the player's
 *   V   a value, at the start and when it changed
 *   P   the position of a deck (id 0 or 1) in 44.1 kHz samples. Between two of
 *       them it ran on a straight line, to within 2 * SLACK samples
 *   D   64 frames of a deck with its effects (id 1 or 2), after its fader and
 *       the crossfader, or of the master (id 0): wet_left() of them, a float,
 *       -1 where that was not looked at, and a deck's floats. Only while an effect works on it or it is
 *       scratched or plays backwards, and TAIL after that or after the last
 *       that was left of it. No more of them once the stick turned out slow:
 *       the player's own WAV has to go on
 *   N   the name of a WAV that is done
 *   E   the end, with the frames in all
 *
 * V, P and D are not in the order of their frames.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/times.h>
#include <unistd.h>

/* What is of one player only is in FACTS, from here to the end of the tables, and
 * after `#ifdef MIXER`: a player whose program is the mixer too. */
#ifndef FACTS
#include "../../../linux/standin/wet.h"

#ifndef PROGRAM
#define PROGRAM "/proc/self/exe"
#define PROGRAM_SIZE 7620543
#define PROGRAM_CODE 0x7880             /* its .text, where a patch may have changed an instruction */
#define PROGRAM_CODE_END 0x3f59b8
#define PROGRAM_CRC 0xf953a666u         /* of all the rest: its data, and the place and size of every function */
#define AT(address) ((uintptr_t)(address))
#endif
#endif

#define RECORDING "/RECTMP.WAV"
#define TICK 20                 /* ms */
#define SLOW 45                 /* ticks */
#define KEPT 250                /* ticks: what is written so far outlives a stick that is pulled out */
#define BUSY 2500               /* ms of KEPT that the stick may take for the log */
#define GONE 500                /* ticks without a recording and without its name */
#define RING 16384              /* blocks: 24 s of 64 frames; a power of two */
#define KNOB_BLOCKS 16          /* a knob is read with every 16th: 23 ms; a power of two */
#define WRAP 1000000            /* the frames in the ring of the player's compressor */
#define SLACK 4                 /* samples */
#define SOUNDS 2048             /* blocks: 3 s; a power of two */
#define LAG 4410                /* frames: the sound waits this long, so that it has the start of an effect */
#define TAIL (5 * 44100)        /* frames; longer than the longest time between two echoes */
#define HEARD 1e-7f             /* -70 dB, a mean square */
#define COLOR_REST 0.02f        /* a COLOR knob this near its middle does nothing */
#define SPAN 22050              /* frames between two positions at most */
#define TEXT 256
#define NAMES 16                /* a power of two */

typedef struct {
    uint8_t kind, id;
    uint16_t len;
    uint32_t frame;
} Head;

#ifndef FACTS
#define KNOBS 18                /* the Reads that are one, of both decks and the mixer */
#define PLAYER "XDJ-RX3 1.20"
#define places_found() 1

/* v1.20. The objects are pointers the player keeps at a fixed place. */
#define DJ 0x11492d8            /* djengine::DjEngineIF */
#define PLAY 0x11497d0          /* playengine::PlayEngine */
#define MIXER 0x11493c0         /* mixerengine::MixerEngine */
#define MIXER_WRITER 0x54       /* its WavWriter */
#define MIXER_INPUTS 0          /* its inputs: decks 1 and 2, the preview, MIC, AUX, the computer */
#define INPUT_AUX 4
#define INPUT_USB 5
#define MIXER_MASTER 0x30       /* its MasterOutChannel */
#define CHANNEL_DRY 0x1c        /* the sound before the fader */
#define CHANNEL_WET 0x20        /* and after it, the crossfader and the effects */
#define CHANNEL_COLORFX 0x1e0   /* its SoundColorFxManager, the effect that is on first in it */
#define COLORFX_PARAMETER 0x20
#define MASTER_WET 0x40
#define MIXER_BEATFX 0x58       /* its BeatEffectManager */
#define BEATFX_CHANNEL 0        /* the channel it is switched to */
#define BEATFX_TYPE 0x50        /* and its effect, 0 while it is off */
#define GET_POSITION 0x5d950    /* PlayEngine::getPlayingPosition(deck) */
#define TRACK_DECODED 0x698     /* of the loaded track its two sources, and the length in samples in each */
#define TRACK_FILE 0x690
#define GET_EQ 0x4d054          /* DjEngineIF::getEqualizerDbValue(deck, band) */
#define GET_EQ_KNOB 0x4ce34     /* getEqualizer(deck, band), 0 to 1 */
#define GET_EQ_MODE 0x4cfa4     /* getEqualizerMode(deck) */
#define ISOLATOR 1
#define EQ_STEPS 255            /* a knob's places in the player's tables */
#define SHUT (-96.0f)           /* dB */
#endif

#define WRITER_COMPRESSOR 0x84  /* of the player's recorder */
#define WRITER_RUNS 0x94        /* a byte: the blocks go into the recording */
#define COMPRESSOR_AT 0xc       /* where in its ring the next frame goes */
#define PLAY_DECKS 0xc          /* its Players, which are never deleted */
#define DECK_OWNER 0xc8         /* the Player's PcmReader, never deleted either */
#define OWNER_TRACK 4           /* the ReaderImpl of the loaded track: 0 and then deleted when another is loaded */
#define DECODED_LENGTH 8
#define FILE_LENGTH 0x14
#define NO_TIME 0x7fffffff

enum { I32, U8, F32, STR };
static const char *const kinds[] = { "i32", "u8", "f32", "str" };

#define PARAMETER 0             /* no object: color_parameter() */
#define TRACK 1                 /* no object: track_length() */
#define SWITCH 2                /* no object: a word of the BeatEffectManager, its place in switches[] in arg */
#define EQ 3                    /* no object: eq_db() */

/* DjEngineIF and the others are asked getter(object, deck, arg), or with OUT
 * getter(room, object, deck, arg), which fills in a structure. */
#define OUT(offset) (offset)

/* For Read.slow. The audio thread reads a knob: the log's own can wait for the
 * stick or for the processor, and what a hand did meanwhile was lost. So its
 * getter may only load and return, without a lock. */
#define KNOB 2

typedef struct {
    const char *name;
    uint8_t type, slow;
    uint16_t out;
    uint32_t object, getter, arg;
} Read;

typedef struct {
    const char *name, *type;
    uint32_t at;
    uint16_t len;
} Table;

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
#define DECKS 2

static uint32_t word(uintptr_t at)
{
    return *(const volatile uint32_t *)at;
}

#ifdef FACTS
#include FACTS
#else
static const Read deck_reads[] = {
    { "file", STR, 0, 0, DJ, 0x45504, 0 },                      /* getFilePath */
    { "loaded", U8, 0, 0, DJ, 0x4518c, 0 },                     /* isLoaded */
    { "length_ms", I32, 0, 0, TRACK, 0, 0 },
    { "tempo", F32, KNOB, 0, PLAY, 0x5dd24, 0 },                /* getTempo */
    { "keylock", U8, 0, 0, DJ, 0x46354, 0 },                    /* isMasterTempo */
    { "looping", U8, 0, 0, DJ, 0x482e4, 0 },                    /* isLooping */
    { "scratching", U8, 0, 0, DJ, 0x470ac, 0 },                 /* isJogScratching */
    { "spinning", U8, 0, 0, DJ, 0x4715c, 0 },                   /* isJogSpinning */
    { "cue_spinning", U8, 0, 0, DJ, 0x48014, 0 },               /* isJogCueSpinning */
    { "reverse", U8, 0, 0, DJ, 0x464bc, 0 },                    /* getReverse */
    { "loop_in_ms", I32, 0, OUT(0x318), DJ, 0x48444, 0 },       /* getCurrentLoopTime */
    { "loop_out_ms", I32, 0, OUT(0x324), DJ, 0x48444, 0 },
    { "cue_ms", I32, 1, OUT(0x318), DJ, 0x48678, 0 },           /* getCueTime(which) */
    { "hotcue1_ms", I32, 1, OUT(0x318), DJ, 0x48678, 1 },
    { "hotcue2_ms", I32, 1, OUT(0x318), DJ, 0x48678, 2 },
    { "hotcue3_ms", I32, 1, OUT(0x318), DJ, 0x48678, 3 },
    { "hotcue4_ms", I32, 1, OUT(0x318), DJ, 0x48678, 4 },
    { "hotcue5_ms", I32, 1, OUT(0x318), DJ, 0x48678, 5 },
    { "hotcue6_ms", I32, 1, OUT(0x318), DJ, 0x48678, 6 },
    { "hotcue7_ms", I32, 1, OUT(0x318), DJ, 0x48678, 7 },
    { "hotcue8_ms", I32, 1, OUT(0x318), DJ, 0x48678, 8 },
    { "trim_knob", F32, KNOB, 0, DJ, 0x4c51c, 0 },              /* getDigitalTrim */
    { "fader_knob", F32, KNOB, 0, DJ, 0x4c744, 0 },             /* getChannelFader */
    { "fader_curve", I32, 0, 0, DJ, 0x4c8ac, 0 },               /* getChannelFaderCurve */
    { "xfader_side", I32, 0, 0, DJ, 0x4ccc4, 0 },               /* getCrossFaderAssign */
    { "eq_high", F32, KNOB, 0, EQ, 0, 0 },
    { "eq_mid", F32, KNOB, 0, EQ, 0, 1 },
    { "eq_low", F32, KNOB, 0, EQ, 0, 2 },
    { "eq_mode", I32, 0, 0, DJ, GET_EQ_MODE, 0 },
    { "color_knob", F32, KNOB, 0, DJ, 0x4e4e4, 0 },             /* getSoundColorFxColor */
    { "color_type", I32, 0, 0, DJ, 0x4e37c, 0 },                /* getSoundColorFxType */
};

static const Read mixer_reads[] = {
    { "xfader_knob", F32, KNOB, 0, DJ, 0x4ca0c, 0 },            /* getCrossFader */
    { "xfader_curve", I32, 0, 0, DJ, 0x4cb64, 0 },              /* getCrossFaderCurve */
    { "master_knob", F32, KNOB, 0, DJ, 0x4e8b4, 0 },            /* getMasterVolume */
    { "color_parameter", F32, KNOB, 0, PARAMETER, 0, 0 },
    { "beatfx_type", I32, 0, 0, SWITCH, 0, 0 },
    { "beatfx_channel", I32, 0, 0, SWITCH, 0, 1 },
    { "beatfx_ms", I32, 0, 0, DJ, 0x4d66c, 0 },                 /* getBeatEffectTime */
    { "beatfx_quantize", U8, 0, 0, DJ, 0x4e1dc, 0 },            /* isBeatEffectQuantizeOn */
    { "beatfx_level", F32, KNOB, 0, MIXER, 0x89ab8, 0 },        /* BeatEffectManager::getBeatEffectLevelDepth */
    { "beatfx_percent", I32, 0, 0, MIXER, 0x89a8c, 0 },         /* BeatEffectManager::getBeatEffectPercent */
};

static const Table tables[] = {
    { "fader", "u16", 0x420280, 6144 },
    { "xfader_smooth", "u16", 0x421aa0, 2048 },
    { "xfader_sharp", "u16", 0x4222a0, 2048 },
    { "xfader_half", "u16", 0x422aa0, 2048 },
    { "trim", "f32", 0x423468, 1024 },
    { "master", "f32", 0x41a0a8, 4096 },
};
#endif

#define NOTHING 255
#define VALUES (DECKS * COUNT(deck_reads) + COUNT(mixer_reads))

static struct {
    uint32_t value;
    int sent;
    char text[TEXT];
} last[VALUES];

/* The player's threads set these for the log's. */
static int running;             /* a recording has a log: 1 from its start until the log's thread is done */
static int ending;              /* its last WAV has its name */
static char names[NAMES][64];
static unsigned names_in, names_out;

#ifdef MIXER
/* What decides when an effect is heard is read with every block: the log's thread
 * can be late, and the echo then begins in the wrong place. */
static const uint8_t switches[] = { BEATFX_TYPE, BEATFX_CHANNEL };
#endif

/* From the player's audio thread. */
typedef struct {
    uint32_t frame;
    int32_t at[DECKS];
#ifdef MIXER
    uint32_t switched[COUNT(switches)];
#endif
} Block;
static Block ring[RING];
static unsigned ring_in, ring_out;
static int ring_full;
static uint32_t knobs[RING / KNOB_BLOCKS][KNOBS];
static uint32_t frame_now;
static uint32_t counted;        /* the compressor's place at the last block */

#ifdef MIXER
/* From the same thread: the master, of which only its tail counts, and the decks. */
static WetBlock sounds[SOUNDS][1 + DECKS];
static unsigned sounds_in, sounds_out;
static int sounds_what[1 + DECKS];              /* WET_REST and so on, from the log's thread */
static uint32_t works_until[1 + DECKS];         /* of each, the frame its D records go on to */
#endif

/* The log's thread's own. */
static char wav[512];           /* RECTMP.WAV with its folder, set before it runs */
static int file = -1;
static uint8_t out[65536];
static unsigned out_len;
static clock_t busy;            /* what the stick took of the time since the last KEPT */
static int slow;                /* too much: the sound of the effects stays out from then on */
static int no_room[2] = { -1, -1 };     /* a pipe, see text_copy() */

#ifdef MIXER
static uintptr_t object(uint32_t place)
{
    uintptr_t mixer = place == PARAMETER || place == TRACK || place == SWITCH || place == EQ ? 0 : word(AT(place));

    return place == MIXER && mixer ? word(mixer + MIXER_BEATFX) : mixer;
}

/* The player's recorder, 0 before it has one. */
static uintptr_t recorder(void)
{
    uintptr_t mixer = word(AT(MIXER));

    return mixer ? word(mixer + MIXER_WRITER) : 0;
}
#endif

static int recorder_runs(void)
{
    uintptr_t writer = recorder();

    return writer && *(const volatile uint8_t *)(writer + WRITER_RUNS);
}

static void out_flush(void)
{
    clock_t began = times(NULL);

    if (file >= 0 && out_len && write(file, out, out_len) != (ssize_t)out_len) {
        close(file);
        file = -1;
    }
    busy += times(NULL) - began;
    out_len = 0;
}

/* What is written so far outlives a stick that is pulled out. */
static void log_keep(void)
{
    clock_t began = times(NULL);

    fsync(file);
    busy += times(NULL) - began;
    slow |= busy > BUSY * sysconf(_SC_CLK_TCK) / 1000;
    busy = 0;
}

static void put(int kind, unsigned id, uint32_t frame, const void *data, unsigned len)
{
    Head h = { kind, id, len, frame };

    if (out_len + sizeof(h) + len > sizeof(out)) {
        out_flush();
    }
    memcpy(out + out_len, &h, sizeof(h));
    memcpy(out + out_len + sizeof(h), data, len);
    out_len += sizeof(h) + len;
}

static const Read *read_of(unsigned i, unsigned *deck)
{
    *deck = i / COUNT(deck_reads);
    return *deck < DECKS ? &deck_reads[i % COUNT(deck_reads)] : &mixer_reads[i - DECKS * COUNT(deck_reads)];
}

/* What the numbers are, a line each. */
static void about(void)
{
    static char text[4096];
    int n = snprintf(text, sizeof(text), "player " PLAYER "\nrate 44100\n");

    for (unsigned i = 0; i < COUNT(tables); i++) {
        n += snprintf(text + n, sizeof(text) - n, "table %u %s %s\n", i, tables[i].name, tables[i].type);
    }
    for (unsigned i = 0; i < VALUES; i++) {
        unsigned deck;
        const Read *r = read_of(i, &deck);

        n += snprintf(text + n, sizeof(text) - n, "value %u %u %s %s\n", i, deck < DECKS ? deck + 1 : 0, r->name,
                      kinds[r->type]);
    }
    put('A', 0, 0, text, n);
    for (unsigned i = 0; i < COUNT(tables); i++) {
        put('T', i, 0, (const void *)AT(tables[i].at), tables[i].len);
    }
}

/* What the player may have freed, or what may not be there: the kernel copies it
 * into a pipe, so a wrong address is an error and no fault. Returns how much of it
 * there was. At most 4096 bytes. */
static int copied(uintptr_t at, void *to, unsigned len)
{
    ssize_t got = at ? write(no_room[1], (const void *)at, len) : -1;

    return got > 0 && read(no_room[0], to, got) == got ? got : 0;
}

static uint32_t word_tried(uintptr_t at)
{
    uint32_t v;

    return copied(at, &v, sizeof(v)) == sizeof(v) ? v : 0;
}

static int text_copy(uintptr_t at, char *to)
{
    unsigned n = 0;

    to[0] = 0;
    while (at && n < TEXT - 1) {
        unsigned part = 4096 - (at & 4095);
        int got;

        part = part < TEXT - 1 - n ? part : TEXT - 1 - n;
        got = copied(at, to + n, part);
        if (!got) {
            return 0;
        }
        n += got;
        at += got;
        to[n] = 0;
        if (strlen(to) < n) {
            break;
        }
    }
    return 1;
}

#ifdef MIXER
static uintptr_t input(unsigned number)
{
    uintptr_t mixer = word(AT(MIXER)), first = mixer ? word(mixer + MIXER_INPUTS) : 0;

    return first ? word(first + 4 * number) : 0;
}

/* The knob's place has no getter: the effect that is on keeps it. The effects
 * are made once, and only chosen between. */
static uint32_t color_parameter(void)
{
    uintptr_t of = input(0), manager = of ? word(of + CHANNEL_COLORFX) : 0;
    uintptr_t effect = manager ? word(manager) : 0;

    return effect ? word(effect + COLORFX_PARAMETER) : 0;
}
#endif

static uint32_t value_got(const Read *r, uintptr_t of, unsigned deck)
{
    return ((uint32_t (*)(uintptr_t, uint32_t, uint32_t))AT(r->getter))(of, deck, r->arg);
}

#ifdef MIXER
/* What an EQ knob does, in dB. For a band that its isolator has shut the player
 * says 0 dB, as for a knob in the middle. Only loads, see KNOB. */
static uint32_t eq_db(unsigned deck, unsigned band)
{
    typedef uint32_t (*Get)(uintptr_t, uint32_t, uint32_t);
    uintptr_t dj = object(DJ);
    uint32_t v = ((Get)AT(GET_EQ_KNOB))(dj, deck, band);
    float knob;

    memcpy(&knob, &v, sizeof(knob));
    if (knob * EQ_STEPS < 0.5f && ((Get)AT(GET_EQ_MODE))(dj, deck, 0) == ISOLATOR) {
        const float shut = SHUT;

        memcpy(&v, &shut, sizeof(v));
        return v;
    }
    return ((Get)AT(GET_EQ))(dj, deck, band);
}
#endif

/* The object of the track that is loaded on a deck, 0 without one. */
static uintptr_t track(unsigned deck)
{
    uintptr_t decks = word_tried(object(PLAY) + PLAY_DECKS), of = decks ? word_tried(decks + 4 * deck) : 0;
    uintptr_t owner = of ? word_tried(of + DECK_OWNER) : 0;

    return owner ? word_tried(owner + OWNER_TRACK) : 0;
}

/* As the player's getTotalTime(), which follows the track's object without a
 * lock. The player can delete that at any moment, so here only the kernel reads
 * it, and what it read counts when the same track is still there after. */
static int track_length(unsigned deck, uint32_t *ms)
{
    uintptr_t of = track(deck), source = of ? word_tried(of + TRACK_DECODED) : 0;
    uint32_t samples = NO_TIME;

    if (source) {
        samples = word_tried(source + DECODED_LENGTH);
    } else if (of && (source = word_tried(of + TRACK_FILE))) {
        samples = word_tried(source + FILE_LENGTH);
    }
    *ms = samples == NO_TIME || !samples ? NO_TIME : (uint32_t)((samples - 1) * (1000.0 / 44100));
    return of == track(deck);
}

static void value_put(unsigned i, uint32_t v, uint32_t frame)
{
    if (!last[i].sent || v != last[i].value) {
        last[i].value = v;
        last[i].sent = 1;
        put('V', i, frame, &v, sizeof(v));
    }
}

static void value_read(unsigned i, const Read *r, unsigned deck, uint32_t frame)
{
    static uint32_t room[512];
    uintptr_t of = object(r->object);
    uint32_t v;

    if (r->slow == KNOB && last[i].sent) {
        return;         /* from now on knobs_take() has them */
    }
#ifdef MIXER
    if (r->object == PARAMETER) {
        v = color_parameter();
    } else if (r->object == EQ) {
        v = eq_db(deck, r->arg);
    } else
#endif
    if (r->object == TRACK) {
        if (!track_length(deck, &v)) {
            return;
        }
#ifdef MIXER
    } else if (r->object == SWITCH) {
        if (last[i].sent) {
            return;     /* from now on switches_take() has them */
        }
        v = word(word(word(AT(MIXER)) + MIXER_BEATFX) + switches[r->arg]);
#else
    } else if (r->object == OWN) {
        if (!own_read(r, deck, &v)) {
            return;
        }
#endif
    } else if (!of) {
        return;
    } else if (r->out) {
        ((void (*)(uint32_t *, uintptr_t, uint32_t, uint32_t))AT(r->getter))(room, of, deck, r->arg);
        v = room[r->out / 4];
    } else {
        v = value_got(r, of, deck);
    }
    if (r->type == STR) {
        char text[TEXT];
        uintptr_t was = track(deck);

        /* It is in the track's object. */
        if (text_copy(v, text) && was == track(deck) && (!last[i].sent || strcmp(text, last[i].text))) {
            strcpy(last[i].text, text);
            last[i].sent = 1;
            put('V', i, frame, text, strlen(text));
        }
        return;
    }
    value_put(i, r->type == U8 ? v & 0xff : v, frame);
}

static void values_read(unsigned tick, uint32_t frame)
{
    for (unsigned i = 0; i < VALUES; i++) {
        unsigned deck;
        const Read *r = read_of(i, &deck);

        /* The slow ones take turns. */
        if (!tick || !r->slow || (tick + i) % SLOW == 0) {
            value_read(i, r, deck, frame);
        }
    }
}

#ifdef MIXER
static uint32_t value_of(const char *name, unsigned deck)
{
    for (unsigned i = 0; i < COUNT(deck_reads); i++) {
        if (!strcmp(deck_reads[i].name, name)) {
            return last[deck * COUNT(deck_reads) + i].value;
        }
    }
    for (unsigned i = 0; i < COUNT(mixer_reads); i++) {
        if (!strcmp(mixer_reads[i].name, name)) {
            return last[DECKS * COUNT(deck_reads) + i].value;
        }
    }
    return 0;
}

static float as_float(uint32_t v)
{
    float f;

    memcpy(&f, &v, sizeof(f));
    return f;
}

/* Whether deck 1 or 2, or the master (0), has an effect on; or a deck is moved by hand or plays backwards. */
static int works(unsigned id)
{
    /* The places of its channel switch: CH 1, CH 2, MIC, crossfader A and B, MASTER. */
    static const uint8_t beatfx_on[] = { 1, 2, NOTHING, 1, 2, 0 };
    uint32_t at = value_of("beatfx_channel", 0);

    if (value_of("beatfx_type", 0) && at < COUNT(beatfx_on) && beatfx_on[at] == id) {
        return 1;
    }
    if (id && (value_of("scratching", id - 1) || value_of("spinning", id - 1) || value_of("cue_spinning", id - 1) ||
               value_of("reverse", id - 1))) {
        return 1;
    }
    if (id && value_of("color_type", id - 1)) {
        float from_middle = 2 * as_float(value_of("color_knob", id - 1)) - 1;

        return from_middle >= COLOR_REST || from_middle <= -COLOR_REST;
    }
    return 0;
}

static void sounds_take(uint32_t now)
{
    unsigned in = __atomic_load_n(&sounds_in, __ATOMIC_ACQUIRE);

    for (unsigned id = 0; id <= DECKS; id++) {
        int on = !slow && works(id);

        if (on || slow) {
            works_until[id] = slow ? 0 : now + TAIL;
        }
        __atomic_store_n(&sounds_what[id], on ? WET_WORKS : now < works_until[id] ? WET_TAIL : WET_REST, __ATOMIC_RELAXED);
    }
    while (sounds_out != in && sounds[sounds_out % SOUNDS][0].frame + LAG <= now) {
        for (unsigned id = 0; id <= DECKS; id++) {
            const WetBlock *b = &sounds[sounds_out % SOUNDS][id];
            struct {
                float left;
                float frames[2 * WET_FRAMES];
            } block;

            if (b->frame >= works_until[id]) {
                continue;
            }
            block.left = wet_left(b);
            if (!slow && block.left > HEARD && b->frame + TAIL > works_until[id]) {
                works_until[id] = b->frame + TAIL;
            }
            if (id) {
                memcpy(block.frames, b->wet, sizeof(block.frames));
            }
            put('D', id, b->frame, &block, id ? sizeof(block) : sizeof(block.left));
        }
        __atomic_store_n(&sounds_out, sounds_out + 1, __ATOMIC_RELEASE);
    }
}
#endif

/* Only the positions where the line bends go into the file. */
static struct Line {
    int has;                    /* 1 the first point is written, 2 there is a last one after it */
    uint32_t frame, last_frame;
    int32_t at, last_at;
    float low, high;            /* the slopes that pass every point since */
} lines[DECKS];

static void line_end(unsigned deck)
{
    struct Line *l = &lines[deck];

    if (l->has == 2) {
        put('P', deck, l->last_frame, &l->last_at, sizeof(l->last_at));
        l->frame = l->last_frame;
        l->at = l->last_at;
        l->has = 1;
    }
}

static void line_add(unsigned deck, uint32_t frame, int32_t at)
{
    struct Line *l = &lines[deck];
    float run, low, high;

    if (!l->has) {
        put('P', deck, frame, &at, sizeof(at));
        l->has = 1;
        l->frame = frame;
        l->at = at;
        return;
    }
    for (;;) {
        run = frame - l->frame;
        low = ((float)(at - l->at) - SLACK) / run;
        high = ((float)(at - l->at) + SLACK) / run;
        if (l->has == 1) {
            break;
        }
        low = low > l->low ? low : l->low;
        high = high < l->high ? high : l->high;
        if (low <= high && run <= SPAN) {
            break;
        }
        line_end(deck);
    }
    l->low = low;
    l->high = high;
    l->last_frame = frame;
    l->last_at = at;
    l->has = 2;
}

#ifdef MIXER
/* The effect's time goes with them, as it is by now. */
static void switches_take(const Block *b)
{
    int moved = 0;

    for (unsigned i = 0; i < COUNT(mixer_reads); i++) {
        const Read *r = &mixer_reads[i];
        unsigned at = DECKS * COUNT(deck_reads) + i;

        if (r->object == SWITCH) {
            moved |= last[at].sent && last[at].value != b->switched[r->arg];
            value_put(at, b->switched[r->arg], b->frame);
        } else if (moved && !strcmp(r->name, "beatfx_ms")) {
            value_read(at, r, 0, b->frame);
        }
    }
}
#endif

static uint32_t knob_got(const Read *r, unsigned deck)
{
#ifdef MIXER
    return r->object == PARAMETER ? color_parameter() : r->object == EQ ? eq_db(deck, r->arg)
                                                            : value_got(r, object(r->object), deck);
#else
    uint32_t v;

    return r->object != OWN ? value_got(r, object(r->object), deck) : own_read(r, deck, &v) ? v : NOT_YET;
#endif
}

/* On the player's audio thread. */
static void knobs_add(uint32_t *to)
{
    for (unsigned i = 0, n = 0; i < VALUES && n < KNOBS; i++) {
        unsigned deck;
        const Read *r = read_of(i, &deck);

        if (r->slow == KNOB) {
            to[n++] = knob_got(r, deck);
        }
    }
}

static void knobs_take(const uint32_t *from, uint32_t frame)
{
    for (unsigned i = 0, n = 0; i < VALUES && n < KNOBS; i++) {
        unsigned deck;

        if (read_of(i, &deck)->slow == KNOB) {
#ifndef MIXER
            if (from[n] == NOT_YET) {
                n++;
                continue;
            }
#endif
            value_put(i, from[n++], frame);
        }
    }
}

static void blocks_take(void)
{
    unsigned in = __atomic_load_n(&ring_in, __ATOMIC_ACQUIRE);

    while (ring_out != in) {
        const Block *b = &ring[ring_out % RING];

        for (unsigned deck = 0; deck < DECKS; deck++) {
            line_add(deck, b->frame, b->at[deck]);
        }
#ifdef MIXER
        switches_take(b);
#endif
        if (ring_out % KNOB_BLOCKS == 0) {
            knobs_take(knobs[ring_out % RING / KNOB_BLOCKS], b->frame);
        }
        __atomic_store_n(&ring_out, ring_out + 1, __ATOMIC_RELEASE);
    }
}

static void log_path(char *path, size_t size, const char *name)
{
    snprintf(path, size, "%.*s/%.*s.SET", (int)(strrchr(wav, '/') - wav), wav, (int)strcspn(name, "."), name);
}

/* All of the stick, the player's WAV too. A renamed file is an entry of size 0
 * on a FAT stick until its inode is written. On a stick that ran full the
 * player does not sync the WAV after its new name, so for up to a minute the
 * stick can hold an empty WAV, with or without a log; syncing the log alone
 * could only write that entry sooner. */
static void stick_sync(void)
{
    if (syscall(__NR_syncfs, file)) {
        sync();
    }
}

/* The log gets the name of the recording's first WAV. */
static void names_take(void)
{
    static int named;
    char from[600], to[600];
    int renamed = 0;

    named = names_out ? named : 0;
    while (names_out != __atomic_load_n(&names_in, __ATOMIC_ACQUIRE)) {
        const char *name = names[names_out % NAMES];

        put('N', 0, frame_now, name, strlen(name));
        if (!named) {
            log_path(from, sizeof(from), &RECORDING[1]);
            log_path(to, sizeof(to), name);
            named = !rename(from, to);
        }
        __atomic_store_n(&names_out, names_out + 1, __ATOMIC_RELEASE);
        renamed = 1;
    }
    if (renamed && file >= 0) {
        stick_sync();
    }
}

static void *log_run(void *arg)
{
    unsigned gone = 0, was = 0;
    char path[600];
    int end;

    log_path(path, sizeof(path), &RECORDING[1]);
    file = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    about();
    for (unsigned tick = 0; file >= 0; tick++) {
        uint32_t frame = __atomic_load_n(&frame_now, __ATOMIC_ACQUIRE);

        end = __atomic_load_n(&ending, __ATOMIC_ACQUIRE);
        if (!tick) {
            /* Before the first position: a deck that plays already has its track by then. */
            values_read(0, 0);
        }
        blocks_take();
        names_take();
        if (tick && frame != was) {
            values_read(tick, frame);
        }
#ifdef MIXER
        sounds_take(frame);
#endif
        was = frame;
        gone = recorder_runs() ? 0 : gone + 1;
        if (end || gone > GONE || __atomic_load_n(&ring_full, __ATOMIC_ACQUIRE)) {
            for (unsigned deck = 0; deck < DECKS; deck++) {
                line_end(deck);
            }
#ifdef MIXER
            sounds_take(frame + LAG);
#endif
            put('E', 0, frame, NULL, 0);
            out_flush();
            break;
        }
        if (tick % (1000 / TICK) == 0 || out_len > sizeof(out) / 2) {
            out_flush();
        }
        if (tick % KEPT == 0 && file >= 0) {
            log_keep();
        }
        usleep(TICK * 1000);
    }
    if (file >= 0) {
        stick_sync();
        close(file);
        file = -1;
    }
    __atomic_store_n(&running, 0, __ATOMIC_RELEASE);
    return NULL;
}

static uint32_t crc32_add(uint32_t crc, const uint8_t *data, size_t n)
{
    static uint32_t table[256];

    if (!table[1]) {
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;

            for (int bit = 0; bit < 8; bit++) {
                c = c >> 1 ^ (c & 1 ? 0xedb88320u : 0);
            }
            table[i] = c;
        }
    }
    while (n--) {
        crc = crc >> 8 ^ table[(crc ^ *data++) & 0xff];
    }
    return crc;
}

/* Whether this is the program the addresses above are of. */
static int program_known(void)
{
    static const uint32_t parts[][2] = { { 0, PROGRAM_CODE }, { PROGRAM_CODE_END, PROGRAM_SIZE } };
    static int known = -1;
    static uint8_t part[16384];
    int fd;
    struct stat st;
    uint32_t crc = ~0u;

    if (known >= 0) {
        return known;
    }
    known = 0;
    fd = open(PROGRAM, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return 0;
    }
    if (!fstat(fd, &st) && st.st_size == PROGRAM_SIZE) {
        for (unsigned i = 0; i < COUNT(parts); i++) {
            uint32_t at = parts[i][0], left;
            ssize_t n;

            while ((left = parts[i][1] - at) && (n = pread(fd, part, left < sizeof(part) ? left : sizeof(part), at)) > 0) {
                crc = crc32_add(crc, part, n);
                at += n;
            }
        }
        known = ~crc == PROGRAM_CRC && places_found();
    }
    close(fd);
    return known;
}

#ifdef MIXER
/* Whether everything the audio thread is going to read is there. */
static int objects_tried(void)
{
    static const struct { uint8_t input, sound; } sounds_of[] = {
        { 0, CHANNEL_WET }, { 1, CHANNEL_WET }, { INPUT_AUX, CHANNEL_WET }, { INPUT_USB, CHANNEL_WET },
        { 0, CHANNEL_DRY }, { 1, CHANNEL_DRY },
    };
    uint8_t sound[sizeof(((WetBlock *)0)->wet)];
    uintptr_t mixer = word_tried(AT(MIXER)), writer = word_tried(mixer + MIXER_WRITER), inputs = word_tried(mixer + MIXER_INPUTS);
    uintptr_t master = word_tried(mixer + MIXER_MASTER), compressor = writer ? word_tried(writer + WRITER_COMPRESSOR) : 0;

    if (!mixer || !writer || !inputs || !master || !compressor || !word_tried(AT(PLAY)) || !word_tried(AT(DJ)) ||
        !copied(word_tried(mixer + MIXER_BEATFX) + BEATFX_TYPE, sound, 4) || !copied(compressor + COMPRESSOR_AT, sound, 4) ||
        !copied(writer + WRITER_RUNS, sound, 1) ||
        copied(word_tried(master + MASTER_WET), sound, sizeof(sound)) != sizeof(sound)) {
        return 0;
    }
    for (unsigned i = 0; i < COUNT(sounds_of); i++) {
        uintptr_t of = word_tried(inputs + 4 * sounds_of[i].input);

        if (!of || copied(word_tried(of + sounds_of[i].sound), sound, sizeof(sound)) != sizeof(sound)) {
            return 0;
        }
    }
    return 1;
}
#endif

/* On the thread of the player's recorder, before any sound goes into the WAV. */
static void log_start(const char *path)
{
    struct sched_param normal = { 0 };
    pthread_attr_t attr;
    pthread_t thread;

    if (__atomic_load_n(&running, __ATOMIC_ACQUIRE) || strlen(path) >= sizeof(wav) || !program_known() ||
        (no_room[0] < 0 && pipe2(no_room, O_CLOEXEC | O_NONBLOCK)) || !objects_tried()) {
        return;
    }
    strcpy(wav, path);
    memset(last, 0, sizeof(last));
    memset(lines, 0, sizeof(lines));
#ifdef MIXER
    memset(works_until, 0, sizeof(works_until));
    memset(sounds_what, 0, sizeof(sounds_what));
    sounds_in = sounds_out = 0;
#else
    own_start();
#endif
    out_len = names_in = names_out = ring_in = ring_out = 0;
    ring_full = ending = slow = 0;
    busy = 0;
    frame_now = counted = 0;
    __atomic_store_n(&running, 1, __ATOMIC_RELEASE);
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
    pthread_attr_setschedparam(&attr, &normal);
    if (pthread_create(&thread, &attr, log_run, NULL)) {
        __atomic_store_n(&running, 0, __ATOMIC_RELEASE);
    }
    pthread_attr_destroy(&attr);
}

#ifdef MIXER
/* On the player's audio thread, as block_add(). When there is no room the sound
 * has a gap; the log does not. */
static void sound_add(uint32_t end)
{
    static const uint8_t inputs[] = { 0, 1, INPUT_AUX, INPUT_USB };     /* what the master is made of */
    uintptr_t mixer = word(AT(MIXER)), master = mixer ? word(mixer + MIXER_MASTER) : 0;
    const float *at[1 + COUNT(inputs)];
    WetBlock *b = sounds[sounds_in % SOUNDS];

    if (sounds_in - __atomic_load_n(&sounds_out, __ATOMIC_ACQUIRE) == SOUNDS || !master || end < WET_FRAMES) {
        return;
    }
    at[0] = (const float *)(uintptr_t)word(master + MASTER_WET);
    for (unsigned i = 0; i < COUNT(inputs); i++) {
        uintptr_t of = input(inputs[i]);

        at[1 + i] = of ? (const float *)(uintptr_t)word(of + CHANNEL_WET) : NULL;
        if (!at[0] || !at[1 + i]) {
            return;
        }
    }
    wet_keep(&b[0], end - WET_FRAMES, at, COUNT(at), 0, __atomic_load_n(&sounds_what[0], __ATOMIC_RELAXED));
    for (unsigned deck = 0; deck < DECKS; deck++) {
        const float *own[] = { at[1 + deck], (const float *)(uintptr_t)word(input(deck) + CHANNEL_DRY) };

        if (!own[1]) {
            return;
        }
        wet_keep(&b[1 + deck], end - WET_FRAMES, own, 2, 1, __atomic_load_n(&sounds_what[1 + deck], __ATOMIC_RELAXED));
    }
    __atomic_store_n(&sounds_in, sounds_in + 1, __ATOMIC_RELEASE);
}
#endif

/* On the player's audio thread: nothing here waits. */
static void block_add(void)
{
    uintptr_t writer = recorder(), play = object(PLAY);
#ifdef MIXER
    uintptr_t mixer = word(AT(MIXER)), others = mixer ? word(mixer + MIXER_BEATFX) : 0;
#else
    uintptr_t others = 1;
#endif
    uint32_t place;
    Block *b;

    if (!recorder_runs() || !play || !others) {
        return;
    }
    place = word(word(writer + WRITER_COMPRESSOR) + COMPRESSOR_AT);
    if (place == counted) {
        return;
    }
    if (ring_in - __atomic_load_n(&ring_out, __ATOMIC_ACQUIRE) == RING) {
        __atomic_store_n(&ring_full, 1, __ATOMIC_RELEASE);
        return;
    }
    b = &ring[ring_in % RING];
    b->frame = frame_now + (place > counted ? place - counted : place + WRAP - counted);
    counted = place;
    for (unsigned deck = 0; deck < DECKS; deck++) {
        b->at[deck] = ((int32_t (*)(uintptr_t, uint32_t))AT(GET_POSITION))(play, deck);
    }
#ifdef MIXER
    for (unsigned i = 0; i < COUNT(switches); i++) {
        b->switched[i] = word(others + switches[i]);
    }
#else
    own_block();
#endif
    if (ring_in % KNOB_BLOCKS == 0) {
        knobs_add(knobs[ring_in % RING / KNOB_BLOCKS]);
    }
#ifdef MIXER
    sound_add(b->frame);
#endif
    __atomic_store_n(&frame_now, b->frame, __ATOMIC_RELEASE);
    __atomic_store_n(&ring_in, ring_in + 1, __ATOMIC_RELEASE);
}

FILE *fopen(const char *path, const char *mode)
{
    static FILE *(*real)(const char *, const char *);
    size_t n = strlen(path), tail = strlen(RECORDING);
    FILE *f;
    int e;

    if (!real) {
        real = dlsym(RTLD_NEXT, "fopen");
    }
    f = real(path, mode);
    if (f && n > tail && !strcmp(path + n - tail, RECORDING) && mode[0] == 'w') {
        e = errno;
        log_start(path);
        errno = e;
    }
    return f;
}

int rename(const char *from, const char *to)
{
    static int (*real)(const char *, const char *);
    const char *name = strrchr(to, '/');
    int ret, e;

    if (!real) {
        real = dlsym(RTLD_NEXT, "rename");
    }
    ret = real(from, to);
    if (!__atomic_load_n(&running, __ATOMIC_ACQUIRE) || strcmp(from, wav) || !name) {
        return ret;
    }
    e = errno;
    if (!ret && names_in - __atomic_load_n(&names_out, __ATOMIC_ACQUIRE) < NAMES) {
        snprintf(names[names_in % NAMES], sizeof(names[0]), "%s", name + 1);
        __atomic_store_n(&names_in, names_in + 1, __ATOMIC_RELEASE);
    }
    /* The player stops its recorder before it names the last WAV, and lets it run when a next one follows. */
    if (ret || !recorder_runs()) {
        __atomic_store_n(&ending, 1, __ATOMIC_RELEASE);
    }
    errno = e;
    return ret;
}

long snd_pcm_writei(void *pcm, const void *buffer, unsigned long size)
{
    static long (*real)(void *, const void *, unsigned long);

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_writei");
    }
    if (__atomic_load_n(&running, __ATOMIC_ACQUIRE)) {
        block_add();
    }
    return real(pcm, buffer, size);
}

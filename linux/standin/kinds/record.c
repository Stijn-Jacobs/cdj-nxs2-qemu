/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * record: what the player does while a set is recorded, for the host
 * (mods/set_recorder/recorder/program.py) at the far end of the virtio-serial
 * port cdj.record.
 * Not a row of the table: the port is there only when the host records.
 *
 * The host asks for the player's own getters by their symbol names, which are
 * looked up in the running program's symbol table, so another version of the
 * player answers or says what it lacks. Every value goes out with the number
 * of master frames written before that moment, and the master's frames go out
 * beside them, so both have one clock whatever the computer's speed.
 *
 * The audio thread, which has the least time to spare, reads only what must be
 * known to the block, the positions. The port's own thread reads the rest, as
 * the player's screen does from its thread.
 *
 * The host's lines:
 *
 *   object <name> <symbol>     the pointer <symbol>() returns
 *   table <id> <symbol> <n>    <n> bytes of the player's data, sent once
 *   read <id> <when> <type> <symbol> [<arg>...]
 *                              a getter with up to four args: a number, @<name>
 *                              for an object, or @out for room for the
 *                              structure it fills in. <when> is block (every
 *                              write; i32, u8 or f32), tick (up to 50 times a
 *                              second) or slow (about once a second); <type> is
 *                              i32, u8, f32, str, or out:<offset> for the word
 *                              there in @out
 *   read <id> <when> frame <unit> <low> <high>
 *                              two bytes of a sub-MCU's frame
 *   sound <id> <path> - <path>...
 *                              the player's own sound, a block of 64 float
 *                              pairs each time it writes one, while the host
 *                              keeps it. A <path> is an
 *                              object and offsets, each to a pointer that the
 *                              next one starts from, the last to the buffer.
 *                              The first is the sound, the others are what
 *                              goes into it
 *   tail <id> <path> - <path>...
 *                              the same, without the sound itself
 *   go                         all asked: the recording begins
 *   keep <id> <0|1|2>          at any time after that: a sound is not wanted,
 *                              wanted, or wanted with how much of it is left of
 *                              an effect. The first blocks are from RECORD_LAG
 *                              before
 *
 * What it gets, little-endian: a RecordHead and its bytes. A value is sent
 * when it changes and once at the start; a format is the rate, the bytes of a
 * sample, how many of its low bits count, and whether it is a float. A sound
 * is wet_left() of the block, a float, and after `sound` its float pairs.
 * It comes RECORD_LAG later than the rest.
 */
#define _GNU_SOURCE
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <link.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <unistd.h>

#include "../standin.h"
#include "../wet.h"
#include "record.h"

#ifndef RECORD_PORT
#define RECORD_PORT "/dev/virtio-ports/cdj.record"
#endif
#define RECORD_READS 96
#define RECORD_OBJECTS 4
#define RECORD_TEXT 256
#define RECORD_TICK 20          /* ms */
#define RECORD_SLOW 45          /* ticks */
#define RECORD_RING (1u << 20)  /* 3 s of the master; a power of two */
#define RECORD_WORDS 32
#define RECORD_SOUNDS 3
#define RECORD_BLOCKS 1024      /* of each sound: 1.5 s; a power of two */
#define RECORD_LAG 11025        /* frames */
#define RECORD_PATHS 5
#define RECORD_OFFSETS 5

typedef struct {
    uint8_t kind, id;           /* 'F'ormat, 'S'ound, 'V'alue, 'T'able, 'D'eck sound, 'E'rror */
    uint16_t len;
    uint32_t frame;
} RecordHead;

typedef uintptr_t (*Getter)(uintptr_t, uintptr_t, uintptr_t, uintptr_t);
typedef float (*FloatGetter)(uintptr_t, uintptr_t, uintptr_t, uintptr_t);

enum { READ_I32, READ_U8, READ_F32, READ_STR, READ_OUT, READ_FRAME };

typedef struct {
    int id, type, every;        /* every: in ticks, 0 for each write, by the audio thread */
    uintptr_t getter, arg[4];
    unsigned at;                /* READ_OUT's offset */
    int sent;
    uint32_t value;
    char text[RECORD_TEXT];
} RecordRead;

static RecordRead reads[RECORD_READS];
static int nreads;
static struct {
    char name[16];
    uintptr_t at;
} objects[RECORD_OBJECTS];
static int nobjects;
typedef struct {
    uintptr_t from;
    uint32_t offset[RECORD_OFFSETS];
    int n;
} RecordPath;
static struct {
    int id, whole, n, what;
    RecordPath path[RECORD_PATHS];
} sounds[RECORD_SOUNDS];
static int nsounds;
static WetBlock blocks[RECORD_BLOCKS][RECORD_SOUNDS];
static uint32_t blocks_in, blocks_out;
static uint64_t filled[256];    /* @out */

/* IDLE and ASKED are left by the port's thread and the audio thread in turn: whoever waits touches nothing. */
enum { RECORD_IDLE, RECORD_ASKED, RECORD_ON };
static int state, hung_up;
static int port = -1;
static uint32_t frames_out;     /* the audio thread's */
static uint32_t frame_now;      /* the last block's, for the port's thread */

/* From the audio thread to the port's. */
static uint8_t *ring;
static uint32_t ring_in, ring_out;
static unsigned long ring_lost;

/* The port's thread's own, so that a round of values is one write. */
static uint8_t batch[8192];
static uint32_t batched;
static unsigned ticks;

static void ring_copy(uint32_t at, const void *from, uint32_t n)
{
    uint32_t i = at & (RECORD_RING - 1), first = n < RECORD_RING - i ? n : RECORD_RING - i;

    memcpy(ring + i, from, first);
    memcpy(ring, (const uint8_t *)from + first, n - first);
}

static int ring_put(int kind, int id, uint32_t frame, const void *data, uint32_t len)
{
    RecordHead h = { kind, id, len, frame };

    if (sizeof(h) + len > RECORD_RING - (ring_in - __atomic_load_n(&ring_out, __ATOMIC_ACQUIRE))) {
        ring_lost++;
        return 0;
    }
    ring_copy(ring_in, &h, sizeof(h));
    ring_copy(ring_in + sizeof(h), data, len);
    __atomic_store_n(&ring_in, ring_in + sizeof(h) + len, __ATOMIC_RELEASE);
    return 1;
}

static int port_write(const void *data, size_t n)
{
    const uint8_t *p = data;

    while (n) {
        ssize_t sent = write(port, p, n);

        if (sent < 0 && errno == EINTR) {
            continue;
        }
        if (sent <= 0) {
            return 0;
        }
        p += sent;
        n -= sent;
    }
    return 1;
}

static void batch_send(void)
{
    port_write(batch, batched);
    batched = 0;
}

static void batch_put(int kind, int id, uint32_t frame, const void *data, uint32_t len)
{
    RecordHead h = { kind, id, len, frame };

    if (batched + sizeof(h) + len > sizeof(batch)) {
        batch_send();
    }
    memcpy(batch + batched, &h, sizeof(h));
    memcpy(batch + batched + sizeof(h), data, len);
    batched += sizeof(h) + len;
}

static int value_put(const RecordRead *r, uint32_t frame, const void *data, uint32_t len)
{
    if (!r->every) {
        return ring_put('V', r->id, frame, data, len);
    }
    batch_put('V', r->id, frame, data, len);
    return 1;
}

/* A string of the player's, which may be freed while it is copied: read as
 * another process's memory is, so an address that has gone is no fault. */
static int text_copy(uintptr_t at, char *out)
{
    size_t left = 4096 - (at & 4095), n = left < RECORD_TEXT - 1 ? left : RECORD_TEXT - 1;
    struct iovec to = { out, RECORD_TEXT - 1 };
    struct iovec from[2] = { { (void *)at, n }, { (void *)(at + n), RECORD_TEXT - 1 - n } };
    long got = at ? syscall(SYS_process_vm_readv, getpid(), &to, 1, from, n < RECORD_TEXT - 1 ? 2 : 1, 0) : 0;

    out[got > 0 ? got : 0] = 0;
    return got >= 0;
}

static void read_text(RecordRead *r, uintptr_t at, uint32_t frame)
{
    char text[RECORD_TEXT];

    if (!text_copy(at, text) || (r->sent && !strcmp(text, r->text))) {
        return;
    }
    r->sent = value_put(r, frame, text, strlen(text));
    strcpy(r->text, text);
}

static void read_one(RecordRead *r, uint32_t frame)
{
    const uintptr_t *a = r->arg;
    uint32_t v = 0;
    float f;

    switch (r->type) {
    case READ_FRAME:
        v = (uint32_t)standin_frame_byte(a[0], a[1]) | (uint32_t)standin_frame_byte(a[0], a[2]) << 8;
        break;
    case READ_F32:
        f = ((FloatGetter)r->getter)(a[0], a[1], a[2], a[3]);
        memcpy(&v, &f, sizeof(v));
        break;
    case READ_STR:
        read_text(r, ((Getter)r->getter)(a[0], a[1], a[2], a[3]), frame);
        return;
    case READ_OUT:
        ((Getter)r->getter)(a[0], a[1], a[2], a[3]);
        memcpy(&v, (const uint8_t *)filled + r->at, sizeof(v));
        break;
    default:
        v = (uint32_t)((Getter)r->getter)(a[0], a[1], a[2], a[3]);
        v = r->type == READ_U8 ? v & 0xff : v;
    }
    if (r->sent && v == r->value) {
        return;
    }
    r->sent = value_put(r, frame, &v, sizeof(v));
    r->value = v;
}

void standin_record_sound(const void *frames, long n, unsigned rate, unsigned bytes, unsigned bits, int is_float)
{
    int s = __atomic_load_n(&state, __ATOMIC_ACQUIRE);

    if (s == RECORD_ON) {
        ring_put('S', 0, frames_out, frames, (uint32_t)n * 2 * bytes);
        frames_out += n;
    } else if (s == RECORD_ASKED) {
        uint32_t format[4] = { rate, bytes, bits, is_float };

        /* It begins with the next block. */
        frames_out = 0;
        __atomic_store_n(&frame_now, 0, __ATOMIC_RELAXED);
        ring_put('F', 0, 0, format, sizeof(format));
        __atomic_store_n(&state, RECORD_ON, __ATOMIC_RELEASE);
    }
}

static const float *path_end(const RecordPath *p)
{
    uintptr_t at = p->from;

    for (int i = 0; at && i < p->n; i++) {
        at = *(const uintptr_t *)(at + p->offset[i]);
    }
    return (const float *)at;
}

/* The player's own blocks, of which the last frame is `end`. */
static void sounds_put(uint32_t end)
{
    WetBlock *b = blocks[blocks_in % RECORD_BLOCKS];

    if (!nsounds || end < WET_FRAMES ||
        blocks_in - __atomic_load_n(&blocks_out, __ATOMIC_ACQUIRE) == RECORD_BLOCKS) {
        return;
    }
    for (int i = 0; i < nsounds; i++) {
        int n = 0, what = __atomic_load_n(&sounds[i].what, __ATOMIC_RELAXED);
        const float *at[RECORD_PATHS];

        while (n < sounds[i].n && (at[n] = path_end(&sounds[i].path[n]))) {
            n++;
        }
        b[i].frame = end - WET_FRAMES;
        b[i].filled = 0;
        if (n > 1 && n == sounds[i].n) {
            wet_keep(&b[i], end - WET_FRAMES, at, n, sounds[i].whole, what);
        }
    }
    __atomic_store_n(&blocks_in, blocks_in + 1, __ATOMIC_RELEASE);
}

void standin_record_values(long ahead)
{
    uint32_t frame = frames_out + ahead;

    if (__atomic_load_n(&state, __ATOMIC_ACQUIRE) != RECORD_ON) {
        return;
    }
    if (__atomic_load_n(&hung_up, __ATOMIC_ACQUIRE)) {
        __atomic_store_n(&state, RECORD_IDLE, __ATOMIC_RELEASE);
        return;
    }
    for (int i = 0; i < nreads; i++) {
        if (!reads[i].every) {
            read_one(&reads[i], frame);
        }
    }
    sounds_put(frame);
    __atomic_store_n(&frame_now, frame, __ATOMIC_RELEASE);
}

/* The running program's symbol table, which the loader does not map. */
static struct {
    const uint8_t *file;
    size_t size;
    const ElfW(Sym) *syms;
    size_t n;
    const char *names;
    uintptr_t base;
} program;

static int program_base(struct dl_phdr_info *info, size_t size, void *base)
{
    *(uintptr_t *)base = info->dlpi_addr;
    return 1;                   /* the program itself comes first */
}

static void program_open(void)
{
    int fd = open("/proc/self/exe", O_RDONLY | O_CLOEXEC);
    const ElfW(Ehdr) *e;
    const ElfW(Shdr) *s;
    struct stat st;

    memset(&program, 0, sizeof(program));
    if (fd < 0) {
        return;
    }
    if (!fstat(fd, &st)) {
        void *map = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);

        program.file = map == MAP_FAILED ? NULL : map;
        program.size = st.st_size;
    }
    close(fd);
    if (!program.file) {
        return;
    }
    e = (const void *)program.file;
    s = (const void *)(program.file + e->e_shoff);
    for (int i = 0; e->e_shoff && i < e->e_shnum; i++) {
        if (s[i].sh_type == SHT_SYMTAB) {
            program.syms = (const void *)(program.file + s[i].sh_offset);
            program.n = s[i].sh_size / sizeof(*program.syms);
            program.names = (const char *)program.file + s[s[i].sh_link].sh_offset;
        }
    }
    dl_iterate_phdr(program_base, &program.base);
}

static uintptr_t program_symbol(const char *name)
{
    for (size_t i = 0; i < program.n; i++) {
        const ElfW(Sym) *s = &program.syms[i];

        if (s->st_value && s->st_shndx != SHN_UNDEF && !strcmp(program.names + s->st_name, name)) {
            return program.base + s->st_value;
        }
    }
    return 0;
}

static void port_send(int kind, int id, const void *data, size_t len)
{
    RecordHead h = { kind, id, len, 0 };

    if (port_write(&h, sizeof(h))) {
        port_write(data, len);
    }
}

static uintptr_t symbol_of(const char *name)
{
    uintptr_t at = program_symbol(name);

    if (!at) {
        port_send('E', 0, name, strlen(name));
    }
    return at;
}

static uintptr_t arg_of(const char *arg)
{
    if (!strcmp(arg, "@out")) {
        return (uintptr_t)filled;
    }
    for (int i = 0; arg[0] == '@' && i < nobjects; i++) {
        if (!strcmp(arg + 1, objects[i].name)) {
            return objects[i].at;
        }
    }
    return strtoul(arg, NULL, 0);
}

static void read_parse(char **word, int n)
{
    static const char *const types[] = { "i32", "u8", "f32", "str" };
    RecordRead *r = &reads[nreads];
    int args = 5;

    if (n < 5 || nreads == RECORD_READS) {
        return;
    }
    memset(r, 0, sizeof(*r));
    r->id = atoi(word[1]);
    r->every = !strcmp(word[2], "block") ? 0 : !strcmp(word[2], "slow") ? RECORD_SLOW : 1;
    r->type = -1;
    for (unsigned i = 0; i < sizeof(types) / sizeof(types[0]); i++) {
        r->type = strcmp(word[3], types[i]) ? r->type : (int)i;
    }
    if (!strncmp(word[3], "out:", 4)) {
        r->type = READ_OUT;
        r->at = strtoul(word[3] + 4, NULL, 0);
    } else if (!strcmp(word[3], "frame")) {
        r->type = READ_FRAME;
        args = 4;
    }
    if (r->type < 0 || (r->type == READ_OUT && r->at > sizeof(filled) - 4)) {
        return;
    }
    if (r->type == READ_OUT || r->type == READ_STR) {
        r->every += !r->every;  /* not on the audio thread */
    }
    if (r->type != READ_FRAME && !(r->getter = symbol_of(word[4]))) {
        return;
    }
    for (int i = 0; i < 4 && args + i < n; i++) {
        r->arg[i] = arg_of(word[args + i]);
    }
    nreads++;
}

static void sound_parse(char **word, int n)
{
    int k = 0;

    if (n < 4 || nsounds == RECORD_SOUNDS) {
        return;
    }
    memset(&sounds[nsounds], 0, sizeof(sounds[0]));
    sounds[nsounds].id = atoi(word[1]);
    sounds[nsounds].whole = !strcmp(word[0], "sound");
    for (int i = 2; i < n && k < RECORD_PATHS; i++, k++) {
        RecordPath *p = &sounds[nsounds].path[k];

        p->from = arg_of(word[i++]);
        for (; i < n && strcmp(word[i], "-"); i++) {
            if (p->n == RECORD_OFFSETS) {
                return;
            }
            p->offset[p->n++] = strtoul(word[i], NULL, 0);
        }
    }
    sounds[nsounds++].n = k;
}

static void line_take(char *line)
{
    char *word[RECORD_WORDS], *save;
    int n = 0;

    for (char *w = strtok_r(line, " ", &save); w && n < RECORD_WORDS; w = strtok_r(NULL, " ", &save)) {
        word[n++] = w;
    }
    if (n == 3 && !strcmp(word[0], "object") && nobjects < RECORD_OBJECTS) {
        uintptr_t instance = symbol_of(word[2]);

        snprintf(objects[nobjects].name, sizeof(objects[0].name), "%s", word[1]);
        objects[nobjects++].at = instance ? ((Getter)instance)(0, 0, 0, 0) : 0;
    } else if (n == 4 && !strcmp(word[0], "table")) {
        uintptr_t at = symbol_of(word[2]);
        size_t len = strtoul(word[3], NULL, 0);

        if (at && len <= UINT16_MAX) {
            port_send('T', atoi(word[1]), (const void *)at, len);
        }
    } else if (n && !strcmp(word[0], "read")) {
        read_parse(word, n);
    } else if (n && (!strcmp(word[0], "sound") || !strcmp(word[0], "tail"))) {
        sound_parse(word, n);
    } else if (n == 3 && !strcmp(word[0], "keep")) {
        for (int i = 0; i < nsounds; i++) {
            if (sounds[i].id == atoi(word[1])) {
                __atomic_store_n(&sounds[i].what, atoi(word[2]), __ATOMIC_RELAXED);
            }
        }
    } else if (n == 1 && !strcmp(word[0], "go")) {
        standin_log("standin record: %d values and the master\n", nreads);
        __atomic_store_n(&state, RECORD_ASKED, __ATOMIC_RELEASE);
    }
}

/* What the host asks. */
static void port_ask(void)
{
    static char line[512];
    static size_t have;
    ssize_t n = read(port, line + have, sizeof(line) - 1 - have);
    char *end;

    if (n <= 0) {
        return;
    }
    have += n;
    line[have] = 0;
    while ((end = strchr(line, '\n'))) {
        *end = 0;
        line_take(line);
        have -= end + 1 - line;
        memmove(line, end + 1, have + 1);
    }
    have = have == sizeof(line) - 1 ? 0 : have;
}

static void ring_send(uint32_t in)
{
    while (ring_out != in) {
        uint32_t i = ring_out & (RECORD_RING - 1), n = in - ring_out;

        n = n < RECORD_RING - i ? n : RECORD_RING - i;
        n = n < 32768 ? n : 32768;
        if (!port_write(ring + i, n)) {
            return;
        }
        __atomic_store_n(&ring_out, ring_out + n, __ATOMIC_RELEASE);
    }
}

static void sounds_send(uint32_t now)
{
    uint32_t in = __atomic_load_n(&blocks_in, __ATOMIC_ACQUIRE);

    while (blocks_out != in && blocks[blocks_out % RECORD_BLOCKS][0].frame + RECORD_LAG <= now) {
        const WetBlock *b = blocks[blocks_out % RECORD_BLOCKS];

        for (int i = 0; i < nsounds; i++) {
            struct {
                float left;
                float frames[2 * WET_FRAMES];
            } sound;

            if (!sounds[i].what || !b[i].filled) {
                continue;
            }
            sound.left = wet_left(&b[i]);
            if (sounds[i].whole) {
                memcpy(sound.frames, b[i].wet, sizeof(sound.frames));
            }
            batch_put('D', sounds[i].id, b[i].frame, &sound, sounds[i].whole ? sizeof(sound) : sizeof(sound.left));
        }
        __atomic_store_n(&blocks_out, blocks_out + 1, __ATOMIC_RELEASE);
    }
}

/* What came from the audio thread, and a round of the values it does not read. */
static void port_round(void)
{
    static uint32_t last;
    uint32_t frame, in;

    if (__atomic_load_n(&state, __ATOMIC_ACQUIRE) != RECORD_ON) {
        return;
    }
    frame = __atomic_load_n(&frame_now, __ATOMIC_ACQUIRE);
    in = __atomic_load_n(&ring_in, __ATOMIC_ACQUIRE);
    if (!ticks) {
        /* How all is when it begins goes right after the format. */
        frame = 0;
        in = ring_out + sizeof(RecordHead) + 4 * sizeof(uint32_t);
    }
    ring_send(in);
    if (ticks && frame == last) {
        return;
    }
    for (int i = 0; i < nreads; i++) {
        /* The slow ones take turns. */
        if (reads[i].every && (!ticks || (ticks + i) % reads[i].every == 0)) {
            read_one(&reads[i], frame);
        }
    }
    if (nsounds) {
        sounds_send(frame);
    }
    batch_send();
    last = frame;
    ticks++;
}

/* The host went: the audio thread stops first, then what it asked is forgotten. */
static void port_closed(void)
{
    __atomic_store_n(&hung_up, 1, __ATOMIC_RELEASE);
    while (__atomic_load_n(&state, __ATOMIC_ACQUIRE) != RECORD_IDLE) {
        usleep(20000);
    }
    if (ring_lost) {
        standin_log("standin record: %lu records found no room\n", ring_lost);
    }
    nreads = nobjects = nsounds = 0;
    ring_in = ring_out = blocks_in = blocks_out = ring_lost = ticks = 0;
    hung_up = 0;
}

static void *port_run(void *arg)
{
    program_open();
    for (;;) {
        struct pollfd p = { port, POLLIN, 0 };

        poll(&p, 1, RECORD_TICK);
        if (p.revents & POLLHUP) {
            if (nreads || nobjects) {
                port_closed();
            }
            usleep(100000);
            continue;
        }
        if (p.revents & POLLIN) {
            port_ask();
        }
        port_round();
    }
    return NULL;
}

void standin_record_open(void)
{
    struct sched_param normal = { 0 };
    pthread_attr_t attr;
    pthread_t thread;

    port = open(RECORD_PORT, O_RDWR | O_CLOEXEC);
    if (port < 0) {
        return;
    }
    ring = malloc(RECORD_RING);
    /* The player's audio thread, which this is, runs before every other: not what it starts here. */
    pthread_attr_init(&attr);
    pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
    pthread_attr_setschedparam(&attr, &normal);
    if (!ring || pthread_create(&thread, &attr, port_run, NULL)) {
        standin_log("standin record: no thread for %s\n", RECORD_PORT);
    }
    pthread_attr_destroy(&attr);
}

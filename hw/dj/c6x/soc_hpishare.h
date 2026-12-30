/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The words of a C6747's L2 that its UHPI host works with, as memory of two
 * processes: c6747run, which runs the DSP, and the QEMU of the host on the same
 * machine. On the chip a host's word is there within its bus cycle; through the
 * stream (soc_uhpi.h) each one read is a round trip, and waits for the end of
 * the runner's step with the host's CPU standing still.
 *
 * The host never touches L2 itself, so nothing here rests on the order of the
 * DSP program's own loads and stores, which are plain ones of the runner's:
 *
 *   ring   what the host writes, in its order. The runner puts it into L2
 *          between two steps, as it does what comes by the stream.
 *   copy   the blocks the host reads, as L2 stood between two steps, after
 *          the ring. The runner writes all that changed at once, under seq
 *          (odd meanwhile), so the host sees one moment, and then only later
 *          ones: a block is whole behind its flag.
 *
 * What the host sees is at most one step old, less than a millisecond: the DSP
 * might as well have stored it that much later, for the two share no clock and
 * the host learns of a store only by looking. Its own words are never old: one
 * the runner has not put into L2 yet is read back from the ring.
 *
 * A block is in the copy (shown) once the host has read it by the stream while
 * the core ran; writes to L2 need nothing first. While the core is held (live
 * 0, its boot) all goes by the stream.
 *
 * The runner makes the memory when the host asks and says its number in the
 * stream; the host opens it and says so, and from then the name is gone: no
 * killed run leaves one, unless it dies in the moment between. The number is
 * drawn, so any number of pairs run side by side.
 */
#ifndef SOC_HPISHARE_H
#define SOC_HPISHARE_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>
#endif

#define HPI_SHARE_L2        0x40000u
#define HPI_SHARE_BLOCK     0x100u
#define HPI_SHARE_BLOCKS    (HPI_SHARE_L2 / HPI_SHARE_BLOCK)
#define HPI_SHARE_RING      2048u       /* words, a power of two */
#define HPI_SHARE_MAGIC     0x3249504Cu

typedef struct hpi_share {
    uint32_t magic, live;
    uint32_t head, tail;        /* of the ring: words written, words in L2 */
    uint32_t seq;
    uint8_t shown[HPI_SHARE_BLOCKS];
    struct { uint32_t off, val; } ring[HPI_SHARE_RING];
    uint32_t copy[HPI_SHARE_L2 / 4];
} hpi_share;

#define HPI_SHARE_SIZE      ((sizeof(hpi_share) + 0x3FFF) & ~(size_t)0x3FFF)

#ifdef _WIN32
#define HPI_SHARE_NAME "Local\\cdj-hpi-%08x"
#elif defined(__linux__)
#define HPI_SHARE_NAME "/dev/shm/cdj-hpi-%08x"
#define hpi_share_open(name, flags) open(name, (flags) | O_CLOEXEC, 0600)
#define hpi_share_remove unlink
#else
#define HPI_SHARE_NAME "/cdj-hpi-%08x"
#define hpi_share_open(name, flags) shm_open(name, flags, 0600)
#define hpi_share_remove shm_unlink
#endif

static inline uint32_t hpi_share_draw(unsigned round)
{
    uint64_t x = (uint64_t)time(NULL) << 20 ^ (uintptr_t)&round ^ (uint64_t)round << 40;

#ifdef _WIN32
    LARGE_INTEGER t;

    QueryPerformanceCounter(&t);
    x ^= (uint64_t)t.QuadPart ^ (uint64_t)GetCurrentProcessId() << 32;
#else
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    x ^= (uint64_t)t.tv_nsec ^ (uint64_t)getpid() << 32;
#endif
    x *= 0x9E3779B97F4A7C15u;
    return (uint32_t)(x >> 32);
}

/* The runner's: new memory, zeroed, and its number; NULL when there is none to
 * be had. */
static inline hpi_share *hpi_share_new(uint32_t *id)
{
    hpi_share *s = NULL;

    for (unsigned round = 0; round < 8 && !s; round++) {
        char name[40];

        snprintf(name, sizeof(name), HPI_SHARE_NAME, *id = hpi_share_draw(round));
#ifdef _WIN32
        /* The name goes with the last process that has the memory. */
        HANDLE h = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, (DWORD)HPI_SHARE_SIZE, name);

        if (h && GetLastError() != ERROR_ALREADY_EXISTS)
            s = (hpi_share *)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, HPI_SHARE_SIZE);
        if (h && !s)
            CloseHandle(h);
#else
        int fd = hpi_share_open(name, O_RDWR | O_CREAT | O_EXCL);
        void *p = MAP_FAILED;

        if (fd < 0)
            continue;
        if (!ftruncate(fd, HPI_SHARE_SIZE))
            p = mmap(NULL, HPI_SHARE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        if (p == MAP_FAILED) {
            hpi_share_remove(name);
            break;
        }
        s = (hpi_share *)p;
#endif
    }
    if (s)
        s->magic = HPI_SHARE_MAGIC;
    return s;
}

/* The runner's: the host has it, or never will. */
static inline void hpi_share_unname(uint32_t id)
{
#ifndef _WIN32
    char name[40];

    snprintf(name, sizeof(name), HPI_SHARE_NAME, id);
    hpi_share_remove(name);
#endif
}

/* The host's: the memory the runner has offered, NULL when it is not to be had. */
static inline hpi_share *hpi_share_join(uint32_t id)
{
    char name[40];
    hpi_share *s = NULL;

    snprintf(name, sizeof(name), HPI_SHARE_NAME, id);
#ifdef _WIN32
    HANDLE h = OpenFileMappingA(FILE_MAP_ALL_ACCESS, FALSE, name);

    if (h) {
        s = (hpi_share *)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, HPI_SHARE_SIZE);
        CloseHandle(h);
    }
#else
    int fd = hpi_share_open(name, O_RDWR);

    if (fd >= 0) {
        void *p = mmap(NULL, HPI_SHARE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);

        s = p == MAP_FAILED ? NULL : (hpi_share *)p;
        close(fd);
    }
#endif
    return s;
}

static inline void hpi_share_leave(hpi_share *s)
{
#ifdef _WIN32
    UnmapViewOfFile(s);
#else
    munmap(s, HPI_SHARE_SIZE);
#endif
}

/* The runner's: the words the host has written, one at a time in its order.
 * 0 for no more. hpi_share_taken() then says that they, and whatever
 * hpi_share_show() showed since, are there. */
static inline int hpi_share_take(hpi_share *s, uint32_t *at, uint32_t *off, uint32_t *val)
{
    if (*at == __atomic_load_n(&s->head, __ATOMIC_ACQUIRE))
        return 0;
    *off = s->ring[*at % HPI_SHARE_RING].off;
    *val = s->ring[*at % HPI_SHARE_RING].val;
    ++*at;
    return 1;
}

static inline void hpi_share_taken(hpi_share *s, uint32_t at)
{
    __atomic_store_n(&s->tail, at, __ATOMIC_RELEASE);
}

/* The runner's: n blocks of L2 into the copy, all of them at one moment. */
static inline void hpi_share_show(hpi_share *s, const uint8_t *l2, const uint16_t *block, unsigned n)
{
    uint32_t seq = s->seq;
    int open = 0;

    for (unsigned i = 0; i < n; i++) {
        uint32_t *to = s->copy + block[i] * (HPI_SHARE_BLOCK / 4);
        const uint8_t *from = l2 + block[i] * HPI_SHARE_BLOCK;

        if (!memcmp(to, from, HPI_SHARE_BLOCK))
            continue;
        if (!open) {
            open = 1;
            __atomic_store_n(&s->seq, seq + 1, __ATOMIC_RELAXED);
            __atomic_thread_fence(__ATOMIC_RELEASE);
        }
        for (unsigned w = 0; w < HPI_SHARE_BLOCK / 4; w++) {
            uint32_t v;

            memcpy(&v, from + 4 * w, 4);
            __atomic_store_n(to + w, v, __ATOMIC_RELAXED);
        }
    }
    if (open)
        __atomic_store_n(&s->seq, seq + 2, __ATOMIC_RELEASE);
}

/* The host's: the L2 offset of a DSP address, HPI_SHARE_L2 for one elsewhere and
 * while the core is held. */
static inline uint32_t hpi_share_at(hpi_share *s, uint32_t addr)
{
    uint32_t off = addr - (addr < 0x11800000u ? 0x00800000u : 0x11800000u);

    return off < HPI_SHARE_L2 && __atomic_load_n(&s->live, __ATOMIC_ACQUIRE) ? off & ~3u : HPI_SHARE_L2;
}

/* The host's: a word of L2, little-endian as the DSP is. 0 when the stream has
 * to bring it. */
static inline int hpi_share_read(hpi_share *s, uint32_t off, uint32_t *val)
{
    uint32_t tail = __atomic_load_n(&s->tail, __ATOMIC_ACQUIRE), seq, v;

    for (uint32_t i = s->head; i != tail; i--)
        if (s->ring[(i - 1) % HPI_SHARE_RING].off == off) {
            *val = s->ring[(i - 1) % HPI_SHARE_RING].val;
            return 1;
        }
    if (!__atomic_load_n(&s->shown[off / HPI_SHARE_BLOCK], __ATOMIC_ACQUIRE))
        return 0;
    do {
        while ((seq = __atomic_load_n(&s->seq, __ATOMIC_ACQUIRE)) & 1) {
        }
        v = __atomic_load_n(&s->copy[off / 4], __ATOMIC_RELAXED);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
    } while (__atomic_load_n(&s->seq, __ATOMIC_RELAXED) != seq);
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
    v = __builtin_bswap32(v);
#endif
    *val = v;
    return 1;
}

/* The host's: 0 when the ring is full, until the runner has gone on. */
static inline int hpi_share_write(hpi_share *s, uint32_t off, uint32_t val)
{
    uint32_t head = s->head;

    if (head - __atomic_load_n(&s->tail, __ATOMIC_ACQUIRE) == HPI_SHARE_RING)
        return 0;
    s->ring[head % HPI_SHARE_RING].off = off;
    s->ring[head % HPI_SHARE_RING].val = val;
    __atomic_store_n(&s->head, head + 1, __ATOMIC_RELEASE);
    return 1;
}

#endif

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The registers the FPGA of a DJM-850 or DJM-900NXS shares between the chips
 * on its buses: 16-bit words, where what one chip writes is what another
 * reads. The 78K0R sees them at 0x60000 (0x40000 in the 900NXS), the DSP at
 * 0x62000000, the 900NXS's SH at 0x30000000.
 *
 * Here they are a file each chip's runner maps. The runners also keep each
 * other's time through it: a chip that is more than FPGA_WINDOW_LAG ahead of
 * another waits, so that a time-out in one program is as long as in the mixer.
 */
#ifndef FPGA_WINDOW_H
#define FPGA_WINDOW_H

#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <sys/mman.h>
#endif

#define FPGA_WINDOW_SIZE  0x2000u       /* bytes; the last register is 0x1006 */
#define FPGA_WINDOW_LAG   50000u        /* ns */
#define FPGA_WINDOW_GONE  UINT64_MAX

enum { FPGA_SIDE_MAIN, FPGA_SIDE_DSP, FPGA_SIDE_NET, FPGA_SIDE_SUB, FPGA_SIDES };

typedef struct fpga_window {
    uint16_t word[FPGA_WINDOW_SIZE / 2];
    uint64_t ns[FPGA_SIDES];            /* each chip's time, GONE without it */
} fpga_window;

/* A new file is all zero: the 78K0R and the DSP then wait for each other to
 * start. Take a new one for every run. NULL when it cannot be had. */
static inline fpga_window *fpga_window_open(const char *path)
{
#ifdef _WIN32
    HANDLE f = CreateFileA(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                           OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    HANDLE m = f == INVALID_HANDLE_VALUE ? NULL
             : CreateFileMappingA(f, NULL, PAGE_READWRITE, 0, sizeof(fpga_window), NULL);
    void *p = m ? MapViewOfFile(m, FILE_MAP_WRITE, 0, 0, sizeof(fpga_window)) : NULL;

    /* the view keeps both alive */
    if (m)
        CloseHandle(m);
    if (f != INVALID_HANDLE_VALUE)
        CloseHandle(f);
    if (!p)
        fprintf(stderr, "%s: cannot be mapped (Windows error %lu)\n", path, GetLastError());
    return p;
#else
    int fd = open(path, O_RDWR | O_CREAT, 0600);
    void *p = MAP_FAILED;

    if (fd >= 0 && !ftruncate(fd, sizeof(fpga_window)))
        p = mmap(NULL, sizeof(fpga_window), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (fd >= 0)
        close(fd);
    if (p == MAP_FAILED) {
        perror(path);
        return NULL;
    }
    return p;
#endif
}

/* Says how far this chip is, and waits for the others that are here. One that
 * stands still for ten seconds is taken to be gone. */
static inline void fpga_window_meet(fpga_window *w, unsigned side, uint64_t ns)
{
    __atomic_store_n(&w->ns[side], ns, __ATOMIC_RELEASE);
    if (ns == FPGA_WINDOW_GONE)
        return;
    for (unsigned o = 0; o < FPGA_SIDES; o++) {
        time_t since = time(NULL);
        uint64_t seen = 0, at;

        /* 0 has not started: the 78K0R and the DSP wait for each other, a
         * 900NXS's SH and the sub 78K0R only count once they are there */
        if (o >= FPGA_SIDE_NET && !__atomic_load_n(&w->ns[o], __ATOMIC_ACQUIRE))
            continue;
        while (o != side && (at = __atomic_load_n(&w->ns[o], __ATOMIC_ACQUIRE)) != FPGA_WINDOW_GONE &&
               at + FPGA_WINDOW_LAG < ns) {
            if (at != seen) {
                seen = at;
                since = time(NULL);
            } else if (time(NULL) - since > 10) {
                fprintf(stderr, "fpga window: chip %u stands still, going on without it\n", o);
                __atomic_store_n(&w->ns[o], FPGA_WINDOW_GONE, __ATOMIC_RELEASE);
            }
            usleep(50);
        }
    }
}

/*
 * The serial side: the sub 78K0R has no bus to the FPGA, it is the master of
 * a clocked serial line to it. While the chip is selected, records of three
 * bytes follow each other: a register's number, then its 16 bits, high byte
 * first. Bit 7 of the number set writes the register; clear, the FPGA sends
 * what it holds. Number 0 is the register at 0xF80.
 *
 * Read in the DJM-850's sub program (0xD2A takes AA from number 0, where the
 * main chip writes AA at 0xF80; 0x849 writes 55 to 0xAE, which the main chip
 * waits for at 0xFAE). That the FPGA sends 0 with the number is a guess: the
 * program adds that byte to its sum, and the main chip's sum has no room for
 * more.
 */
#define FPGA_SERIAL_AT  0xF80u

typedef struct fpga_serial {
    unsigned at;                /* bytes since the chip was selected */
    uint8_t  number, high;
    uint16_t held;
} fpga_serial;

static inline void fpga_serial_select(fpga_serial *s)
{
    s->at = 0;
}

/* One byte each way. */
static inline uint8_t fpga_serial_byte(fpga_serial *s, fpga_window *w, uint8_t in)
{
    uint16_t *word;

    if (s->at++ % 3 == 0) {
        s->number = in;
        /* taken whole, so that both bytes are of one value */
        s->held = in & 0x80 ? 0 : __atomic_load_n(&w->word[(FPGA_SERIAL_AT + (in & 0x7E)) / 2],
                                                  __ATOMIC_ACQUIRE);
        return 0;
    }
    if (s->at % 3 == 2) {
        s->high = in;
        return s->held >> 8;
    }
    if (s->number & 0x80) {
        word = &w->word[(FPGA_SERIAL_AT + (s->number & 0x7E)) / 2];
        __atomic_store_n(word, s->high << 8 | in, __ATOMIC_RELEASE);
    }
    return s->held;
}

#endif

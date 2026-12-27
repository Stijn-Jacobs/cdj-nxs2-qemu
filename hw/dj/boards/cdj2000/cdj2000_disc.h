/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The CDJ-2000 drive's media (cdj2000_disc.c): an ISO, one MODE1/2048 data
 * track, or a CUE sheet over BINARY files. */
#ifndef CDJ2000_DISC_H
#define CDJ2000_DISC_H
#include "qemu/osdep.h"

#define CD_RAW          2352
#define CD_DATA         2048
#define CD_MSF_OFFSET   150         /* LBA 0 is MSF 00:02:00 */
#define CD_LEADOUT      0xaa

typedef struct CdjDiscTrack {
    uint8_t number;
    uint8_t control;            /* TOC/Q CONTROL nibble: 0 audio, 4 data */
    uint16_t sector;            /* bytes per sector in its file */
    bool mode2;
    int file;
    uint64_t file_offset;       /* byte offset of `index0` in the file */
    uint32_t index0;            /* first LBA of the track (INDEX 00 or 01) */
    uint32_t start;             /* LBA of INDEX 01 */
} CdjDiscTrack;

typedef struct CdjDisc {
    char *path;
    GMappedFile *file[99];
    int nfiles;
    CdjDiscTrack track[99];
    int ntracks;
    uint32_t leadout;           /* LBA */
} CdjDisc;

CdjDisc *cdj_disc_open(const char *path, char **err);
void cdj_disc_free(CdjDisc *d);
CdjDiscTrack *cdj_disc_track(CdjDisc *d, uint32_t lba);
bool cdj_disc_raw(CdjDisc *d, uint32_t lba, uint8_t *out);
bool cdj_disc_data(CdjDisc *d, uint32_t lba, uint8_t *out);
void cdj_disc_q(CdjDisc *d, uint32_t lba, uint8_t *q);
void lba_to_msf(uint32_t frames, uint8_t *msf);

#endif

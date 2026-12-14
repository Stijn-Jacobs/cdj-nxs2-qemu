/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj2000_disc.h"


void cdj_disc_free(CdjDisc *d)
{
    int i;

    if (!d) {
        return;
    }
    for (i = 0; i < d->nfiles; i++) {
        g_mapped_file_unref(d->file[i]);
    }
    g_free(d->path);
    g_free(d);
}

static bool cdj_disc_parse_msf(const char *text, uint32_t *frames)
{
    unsigned m, s, f;

    if (!text || sscanf(text, "%u:%u:%u", &m, &s, &f) != 3 || s > 59 || f > 74) {
        return false;
    }
    *frames = (m * 60 + s) * 75 + f;
    return true;
}

static uint32_t cdj_disc_file_sectors(CdjDisc *d, int file, unsigned sector)
{
    return g_mapped_file_get_length(d->file[file]) / sector;
}

/* An ISO image, or a CUE sheet; NULL with *err set when it cannot be used. */
CdjDisc *cdj_disc_open(const char *path, char **err)
{
    CdjDisc *d = g_new0(CdjDisc, 1);
    GError *gerr = NULL;

    d->path = g_strdup(path);
    if (!g_str_has_suffix(path, ".cue") && !g_str_has_suffix(path, ".CUE")) {
        d->file[0] = g_mapped_file_new(path, FALSE, &gerr);
        if (!d->file[0]) {
            goto gerror;
        }
        d->nfiles = 1;
        d->ntracks = 1;
        d->track[0] = (CdjDiscTrack){ .number = 1, .control = 4,
                                      .sector = CD_DATA };
        d->leadout = cdj_disc_file_sectors(d, 0, CD_DATA);
        if (d->leadout == 0) {
            *err = g_strdup_printf("%s: empty image", path);
            goto fail;
        }
        return d;
    }

    {
        g_autofree char *text = NULL;
        g_autofree char *dir = g_path_get_dirname(path);
        g_auto(GStrv) lines = NULL;
        uint32_t file_base = 0;
        unsigned file_sector = 0;
        int i;

        if (!g_file_get_contents(path, &text, NULL, &gerr)) {
            goto gerror;
        }
        lines = g_strsplit_set(text, "\r\n", -1);
        for (i = 0; lines[i]; i++) {
            g_auto(GStrv) w = NULL;
            char *line = g_strstrip(lines[i]);
            CdjDiscTrack *t = d->ntracks ? &d->track[d->ntracks - 1] : NULL;

            if (!*line) {
                continue;
            }
            if (g_str_has_prefix(line, "FILE ")) {
                char *open = strchr(line, '"');
                char *close = open ? strrchr(line, '"') : NULL;
                g_autofree char *name = NULL;
                g_autofree char *full = NULL;

                if (!open || close == open || !g_str_has_suffix(line, "BINARY")
                    || d->nfiles == G_N_ELEMENTS(d->file)) {
                    *err = g_strdup_printf("%s:%d: only FILE \"name\" BINARY "
                                           "is supported", path, i + 1);
                    goto fail;
                }
                if (d->nfiles && !file_sector) {
                    *err = g_strdup_printf("%s:%d: FILE has no tracks", path,
                                           i + 1);
                    goto fail;
                }
                if (d->nfiles) {
                    file_base += cdj_disc_file_sectors(d, d->nfiles - 1,
                                                       file_sector);
                }
                name = g_strndup(open + 1, close - open - 1);
                full = g_path_is_absolute(name) ? g_strdup(name)
                                                : g_build_filename(dir, name, NULL);
                d->file[d->nfiles] = g_mapped_file_new(full, FALSE, &gerr);
                if (!d->file[d->nfiles]) {
                    goto gerror;
                }
                d->nfiles++;
                file_sector = 0;
                continue;
            }
            w = g_strsplit(line, " ", -1);
            if (!strcmp(w[0], "TRACK") && w[1] && w[2]) {
                if (!d->nfiles || d->ntracks == G_N_ELEMENTS(d->track)) {
                    *err = g_strdup_printf("%s:%d: TRACK before FILE", path, i + 1);
                    goto fail;
                }
                t = &d->track[d->ntracks++];
                t->number = atoi(w[1]);
                t->file = d->nfiles - 1;
                t->index0 = t->start = UINT32_MAX;
                if (!strcmp(w[2], "AUDIO")) {
                    t->sector = CD_RAW;
                } else if (!strcmp(w[2], "MODE1/2352")) {
                    t->sector = CD_RAW;
                    t->control = 4;
                } else if (!strcmp(w[2], "MODE2/2352")) {
                    t->sector = CD_RAW;
                    t->control = 4;
                    t->mode2 = true;
                } else if (!strcmp(w[2], "MODE1/2048")) {
                    t->sector = CD_DATA;
                    t->control = 4;
                } else {
                    *err = g_strdup_printf("%s:%d: track type %s is not "
                                           "supported", path, i + 1, w[2]);
                    goto fail;
                }
                if (file_sector && file_sector != t->sector) {
                    *err = g_strdup_printf("%s:%d: mixed sector sizes in one "
                                           "FILE", path, i + 1);
                    goto fail;
                }
                file_sector = t->sector;
            } else if (!strcmp(w[0], "INDEX") && t && w[1] && w[2]) {
                uint32_t rel;

                if (!cdj_disc_parse_msf(w[2], &rel)) {
                    *err = g_strdup_printf("%s:%d: bad INDEX time", path, i + 1);
                    goto fail;
                }
                if (atoi(w[1]) == 0) {
                    t->index0 = file_base + rel;
                    t->file_offset = (uint64_t)rel * t->sector;
                } else if (atoi(w[1]) == 1) {
                    t->start = file_base + rel;
                    if (t->index0 == UINT32_MAX) {
                        t->index0 = t->start;
                        t->file_offset = (uint64_t)rel * t->sector;
                    }
                }
            } else if (!strcmp(w[0], "PREGAP") || !strcmp(w[0], "POSTGAP")) {
                /* not supported: gaps that are not in the file */
                *err = g_strdup_printf("%s:%d: %s is not supported", path,
                                       i + 1, w[0]);
                goto fail;
            }
        }
        if (!d->ntracks || !file_sector) {
            *err = g_strdup_printf("%s: no tracks", path);
            goto fail;
        }
        for (i = 0; i < d->ntracks; i++) {
            if (d->track[i].start == UINT32_MAX ||
                d->track[i].number != (d->ntracks ? d->track[0].number + i : 0) ||
                (i && d->track[i].index0 < d->track[i - 1].start)) {
                *err = g_strdup_printf("%s: track %d has no INDEX 01 or is out "
                                       "of order", path, d->track[i].number);
                goto fail;
            }
        }
        d->leadout = file_base + cdj_disc_file_sectors(d, d->nfiles - 1,
                                                       file_sector);
        if (d->leadout <= d->track[d->ntracks - 1].start) {
            *err = g_strdup_printf("%s: the last track is empty", path);
            goto fail;
        }
        return d;
    }

gerror:
    *err = g_strdup(gerr->message);
    g_error_free(gerr);
fail:
    cdj_disc_free(d);
    return NULL;
}

/* The track an LBA falls in (pregap included), NULL past the program area. */
CdjDiscTrack *cdj_disc_track(CdjDisc *d, uint32_t lba)
{
    int i;

    if (lba >= d->leadout) {
        return NULL;
    }
    for (i = d->ntracks - 1; i >= 0; i--) {
        if (lba >= d->track[i].index0) {
            return &d->track[i];
        }
    }
    return NULL;
}

static const uint8_t *cdj_disc_sector(CdjDisc *d, CdjDiscTrack *t, uint32_t lba)
{
    uint64_t off = t->file_offset + (uint64_t)(lba - t->index0) * t->sector;
    GMappedFile *f = d->file[t->file];

    if (off + t->sector > g_mapped_file_get_length(f)) {
        return NULL;
    }
    return (const uint8_t *)g_mapped_file_get_contents(f) + off;
}

static uint8_t bcd(unsigned v)
{
    return ((v / 10) << 4) | (v % 10);
}

void lba_to_msf(uint32_t frames, uint8_t *msf)
{
    msf[0] = frames / (60 * 75);
    msf[1] = frames / 75 % 60;
    msf[2] = frames % 75;
}

/* All 2352 bytes of a sector; a 2048-byte data track gets sync and header. */
bool cdj_disc_raw(CdjDisc *d, uint32_t lba, uint8_t *out)
{
    CdjDiscTrack *t = cdj_disc_track(d, lba);
    const uint8_t *src = t ? cdj_disc_sector(d, t, lba) : NULL;
    uint8_t msf[3];

    if (!src) {
        return false;
    }
    if (t->sector == CD_RAW) {
        memcpy(out, src, CD_RAW);
        return true;
    }
    /* not supported: EDC/ECC stay zero; nothing in MAIN checks them on a read */
    memset(out, 0, CD_RAW);
    memset(out + 1, 0xff, 10);
    lba_to_msf(lba + CD_MSF_OFFSET, msf);
    out[12] = bcd(msf[0]);
    out[13] = bcd(msf[1]);
    out[14] = bcd(msf[2]);
    out[15] = 1;
    memcpy(out + 16, src, CD_DATA);
    return true;
}

/* The 2048 user bytes of a data sector. */
bool cdj_disc_data(CdjDisc *d, uint32_t lba, uint8_t *out)
{
    CdjDiscTrack *t = cdj_disc_track(d, lba);
    const uint8_t *src = t && (t->control & 4) ? cdj_disc_sector(d, t, lba) : NULL;

    if (!src) {
        return false;
    }
    memcpy(out, t->sector == CD_RAW ? src + (t->mode2 ? 24 : 16) : src, CD_DATA);
    return true;
}

/* CRC-16-CCITT (x^16 + x^12 + x^5 + 1), as the Q sub-channel carries it. */
static uint16_t cdj_q_crc(const uint8_t *q, int len)
{
    uint16_t crc = 0;
    int i, b;

    for (i = 0; i < len; i++) {
        crc ^= q[i] << 8;
        for (b = 0; b < 8; b++) {
            crc = crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1;
        }
    }
    return crc;
}

/*
 * The 16-byte formatted Q of READ CD sub-channel 010b, exactly what
 * `maybe_cd_subcode_verify_and_index` (0x041cc910) checks: ADR 1 in the low
 * nibble of byte 0, BCD track/index/relative/absolute times, and the inverted
 * CRC big-endian in bytes 10..11 (a frame with both CRC bytes zero is skipped).
 */
void cdj_disc_q(CdjDisc *d, uint32_t lba, uint8_t *q)
{
    CdjDiscTrack *t = cdj_disc_track(d, lba);
    uint8_t rel[3], abs[3];
    uint16_t crc;

    memset(q, 0, 16);
    lba_to_msf(lba + CD_MSF_OFFSET, abs);
    if (!t) {
        q[0] = 0x01 | (d->track[d->ntracks - 1].control << 4);
        q[1] = CD_LEADOUT;
        q[2] = 1;
        lba_to_msf(lba - d->leadout, rel);
    } else {
        q[0] = 0x01 | (t->control << 4);
        q[1] = bcd(t->number);
        q[2] = lba < t->start ? 0 : 1;
        lba_to_msf(lba < t->start ? t->start - lba : lba - t->start, rel);
    }
    q[3] = bcd(rel[0]);
    q[4] = bcd(rel[1]);
    q[5] = bcd(rel[2]);
    q[7] = bcd(abs[0]);
    q[8] = bcd(abs[1]);
    q[9] = bcd(abs[2]);
    crc = ~cdj_q_crc(q, 10);
    q[10] = crc >> 8;
    q[11] = crc;
}

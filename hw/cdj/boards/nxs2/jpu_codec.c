/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Baseline JPEG decoder shaped like the SH7724 JPU (manual section 37): it
 * accepts the markers the JPU lists, reports the JCDERR code of the first
 * thing it rejects, and hands back planar Y plus interleaved Cb,Cr. */
#include <math.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include "jpu_codec.h"

typedef struct HuffTable {
    bool set;
    uint8_t vals[256];
    int mincode[17], maxcode[17], valptr[17];
} HuffTable;

typedef struct JpuComponent {
    uint8_t id, h, v, tq, td, ta;
} JpuComponent;

struct JpuState {
    const uint8_t *buf;
    size_t len;
    uint16_t quant[4][64];          /* natural order */
    bool quant_set[4];
    HuffTable dc[2], ac[2];
    unsigned restart_interval;
    unsigned ncomp;
    JpuComponent comp[4];
    size_t scan;                    /* first byte of entropy-coded data */
    bool have_sof;
};

typedef struct BitReader {
    const uint8_t *buf;
    size_t len, pos;
    uint32_t acc;
    int bits;
} BitReader;

static const uint8_t zigzag[64] = {
     0,  1,  8, 16,  9,  2,  3, 10,
    17, 24, 32, 25, 18, 11,  4,  5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13,  6,  7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
};

static unsigned be16(const uint8_t *p)
{
    return p[0] << 8 | p[1];
}

static bool is_sof_other(unsigned m)
{
    return m >= 0xC1 && m <= 0xCF && m != 0xC4 && m != 0xC8 && m != 0xCC;
}

size_t jpu_stream_end(const uint8_t *buf, size_t len)
{
    size_t pos = 2;

    if (len < 2 || buf[0] != 0xFF || buf[1] != 0xD8) {
        return 0;
    }
    for (;;) {
        unsigned m;

        while (pos < len && buf[pos] != 0xFF) {
            pos++;
        }
        while (pos < len && buf[pos] == 0xFF) {
            pos++;
        }
        if (pos >= len) {
            return 0;
        }
        m = buf[pos++];
        if (m == 0xD9) {
            return pos;
        }
        if (m == 0x01 || (m >= 0xD0 && m <= 0xD7)) {
            continue;
        }
        if (pos + 2 > len) {
            return 0;
        }
        pos += be16(buf + pos);
        if (m != 0xDA) {
            continue;
        }
        /* Entropy-coded data runs to the next marker that is not a stuffed
         * 0xFF 0x00 or a restart. */
        while (pos + 1 < len) {
            if (buf[pos] != 0xFF) {
                pos++;
            } else if (buf[pos + 1] == 0x00
                       || (buf[pos + 1] >= 0xD0 && buf[pos + 1] <= 0xD7)) {
                pos += 2;
            } else if (buf[pos + 1] == 0xFF) {
                pos++;
            } else {
                break;
            }
        }
    }
}

static void huff_build(HuffTable *t, const uint8_t *counts, const uint8_t *vals,
                       unsigned nvals)
{
    unsigned l, k = 0;
    int code = 0;

    memcpy(t->vals, vals, nvals);
    for (l = 1; l <= 16; l++) {
        t->valptr[l] = k;
        t->mincode[l] = code;
        code += counts[l - 1];
        k += counts[l - 1];
        t->maxcode[l] = counts[l - 1] ? code - 1 : -1;
        code <<= 1;
    }
    t->set = true;
}

static int parse_dht(JpuState *st, const uint8_t *seg, size_t n)
{
    while (n >= 17) {
        unsigned tc = seg[0] >> 4, th = seg[0] & 15, total = 0, i;

        for (i = 0; i < 16; i++) {
            total += seg[1 + i];
        }
        if (tc > 1 || th > 1 || total > 256 || n < 17 + total) {
            return JPU_ERR_NO_TABLES;
        }
        huff_build(tc ? &st->ac[th] : &st->dc[th], seg + 1, seg + 17, total);
        seg += 17 + total;
        n -= 17 + total;
    }
    return JPU_ERR_NONE;
}

static int parse_dqt(JpuState *st, const uint8_t *seg, size_t n)
{
    while (n >= 65) {
        unsigned i;

        if (seg[0] >> 4) {
            return JPU_ERR_DQT_PRECISION;
        }
        if ((seg[0] & 15) > 3) {
            return JPU_ERR_NO_TABLES;
        }
        for (i = 0; i < 64; i++) {
            st->quant[seg[0] & 15][zigzag[i]] = seg[1 + i];
        }
        st->quant_set[seg[0] & 15] = true;
        seg += 65;
        n -= 65;
    }
    return JPU_ERR_NONE;
}

static int parse_sof0(JpuImage *img, const uint8_t *seg, size_t n)
{
    JpuState *st = img->st;
    unsigned i;

    if (n < 6) {
        return JPU_ERR_COMPONENTS;
    }
    if (seg[0] != 8) {
        return JPU_ERR_PRECISION;
    }
    img->height = be16(seg + 1);
    img->width = be16(seg + 3);
    st->ncomp = seg[5];
    if (st->ncomp != 1 && st->ncomp != 3 && st->ncomp != 4) {
        return JPU_ERR_COMPONENTS;
    }
    if (n < 6 + 3 * st->ncomp) {
        return JPU_ERR_COMPONENTS;
    }
    if (!img->width || !img->height || img->width > 4092
        || img->height > 4092) {
        return JPU_ERR_SIZE;
    }
    for (i = 0; i < st->ncomp; i++) {
        st->comp[i].id = seg[6 + 3 * i];
        st->comp[i].h = seg[7 + 3 * i] >> 4;
        st->comp[i].v = seg[7 + 3 * i] & 15;
        st->comp[i].tq = seg[8 + 3 * i] & 3;
    }
    st->have_sof = true;
    return JPU_ERR_NONE;
}

/* 4:2:2 and 4:2:0 are what the JPU can hand to memory; 4:4:4, 4:1:1 and the
 * non-colour layouts are valid files that it stops on at the size read-out. */
static int classify_sampling(JpuImage *img)
{
    JpuState *st = img->st;
    const JpuComponent *c = st->comp;

    img->redu = JPU_REDU_OTHER;
    if (st->ncomp != 3) {
        return JPU_ERR_NONE;
    }
    if (c[1].h != 1 || c[1].v != 1 || c[2].h != 1 || c[2].v != 1) {
        return JPU_ERR_SAMPLING;
    }
    if (c[0].v == 1 && c[0].h == 2) {
        img->redu = JPU_REDU_422;
    } else if (c[0].v == 2 && c[0].h == 2) {
        img->redu = JPU_REDU_420;
    } else if (!(c[0].v == 1 && (c[0].h == 1 || c[0].h == 4))) {
        return JPU_ERR_SAMPLING;
    }
    if (img->redu != JPU_REDU_OTHER) {
        img->chroma_w = (img->width + 1) / 2;
        img->chroma_h = img->redu == JPU_REDU_420 ? (img->height + 1) / 2
                                                  : img->height;
    }
    return JPU_ERR_NONE;
}

static int parse_sos(JpuImage *img, const uint8_t *seg, size_t n)
{
    JpuState *st = img->st;
    unsigned i, j;

    if (!st->have_sof) {
        return JPU_ERR_NO_TABLES;
    }
    if (n < 1 || seg[0] != st->ncomp || n < 1 + 2 * st->ncomp) {
        return JPU_ERR_SOS_COMPONENTS;
    }
    for (i = 0; i < st->ncomp; i++) {
        for (j = 0; j < st->ncomp; j++) {
            if (st->comp[j].id == seg[1 + 2 * i]) {
                st->comp[j].td = seg[2 + 2 * i] >> 4 & 1;
                st->comp[j].ta = seg[2 + 2 * i] & 1;
                break;
            }
        }
        if (j == st->ncomp) {
            return JPU_ERR_SOS_COMPONENTS;
        }
    }
    for (i = 0; i < st->ncomp; i++) {
        if (!st->quant_set[st->comp[i].tq] || !st->dc[st->comp[i].td].set
            || !st->ac[st->comp[i].ta].set) {
            return JPU_ERR_NO_TABLES;
        }
    }
    return classify_sampling(img);
}

int jpu_parse(JpuImage *img, const uint8_t *buf, size_t len)
{
    JpuState *st = calloc(1, sizeof(*st));
    size_t pos = 2;

    memset(img, 0, sizeof(*img));
    img->st = st;
    st->buf = buf;
    st->len = len;
    if (len < 2 || buf[0] != 0xFF || buf[1] != 0xD8) {
        return JPU_ERR_NO_SOI;
    }
    for (;;) {
        unsigned m, seglen;
        const uint8_t *seg;
        int err = JPU_ERR_NONE;

        while (pos < len && buf[pos] != 0xFF) {
            pos++;
        }
        while (pos < len && buf[pos] == 0xFF) {
            pos++;
        }
        if (pos >= len) {
            return JPU_ERR_NO_SOS;
        }
        m = buf[pos++];
        if (m == 0xD9) {
            return JPU_ERR_NO_SOS;
        }
        if (m == 0x01 || (m >= 0xD0 && m <= 0xD7)) {
            continue;
        }
        if (pos + 2 > len) {
            return JPU_ERR_NO_SOS;
        }
        seglen = be16(buf + pos);
        if (seglen < 2 || pos + seglen > len) {
            return JPU_ERR_NO_SOS;
        }
        seg = buf + pos + 2;
        if (m == 0xC0) {
            err = parse_sof0(img, seg, seglen - 2);
        } else if (is_sof_other(m)) {
            err = JPU_ERR_SOF_TYPE;
        } else if (m == 0xC4) {
            err = parse_dht(st, seg, seglen - 2);
        } else if (m == 0xDB) {
            err = parse_dqt(st, seg, seglen - 2);
        } else if (m == 0xDD && seglen >= 4) {
            st->restart_interval = be16(seg);
        } else if (m == 0xDA) {
            err = parse_sos(img, seg, seglen - 2);
            st->scan = pos + seglen;
            return err;
        }
        if (err) {
            return err;
        }
        pos += seglen;
    }
}

static int get_bits(BitReader *br, int n)
{
    int v;

    while (br->bits < n) {
        uint8_t b = 0;

        /* A marker ends the data; the bits after it are zeros. */
        if (br->pos < br->len) {
            b = br->buf[br->pos];
            if (b == 0xFF) {
                if (br->pos + 1 < br->len && br->buf[br->pos + 1] == 0x00) {
                    br->pos += 2;
                } else {
                    b = 0;
                }
            } else {
                br->pos++;
            }
        }
        br->acc = br->acc << 8 | b;
        br->bits += 8;
    }
    v = br->acc >> (br->bits - n) & ((1 << n) - 1);
    br->bits -= n;
    return v;
}

static int huff_decode(BitReader *br, const HuffTable *t)
{
    int code = 0, l;

    for (l = 1; l <= 16; l++) {
        code = code << 1 | get_bits(br, 1);
        if (code <= t->maxcode[l]) {
            return t->vals[t->valptr[l] + code - t->mincode[l]];
        }
    }
    return -1;
}

static int extend(int v, int s)
{
    return v < 1 << (s - 1) ? v - (1 << s) + 1 : v;
}

/* Rows of the 8-point inverse DCT basis, already scaled by C(u)/2. */
static double idct_basis[8][8];

static void idct_init(void)
{
    unsigned x, u;

    if (idct_basis[0][0]) {
        return;
    }
    for (x = 0; x < 8; x++) {
        for (u = 0; u < 8; u++) {
            idct_basis[x][u] = (u ? 0.5 : M_SQRT1_2 / 2)
                               * cos((2 * x + 1) * u * M_PI / 16);
        }
    }
}

static void idct_block(const int coef[64], uint8_t *dst, unsigned stride)
{
    double tmp[64];
    unsigned x, y, u;

    for (y = 0; y < 8; y++) {
        for (x = 0; x < 8; x++) {
            double s = 0;

            for (u = 0; u < 8; u++) {
                s += idct_basis[x][u] * coef[y * 8 + u];
            }
            tmp[y * 8 + x] = s;
        }
    }
    for (x = 0; x < 8; x++) {
        for (y = 0; y < 8; y++) {
            double s = 0;
            int v;

            for (u = 0; u < 8; u++) {
                s += idct_basis[y][u] * tmp[u * 8 + x];
            }
            v = (int)floor(s + 128.5);
            dst[y * stride + x] = v < 0 ? 0 : v > 255 ? 255 : v;
        }
    }
}

static int decode_block(BitReader *br, const HuffTable *dc, const HuffTable *ac,
                        const uint16_t *quant, int *pred, uint8_t *dst,
                        unsigned stride)
{
    int coef[64] = { 0 };
    int s = huff_decode(br, dc), k;

    if (s < 0 || s > 11) {
        return JPU_ERR_BLOCK;
    }
    *pred += s ? extend(get_bits(br, s), s) : 0;
    coef[0] = *pred * quant[0];
    for (k = 1; k < 64;) {
        int rs = huff_decode(br, ac);

        if (rs < 0) {
            return JPU_ERR_BLOCK;
        }
        s = rs & 15;
        if (!s) {
            if (rs >> 4 != 15) {
                break;
            }
            k += 16;
            continue;
        }
        k += rs >> 4;
        if (k > 63) {
            return JPU_ERR_BLOCK;
        }
        coef[zigzag[k]] = extend(get_bits(br, s), s) * quant[zigzag[k]];
        k++;
    }
    idct_block(coef, dst, stride);
    return JPU_ERR_NONE;
}

/* Between restart intervals the encoder byte-aligns and writes RSTn. */
static void restart_sync(BitReader *br, int pred[3])
{
    br->bits = 0;
    while (br->pos + 1 < br->len
           && !(br->buf[br->pos] == 0xFF && br->buf[br->pos + 1] >= 0xD0
                && br->buf[br->pos + 1] <= 0xD7)) {
        br->pos++;
    }
    br->pos += 2;
    pred[0] = pred[1] = pred[2] = 0;
}

int jpu_decode(JpuImage *img)
{
    JpuState *st = img->st;
    BitReader br = { st->buf, st->len, st->scan, 0, 0 };
    unsigned hmax = st->comp[0].h, vmax = st->comp[0].v;
    unsigned mcu_w = 8 * hmax, mcu_h = 8 * vmax;
    unsigned mcux = (img->width + mcu_w - 1) / mcu_w;
    unsigned mcuy = (img->height + mcu_h - 1) / mcu_h;
    unsigned mx, my, i, bx, by, n = 0;
    unsigned cstride = mcux * 8, crows = mcuy * 8;
    uint8_t *cb, *cr;
    int pred[3] = { 0 };
    int err = JPU_ERR_NONE;

    if (img->redu == JPU_REDU_OTHER) {
        return JPU_ERR_SAMPLING;
    }
    idct_init();
    img->y_stride = mcux * mcu_w;
    img->c_stride = cstride * 2;
    img->y = calloc(img->y_stride, mcuy * mcu_h);
    img->cbcr = calloc(img->c_stride, crows);
    cb = calloc(cstride, crows);
    cr = calloc(cstride, crows);

    for (my = 0; my < mcuy && !err; my++) {
        for (mx = 0; mx < mcux && !err; mx++, n++) {
            if (st->restart_interval && n && n % st->restart_interval == 0) {
                restart_sync(&br, pred);
            }
            for (by = 0; by < vmax && !err; by++) {
                for (bx = 0; bx < hmax && !err; bx++) {
                    const JpuComponent *c = &st->comp[0];

                    err = decode_block(&br, &st->dc[c->td], &st->ac[c->ta],
                                       st->quant[c->tq], &pred[0],
                                       img->y + (my * mcu_h + by * 8) * img->y_stride
                                       + mx * mcu_w + bx * 8, img->y_stride);
                }
            }
            for (i = 1; i < 3 && !err; i++) {
                const JpuComponent *c = &st->comp[i];

                err = decode_block(&br, &st->dc[c->td], &st->ac[c->ta],
                                   st->quant[c->tq], &pred[i],
                                   (i == 1 ? cb : cr) + my * 8 * cstride + mx * 8,
                                   cstride);
            }
        }
    }
    for (my = 0; my < crows; my++) {
        for (mx = 0; mx < cstride; mx++) {
            img->cbcr[my * img->c_stride + mx * 2] = cb[my * cstride + mx];
            img->cbcr[my * img->c_stride + mx * 2 + 1] = cr[my * cstride + mx];
        }
    }
    free(cb);
    free(cr);
    return err;
}

void jpu_free(JpuImage *img)
{
    free(img->y);
    free(img->cbcr);
    free(img->st);
    memset(img, 0, sizeof(*img));
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Baseline JPEG decoder with the output layout of the SH7724 JPU: a Y plane
 * and one interleaved Cb,Cr plane at the sampling the file was coded in. No
 * QEMU types, so tests/jpu_codec_test.c builds it with a plain compiler. */
#ifndef CDJ_JPU_CODEC_H
#define CDJ_JPU_CODEC_H
#include <stddef.h>
#include <stdint.h>

/* JCDERR codes, manual table 37.4 */
enum {
    JPU_ERR_NONE = 0x0,
    JPU_ERR_NO_SOI = 0x1,
    JPU_ERR_SOF_TYPE = 0x2,
    JPU_ERR_SAMPLING = 0x3,
    JPU_ERR_PRECISION = 0x4,
    JPU_ERR_DQT_PRECISION = 0x5,
    JPU_ERR_COMPONENTS = 0x6,
    JPU_ERR_SOS_COMPONENTS = 0x7,
    JPU_ERR_NO_TABLES = 0x8,
    JPU_ERR_NO_SOS = 0x9,
    JPU_ERR_NO_EOI = 0xA,
    JPU_ERR_SIZE = 0xC,
    JPU_ERR_BLOCK = 0xE,
};

/* JCMOD.REDU as read back after the header was analysed */
enum {
    JPU_REDU_OTHER = 0,
    JPU_REDU_422 = 1,
    JPU_REDU_420 = 2,
};

typedef struct JpuState JpuState;

typedef struct JpuImage {
    unsigned width, height;
    unsigned redu;
    unsigned chroma_w, chroma_h;    /* Cb,Cr sample pairs per row, rows */
    unsigned y_stride, c_stride;    /* whole MCUs wide; the padding is decoded */
    uint8_t *y;
    uint8_t *cbcr;
    JpuState *st;
} JpuImage;

/* Offset just past the EOI of the JPEG at buf, or 0 while it is cut short. */
size_t jpu_stream_end(const uint8_t *buf, size_t len);

/* Read the headers up to the start of scan. buf must outlive img. Returns a
 * JPU_ERR_* code, JPU_ERR_NONE with width, height and redu filled in. */
int jpu_parse(JpuImage *img, const uint8_t *buf, size_t len);

/* Decode the scan into y and cbcr; the sampling must be 4:2:2 or 4:2:0. */
int jpu_decode(JpuImage *img);

void jpu_free(JpuImage *img);

#endif

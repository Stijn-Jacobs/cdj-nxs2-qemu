/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The part of the SH7724 VEU the player uses: YCbCr to RGB565, with the
 * resize filter. No QEMU types, so tests/jpu_codec_test.c builds it. */
#ifndef CDJ_VEU_XFORM_H
#define CDJ_VEU_XFORM_H
#include <stdint.h>

/* VTRCR.CHRR */
enum {
    VEU_CHROMA_420 = 0,
    VEU_CHROMA_422 = 1,
    VEU_CHROMA_444 = 2,
};

typedef struct VeuXform {
    unsigned src_w, src_h;          /* VESSR */
    unsigned chroma;
    const uint8_t *y;
    unsigned y_stride;
    const uint8_t *c;               /* Cb,Cr interleaved */
    unsigned c_stride;
    unsigned matrix;                /* VTRCR.TM[1:0] */
    unsigned hscale, vscale;        /* VRFCR MANT:FRAC, source per output in 1/4096 */
    unsigned out_w, out_h;
} VeuXform;

/* Convert and resize into out, out_w * out_h pixels of RGB565. */
void veu_xform_rgb565(const VeuXform *x, uint16_t *out);

/* Memory lane of byte i of an 8-byte bus beat for a VSWPR swap nibble: the
 * VEU sees the bus as big-endian 64-bit words, and the three swap bits flip
 * the longword, word and byte index. Input reads stream byte i from this
 * lane, output writes it there. */
unsigned veu_lane(unsigned i, unsigned swap);

#endif

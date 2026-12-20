/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdlib.h>
#include "veu_xform.h"

unsigned veu_lane(unsigned i, unsigned swap)
{
    return (7 - i) ^ (swap & 7);
}

static uint8_t clamp8(int v)
{
    return v < 0 ? 0 : v > 255 ? 255 : v;
}

/* Fixed-point 16.16 coefficients: BT.601 full range, BT.601 studio range,
 * BT.709 studio range. */
static void ycc_to_rgb(unsigned matrix, int y, int cb, int cr, uint8_t *rgb)
{
    cb -= 128;
    cr -= 128;
    if (matrix == 1) {
        rgb[0] = clamp8(y + ((91881 * cr + 32768) >> 16));
        rgb[1] = clamp8(y - ((22554 * cb + 46802 * cr + 32768) >> 16));
        rgb[2] = clamp8(y + ((116130 * cb + 32768) >> 16));
    } else {
        int luma = 76284 * (y - 16) + 32768;

        if (matrix == 0) {
            rgb[0] = clamp8((luma + 104597 * cr) >> 16);
            rgb[1] = clamp8((luma - 25675 * cb - 53279 * cr) >> 16);
            rgb[2] = clamp8((luma + 132201 * cb) >> 16);
        } else {
            rgb[0] = clamp8((luma + 117489 * cr) >> 16);
            rgb[1] = clamp8((luma - 13975 * cb - 34925 * cr) >> 16);
            rgb[2] = clamp8((luma + 138438 * cb) >> 16);
        }
    }
}

static void source_rgb(const VeuXform *x, uint8_t *rgb)
{
    unsigned px, py;

    for (py = 0; py < x->src_h; py++) {
        for (px = 0; px < x->src_w; px++) {
            unsigned crow = x->chroma == VEU_CHROMA_420 ? py >> 1 : py;
            unsigned ccol = x->chroma == VEU_CHROMA_444 ? px : px >> 1;
            const uint8_t *c = x->c + crow * x->c_stride + ccol * 2;

            ycc_to_rgb(x->matrix, x->y[py * x->y_stride + px], c[0], c[1],
                       rgb + 3 * (py * x->src_w + px));
        }
    }
}

/* One output channel at (ox, oy). A step above 1 is a box average over the
 * source pixels the output pixel covers; at or below 1 the source is sampled
 * bilinearly with the first and last output pixels on the first and last
 * source pixels, which is what the manual's size formula for scaling up
 * implies. */
static unsigned sample(const VeuXform *x, const uint8_t *rgb, unsigned ox,
                       unsigned oy, unsigned ch)
{
    uint64_t hs = x->hscale ? x->hscale : 4096;
    uint64_t vs = x->vscale ? x->vscale : 4096;
    unsigned w = x->src_w, h = x->src_h;

    if (hs > 4096 || vs > 4096) {
        unsigned x0 = ox * hs / 4096, x1 = (ox + 1) * hs / 4096;
        unsigned y0 = oy * vs / 4096, y1 = (oy + 1) * vs / 4096;
        unsigned sx, sy, n = 0;
        uint64_t sum = 0;

        if (x1 <= x0) {
            x1 = x0 + 1;
        }
        if (y1 <= y0) {
            y1 = y0 + 1;
        }
        for (sy = y0; sy < y1 && sy < h; sy++) {
            for (sx = x0; sx < x1 && sx < w; sx++, n++) {
                sum += rgb[3 * (sy * w + sx) + ch];
            }
        }
        return n ? (sum + n / 2) / n : rgb[3 * (h * w - 1) + ch];
    } else {
        uint64_t px = ox * hs * 16, py = oy * vs * 16;
        unsigned x0 = px >> 16, y0 = py >> 16;
        unsigned x1, y1, fx = px & 0xFFFF, fy = py & 0xFFFF;
        uint64_t top, bottom;

        x0 = x0 >= w ? w - 1 : x0;
        y0 = y0 >= h ? h - 1 : y0;
        x1 = x0 + 1 < w ? x0 + 1 : x0;
        y1 = y0 + 1 < h ? y0 + 1 : y0;
        top = rgb[3 * (y0 * w + x0) + ch] * (65536 - fx)
              + (uint64_t)rgb[3 * (y0 * w + x1) + ch] * fx;
        bottom = rgb[3 * (y1 * w + x0) + ch] * (65536 - fx)
                 + (uint64_t)rgb[3 * (y1 * w + x1) + ch] * fx;
        return (top * (65536 - fy) + bottom * fy + (1ULL << 31)) >> 32;
    }
}

void veu_xform_rgb565(const VeuXform *x, uint16_t *out)
{
    uint8_t *rgb = malloc(3 * x->src_w * x->src_h);
    unsigned ox, oy;

    source_rgb(x, rgb);
    for (oy = 0; oy < x->out_h; oy++) {
        for (ox = 0; ox < x->out_w; ox++) {
            out[oy * x->out_w + ox] =
                (sample(x, rgb, ox, oy, 0) >> 3) << 11
                | (sample(x, rgb, ox, oy, 1) >> 2) << 5
                | sample(x, rgb, ox, oy, 2) >> 3;
        }
    }
    free(rgb);
}

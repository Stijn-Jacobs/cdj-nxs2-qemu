/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The JPEG decoder and the YCbCr to RGB565 stage, run against files whose
 * coefficients mk_jpu_fixtures.py picked, so the expected pixels are known by
 * construction. The flat-block files decode to exact values; the one with AC
 * terms is compared with a direct evaluation of the inverse DCT.
 */
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "jpu_codec.h"
#include "veu_xform.h"
#include "jpu_fixtures.h"

static int failures;

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("FAIL %s:%d: ", __func__, __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
        failures++; \
    } \
} while (0)

static int load(JpuImage *img, const uint8_t *data, size_t len)
{
    int err = jpu_parse(img, data, len);

    return err ? err : jpu_decode(img);
}

static unsigned cb_at(const JpuImage *img, unsigned col, unsigned row)
{
    return img->cbcr[row * img->c_stride + col * 2];
}

static unsigned cr_at(const JpuImage *img, unsigned col, unsigned row)
{
    return img->cbcr[row * img->c_stride + col * 2 + 1];
}

static void test_420(void)
{
    JpuImage img;
    unsigned x, y;

    CHECK(load(&img, jpeg_420, sizeof(jpeg_420)) == JPU_ERR_NONE, "decode");
    CHECK(img.width == 32 && img.height == 16, "size %ux%u", img.width,
          img.height);
    CHECK(img.redu == JPU_REDU_420, "redu %u", img.redu);
    CHECK(img.chroma_w == 16 && img.chroma_h == 8, "chroma %ux%u",
          img.chroma_w, img.chroma_h);
    for (y = 0; y < 16; y++) {
        for (x = 0; x < 32; x++) {
            unsigned want = x < 16 ? 100 : 200;

            CHECK(img.y[y * img.y_stride + x] == want, "Y(%u,%u) = %u", x, y,
                  img.y[y * img.y_stride + x]);
        }
    }
    for (y = 0; y < 8; y++) {
        for (x = 0; x < 16; x++) {
            CHECK(cb_at(&img, x, y) == (x < 8 ? 90 : 60), "Cb(%u,%u)", x, y);
            CHECK(cr_at(&img, x, y) == (x < 8 ? 160 : 200), "Cr(%u,%u)", x, y);
        }
    }
    jpu_free(&img);
}

static void test_422(void)
{
    static const unsigned luma[2][2] = { { 50, 100 }, { 150, 250 } };
    static const unsigned cb[2][2] = { { 128, 100 }, { 200, 20 } };
    static const unsigned cr[2][2] = { { 128, 150 }, { 60, 230 } };
    JpuImage img;
    unsigned x, y;

    CHECK(load(&img, jpeg_422, sizeof(jpeg_422)) == JPU_ERR_NONE, "decode");
    CHECK(img.redu == JPU_REDU_422, "redu %u", img.redu);
    CHECK(img.chroma_w == 16 && img.chroma_h == 16, "chroma %ux%u",
          img.chroma_w, img.chroma_h);
    for (y = 0; y < 16; y++) {
        for (x = 0; x < 32; x++) {
            CHECK(img.y[y * img.y_stride + x] == luma[y / 8][x / 16],
                  "Y(%u,%u) = %u", x, y, img.y[y * img.y_stride + x]);
        }
        for (x = 0; x < 16; x++) {
            CHECK(cb_at(&img, x, y) == cb[y / 8][x / 8], "Cb(%u,%u)", x, y);
            CHECK(cr_at(&img, x, y) == cr[y / 8][x / 8], "Cr(%u,%u)", x, y);
        }
    }
    jpu_free(&img);
}

static void test_cropped(void)
{
    JpuImage img;

    CHECK(load(&img, jpeg_420_cropped, sizeof(jpeg_420_cropped)) == JPU_ERR_NONE,
          "decode");
    CHECK(img.width == 20 && img.height == 10, "size %ux%u", img.width,
          img.height);
    CHECK(img.chroma_w == 10 && img.chroma_h == 5, "chroma %ux%u",
          img.chroma_w, img.chroma_h);
    CHECK(img.y[9 * img.y_stride + 19] == 200, "last pixel");
    CHECK(img.y_stride >= 32, "whole MCUs decoded, stride %u", img.y_stride);
    jpu_free(&img);
}

static void test_same_picture(const uint8_t *data, size_t len, const char *what)
{
    JpuImage a, b;

    CHECK(load(&a, jpeg_420, sizeof(jpeg_420)) == JPU_ERR_NONE, "decode plain");
    CHECK(load(&b, data, len) == JPU_ERR_NONE, "decode %s", what);
    CHECK(!memcmp(a.y, b.y, a.y_stride * 16), "%s: Y differs", what);
    CHECK(!memcmp(a.cbcr, b.cbcr, a.c_stride * 8), "%s: CbCr differs", what);
    jpu_free(&a);
    jpu_free(&b);
}

/* The block carries DC 64 (decodes to +8), F(u=1,v=0) = 40 and F(u=0,v=2) =
 * -24, written out term by term from the inverse DCT definition. */
static double ac_block_sample(unsigned x, unsigned y)
{
    double dc = 64 * M_SQRT1_2 * M_SQRT1_2 / 4;
    double horizontal = 40 * 1.0 * M_SQRT1_2 / 4
                        * cos((2 * x + 1) * M_PI / 16);
    double vertical = -24 * M_SQRT1_2 * 1.0 / 4
                      * cos((2 * y + 1) * 2 * M_PI / 16);

    return 128 + dc + horizontal + vertical;
}

static void test_ac(void)
{
    JpuImage img;
    unsigned x, y;

    CHECK(load(&img, jpeg_422_ac, sizeof(jpeg_422_ac)) == JPU_ERR_NONE, "decode");
    for (y = 0; y < 8; y++) {
        for (x = 0; x < 16; x++) {
            double want = x < 8 ? ac_block_sample(x, y) : 128;
            int got = img.y[y * img.y_stride + x];

            CHECK(fabs(got - want) <= 1, "Y(%u,%u) = %d, expected %.2f", x, y,
                  got, want);
        }
    }
    jpu_free(&img);
}

static void test_other_sampling(void)
{
    JpuImage img;

    CHECK(jpu_parse(&img, jpeg_444, sizeof(jpeg_444)) == JPU_ERR_NONE, "parse");
    CHECK(img.redu == JPU_REDU_OTHER && img.width == 8, "redu %u", img.redu);
    CHECK(jpu_decode(&img) == JPU_ERR_SAMPLING,
          "4:4:4 is not written to memory");
    jpu_free(&img);
}

static int parse_mutated(unsigned at, uint8_t value)
{
    uint8_t copy[sizeof(jpeg_420)];
    JpuImage img;
    int err;

    memcpy(copy, jpeg_420, sizeof(copy));
    copy[at] = value;
    err = jpu_parse(&img, copy, sizeof(copy));
    jpu_free(&img);
    return err;
}

static unsigned find_marker(unsigned marker)
{
    unsigned i;

    for (i = 0; i + 1 < sizeof(jpeg_420); i++) {
        if (jpeg_420[i] == 0xFF && jpeg_420[i + 1] == marker) {
            return i;
        }
    }
    return 0;
}

static void test_errors(void)
{
    JpuImage img;
    unsigned sof = find_marker(0xC0);

    CHECK(parse_mutated(0, 0x00) == JPU_ERR_NO_SOI, "SOI");
    CHECK(parse_mutated(sof + 1, 0xC2) == JPU_ERR_SOF_TYPE, "progressive");
    CHECK(parse_mutated(sof + 4, 12) == JPU_ERR_PRECISION, "12 bit");
    CHECK(parse_mutated(sof + 9, 2) == JPU_ERR_COMPONENTS, "components");
    CHECK(parse_mutated(sof + 11, 0x31) == JPU_ERR_SAMPLING, "sampling 3:1");
    CHECK(jpu_parse(&img, jpeg_420, 40) == JPU_ERR_NO_SOS, "cut short");
    jpu_free(&img);
}

static void test_stream_end(void)
{
    uint8_t padded[sizeof(jpeg_420) + 16];

    memset(padded, 0xAA, sizeof(padded));
    memcpy(padded, jpeg_420, sizeof(jpeg_420));
    CHECK(jpu_stream_end(padded, sizeof(padded)) == sizeof(jpeg_420),
          "trailing bytes");
    CHECK(jpu_stream_end(jpeg_420, sizeof(jpeg_420) - 1) == 0, "no EOI yet");
    CHECK(jpu_stream_end(jpeg_420_app1, sizeof(jpeg_420_app1))
          == sizeof(jpeg_420_app1), "EOI inside an APP1 segment");
}

static VeuXform gray_row(const uint8_t *y, unsigned w, unsigned out_w,
                         unsigned hscale)
{
    static const uint8_t chroma[16] = {
        128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128, 128,
        128, 128,
    };
    VeuXform x = {
        .src_w = w, .src_h = 1, .chroma = VEU_CHROMA_420,
        .y = y, .y_stride = w, .c = chroma, .c_stride = 16, .matrix = 1,
        .hscale = hscale, .out_w = out_w, .out_h = 1,
    };

    return x;
}

static void test_veu_colour(void)
{
    static const uint8_t luma[4] = { 76, 76, 0, 128 };
    static const uint8_t chroma[4] = { 85, 255, 128, 128 };
    VeuXform x = {
        .src_w = 4, .src_h = 1, .chroma = VEU_CHROMA_422,
        .y = luma, .y_stride = 4, .c = chroma, .c_stride = 4, .matrix = 1,
        .out_w = 4, .out_h = 1,
    };
    uint16_t out[4];

    veu_xform_rgb565(&x, out);
    CHECK(out[0] == 0xF800, "red %#x", out[0]);
    CHECK(out[1] == 0xF800, "red, shared chroma %#x", out[1]);
    CHECK(out[2] == 0x0000, "black %#x", out[2]);
    CHECK(out[3] == 0x8410, "mid grey %#x", out[3]);
}

static void test_veu_resize(void)
{
    static const uint8_t ramp[4] = { 0, 85, 170, 255 };
    static const uint8_t pairs[4] = { 0, 100, 200, 100 };
    uint16_t out[7];
    VeuXform up = gray_row(ramp, 4, 7, 2048);
    VeuXform down = gray_row(pairs, 4, 2, 8192);

    veu_xform_rgb565(&up, out);
    CHECK(out[0] == 0x0000 && out[6] == 0xFFFF, "ends %#x %#x", out[0], out[6]);
    CHECK(out[2] == 0x52AA, "source pixel 1 %#x", out[2]);
    CHECK(out[1] == 0x2945, "halfway 0..85 %#x", out[1]);
    CHECK(out[3] == 0x8410, "halfway 85..170 %#x", out[3]);
    veu_xform_rgb565(&down, out);
    CHECK(out[0] == 0x3186 && out[1] == 0x94B2, "box average %#x %#x", out[0],
          out[1]);
}

static void test_veu_jacket_resize(void)
{
    /* The player's 80x80 to 110x117 step: VRFCR 0x0AF00BBE, 4:2:2 input with
     * a 160 byte row, grey ramps along x and then along y. */
    static uint8_t luma[80 * 160], chroma[80 * 160];
    static uint16_t out[110 * 117];
    VeuXform x = {
        .src_w = 80, .src_h = 80, .chroma = VEU_CHROMA_422,
        .y = luma, .y_stride = 160, .c = chroma, .c_stride = 160, .matrix = 1,
        .hscale = 0xBBE, .vscale = 0xAF0, .out_w = 110, .out_h = 117,
    };
    unsigned i;

    memset(chroma, 128, sizeof(chroma));
    for (i = 0; i < sizeof(luma); i++) {
        luma[i] = i % 160 * 255 / 79;
    }
    veu_xform_rgb565(&x, out);
    CHECK(out[0] == 0x0000 && out[109] == 0xFFFF, "row ends %#x %#x", out[0],
          out[109]);
    CHECK(out[116 * 110] == 0x0000 && out[117 * 110 - 1] == 0xFFFF,
          "last row ends %#x %#x", out[116 * 110], out[117 * 110 - 1]);
    for (i = 1; i < 110; i++) {
        CHECK(out[i] >= out[i - 1], "ramp not monotonic at %u", i);
    }
    for (i = 0; i < sizeof(luma); i++) {
        luma[i] = i / 160 * 255 / 79;
    }
    veu_xform_rgb565(&x, out);
    CHECK(out[0] == 0x0000 && out[116 * 110] == 0xFFFF, "column ends %#x %#x",
          out[0], out[116 * 110]);
    CHECK(out[109] == 0x0000 && out[117 * 110 - 1] == 0xFFFF,
          "right column ends %#x %#x", out[109], out[117 * 110 - 1]);
}

static void test_veu_lane(void)
{
    unsigned i;

    for (i = 0; i < 8; i++) {
        CHECK(veu_lane(i, 7) == i, "swap 7 keeps byte %u in place", i);
    }
    /* VSWPR = 0x67 writes each pixel as a little-endian halfword */
    CHECK(veu_lane(0, 6) == 1 && veu_lane(1, 6) == 0, "halfword swap");
    CHECK(veu_lane(6, 6) == 7 && veu_lane(7, 6) == 6, "last halfword");
}

int main(void)
{
    test_420();
    test_422();
    test_cropped();
    test_same_picture(jpeg_420_restart, sizeof(jpeg_420_restart),
                      "restart markers");
    test_same_picture(jpeg_420_app1, sizeof(jpeg_420_app1),
                      "APP1 with a stray EOI");
    test_ac();
    test_other_sampling();
    test_errors();
    test_stream_end();
    test_veu_colour();
    test_veu_resize();
    test_veu_jacket_resize();
    test_veu_lane();
    if (failures) {
        printf("%d checks failed\n", failures);
        return 1;
    }
    printf("jpu_codec_test: ok\n");
    return 0;
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj.h"
#include "system/address-spaces.h"
#include "veu_xform.h"

/* ---------------------------------------------------------------------------
 * SH7724 video engine unit 0 (manual section 35), at 0xFE920000.
 *
 * The cover-art path runs the JPU's Y and Cb,Cr planes through it: YCbCr to
 * RGB565, optionally through the resize filter, then a VEEND interrupt. The
 * conversion runs to completion inside the VESTR write.
 *
 * Only that configuration is modelled: YCbCr in, 16 bpp RGB out (VTRCR.WPKF 6),
 * the scaling filter, and the bus swaps. Dithering, rotation, mirroring, the
 * enhancer, the other filters and bundle read are ignored. Another output
 * format is logged, writes nothing and still signals the end.
 */
#define CDJ_VEU_SIZE        0x100

#define VEU_VESTR           0x00
#define VEU_VESWR           0x10    /* source width in bytes */
#define VEU_VESSR           0x14    /* source size, VVSS:VHSS */
#define VEU_VSAYR           0x18
#define VEU_VSACR           0x1C
#define VEU_VEDWR           0x30    /* destination width in bytes */
#define VEU_VDAYR           0x34
#define VEU_VTRCR           0x50
#define VEU_VRFCR           0x54    /* resize factors, VVMNT:VVFRC:VHMNT:VHFRC */
#define VEU_VRFSR           0x58    /* output size after resize, VVCLP:VHCLP */
#define VEU_VSWPR           0x94
#define VEU_VEIER           0xA0
#define VEU_VEVTR           0xA4
#define VEU_VSTAR           0xB0

#define VESTR_VE            0x001
#define VESTR_VBE           0x100
#define VEVTR_VEEND         0x001
#define VSTAR_INTL          0x1000000

#define VTRCR_RY            0x01
#define VTRCR_TE            0x02
#define VTRCR_WPKF_RGB565   6

typedef struct CdjVeuState {
    MemoryRegion iomem, alias;
    const char *name;
    qemu_irq irq;
    uint32_t reg[CDJ_VEU_SIZE / 4];
    unsigned runs, unsupported, logged;
    Notifier exit;
} CdjVeuState;

static bool cdj_veu_irq_level(const CdjVeuState *s)
{
    return (s->reg[VEU_VEVTR >> 2] & s->reg[VEU_VEIER >> 2]) != 0;
}

static void cdj_veu_update(CdjVeuState *s)
{
    qemu_set_irq(s->irq, cdj_veu_irq_level(s));
}

/* Read rows of an aligned span of the bus, as the VEU's 64-bit input path
 * delivers them: byte i of each 8-byte beat comes from lane veu_lane(i). */
static void cdj_veu_read_plane(hwaddr addr, unsigned stride, unsigned rows,
                               unsigned row_bytes, unsigned swap,
                               uint8_t *out)
{
    unsigned r, k;

    for (r = 0; r < rows; r++) {
        hwaddr base = addr + (hwaddr)r * stride;
        hwaddr first = base & ~7ULL;
        size_t span = ROUND_UP(base + row_bytes, 8) - first;
        g_autofree uint8_t *beats = g_malloc(span);

        address_space_read(&address_space_memory, A7ADDR(first), MEMTXATTRS_UNSPECIFIED, beats, span);
        for (k = 0; k < row_bytes; k++) {
            hwaddr a = base + k;

            out[r * row_bytes + k] = beats[(a & ~7ULL) - first
                                           + veu_lane(a & 7, swap)];
        }
    }
}

static void cdj_veu_write_rows(hwaddr addr, unsigned stride, unsigned rows,
                               unsigned row_bytes, unsigned swap,
                               const uint8_t *in)
{
    unsigned r, k;

    for (r = 0; r < rows; r++) {
        hwaddr base = addr + (hwaddr)r * stride;
        hwaddr first = base & ~7ULL;
        size_t span = ROUND_UP(base + row_bytes, 8) - first;
        g_autofree uint8_t *beats = g_malloc(span);

        /* Bytes of the beats this row does not cover stay as they were */
        address_space_read(&address_space_memory, A7ADDR(first), MEMTXATTRS_UNSPECIFIED, beats, span);
        for (k = 0; k < row_bytes; k++) {
            hwaddr a = base + k;

            beats[(a & ~7ULL) - first + veu_lane(a & 7, swap)] =
                in[r * row_bytes + k];
        }
        address_space_write(&address_space_memory, A7ADDR(first), MEMTXATTRS_UNSPECIFIED, beats, span);
    }
}

static void cdj_veu_run(CdjVeuState *s)
{
    uint32_t trcr = s->reg[VEU_VTRCR >> 2];
    uint32_t rfcr = s->reg[VEU_VRFCR >> 2], rfsr = s->reg[VEU_VRFSR >> 2];
    uint32_t swpr = s->reg[VEU_VSWPR >> 2];
    unsigned chroma = trcr >> 14 & 3;
    VeuXform x = {
        .src_w = s->reg[VEU_VESSR >> 2] & 0xFFF,
        .src_h = s->reg[VEU_VESSR >> 2] >> 16 & 0xFFF,
        .chroma = chroma,
        .matrix = trcr >> 2 & 3,
        .hscale = (rfcr >> 12 & 0xF) * 4096 + (rfcr & 0xFFF),
        .vscale = (rfcr >> 28 & 0xF) * 4096 + (rfcr >> 16 & 0xFFF),
    };
    unsigned src_stride = s->reg[VEU_VESWR >> 2] & 0xFFFC;
    unsigned c_cols, c_rows;
    g_autofree uint8_t *y_plane = NULL, *c_plane = NULL, *bytes = NULL;
    g_autofree uint16_t *pixels = NULL;
    unsigned i;

    s->runs++;
    if ((trcr & (VTRCR_TE | VTRCR_RY)) != VTRCR_TE
        || (trcr >> 16 & 0x1F) != VTRCR_WPKF_RGB565 || chroma > VEU_CHROMA_444
        || !x.src_w || !x.src_h) {
        qemu_log_mask(LOG_UNIMP, "%s: VTRCR %#x VESSR %#x is not modelled\n",
                      s->name, trcr, s->reg[VEU_VESSR >> 2]);
        s->unsupported++;
        goto done;
    }
    if (rfcr) {
        /* VRFSR only clips: the resized picture is the source over the step */
        x.out_w = MIN(rfsr & 0xFFF,
                      DIV_ROUND_UP((uint64_t)x.src_w * 4096,
                                   x.hscale ? x.hscale : 4096));
        x.out_h = MIN(rfsr >> 16 & 0xFFF,
                      DIV_ROUND_UP((uint64_t)x.src_h * 4096,
                                   x.vscale ? x.vscale : 4096));
    } else {
        x.out_w = x.src_w;
        x.out_h = x.src_h;
    }
    if (!x.out_w || !x.out_h) {
        goto done;
    }

    c_cols = chroma == VEU_CHROMA_444 ? x.src_w : (x.src_w + 1) / 2;
    c_rows = chroma == VEU_CHROMA_420 ? (x.src_h + 1) / 2 : x.src_h;
    y_plane = g_malloc(x.src_w * x.src_h);
    c_plane = g_malloc(c_cols * 2 * c_rows);
    cdj_veu_read_plane(s->reg[VEU_VSAYR >> 2], src_stride, x.src_h, x.src_w,
                       swpr & 7, y_plane);
    /* 4:4:4 chroma rows are twice as wide as the Y rows */
    cdj_veu_read_plane(s->reg[VEU_VSACR >> 2],
                       chroma == VEU_CHROMA_444 ? src_stride * 2 : src_stride,
                       c_rows, c_cols * 2, swpr & 7, c_plane);
    x.y = y_plane;
    x.y_stride = x.src_w;
    x.c = c_plane;
    x.c_stride = c_cols * 2;

    pixels = g_malloc(x.out_w * x.out_h * 2);
    veu_xform_rgb565(&x, pixels);
    /* The pack form puts pixel 0 in the high half of the longword */
    bytes = g_malloc(x.out_w * x.out_h * 2);
    for (i = 0; i < x.out_w * x.out_h; i++) {
        bytes[2 * i] = pixels[i] >> 8;
        bytes[2 * i + 1] = pixels[i] & 0xFF;
    }
    cdj_veu_write_rows(s->reg[VEU_VDAYR >> 2], s->reg[VEU_VEDWR >> 2] & 0xFFFF,
                       x.out_h, x.out_w * 2, swpr >> 4 & 7, bytes);
    if (s->logged++ < 4) {
        info_report("%s: %ux%u chroma %u -> %ux%u RGB565 at %#x width %u",
                    s->name, x.src_w, x.src_h, chroma, x.out_w, x.out_h,
                    s->reg[VEU_VDAYR >> 2], s->reg[VEU_VEDWR >> 2]);
    }
done:
    s->reg[VEU_VEVTR >> 2] |= VEVTR_VEEND;
    cdj_veu_update(s);
}

static uint64_t cdj_veu_read(void *opaque, hwaddr offset, unsigned size)
{
    CdjVeuState *s = opaque;

    switch (offset) {
    case VEU_VESTR:
        return 0;
    case VEU_VSTAR:
        return cdj_veu_irq_level(s) ? VSTAR_INTL : 0;
    default:
        return s->reg[(offset & (CDJ_VEU_SIZE - 1)) >> 2];
    }
}

static void cdj_veu_write(void *opaque, hwaddr offset, uint64_t value,
                          unsigned size)
{
    CdjVeuState *s = opaque;
    unsigned idx = (offset & (CDJ_VEU_SIZE - 1)) >> 2;

    switch (offset) {
    case VEU_VESTR:
        if (value & VESTR_VBE) {
            qemu_log_mask(LOG_UNIMP, "%s: bundle read is not modelled\n",
                          s->name);
        }
        if (value & VESTR_VE) {
            cdj_veu_run(s);
        }
        break;
    case VEU_VEVTR:
        /* Write 0 to clear a flag, 1 leaves it */
        s->reg[idx] &= value;
        cdj_veu_update(s);
        break;
    case VEU_VEIER:
        s->reg[idx] = value;
        cdj_veu_update(s);
        break;
    default:
        s->reg[idx] = value;
        break;
    }
}

static const MemoryRegionOps cdj_veu_ops = {
    .read = cdj_veu_read,
    .write = cdj_veu_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
};

static void cdj_veu_summary(Notifier *n, void *opaque)
{
    CdjVeuState *s = container_of(n, CdjVeuState, exit);

    if (s->runs) {
        info_report("%s: %u runs, %u not modelled", s->name, s->runs,
                    s->unsupported);
    }
}

static const VMStateDescription vmstate_cdj_veu = {
    .name = "cdj-veu",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(reg, CdjVeuState, CDJ_VEU_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

void cdj_veu(MemoryRegion *sysmem, const char *name, hwaddr addr, qemu_irq irq)
{
    CdjVeuState *s = g_new0(CdjVeuState, 1);

    s->name = g_strdup(name);
    s->irq = irq;
    s->exit.notify = cdj_veu_summary;
    qemu_add_exit_notifier(&s->exit);
    vmstate_register_any(NULL, &vmstate_cdj_veu, s);
    memory_region_init_io(&s->iomem, NULL, &cdj_veu_ops, s, name,
                          CDJ_VEU_SIZE);
    /* MAIN reaches the block through P4, where the access keeps its 0xFE.. address;
     * the physical alias is mapped too, as cdj_unimp() does. */
    memory_region_add_subregion_overlap(sysmem, addr, &s->iomem, 1);
    memory_region_init_alias(&s->alias, NULL, name, &s->iomem, 0, CDJ_VEU_SIZE);
    memory_region_add_subregion_overlap(sysmem, A7ADDR(addr), &s->alias, 1);
}

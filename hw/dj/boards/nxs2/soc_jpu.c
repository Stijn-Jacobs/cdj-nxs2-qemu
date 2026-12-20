/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj.h"
#include "system/address-spaces.h"
#include "jpu_codec.h"

/* ---------------------------------------------------------------------------
 * SH7724 JPEG processing unit, decode direction (manual section 37), at
 * 0xFE980000.
 *
 * MAIN decodes cover art through it: the JPEG sits in RAM, the driver points
 * JIFDSA1 at it, starts the core with JCCMD.JSRT and waits for two
 * interrupts. INS3 says the size and sampling can be read (the core then
 * stops, JCRST = 1) and INS10 says the Y and Cb,Cr planes have been written.
 * The decode runs to completion inside the register write that starts it.
 *
 * Not modelled: encoding, reload mode, line buffer mode, the encoder tables
 * and the data count registers.
 */
#define CDJ_JPU_SIZE        0x100

#define JPU_JCMOD           0x00
#define JPU_JCCMD           0x04
#define JPU_JCVSZU          0x1C    /* size, high byte then low byte */
#define JPU_JCVSZD          0x20
#define JPU_JCHSZU          0x24
#define JPU_JCHSZD          0x28
#define JPU_JINTE           0x38
#define JPU_JINTS           0x3C
#define JPU_JCDERR          0x40
#define JPU_JCRST           0x44
#define JPU_JIFECNT         0x70
#define JPU_JIFDCNT         0xA0
#define JPU_JIFDSA1         0xA4
#define JPU_JIFDDMW         0xB0
#define JPU_JIFDDVSZ        0xB4
#define JPU_JIFDDHSZ        0xB8
#define JPU_JIFDDYA1        0xBC
#define JPU_JIFDDCA1        0xC0

#define JCMOD_DSP           0x08
#define JCMOD_REDU          0x07
#define JCCMD_JSRT          0x01
#define JCCMD_JRST          0x02
#define JCCMD_BRST          0x80
#define JCCMD_SRST          0x1000
#define JINT_3              0x008   /* size and sampling readable */
#define JINT_5              0x020   /* coded data error */
#define JINT_6              0x040
#define JINT_10             0x400   /* all data transferred */
#define JCDERR_DEFAULT      0xA

/* The first read covers any cover-art file; the buffer doubles until the EOI
 * is in it. */
#define JPU_STREAM_START    0x10000
#define JPU_STREAM_MAX      (8 * MiB)

typedef struct CdjJpuState {
    MemoryRegion iomem, alias;
    const char *name;
    qemu_irq irq;
    uint32_t reg[CDJ_JPU_SIZE / 4];
    bool suspended;                 /* stopped at INS3 until JCCMD.JRST */
    uint8_t *stream;
    JpuImage img;
    unsigned decodes, errors, logged;
    Notifier exit;
} CdjJpuState;

static void cdj_jpu_update(CdjJpuState *s)
{
    uint32_t ints = s->reg[JPU_JINTS >> 2];

    /* The error sources stop the core and interrupt whether or not the
     * driver enabled them; it only arms INT3 and INT10. */
    qemu_set_irq(s->irq, (ints & (s->reg[JPU_JINTE >> 2] | JINT_5 | JINT_6)) != 0);
}

static void cdj_jpu_release(CdjJpuState *s)
{
    jpu_free(&s->img);
    g_free(s->stream);
    s->stream = NULL;
}

static void cdj_jpu_fail(CdjJpuState *s, int err)
{
    s->reg[JPU_JCDERR >> 2] = err;
    s->reg[JPU_JINTS >> 2] |= JINT_5;
    s->suspended = false;
    s->errors++;
    info_report("%s: decode failed, JCDERR %#x", s->name, err);
    cdj_jpu_release(s);
    cdj_jpu_update(s);
}

/* The coded data is read through JIFECNT.SWAP; 3 puts the bytes back in file
 * order on this little-endian bus. */
static void cdj_jpu_unswap(uint8_t *buf, size_t len, unsigned swap)
{
    size_t i;
    unsigned j;

    for (i = 0; i < len; i += 4) {
        uint8_t raw[4];

        memcpy(raw, buf + i, 4);
        for (j = 0; j < 4; j++) {
            buf[i + j] = raw[(3 - j) ^ swap];
        }
    }
}

/* One plane row to memory, a longword at a time as the JPU writes it:
 * JIFDCNT.SWAP picks which pixel lands in which byte of the longword. */
static void cdj_jpu_put_row(hwaddr dst, const uint8_t *row, unsigned n,
                            unsigned swap)
{
    uint8_t out[4096];
    unsigned i;

    n = MIN(n, sizeof(out));
    for (i = 0; i < n; i++) {
        out[i] = row[(i & ~3u) + ((3 - (i & 3)) ^ swap)];
    }
    address_space_write(&address_space_memory, A7ADDR(dst), MEMTXATTRS_UNSPECIFIED, out, n);
}

static void cdj_jpu_store(CdjJpuState *s)
{
    const JpuImage *img = &s->img;
    uint32_t cnt = s->reg[JPU_JIFDCNT >> 2];
    unsigned swap = cnt >> 1 & 3;
    unsigned mem_width = s->reg[JPU_JIFDDMW >> 2] ? s->reg[JPU_JIFDDMW >> 2]
                                                   : img->width;
    hwaddr ya = s->reg[JPU_JIFDDYA1 >> 2], ca = s->reg[JPU_JIFDDCA1 >> 2];
    unsigned y_bytes = MIN(ROUND_UP(img->width, 4), img->y_stride);
    unsigned c_bytes = MIN(ROUND_UP(img->chroma_w * 2, 4), img->c_stride);
    unsigned r;

    for (r = 0; r < img->height; r++) {
        cdj_jpu_put_row(ya + (hwaddr)r * mem_width, img->y + r * img->y_stride,
                        y_bytes, swap);
    }
    for (r = 0; r < img->chroma_h; r++) {
        cdj_jpu_put_row(ca + (hwaddr)r * mem_width, img->cbcr + r * img->c_stride,
                        c_bytes, swap);
    }
}

static void cdj_jpu_finish(CdjJpuState *s)
{
    int err = jpu_decode(&s->img);

    if (err) {
        cdj_jpu_fail(s, err);
        return;
    }
    cdj_jpu_store(s);
    s->reg[JPU_JCDERR >> 2] = 0;
    s->reg[JPU_JINTS >> 2] |= JINT_10;
    s->decodes++;
    cdj_jpu_release(s);
    cdj_jpu_update(s);
}

/* Read the file and parse its headers. Returns a JCDERR code. */
static int cdj_jpu_load(CdjJpuState *s)
{
    hwaddr src = s->reg[JPU_JIFDSA1 >> 2];
    unsigned swap = s->reg[JPU_JIFECNT >> 2] >> 4 & 3;
    size_t len = JPU_STREAM_START, end;

    cdj_jpu_release(s);
    for (;;) {
        s->stream = g_realloc(s->stream, len);
        address_space_read(&address_space_memory, A7ADDR(src), MEMTXATTRS_UNSPECIFIED, s->stream, len);
        cdj_jpu_unswap(s->stream, len, swap);
        end = jpu_stream_end(s->stream, len);
        if (end || len >= JPU_STREAM_MAX) {
            break;
        }
        len *= 2;
    }
    return jpu_parse(&s->img, s->stream, end ? end : len);
}

static void cdj_jpu_start(CdjJpuState *s)
{
    int err;

    if (!(s->reg[JPU_JCMOD >> 2] & JCMOD_DSP)) {
        qemu_log_mask(LOG_UNIMP, "%s: encoding is not modelled\n", s->name);
        return;
    }
    s->reg[JPU_JCDERR >> 2] = JCDERR_DEFAULT;
    err = cdj_jpu_load(s);
    if (err) {
        cdj_jpu_fail(s, err);
        return;
    }
    if (s->logged++ < 4) {
        info_report("%s: %ux%u redu %u from %#x -> Y %#x C %#x width %u",
                    s->name, s->img.width, s->img.height, s->img.redu,
                    s->reg[JPU_JIFDSA1 >> 2], s->reg[JPU_JIFDDYA1 >> 2],
                    s->reg[JPU_JIFDDCA1 >> 2], s->reg[JPU_JIFDDMW >> 2]);
    }
    s->reg[JPU_JCMOD >> 2] = (s->reg[JPU_JCMOD >> 2] & ~JCMOD_REDU) | s->img.redu;
    s->reg[JPU_JIFDDHSZ >> 2] = s->img.width;
    s->reg[JPU_JIFDDVSZ >> 2] = s->img.height;
    s->reg[JPU_JCHSZU >> 2] = s->img.width >> 8;
    s->reg[JPU_JCHSZD >> 2] = s->img.width & 0xFF;
    s->reg[JPU_JCVSZU >> 2] = s->img.height >> 8;
    s->reg[JPU_JCVSZD >> 2] = s->img.height & 0xFF;
    if (s->reg[JPU_JINTE >> 2] & JINT_3) {
        s->suspended = true;
        s->reg[JPU_JINTS >> 2] |= JINT_3;
        cdj_jpu_update(s);
    } else {
        cdj_jpu_finish(s);
    }
}

static void cdj_jpu_resume(CdjJpuState *s)
{
    if (!s->suspended) {
        return;
    }
    s->suspended = false;
    if (!s->img.st && cdj_jpu_load(s)) {
        cdj_jpu_fail(s, JPU_ERR_NO_SOS);
        return;
    }
    cdj_jpu_finish(s);
}

static void cdj_jpu_reset(CdjJpuState *s)
{
    s->suspended = false;
    s->reg[JPU_JINTS >> 2] = 0;
    s->reg[JPU_JCDERR >> 2] = JCDERR_DEFAULT;
    cdj_jpu_release(s);
    cdj_jpu_update(s);
}

static uint64_t cdj_jpu_read(void *opaque, hwaddr offset, unsigned size)
{
    CdjJpuState *s = opaque;

    if (offset == JPU_JCRST) {
        return s->suspended;
    }
    return s->reg[(offset & (CDJ_JPU_SIZE - 1)) >> 2];
}

static void cdj_jpu_write(void *opaque, hwaddr offset, uint64_t value,
                          unsigned size)
{
    CdjJpuState *s = opaque;
    unsigned idx = (offset & (CDJ_JPU_SIZE - 1)) >> 2;

    switch (offset) {
    case JPU_JCMOD:
        /* REDU is read-only while decoding */
        s->reg[idx] = (value & ~JCMOD_REDU) | (s->reg[idx] & JCMOD_REDU);
        break;
    case JPU_JCCMD:
        if (value & (JCCMD_BRST | JCCMD_SRST)) {
            cdj_jpu_reset(s);
        } else if (value & JCCMD_JRST) {
            cdj_jpu_resume(s);
        } else if (value & JCCMD_JSRT) {
            cdj_jpu_start(s);
        }
        break;
    case JPU_JINTS:
        /* Write 0 to clear a status bit, 1 leaves it */
        s->reg[idx] &= value;
        cdj_jpu_update(s);
        break;
    case JPU_JINTE:
        s->reg[idx] = value;
        cdj_jpu_update(s);
        break;
    default:
        s->reg[idx] = value;
        break;
    }
}

static const MemoryRegionOps cdj_jpu_ops = {
    .read = cdj_jpu_read,
    .write = cdj_jpu_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
};

static void cdj_jpu_summary(Notifier *n, void *opaque)
{
    CdjJpuState *s = container_of(n, CdjJpuState, exit);

    if (s->decodes || s->errors) {
        info_report("%s: %u decodes, %u failed", s->name, s->decodes, s->errors);
    }
}

static const VMStateDescription vmstate_cdj_jpu = {
    .name = "cdj-jpu",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(reg, CdjJpuState, CDJ_JPU_SIZE / 4),
        VMSTATE_BOOL(suspended, CdjJpuState),
        VMSTATE_END_OF_LIST()
    }
};

void cdj_jpu(MemoryRegion *sysmem, const char *name, hwaddr addr, qemu_irq irq)
{
    CdjJpuState *s = g_new0(CdjJpuState, 1);

    s->name = g_strdup(name);
    s->irq = irq;
    s->reg[JPU_JCDERR >> 2] = JCDERR_DEFAULT;
    s->exit.notify = cdj_jpu_summary;
    qemu_add_exit_notifier(&s->exit);
    vmstate_register_any(NULL, &vmstate_cdj_jpu, s);
    memory_region_init_io(&s->iomem, NULL, &cdj_jpu_ops, s, name,
                          CDJ_JPU_SIZE);
    /* MAIN reaches the block through P4, where the access keeps its 0xFE.. address;
     * the physical alias is mapped too, as cdj_unimp() does. */
    memory_region_add_subregion_overlap(sysmem, addr, &s->iomem, 1);
    memory_region_init_alias(&s->alias, NULL, name, &s->iomem, 0, CDJ_JPU_SIZE);
    memory_region_add_subregion_overlap(sysmem, A7ADDR(addr), &s->alias, 1);
}

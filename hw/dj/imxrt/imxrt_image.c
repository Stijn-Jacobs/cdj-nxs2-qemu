/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx boot images: S-record loading, the IVT and the DCD. See
 * imxrt_image.h.
 */
#include <string.h>

#include "imxrt_image.h"

static int hexval(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'A' && c <= 'F')
        return c - 'A' + 10;
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    return -1;
}

int imxrt_is_srec(const uint8_t *buf, size_t len)
{
    return len >= 4 && buf[0] == 'S' && buf[1] >= '0' && buf[1] <= '9' &&
           hexval(buf[2]) >= 0 && hexval(buf[3]) >= 0;
}

int imxrt_srec_load(const char *text, size_t len, uint32_t base,
                    uint8_t *flash, size_t size, uint32_t *hi)
{
    const char *p = text, *end = text + len;
    int records = 0;

    *hi = base;
    while (p < end) {
        const char *eol = memchr(p, '\n', end - p);
        const char *line = p;
        size_t n;
        uint8_t rec[260];
        unsigned count, sum = 0, alen;
        uint32_t addr = 0;

        if (!eol)
            eol = end;
        p = eol + 1;
        n = eol - line;
        while (n && (line[n - 1] == '\r' || line[n - 1] == ' '))
            n--;
        if (!n)
            continue;
        if (n < 4 || line[0] != 'S' || (n - 2) % 2)
            return -1;
        for (size_t i = 0; i < (n - 2) / 2; i++) {
            int h = hexval(line[2 + 2 * i]), l = hexval(line[3 + 2 * i]);
            if (h < 0 || l < 0 || i >= sizeof(rec))
                return -1;
            rec[i] = h << 4 | l;
        }
        count = rec[0];
        if (count + 1 != (n - 2) / 2)
            return -1;
        for (unsigned i = 0; i <= count; i++)
            sum += rec[i];
        if ((sum & 0xFF) != 0xFF)
            return -1;
        switch (line[1]) {
        case '1': alen = 2; break;
        case '2': alen = 3; break;
        case '3': alen = 4; break;
        case '0': case '5': case '6': case '7': case '8': case '9':
            continue;
        default:
            return -1;
        }
        if (count < alen + 1)
            return -1;
        for (unsigned i = 0; i < alen; i++)
            addr = addr << 8 | rec[1 + i];
        n = count - alen - 1;
        if (addr < base || addr - base > size || n > size - (addr - base))
            return -1;
        memcpy(flash + (addr - base), rec + 1 + alen, n);
        if (addr + n > *hi)
            *hi = addr + n;
        records++;
    }
    return records;
}

static uint32_t le32(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint32_t be32(const uint8_t *p)
{
    return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3];
}

static int ivt_at(const uint8_t *flash, size_t size, uint32_t base,
                  uint32_t off, imxrt_ivt *ivt)
{
    const uint8_t *h = flash + off;

    if (off + 32 > size || h[0] != IMXRT_IVT_TAG || h[1] != 0 || h[2] != 0x20 ||
        (h[3] & 0xF0) != 0x40)
        return -1;
    memset(ivt, 0, sizeof(*ivt));
    ivt->at = base + off;
    ivt->entry = le32(h + 4);
    ivt->dcd = le32(h + 12);
    ivt->boot_data = le32(h + 16);
    ivt->self = le32(h + 20);
    if (ivt->self != ivt->at)
        return -1;
    if (ivt->boot_data - base <= size - 12) {
        const uint8_t *b = flash + (ivt->boot_data - base);
        ivt->start = le32(b);
        ivt->length = le32(b + 4);
        ivt->plugin = le32(b + 8);
    }
    /* The plugin flag aside, the entry is a vector table: SP, then a Thumb
     * reset handler. */
    if (ivt->entry - base > size - 8)
        return -1;
    ivt->sp = le32(flash + (ivt->entry - base));
    ivt->pc = le32(flash + (ivt->entry - base) + 4);
    return (ivt->pc & 1) ? 0 : -1;
}

int imxrt_ivt_find(const uint8_t *flash, size_t size, uint32_t base,
                   uint32_t offset_hint, imxrt_ivt *ivt)
{
    static const uint32_t offsets[] = { 0x1000, 0x400 };

    if (offset_hint)
        return ivt_at(flash, size, base, offset_hint, ivt);
    for (size_t i = 0; i < sizeof(offsets) / sizeof(offsets[0]); i++)
        if (ivt_at(flash, size, base, offsets[i], ivt) == 0)
            return 0;
    return -1;
}

int imxrt_dcd_walk(const uint8_t *buf, size_t len,
                   int (*fn)(void *opaque, const imxrt_dcd_op *op),
                   void *opaque)
{
    size_t total, at = 4;
    int ops = 0;

    if (len < 4 || buf[0] != IMXRT_DCD_TAG || (buf[3] & 0xF0) != 0x40)
        return -1;
    total = buf[1] << 8 | buf[2];
    if (total < 4 || total > len)
        return -1;
    while (at < total) {
        const uint8_t *c = buf + at;
        size_t clen;
        unsigned flags, width;
        imxrt_dcd_op op;

        if (total - at < 4)
            return -1;
        clen = c[1] << 8 | c[2];
        flags = c[3];
        if (clen < 4 || clen > total - at)
            return -1;
        width = flags & 7;
        memset(&op, 0, sizeof(op));
        op.width = width;
        switch (c[0]) {
        case 0xCC:          /* write data: address/value pairs */
            if ((clen - 4) % 8 || (width != 1 && width != 2 && width != 4))
                return -1;
            op.kind = !(flags & 0x08) ? IMXRT_DCD_WRITE
                    : (flags & 0x10) ? IMXRT_DCD_SET : IMXRT_DCD_CLEAR;
            for (size_t i = 4; i < clen; i += 8) {
                op.addr = be32(c + i);
                op.value = be32(c + i + 4);
                ops++;
                if (fn(opaque, &op))
                    return ops;
            }
            break;
        case 0xCF:          /* check data: address, mask[, count] */
            if ((clen != 12 && clen != 16) ||
                (width != 1 && width != 2 && width != 4))
                return -1;
            op.kind = IMXRT_DCD_CHECK;
            op.any = !!(flags & 0x08);
            op.set = !!(flags & 0x10);
            op.addr = be32(c + 4);
            op.value = be32(c + 8);
            op.count = clen == 16 ? be32(c + 12) : 0;
            ops++;
            if (fn(opaque, &op))
                return ops;
            break;
        case 0xC0:          /* nop */
        case 0xB2:          /* unlock: only matters to HAB */
            break;
        default:
            return -1;
        }
        at += clen;
    }
    return ops;
}

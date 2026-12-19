/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 MTU2 at 0xFFFE4000 (manual section 16). Channel 2's counter is
 * modelled; the other channels' registers are storage.
 *
 *   +0x000 TCR_2  +0x001 TMDR_2 (MD 3:0, 4..7 phase counting)
 *   +0x006 TCNT_2 (16)  +0x008 TGRA_2  +0x00A TGRB_2
 *   +0x280 TSTR   bit2 CST2
 *
 * In phase counting mode TCNT_2 follows an encoder on TCLKC/TCLKD: the
 * chardev with id mtu2.2 carries the encoder's position, 8-byte records of
 * a little-endian int32 count and a uint32 that is ignored here (the step
 * time of the i.MX RT encoder's records, which this one shares), and
 * TCNT_2 moves by the change in count. The XDJ-XZ mixer sets TMDR_2 = 7
 * and TCNT_2 = 0x8000 (0x1C01257C) and reads the counter every scan as the
 * BROWSE encoder.
 */
#include "sh7269.h"
#include "chardev/char.h"

#define SH7269_MTU2_BASE    0xFFFE4000
#define MTU2_SIZE           0x300
#define MTU2_TMDR_2         0x001
#define MTU2_TCNT_2         0x006
#define MTU2_TSTR           0x280

#define ENC_RECORD          8

struct Sh7269Mtu2 {
    MemoryRegion iomem;
    uint8_t reg[MTU2_SIZE];
    CharFrontend enc;
    uint8_t record[ENC_RECORD];
    unsigned got;
    int32_t position;
};

static uint16_t mtu2_reg16(Sh7269Mtu2 *s, unsigned off)
{
    return s->reg[off] << 8 | s->reg[off + 1];
}

static void mtu2_count(Sh7269Mtu2 *s, int steps)
{
    uint16_t tcnt;

    if (!(s->reg[MTU2_TSTR] & 4) ||
        (s->reg[MTU2_TMDR_2] & 0xf) < 4) {
        return;
    }
    tcnt = mtu2_reg16(s, MTU2_TCNT_2) + steps;
    s->reg[MTU2_TCNT_2] = tcnt >> 8;
    s->reg[MTU2_TCNT_2 + 1] = tcnt;
}

static int enc_can_receive(void *opaque)
{
    Sh7269Mtu2 *s = opaque;

    return ENC_RECORD - s->got;
}

static void enc_receive(void *opaque, const uint8_t *buf, int size)
{
    Sh7269Mtu2 *s = opaque;
    int32_t position;

    memcpy(s->record + s->got, buf, size);
    s->got += size;
    if (s->got < ENC_RECORD) {
        return;
    }
    s->got = 0;
    position = ldl_le_p(s->record);
    mtu2_count(s, position - s->position);
    s->position = position;
}

static uint64_t mtu2_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Mtu2 *s = opaque;
    uint64_t v = 0;
    unsigned i;

    for (i = 0; i < size && off + i < MTU2_SIZE; i++) {
        v = v << 8 | s->reg[off + i];
    }
    return v;
}

static void mtu2_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Mtu2 *s = opaque;
    unsigned i;

    for (i = 0; i < size && off + i < MTU2_SIZE; i++) {
        s->reg[off + i] = val >> (8 * (size - 1 - i));
    }
}

static const MemoryRegionOps mtu2_ops = {
    .read = mtu2_read,
    .write = mtu2_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_mtu2 = {
    .name = "sh7269-mtu2",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Mtu2, MTU2_SIZE),
        VMSTATE_INT32(position, Sh7269Mtu2),
        VMSTATE_END_OF_LIST()
    }
};

Sh7269Mtu2 *sh7269_mtu2_init(MemoryRegion *sysmem)
{
    Sh7269Mtu2 *s = g_new0(Sh7269Mtu2, 1);

    vmstate_register_any(NULL, &vmstate_mtu2, s);
    memory_region_init_io(&s->iomem, NULL, &mtu2_ops, s, "sh7269.mtu2",
                          MTU2_SIZE);
    memory_region_add_subregion(sysmem, SH7269_MTU2_BASE, &s->iomem);
    if (qemu_chr_find("mtu2.2")) {
        qemu_chr_fe_init(&s->enc, qemu_chr_find("mtu2.2"), &error_fatal);
        qemu_chr_fe_set_handlers(&s->enc, enc_can_receive, enc_receive,
                                 NULL, NULL, s, NULL, true);
    }
    return s;
}

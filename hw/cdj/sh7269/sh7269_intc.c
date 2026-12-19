/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 INTC at 0xFFFE0800. The registers are storage, so read-modify-writes
 * read back (IBNR at +0x0E, IPR01..IPR05 at +0x18.., IPR06..IPR26 at +0x400
 * to +0x428); what the models need from it is the level each source's IPR
 * field gives it.
 */
#include "sh7269.h"

#define SH7269_INTC_BASE    0xFFFE0800
#define SH7269_INTC_SIZE    0x800
#define INTC_IPR06          0x400   /* 0xFFFE0C00, IPRn at +2 per register */

/*
 * Manual table 7.4: which IPR field holds each source's priority. A field
 * is (register, nibble) with nibble 3 in bits 15:12; vectors from first
 * through last share it.
 */
static const struct {
    uint16_t first, last;
    uint8_t ipr, nibble;
} intc_fields[] = {
    { 108, 111,  6, 3 }, { 112, 115,  6, 2 },   /* DEI0/HEI0, DEI1 */
    { 116, 119,  6, 1 }, { 120, 123,  6, 0 },   /* DEI2, DEI3 */
    { 124, 127,  7, 3 }, { 128, 131,  7, 2 },   /* DEI4, DEI5 */
    { 132, 135,  7, 1 }, { 136, 139,  7, 0 },   /* DEI6, DEI7 */
    { 140, 143,  8, 3 }, { 144, 147,  8, 2 },   /* DEI8, DEI9 */
    { 148, 151,  8, 1 }, { 152, 155,  8, 0 },   /* DEI10, DEI11 */
    { 156, 159,  9, 3 }, { 160, 163,  9, 2 },   /* DEI12, DEI13 */
    { 164, 167,  9, 1 }, { 168, 169,  9, 0 },   /* DEI14, DEI15 */
    { 170, 170, 10, 3 },                        /* USBI0 */
    { 188, 188, 12, 3 }, { 189, 189, 12, 2 },   /* CMI0, CMI1 */
    { 223, 223, 17, 3 },                        /* ADI */
    { 224, 226, 17, 2 }, { 227, 228, 17, 1 },   /* SSIF0, SSIF1 */
    { 229, 230, 17, 0 }, { 231, 232, 18, 3 },   /* SSIF2, SSIF3 */
    { 258, 261, 20, 3 }, { 262, 265, 20, 2 },   /* SCIF0, SCIF1 */
    { 266, 269, 20, 1 }, { 270, 273, 20, 0 },   /* SCIF2, SCIF3 */
    { 274, 277, 21, 3 }, { 278, 281, 21, 2 },   /* SCIF4, SCIF5 */
    { 282, 285, 21, 1 }, { 286, 289, 21, 0 },   /* SCIF6, SCIF7 */
    { 306, 308, 23, 3 }, { 309, 311, 23, 2 },   /* RSPI0, RSPI1 */
};

typedef struct {
    MemoryRegion iomem;
    uint8_t reg[SH7269_INTC_SIZE];
} Sh7269Intc;

static Sh7269Intc *intc;

uint8_t sh7269_intc_level(uint16_t vec)
{
    unsigned i;

    if (!intc) {
        return 0;
    }
    for (i = 0; i < ARRAY_SIZE(intc_fields); i++) {
        if (vec >= intc_fields[i].first && vec <= intc_fields[i].last) {
            unsigned off = INTC_IPR06 + (intc_fields[i].ipr - 6) * 2;
            uint16_t ipr = intc->reg[off] << 8 | intc->reg[off + 1];

            return (ipr >> (intc_fields[i].nibble * 4)) & 0xf;
        }
    }
    return 0;
}

static uint64_t intc_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Intc *s = opaque;
    uint64_t v = 0;
    unsigned i;

    for (i = 0; i < size; i++) {
        v = (v << 8) | s->reg[(off + i) & (SH7269_INTC_SIZE - 1)];
    }
    return v;
}

static void intc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Intc *s = opaque;
    unsigned i;

    for (i = 0; i < size; i++) {
        s->reg[(off + size - 1 - i) & (SH7269_INTC_SIZE - 1)] = val >> (8 * i);
    }
}

static const MemoryRegionOps intc_ops = {
    .read = intc_read,
    .write = intc_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_intc = {
    .name = "sh7269-intc",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Intc, SH7269_INTC_SIZE),
        VMSTATE_END_OF_LIST()
    }
};

void sh7269_intc_init(MemoryRegion *sysmem)
{
    Sh7269Intc *s = g_new0(Sh7269Intc, 1);

    intc = s;
    vmstate_register_any(NULL, &vmstate_intc, s);
    memory_region_init_io(&s->iomem, NULL, &intc_ops, s, "sh7269.intc",
                          SH7269_INTC_SIZE);
    /* priority 1: the CPG stub (0xFFFE0000 + 0x8000) covers this range */
    memory_region_add_subregion_overlap(sysmem, SH7269_INTC_BASE, &s->iomem, 1);
}

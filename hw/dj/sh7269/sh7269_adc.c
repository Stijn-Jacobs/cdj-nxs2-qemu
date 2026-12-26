/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 A/D converter at 0xE8005800 (manual section 41):
 *
 *   +0x00..+0x0E ADDRA..ADDRH  the result of AN0..AN7, 10 bits in 15:6
 *   +0x20 ADCSR  bit15 ADF, bit14 ADIE, bit13 ADST, mode and channels below
 *
 * Setting ADST runs one scan over the channels: ADST clears, ADF sets and,
 * with ADIE, ADI (vector 223) is raised. The XDJ-XZ mixer starts a scan
 * from its scan path (0xFFF82900) and its ADI handler (0xFFF82934) reads
 * the eight results. ADF is cleared by writing 0.
 *
 * How long a scan takes matters: the DJM-750MK2's handler starts the next one,
 * so it is the rate of its interrupts. CKS (8:6), MDS (5:3) and CH (2:0) set
 * it. The cycles a channel are the SH7264 manual's (24.3.2), which has the
 * same register; counted in P1 clocks they give 4.6 us at that program's
 * setting, by the converter's 4 us at the least. That clock is inferred.
 *
 * A pin's voltage is the last record on the chardev with id adc.<n> (AN<n>),
 * 2 bytes little-endian, 10-bit full scale; a pin without one reads 0.
 */
#include "sh7269.h"
#include "chardev/char.h"

#define SH7269_ADC_BASE     0xE8005800
#define SH7269_ADI_VECTOR   223
#define ADCSR_ADF           0x8000
#define ADCSR_ADIE          0x4000
#define ADCSR_ADST          0x2000
#define ADC_CLOCK_HZ        (2 * SH7269_P0_HZ)

typedef struct {
    CharFrontend chr;
    Sh7269Adc *adc;
    unsigned an;
    uint8_t record[2];
    unsigned got;
} AdcInput;

struct Sh7269Adc {
    MemoryRegion iomem;
    QEMUTimer *done;
    uint16_t addr[8];
    uint16_t in[8];             /* the pin levels, 10 bits */
    uint16_t adcsr;
};

static void adc_done(void *opaque)
{
    Sh7269Adc *s = opaque;
    unsigned i;

    for (i = 0; i < 8; i++) {
        s->addr[i] = s->in[i] << 6;
    }
    s->adcsr = (s->adcsr & ~ADCSR_ADST) | ADCSR_ADF;
    if (s->adcsr & ADCSR_ADIE) {
        sh7269_irq_raise_ipr(SH7269_ADI_VECTOR);
    }
}

static int64_t adc_scan_ns(uint16_t adcsr)
{
    static const uint16_t cycles[8] = { 212, 276, 308, 340, 404, 548, 548, 548 };
    unsigned channels = 1;

    if (adcsr & 0x20) {         /* multi and scan: to channel CH, from 0 or 4 */
        channels += adcsr & (adcsr & 8 ? 7 : 3);
    }
    return cycles[adcsr >> 6 & 7] * channels * 1000000000LL / ADC_CLOCK_HZ;
}

static uint64_t adc_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Adc *s = opaque;

    if (off < 0x10) {
        return s->addr[off / 2];
    }
    return off == 0x20 ? s->adcsr : 0;
}

static void adc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Adc *s = opaque;

    if (off != 0x20) {
        return;
    }
    if (!(val & ADCSR_ADF) && (s->adcsr & ADCSR_ADF)) {
        sh7269_irq_ack(SH7269_ADI_VECTOR);
    }
    s->adcsr = (s->adcsr & val & ADCSR_ADF) | (val & ~ADCSR_ADF);
    if (s->adcsr & ADCSR_ADST && !timer_pending(s->done)) {
        timer_mod(s->done, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + adc_scan_ns(s->adcsr));
    }
}

static const MemoryRegionOps adc_ops = {
    .read = adc_read,
    .write = adc_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 2, .max_access_size = 2 },
};

static const VMStateDescription vmstate_adc = {
    .name = "sh7269-adc",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(done, Sh7269Adc),
        VMSTATE_UINT16_ARRAY(addr, Sh7269Adc, 8),
        VMSTATE_UINT16_ARRAY(in, Sh7269Adc, 8),
        VMSTATE_UINT16(adcsr, Sh7269Adc),
        VMSTATE_END_OF_LIST()
    }
};

static int input_can_receive(void *opaque)
{
    AdcInput *in = opaque;

    return sizeof(in->record) - in->got;
}

static void input_receive(void *opaque, const uint8_t *buf, int size)
{
    AdcInput *in = opaque;

    memcpy(in->record + in->got, buf, size);
    in->got += size;
    if (in->got == sizeof(in->record)) {
        in->adc->in[in->an] = lduw_le_p(in->record) & 0x3ff;
        in->got = 0;
    }
}

Sh7269Adc *sh7269_adc_init(MemoryRegion *sysmem)
{
    Sh7269Adc *s = g_new0(Sh7269Adc, 1);

    s->done = timer_new_ns(QEMU_CLOCK_VIRTUAL, adc_done, s);
    vmstate_register_any(NULL, &vmstate_adc, s);
    memory_region_init_io(&s->iomem, NULL, &adc_ops, s, "sh7269.adc", 0x40);
    memory_region_add_subregion(sysmem, SH7269_ADC_BASE, &s->iomem);
    for (unsigned an = 0; an < 8; an++) {
        g_autofree char *id = g_strdup_printf("adc.%u", an);
        Chardev *chr = qemu_chr_find(id);
        AdcInput *in;

        if (!chr) {
            continue;
        }
        in = g_new0(AdcInput, 1);
        in->adc = s;
        in->an = an;
        qemu_chr_fe_init(&in->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&in->chr, input_can_receive, input_receive,
                                 NULL, NULL, in, NULL, true);
    }
    return s;
}

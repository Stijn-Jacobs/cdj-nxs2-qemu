/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx ADC1 and ADC2 under the ADC external trigger controller
 * (ADC_ETC). Modelled: a trigger chain started by software (TRIGn_CTRL
 * SW_TRIG), each of its segments converting the channel it names at once
 * into the chain's results and raising the DONE interrupt it asks for;
 * triggers 0-3 drive ADC1, 4-7 ADC2. CTRL's TRIG_ENABLE gates the hardware
 * triggers only: firmware that sets the block up once per trigger leaves the
 * bit of the last one alone there and starts them all. A conversion started
 * from the ADC's own HC registers, the hardware triggers and the touch
 * screen's are not.
 *
 * An input's voltage is the last record on the chardev with id
 * adc<n>.<channel>, 2 bytes little-endian, 12-bit full scale; an input
 * without one reads 0.
 */
#include "qemu/osdep.h"
#include "chardev/char.h"
#include "chardev/char-fe.h"
#include "hw/core/irq.h"
#include "hw/core/sysbus.h"
#include "qapi/error.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtAdc, IMXRT_ADC)

#define NCHANNELS 16
#define NTRIGGERS 8

enum {
    DONE0_1_IRQ = 0x04, DONE2_ERR_IRQ = 0x08, TRIG = 0x10, TRIG_SIZE = 0x28,
    T_CTRL = 0x00, T_CHAIN = 0x08, T_RESULT = 0x18, ETC_REGS = 0x150,
};

#define TCTRL_SW_TRIG (1u << 0)
#define ADC_REGS      0x5C
#define ADC_CFG       0x44

typedef struct AdcInput {
    CharFrontend chr;
    uint16_t level;
    uint8_t record[2];
    unsigned got;
} AdcInput;

struct ImxrtAdc {
    SysBusDevice parent_obj;
    MemoryRegion etc_mr, adc_mr[2];
    qemu_irq irq[3];
    uint32_t etc[ETC_REGS / 4], adc[2][ADC_REGS / 4];
    AdcInput *input[2][NCHANNELS];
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
        in->level = lduw_le_p(in->record) & 0xFFF;
        in->got = 0;
    }
}

static void adc_update(ImxrtAdc *s)
{
    uint32_t done01 = s->etc[DONE0_1_IRQ / 4], done2 = s->etc[DONE2_ERR_IRQ / 4];

    qemu_set_irq(s->irq[0], !!(done01 & 0xFF));
    qemu_set_irq(s->irq[1], !!(done01 & 0xFF0000));
    qemu_set_irq(s->irq[2], !!(done2 & 0xFF));
}

/* A reading in the resolution of CFG.MODE: 8, 10 or 12 bits. */
static uint32_t adc_convert(ImxrtAdc *s, int adc, int channel)
{
    AdcInput *in = s->input[adc][channel];
    unsigned mode = extract32(s->adc[adc][ADC_CFG / 4], 2, 2);

    return in ? in->level >> (4 - 2 * MIN(mode, 2)) : 0;
}

static void etc_run_chain(ImxrtAdc *s, int trig)
{
    uint32_t *t = &s->etc[(TRIG + trig * TRIG_SIZE) / 4];
    unsigned last = extract32(t[T_CTRL / 4], 8, 3);

    for (unsigned seg = 0; seg <= last; seg++) {
        unsigned shift = seg % 2 * 16;
        uint32_t chain = t[T_CHAIN / 4 + seg / 2] >> shift;
        uint32_t *result = &t[T_RESULT / 4 + seg / 2];

        *result = deposit32(*result, shift, 12, adc_convert(s, trig / 4, chain & 0xF));
        switch (extract32(chain, 13, 2)) {
        case 1: s->etc[DONE0_1_IRQ / 4] |= 1u << trig; break;
        case 2: s->etc[DONE0_1_IRQ / 4] |= 0x10000u << trig; break;
        case 3: s->etc[DONE2_ERR_IRQ / 4] |= 1u << trig; break;
        }
    }
    adc_update(s);
}

static uint64_t etc_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtAdc *s = opaque;

    return off < ETC_REGS ? s->etc[off / 4] : 0;
}

static void etc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtAdc *s = opaque;

    if (off >= ETC_REGS)
        return;
    if (off == DONE0_1_IRQ || off == DONE2_ERR_IRQ) {
        s->etc[off / 4] &= ~val;
        adc_update(s);
        return;
    }
    if (off >= TRIG && (off - TRIG) % TRIG_SIZE == T_CTRL) {
        int trig = (off - TRIG) / TRIG_SIZE;

        s->etc[off / 4] = val & ~TCTRL_SW_TRIG;
        if (val & TCTRL_SW_TRIG)
            etc_run_chain(s, trig);
        return;
    }
    s->etc[off / 4] = val;
}

static uint64_t adc_read(void *opaque, hwaddr off, unsigned size)
{
    uint32_t *regs = opaque;

    return off < ADC_REGS ? regs[off / 4] : 0;
}

static void adc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    uint32_t *regs = opaque;

    if (off < ADC_REGS)
        regs[off / 4] = val;
}

static const MemoryRegionOps etc_ops = {
    .read = etc_read,
    .write = etc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

static const MemoryRegionOps adc_ops = {
    .read = adc_read,
    .write = adc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

static void adc_reset(DeviceState *dev)
{
    ImxrtAdc *s = IMXRT_ADC(dev);

    memset(s->etc, 0, sizeof(s->etc));
    memset(s->adc, 0, sizeof(s->adc));
    adc_update(s);
}

static void adc_realize(DeviceState *dev, Error **errp)
{
    ImxrtAdc *s = IMXRT_ADC(dev);

    for (int i = 0; i < 2 * NCHANNELS; i++) {
        g_autofree char *id = g_strdup_printf("adc%d.%d", i / NCHANNELS + 1, i % NCHANNELS);
        Chardev *chr = qemu_chr_find(id);
        AdcInput *in;

        if (!chr)
            continue;
        in = s->input[i / NCHANNELS][i % NCHANNELS] = g_new0(AdcInput, 1);
        qemu_chr_fe_init(&in->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&in->chr, input_can_receive, input_receive, NULL, NULL, in, NULL, true);
    }
}

static void adc_init(Object *obj)
{
    ImxrtAdc *s = IMXRT_ADC(obj);
    SysBusDevice *sbd = SYS_BUS_DEVICE(obj);

    memory_region_init_io(&s->etc_mr, obj, &etc_ops, s, "imxrt.adc-etc", 0x4000);
    sysbus_init_mmio(sbd, &s->etc_mr);
    for (int i = 0; i < 2; i++) {
        memory_region_init_io(&s->adc_mr[i], obj, &adc_ops, s->adc[i], "imxrt.adc", 0x4000);
        sysbus_init_mmio(sbd, &s->adc_mr[i]);
    }
    for (int i = 0; i < 3; i++)
        sysbus_init_irq(sbd, &s->irq[i]);
}

static void adc_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = adc_realize;
    device_class_set_legacy_reset(dc, adc_reset);
}

static const TypeInfo adc_info = {
    .name = TYPE_IMXRT_ADC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtAdc),
    .instance_init = adc_init,
    .class_init = adc_class_init,
};

static void adc_register_types(void)
{
    type_register_static(&adc_info);
}

type_init(adc_register_types)

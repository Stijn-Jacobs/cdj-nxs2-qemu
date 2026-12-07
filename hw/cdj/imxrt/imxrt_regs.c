/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx plain register blocks and the unmodelled rest of the
 * peripheral space. See imxrt.h.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "imxrt.h"

struct ImxrtRegs {
    MemoryRegion mr;
    uint32_t *regs;
    uint32_t size;
    bool sct;
    const ImxrtRegRule *rules;
};

static uint64_t regs_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtRegs *r = opaque;
    uint32_t v;

    if (r->sct)
        off &= ~0xFull;
    v = r->regs[off >> 2];
    for (const ImxrtRegRule *ru = r->rules; ru && ru->ones | ru->zeros; ru++)
        if (ru->off == off)
            v = (v | ru->ones) & ~ru->zeros;
    return v;
}

static void regs_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtRegs *r = opaque;
    uint32_t *reg;

    if (!r->sct) {
        r->regs[off >> 2] = val;
        return;
    }
    reg = &r->regs[(off & ~0xFull) >> 2];
    switch (off & 0xC) {
    case 0x0: *reg = val; break;
    case 0x4: *reg |= val; break;
    case 0x8: *reg &= ~val; break;
    case 0xC: *reg ^= val; break;
    }
}

static const MemoryRegionOps regs_ops = {
    .read = regs_read,
    .write = regs_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

ImxrtRegs *imxrt_regs_new(MemoryRegion *parent, hwaddr base, uint32_t size,
                          const char *name, bool sct,
                          const ImxrtRegRule *rules, const ImxrtRegInit *init)
{
    ImxrtRegs *r = g_new0(ImxrtRegs, 1);

    r->regs = g_new0(uint32_t, size / 4);
    r->size = size;
    r->sct = sct;
    r->rules = rules;
    for (; init && init->off | init->value; init++)
        r->regs[init->off >> 2] = init->value;
    memory_region_init_io(&r->mr, NULL, &regs_ops, r, name, size);
    memory_region_add_subregion(parent, base, &r->mr);
    return r;
}

uint32_t imxrt_regs_get(ImxrtRegs *r, hwaddr off)
{
    return r->regs[off >> 2];
}

/* AIPS peripheral bases of the RT1050/RT1060 memory maps, for the log. */
static const struct {
    uint32_t base;
    const char *name;
} periph_names[] = {
    { 0x40080000, "DCDC" },       { 0x40084000, "PIT" },
    { 0x40094000, "ACMP" },       { 0x400A4000, "IOMUXC_SNVS_GPR" },
    { 0x400A8000, "IOMUXC_SNVS" }, { 0x400AC000, "IOMUXC_GPR" },
    { 0x400B0000, "FLEXRAM" },    { 0x400B4000, "EWM" },
    { 0x400B8000, "WDOG1" },      { 0x400BC000, "RTWDOG" },
    { 0x400C0000, "GPIO5" },      { 0x400C4000, "ADC1" },
    { 0x400C8000, "ADC2" },       { 0x400CC000, "TRNG" },
    { 0x400D0000, "WDOG2" },      { 0x400D4000, "SNVS" },
    { 0x400D8000, "CCM_ANALOG" }, { 0x400D9000, "USBPHY1" },
    { 0x400DA000, "USBPHY2" },    { 0x400E8000, "DMA0" },
    { 0x400EC000, "DMAMUX" },     { 0x400F4000, "GPC" },
    { 0x400F8000, "SRC" },        { 0x400FC000, "CCM" },
    { 0x40184000, "LPUART1" },    { 0x40188000, "LPUART2" },
    { 0x4018C000, "LPUART3" },    { 0x40190000, "LPUART4" },
    { 0x40194000, "LPUART5" },    { 0x40198000, "LPUART6" },
    { 0x4019C000, "LPUART7" },    { 0x401A0000, "LPUART8" },
    { 0x401AC000, "FLEXIO1" },    { 0x401B0000, "FLEXIO2" },
    { 0x401B8000, "GPIO1" },      { 0x401BC000, "GPIO2" },
    { 0x401C0000, "GPIO3" },      { 0x401C4000, "GPIO4" },
    { 0x401D0000, "CAN1" },       { 0x401D4000, "CAN2" },
    { 0x401DC000, "TMR1" },       { 0x401E0000, "TMR2" },
    { 0x401E4000, "TMR3" },       { 0x401E8000, "TMR4" },
    { 0x401EC000, "GPT1" },       { 0x401F0000, "GPT2" },
    { 0x401F4000, "OCOTP" },      { 0x401F8000, "IOMUXC" },
    { 0x401FC000, "KPP" },        { 0x402A4000, "FLEXSPI2" },
    { 0x402A8000, "FLEXSPI" },    { 0x402B4000, "PXP" },
    { 0x402B8000, "LCDIF" },      { 0x402BC000, "CSI" },
    { 0x402C0000, "USDHC1" },     { 0x402C4000, "USDHC2" },
    { 0x402D8000, "ENET" },       { 0x402E0000, "USB/USBNC" },
    { 0x402F0000, "SEMC" },       { 0x402FC000, "DCP" },
    { 0x40380000, "SPDIF" },      { 0x40384000, "SAI1" },
    { 0x40388000, "SAI2" },       { 0x4038C000, "SAI3" },
    { 0x40394000, "LPSPI1" },     { 0x40398000, "LPSPI2" },
    { 0x4039C000, "LPSPI3" },     { 0x403A0000, "LPSPI4" },
    { 0x403B0000, "ADC_ETC" },    { 0x403B4000, "AOI1" },
    { 0x403BC000, "XBAR1" },      { 0x403C0000, "XBAR2" },
    { 0x403C4000, "XBAR3" },      { 0x403C8000, "ENC1" },
    { 0x403CC000, "ENC2" },       { 0x403D0000, "ENC3" },
    { 0x403D4000, "ENC4" },       { 0x403DC000, "PWM1" },
    { 0x403E0000, "PWM2" },       { 0x403E4000, "PWM3" },
    { 0x403E8000, "PWM4" },       { 0x403EC000, "BEE" },
    { 0x403F0000, "LPI2C1" },     { 0x403F4000, "LPI2C2" },
    { 0x403F8000, "LPI2C3" },     { 0x403FC000, "LPI2C4" },
};

const char *imxrt_periph_name(hwaddr addr)
{
    for (size_t i = 0; i < ARRAY_SIZE(periph_names); i++)
        if ((addr & ~0x3FFFull) == periph_names[i].base)
            return periph_names[i].name;
    return "?";
}

typedef struct Unmodelled {
    MemoryRegion mr;
    hwaddr base;
    uint32_t *regs;
    GHashTable *seen;
} Unmodelled;

static void unmodelled_note(Unmodelled *u, hwaddr off, const char *what,
                            uint64_t val)
{
    hwaddr addr = u->base + off;

    if (g_hash_table_add(u->seen, GUINT_TO_POINTER(addr | (*what == 'w'))))
        qemu_log_mask(LOG_UNIMP, "imxrt: unmodelled %s %s+0x%03x (0x%08x) "
                      "0x%08x\n", what, imxrt_periph_name(addr),
                      (unsigned)(addr & 0x3FFF), (unsigned)addr, (unsigned)val);
}

static uint64_t unmodelled_read(void *opaque, hwaddr off, unsigned size)
{
    Unmodelled *u = opaque;
    uint32_t v = u->regs[off >> 2];

    unmodelled_note(u, off, "read", v);
    return v;
}

static void unmodelled_write(void *opaque, hwaddr off, uint64_t val,
                             unsigned size)
{
    Unmodelled *u = opaque;

    unmodelled_note(u, off, "write", val);
    u->regs[off >> 2] = val;
}

static const MemoryRegionOps unmodelled_ops = {
    .read = unmodelled_read,
    .write = unmodelled_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

void imxrt_unmodelled_new(MemoryRegion *parent, hwaddr base, uint64_t size)
{
    Unmodelled *u = g_new0(Unmodelled, 1);

    u->base = base;
    u->regs = g_new0(uint32_t, size / 4);
    u->seen = g_hash_table_new(NULL, NULL);
    memory_region_init_io(&u->mr, NULL, &unmodelled_ops, u, "imxrt.unmodelled",
                          size);
    memory_region_add_subregion_overlap(parent, base, &u->mr, -1000);
}

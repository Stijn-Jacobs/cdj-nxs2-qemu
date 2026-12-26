/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A register-file stand-in for an unmodelled AM335x peripheral. */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/error-report.h"
#include "hw/core/cpu.h"
#include "hw/core/qdev-properties.h"
#include "system/memory.h"
#include "am335x_stub.h"

static void stub_touch(Am335xStub *s, hwaddr addr, bool write, uint64_t val)
{
    if (!s->page_seen[addr >> 12]) {
        uint64_t pc = current_cpu ?
            CPU_GET_CLASS(current_cpu)->get_pc(current_cpu) : 0;

        s->page_seen[addr >> 12] = true;
        info_report("%s: stubbed page 0x%08" PRIx64 " first %s 0x%" PRIx64
                    " at 0x%08" PRIx64 ", pc 0x%08" PRIx64,
                    s->name, (uint64_t)(s->base + (addr & ~0xfffull)),
                    write ? "write of" : "read at", write ? val : s->base + addr,
                    (uint64_t)(s->base + addr), pc);
    }
}

static uint64_t stub_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xStub *s = opaque;
    uint32_t v = s->regs[addr / 4];

    stub_touch(s, addr, false, 0);

    for (int i = 0; i < s->nquirks; i++) {
        if (s->quirks[i].kind == STUB_READ_SET &&
            s->quirks[i].offset == (addr & ~3)) {
            v |= s->quirks[i].bits;
        }
    }
    return v;
}

static void stub_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xStub *s = opaque;

    stub_touch(s, addr, true, val);
    for (int i = 0; i < s->nquirks; i++) {
        if (s->quirks[i].kind == STUB_WRITE_CLEAR &&
            s->quirks[i].offset == (addr & ~3)) {
            val &= ~s->quirks[i].bits;
        }
    }
    s->regs[addr / 4] = val;
}

static const MemoryRegionOps stub_ops = {
    .read = stub_read,
    .write = stub_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void stub_realize(DeviceState *dev, Error **errp)
{
    Am335xStub *s = AM335X_STUB(dev);

    s->regs = g_new0(uint32_t, s->size / 4);
    s->page_seen = g_new0(bool, DIV_ROUND_UP(s->size, 4096));
    memory_region_init_io(&s->iomem, OBJECT(s), &stub_ops, s,
                          TYPE_AM335X_STUB, s->size);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
}

static const Property stub_props[] = {
    DEFINE_PROP_UINT64("size", Am335xStub, size, 0x1000),
};

static void stub_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = stub_realize;
    device_class_set_props(dc, stub_props);
}

static const TypeInfo stub_info = {
    .name = TYPE_AM335X_STUB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xStub),
    .class_init = stub_class_init,
};

Am335xStub *am335x_stub_new(MemoryRegion *sys, const char *name, hwaddr base,
                            uint64_t size, const Am335xStubQuirk *quirks,
                            int nquirks)
{
    DeviceState *dev = qdev_new(TYPE_AM335X_STUB);
    Am335xStub *s = AM335X_STUB(dev);

    qdev_prop_set_uint64(dev, "size", size);
    s->name = name;
    s->base = base;
    s->quirks = quirks;
    s->nquirks = nquirks;
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    memory_region_add_subregion(sys, base,
                                sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0));
    return s;
}

static void stub_register_types(void)
{
    type_register_static(&stub_info);
}

type_init(stub_register_types)

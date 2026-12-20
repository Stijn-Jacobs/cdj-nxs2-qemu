/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Catch-all for address space no device models. The board maps it below
 * every real device, so only what nothing else answers lands here. Each page
 * is reported once, with the first access's kind, address and PC, to stderr.
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "hw/core/cpu.h"
#include "hw/core/qdev-properties.h"
#include "cdj_mmio_trace.h"

static void trace_page(CdjMmioTrace *s, hwaddr off, bool write, uint64_t val)
{
    uint64_t addr = s->base + off;
    uint64_t page = addr >> s->page_shift;
    uint64_t pc = 0;

    if (g_hash_table_contains(s->seen, &page)) {
        return;
    }
    if (current_cpu) {
        pc = CPU_GET_CLASS(current_cpu)->get_pc(current_cpu);
    }
    g_hash_table_add(s->seen, g_memdup2(&page, sizeof(page)));
    s->pages++;
    info_report("%s: unmapped page #%u 0x%08" PRIx64 " first %s 0x%" PRIx64
                " at 0x%08" PRIx64 ", pc 0x%08" PRIx64,
                s->name, s->pages, page << s->page_shift,
                write ? "write of" : "read at", write ? val : addr, addr, pc);
}

static uint64_t trace_read(void *opaque, hwaddr off, unsigned size)
{
    trace_page(opaque, off, false, 0);
    return 0;
}

static void trace_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    trace_page(opaque, off, true, val);
}

static const MemoryRegionOps trace_ops = {
    .read = trace_read,
    .write = trace_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 8 },
};

static void trace_realize(DeviceState *dev, Error **errp)
{
    CdjMmioTrace *s = CDJ_MMIO_TRACE(dev);

    s->seen = g_hash_table_new_full(g_int64_hash, g_int64_equal, g_free, NULL);
    memory_region_init_io(&s->iomem, OBJECT(s), &trace_ops, s,
                          TYPE_CDJ_MMIO_TRACE, s->size);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
}

static const Property trace_props[] = {
    DEFINE_PROP_UINT64("base", CdjMmioTrace, base, 0),
    DEFINE_PROP_UINT64("size", CdjMmioTrace, size, 0),
    DEFINE_PROP_UINT32("page-shift", CdjMmioTrace, page_shift, 12),
    DEFINE_PROP_STRING("name", CdjMmioTrace, name),
};

static void trace_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = trace_realize;
    device_class_set_props(dc, trace_props);
}

static const TypeInfo trace_info = {
    .name = TYPE_CDJ_MMIO_TRACE,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CdjMmioTrace),
    .class_init = trace_class_init,
};

static void trace_register_types(void)
{
    type_register_static(&trace_info);
}

type_init(trace_register_types)

/* SPDX-License-Identifier: GPL-2.0-or-later */
/* As much of QEMU's API as the AM335x GPIO, EDMA and McSPI models use, so a test can build them on their own. The
 * test gives them their memory and their bus (address_space_read and _write) and runs the bottom halves itself. */
#ifndef QEMU_MIN_H
#define QEMU_MIN_H
#include <assert.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t hwaddr;
typedef struct Error Error;
typedef struct Object Object;
typedef struct { int x; } ObjectClass, VMStateField, Property;

/* an interrupt line is a call */
typedef struct IRQState { void (*fn)(void *opaque, int n, int level); void *opaque; int n; } *qemu_irq;
static inline void qemu_set_irq(qemu_irq i, int level)
{
    if (i) {
        i->fn(i->opaque, i->n, level);
    }
}
static inline void qemu_irq_lower(qemu_irq i)
{
    qemu_set_irq(i, 0);
}
static inline void qemu_irq_pulse(qemu_irq i)
{
    qemu_set_irq(i, 1);
    qemu_set_irq(i, 0);
}
static inline qemu_irq qemu_allocate_irq(void (*fn)(void *, int, int), void *opaque, int n)
{
    qemu_irq i = calloc(1, sizeof(*i));

    *i = (struct IRQState){ fn, opaque, n };
    return i;
}

typedef struct MemoryRegionOps {
    uint64_t (*read)(void *opaque, hwaddr addr, unsigned size);
    void (*write)(void *opaque, hwaddr addr, uint64_t val, unsigned size);
    int endianness;
    struct { unsigned min_access_size, max_access_size; } valid, impl;
} MemoryRegionOps;
enum { DEVICE_LITTLE_ENDIAN };
typedef struct MemoryRegion { const MemoryRegionOps *ops; void *opaque; } MemoryRegion;
#define memory_region_init_io(mr, o, op, opq, name, size) (*(mr) = (MemoryRegion){ op, opq })

/* a device: its registers, its sysbus lines, its GPIO inputs, and its outputs in the order it makes them */
typedef struct DeviceState { MemoryRegion *mmio; qemu_irq *irq[16], *out[4], in[128]; int nirq, nout; } DeviceState, SysBusDevice;
#define DEVICE(d) ((DeviceState *)(d))
#define SYS_BUS_DEVICE(d) ((SysBusDevice *)(d))
#define OBJECT(d) ((Object *)(d))
#define OBJECT_DECLARE_SIMPLE_TYPE(T, M) typedef struct T T; static inline T *M(void *d) { return d; }
#define sysbus_init_mmio(d, mr) ((d)->mmio = (mr))
#define sysbus_init_irq(d, line) ((d)->irq[(d)->nirq++] = (line))
#define qdev_init_gpio_out(d, lines, count) ((d)->out[(d)->nout++] = (lines))
#define qdev_init_gpio_out_named(d, lines, name, count) qdev_init_gpio_out(d, lines, count)
static inline void qdev_init_gpio_in(DeviceState *d, void (*fn)(void *, int, int), int count)
{
    for (int i = 0; i < count; i++) {
        d->in[i] = qemu_allocate_irq(fn, d, i);
    }
}

typedef struct VMStateDescription {
    const char *name;
    int version_id, minimum_version_id;
    const VMStateField *fields;
} VMStateDescription;
#define VMSTATE_UINT32(...) { 0 }
#define VMSTATE_UINT64(...) { 0 }
#define VMSTATE_UINT32_ARRAY(...) { 0 }
#define VMSTATE_UINT32_2DARRAY(...) { 0 }
#define VMSTATE_UINT32_2DARRAY_V(...) { 0 }
#define VMSTATE_END_OF_LIST() { 0 }
#define DEFINE_PROP_BOOL(...) { 0 }
#define DEFINE_PROP_UINT32(...) { 0 }
#define DEFINE_PROP_UINT64(...) { 0 }

/* the class is what a test takes a device's functions from */
typedef struct DeviceClass {
    void (*realize)(DeviceState *, Error **);
    void (*reset)(DeviceState *);
    const VMStateDescription *vmsd;
} DeviceClass;
#define DEVICE_CLASS(c) ((DeviceClass *)(c))
#define device_class_set_legacy_reset(dc, fn) ((dc)->reset = (fn))
#define device_class_set_props(dc, p) ((void)(p))
typedef struct TypeInfo {
    const char *name, *parent;
    size_t instance_size;
    void (*class_init)(ObjectClass *, const void *);
} TypeInfo;
#define TYPE_SYS_BUS_DEVICE "sys-bus-device"
void type_register_static(const TypeInfo *info);
#define type_init(fn) __attribute__((constructor)) static void init_##fn(void) { fn(); }

typedef struct QEMUBH { void (*fn)(void *); void *opaque; bool due; } QEMUBH;
QEMUBH *qemu_bh_new(void (*fn)(void *), void *opaque);
#define qemu_bh_schedule(b) ((b)->due = true)
typedef struct QEMUTimer QEMUTimer;

extern int address_space_memory;
#define MEMTXATTRS_UNSPECIFIED 0
void address_space_read(int *as, hwaddr addr, int attrs, void *buf, hwaddr len);
void address_space_write(int *as, hwaddr addr, int attrs, const void *buf, hwaddr len);

typedef struct CPUState CPUState;
typedef struct { uint64_t (*get_pc)(CPUState *); } CPUClass;
#define current_cpu ((CPUState *)NULL)
#define CPU_GET_CLASS(c) ((CPUClass *)NULL)
static inline void g_free_at(void *p) { free(*(void **)p); }
#define g_autofree __attribute__((cleanup(g_free_at)))
#define g_malloc malloc
#define qatomic_read(p) __atomic_load_n(p, __ATOMIC_RELAXED)
#define qatomic_set(p, v) __atomic_store_n(p, v, __ATOMIC_RELAXED)
#define qatomic_or(p, v) ((void)__atomic_fetch_or(p, v, __ATOMIC_SEQ_CST))
#define qatomic_and(p, v) ((void)__atomic_fetch_and(p, v, __ATOMIC_SEQ_CST))
#define barrier() __asm__ volatile("" ::: "memory")
#define ctz64 __builtin_ctzll
#define error_setg(errp, ...) abort()
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define qemu_log_mask(...) ((void)0)
#define info_report(...) ((void)0)
#endif

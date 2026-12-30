/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The 66AK2G's C66x, running beside the Cortex-A15.
 *
 * The core and its interrupt controller are c6x/'s. L1, L2, MSMC RAM and DDR
 * are the machine's own memory, mapped into the core, so both processors see
 * each other's stores at once. Every other address goes through the MPAX to
 * the same memory or to the system bus, where the ARM's devices are. A segment
 * that moves one of the mapped ranges themselves is not followed. The DSP starts when the PSC lets go of its
 * local reset, at the address in DSP_BOOT_ADDR0 (SPRUHY8I 5.3.5.1).
 *
 * The core has a thread, which takes the big lock only for that bus. It never
 * runs more than AUDIO_NS ahead of virtual time. A host that is late is caught up with; what is
 * more than LATE_NS late is lost, and a host too slow makes the DSP slower.
 *
 * The audio ports run on the DSP's time, and its thread takes them along every
 * AUDIO_NS: a buffer is never played before the program had its time to fill
 * it, however late the host is. Programs wait for the ports' DMA by reading one
 * of its registers over and over; that is taken as such, and the time up to the
 * next audio slots passes at once. The core's own cycle counter does not count
 * it, as writes in flight would land early. With own-clock=off the ports run on
 * virtual time instead, and what a host is late is lost to each on its own.
 *
 * The DMA's registers are read, and its parameter sets written, without the
 * lock: the RMX-IGNITE's program looks at a parameter thousands of times a
 * block, writes 190 of them and moves its delay lines with 24 transfers.
 * With C66X_JIT_PROFILE set, the core writes what it ran as QEMU ends.
 */
#include "qemu/osdep.h"
#include "qemu/atomic.h"
#include "qemu/error-report.h"
#include "qemu/main-loop.h"
#include "qemu/rcu.h"
#include "qemu/thread.h"
#include "qemu/timer.h"
#include "qapi/error.h"
#include "exec/cpu-common.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "system/address-spaces.h"
#include "system/system.h"
#include "k2g.h"
#include "cdj_getenv.h"
#include "../am335x/am335x_edma.h"
#include "k2g_mpax_core.h"
#include "../c6x/c66x.h"
#include "../c6x/soc_c6655.h"

#define STEP_CYCLES     2000            /* how long an interrupt may wait */
#define AUDIO_NS        100000          /* how late an audio slot may be */
#define LATE_NS         50000000        /* 1 ms without its own clock */
#define WAIT_READS      16              /* the same register, the same value, */
#define WAIT_CYCLES     64              /* each so soon after the last */
#define EVTSET          0x01800020u     /* CorePac INTC, 32 events a word */
#define STATS_NS        NANOSECONDS_PER_SECOND

struct K2gDspCore {
    c66x_core *cpu;
    c6655_soc *intc;                    /* used for its CorePac registers */
    K2gMpaxCore mpax;
    uint32_t read_addr, read_value;     /* the last DMA register read */
    uint64_t read_at;                   /* its cycle */
    unsigned reads;                     /* how often in a row */
};

/* What only the DSP sees: its INTC, cache and protection registers, and the
 * memory controller in front of its L2 */
static bool dsp_private(uint32_t addr)
{
    return (addr >= 0x01800000 && addr < 0x01850000) ||
           (addr >= 0x08000000 && addr < 0x08010000);
}

/* Where the MPAX sends an address: host memory, or *addr on the system bus.
 * DDR is at 8:0000_0000 for the DSP and at 0x80000000 for that bus. */
static uint8_t *dsp_translate(K2gDsp *s, uint32_t *addr, unsigned size)
{
    uint64_t to = k2g_mpax(&s->core->mpax, *addr);

    if (to >> 31 == 0x10) {
        to -= 0x780000000ull;
    }
    if (to >> 32) {
        warn_report_once("k2g dsp: 0x%08x is in no MPAX segment, or in one "
                         "with nothing behind it", *addr);
        return NULL;
    }
    *addr = to;
    for (int i = 0; i < ARRAY_SIZE(s->ram); i++) {
        if (*addr >= s->ram[i].base &&
            *addr - s->ram[i].base <= s->ram[i].size - size) {
            return s->ram[i].host + (*addr - s->ram[i].base);
        }
    }
    return NULL;
}

/* The DMA controller at an address, which becomes an offset there, or NULL */
static Am335xEdma *dsp_dma(K2gDsp *s, uint32_t addr, unsigned size,
                           uint32_t *offset)
{
    for (int i = 0; size == 4 && i < ARRAY_SIZE(s->dma); i++) {
        *offset = addr - s->dma[i].base;
        if (*offset < 0x8000) {
            return s->dma[i].edma;
        }
    }
    return NULL;
}

static uint32_t dsp_read(void *opaque, uint32_t addr, unsigned size)
{
    K2gDsp *s = opaque;
    uint8_t buf[4] = { 0 }, *host;
    Am335xEdma *dma;
    uint32_t offset;

    if (addr - K2G_MPAX_BASE < K2G_MPAX_SIZE) {
        return s->core->mpax.regs[(addr - K2G_MPAX_BASE) / 4];
    }
    if (dsp_private(addr)) {
        return c6655_soc_read(s->core->intc, addr, size);
    }
    host = dsp_translate(s, &addr, size);
    if (host) {
        memcpy(buf, host, size);
        return ldl_le_p(buf);
    }
    dma = dsp_dma(s, addr, size, &offset);
    if (dma) {
        uint32_t val = am335x_edma_quick_read(dma, offset);
        uint64_t at = c66x_get_cycle(s->core->cpu);

        if (addr != s->core->read_addr || val != s->core->read_value ||
            at - s->core->read_at > WAIT_CYCLES) {
            s->core->read_addr = addr;
            s->core->read_value = val;
            s->core->reads = 0;
        }
        s->core->read_at = at;
        if (++s->core->reads == WAIT_READS && s->own_clock) {
            c66x_cut(s->core->cpu, 0);
        }
        return val;
    }
    s->core->reads = 0;
    bql_lock();
    address_space_read(&address_space_memory, addr, MEMTXATTRS_UNSPECIFIED,
                       buf, size);
    bql_unlock();
    return ldl_le_p(buf);
}

static void dsp_write(void *opaque, uint32_t addr, uint32_t val, unsigned size)
{
    K2gDsp *s = opaque;
    uint8_t buf[4], *host;
    Am335xEdma *dma;
    uint32_t offset;

    if (addr - K2G_MPAX_BASE < K2G_MPAX_SIZE) {
        k2g_mpax_write(&s->core->mpax, addr - K2G_MPAX_BASE, val);
        return;
    }
    if (dsp_private(addr)) {
        c6655_soc_write(s->core->intc, addr, val, size);
        return;
    }
    s->core->reads = 0;
    stl_le_p(buf, val);
    host = dsp_translate(s, &addr, size);
    if (host) {
        memcpy(host, buf, size);
        return;
    }
    dma = dsp_dma(s, addr, size, &offset);
    if (dma && am335x_edma_quick_write(dma, offset, val)) {
        return;
    }
    bql_lock();
    address_space_write(&address_space_memory, addr, MEMTXATTRS_UNSPECIFIED,
                        buf, size);
    bql_unlock();
}

static void dsp_log(void *opaque, const char *msg)
{
    info_report("k2g dsp: %s", msg);
}

/* A CorePac event, under the big lock. The INTC latches rising edges. */
static void dsp_event(void *opaque, int n, int level)
{
    K2gDsp *s = opaque;
    uint32_t bit = 1u << (n % 32), *was = &s->levels[n / 32];

    if (level && !(*was & bit)) {
        qatomic_or(&s->events[n / 32], bit);
        qemu_event_set(&s->wake);
    }
    *was = level ? *was | bit : *was & ~bit;
}

/* The local reset. The ARM goes on at once, while the DSP may finish a step. */
static void dsp_run(void *opaque, int n, int level)
{
    K2gDsp *s = opaque;

    if (s->hold) {                      /* the debug option */
        info_report("k2g dsp: %s, but held back by hold-dsp",
                    level ? "let go" : "in reset");
        return;
    }
    if (level) {
        qatomic_set(&s->entry, *s->boot & ~0x3ffu);
    }
    /* odd: let go; each change is a new start or a stop */
    if (level != (s->generation & 1)) {
        qatomic_store_release(&s->generation, s->generation + 1);
    }
    qemu_event_set(&s->wake);
}

static const char *const stop_names[] = {
    [C66X_STOP_BUDGET] = "running", [C66X_STOP_IDLE] = "idle",
    [C66X_STOP_UNDEF] = "UNDEFINED", [C66X_STOP_HOOK] = "hook",
    [C66X_STOP_FAULT] = "FAULT",
};

static void dsp_audio(K2gDsp *s)
{
    for (int i = 0; i < ARRAY_SIZE(s->audio); i++) {
        if (s->audio[i]) {
            k2g_mcasp_catch_up(s->audio[i]);
        }
    }
}

static void *dsp_thread(void *opaque)
{
    K2gDsp *s = opaque;
    c66x_core *cpu = s->core->cpu;
    uint32_t ran = 0;                   /* the generation last looked at */
    int64_t behind = 0, stats = 0;      /* behind virtual time, for good */
    int64_t lost = 0, late = 0;         /* for the statistics */
    uint64_t cycles = 0;                /* what its time is made of */
    bool waits = false;
    c66x_stop stop = C66X_STOP_FAULT;
    c66x_stats st;

    rcu_register_thread();
    while (!qatomic_read(&s->quit)) {
        uint32_t gen = qatomic_load_acquire(&s->generation);
        int64_t now;
        uint64_t n = 0;

        qemu_event_reset(&s->wake);
        if (gen != ran) {
            ran = gen;
            stop = C66X_STOP_BUDGET;
            if (gen & 1) {
                /* the ARM or a DMA channel put the program there */
                for (int i = 0; i < ARRAY_SIZE(s->ram); i++) {
                    c66x_invalidate(cpu, s->ram[i].base, s->ram[i].size);
                }
                c6655_soc_reset(s->core->intc);
                k2g_mpax_reset(&s->core->mpax);
                c66x_reset(cpu, qatomic_read(&s->entry));
                stats = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
                behind = stats - s->time;
                s->core->reads = 0;
            }
        }
        if (!(gen & 1) || stop == C66X_STOP_UNDEF || stop == C66X_STOP_FAULT) {
            if (qatomic_load_acquire(&s->generation) == gen &&
                !qatomic_read(&s->quit)) {
                qemu_event_wait(&s->wake);
            }
            continue;
        }
        for (int i = 0; i < ARRAY_SIZE(s->events); i++) {
            uint32_t e = qatomic_xchg(&s->events[i], 0);

            if (e) {
                c6655_soc_write(s->core->intc, EVTSET + 4 * i, e, 4);
            }
        }
        now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        if (s->stats && now - stats >= STATS_NS) {
            stats = now;
            c66x_get_stats(cpu, &st);
            info_report("k2g dsp: t=%.2fs pc=0x%08x b3=0x%08x cycles=%" PRIu64
                        " (%" PRIu64 " compiled) gie=%u ier=%04x ifr=%04x"
                        " int5=%u int6=%u int7=%u int8=%u"
                        " lost=%dms ports=%d+%dms late=%dus %s",
                        now / 1e9, c66x_get_exec_pc(cpu),
                        c66x_get_reg(cpu, 35), st.cycles,
                        c66x_jit_cycles(cpu),
                        c66x_get_creg(cpu, 1) & 1, c66x_get_creg(cpu, 4),
                        c66x_get_creg(cpu, 2), st.irq_edges[5],
                        st.irq_edges[6], st.irq_edges[7], st.irq_edges[8],
                        (int)(lost / 1000000),
                        (int)(s->audio[0] ? s->audio[0]->lost / 1000000 : 0),
                        (int)(s->audio[1] ? s->audio[1]->lost / 1000000 : 0),
                        (int)(late / 1000), stop_names[stop]);
            late = 0;
        }
        late = MAX(late, now - behind - s->time);
        if (!s->own_clock && now >= s->audio_due) {
            s->audio_due = now + AUDIO_NS;
            dsp_audio(s);
        } else if (s->own_clock && s->time >= s->audio_due) {
            s->audio_due = s->time + AUDIO_NS;
            dsp_audio(s);
            continue;                   /* with the events of it */
        }
        if (s->time >= now - behind) {
            if (waits || stop == C66X_STOP_IDLE) {
                g_usleep(50);           /* on some hosts a millisecond */
            }
            continue;
        }
        if (now - behind - s->time > (s->own_clock ? LATE_NS : 1000000)) {
            lost += now - behind - s->time;
            behind = now - s->time;
        }
        if (s->own_clock && s->core->reads >= WAIT_READS) {
            s->core->reads = 0;
            waits = true;
            cycles = MAX(cycles, s->audio_due * s->mhz / 1000);
            qatomic_set(&s->time, MAX(s->time, s->audio_due));
            continue;
        }
        waits = false;
        stop = c66x_step(cpu, STEP_CYCLES, &n);
        cycles += n;
        if (stop == C66X_STOP_IDLE) {
            /* only an event ends it */
            n = now - behind;
            if (s->own_clock) {
                n = MIN(n, s->audio_due);
            }
            n = n * s->mhz / 1000;
            if (n > cycles) {
                c66x_skip_cycles(cpu, n - cycles);
                cycles = n;
            }
        } else if (stop != C66X_STOP_BUDGET) {
            error_report("k2g dsp: %s at 0x%08x, it stands still",
                         stop_names[stop], c66x_trap_pc(cpu));
        }
        qatomic_set(&s->time, MAX(s->time, cycles * 1000 / s->mhz));
    }
    rcu_unregister_thread();
    return NULL;
}

/* The profile is written when the core is freed; CDJ_REPORT says first what
 * the program did */
static void dsp_exit(Notifier *n, void *unused)
{
    K2gDsp *s = container_of(n, K2gDsp, exit);
    bool locked = bql_locked();

    qatomic_set(&s->quit, true);
    qemu_event_set(&s->wake);
    if (locked) {
        bql_unlock();                   /* its thread may be waiting for it */
    }
    qemu_thread_join(&s->thread);
    if (locked) {
        bql_lock();
    }
    if (cdj_report_enabled()) {
        unsigned loudest = 0;
        c66x_stats st;

        for (int i = 0; i < ARRAY_SIZE(s->audio); i++) {
            loudest = MAX(loudest, s->audio[i] ? s->audio[i]->loudest : 0);
        }
        c66x_get_stats(s->core->cpu, &st);
        info_report("k2g dsp: %" PRIu64 " cycles, loudest sample %u",
                    st.cycles, loudest);
    }
    c66x_free(s->core->cpu);
}

static void dsp_realize(DeviceState *dev, Error **errp)
{
    K2gDsp *s = K2G_DSP(dev);
    c66x_bus bus = { s, dsp_read, dsp_write };
    c6655_soc_config cfg = { .opaque = s, .log = dsp_log };

    if (!s->boot || !s->mhz) {
        error_setg(errp, "k2g dsp: not connected");
        return;
    }
    s->core = g_new0(struct K2gDspCore, 1);
    s->core->cpu = cfg.core = c66x_new(&bus);
    for (int i = 0; i < ARRAY_SIZE(s->ram); i++) {
        if (!s->ram[i].host || !c66x_map_ram(cfg.core, s->ram[i].base,
                                             s->ram[i].size, s->ram[i].host)) {
            error_setg(errp, "k2g dsp: no memory at 0x%08x", s->ram[i].base);
            return;
        }
    }
    s->core->intc = c6655_soc_new(&cfg);
    qemu_event_init(&s->wake, false);
    qdev_init_gpio_in_named(dev, dsp_event, "event", K2G_DSP_EVENTS);
    qdev_init_gpio_in_named(dev, dsp_run, "run", 1);
    qemu_thread_create(&s->thread, "k2g-c66x", dsp_thread, s,
                       QEMU_THREAD_JOINABLE);
    if (getenv("C66X_JIT_PROFILE") || cdj_report_enabled()) {
        s->exit.notify = dsp_exit;
        qemu_add_exit_notifier(&s->exit);
    }
}

static const Property dsp_props[] = {
    DEFINE_PROP_UINT32("mhz", K2gDsp, mhz, 1000),
    DEFINE_PROP_BOOL("stats", K2gDsp, stats, false),
    DEFINE_PROP_BOOL("hold", K2gDsp, hold, false),
    DEFINE_PROP_BOOL("own-clock", K2gDsp, own_clock, true),
};

static void dsp_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = dsp_realize;
    dc->user_creatable = false;         /* the machine gives it its memory */
    device_class_set_props(dc, dsp_props);
}

static const TypeInfo dsp_info = {
    .name = TYPE_K2G_DSP,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gDsp),
    .class_init = dsp_class_init,
};

static void dsp_register(void)
{
    type_register_static(&dsp_info);
}

type_init(dsp_register)

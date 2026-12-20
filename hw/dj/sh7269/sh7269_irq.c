/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 interrupt delivery. The SH-2A core takes one vector at a time from
 * env.sh2a_irq_vector, so sources queue here and a pump presents them, the
 * highest level first.
 */
#include "sh7269.h"

#define SH7269_IRQ_QUEUE_LEN    32

typedef struct {
    uint16_t vec;
    uint8_t level;
    bool used;
} Sh7269Irq;

static struct Sh7269IrqQueue {
    Sh7269Irq q[SH7269_IRQ_QUEUE_LEN];
    unsigned head, tail;
    QEMUTimer *pump;
    SuperHCPU *cpu;
    Sh7269IrqOptions opt;
    unsigned dropped;
    uint16_t cur_vec;        /* vector last handed to the CPU */
    uint8_t cur_level;
    bool cur_valid;          /* ... and not yet taken or cancelled */
    unsigned stolen;         /* foreign acknowledgements refused */
    unsigned presented;
    int64_t present_ns;
    int64_t warn_ns;
    unsigned warned_stuck;
} irq;

static void irq_pump(void *opaque);

unsigned sh7269_irq_refused(void)
{
    return irq.stolen;
}

/*
 * Acknowledge one source. A peripheral clearing its request must only clear
 * CPU_INTERRUPT_HARD if the vector on the pin is its own; otherwise it would
 * destroy another source's pending interrupt (e.g. a DMAC DEI presented while
 * the CMI0 handler runs).
 */
void sh7269_irq_ack(uint16_t vec)
{
    CPUState *cs;

    if (!irq.cpu) {
        return;
    }
    cs = CPU(irq.cpu);
    if (irq.opt.fifo) {
        cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
        return;
    }

    if (!(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        return;                 /* already taken -- nothing to withdraw */
    }
    if (irq.cur_valid && irq.cur_vec != vec) {
        /* Another source's request is standing. */
        if (irq.stolen++ < 8) {
            info_report("sh2a: refused ack of vector %u by %u",
                        irq.cur_vec, vec);
        }
        return;
    }
    irq.cur_valid = false;
    cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
    irq_pump(NULL);             /* let anything queued behind it through */
}

/*
 * The pump presents the highest level first, so a request taken from the
 * middle of the ring leaves a hole that is only reclaimed once the head gets
 * there. A masked request at the head lets the holes behind it fill the ring,
 * and a dropped DEI4 kills the NXS2 display link, so a full ring is squeezed
 * before anything is added to it.
 */
static void irq_compact(void)
{
    unsigned i, n;

    if ((irq.tail + 1) % SH7269_IRQ_QUEUE_LEN != irq.head) {
        return;
    }
    n = irq.head;
    for (i = irq.head; i != irq.tail; i = (i + 1) % SH7269_IRQ_QUEUE_LEN) {
        if (irq.q[i].used) {
            irq.q[n] = irq.q[i];
            n = (n + 1) % SH7269_IRQ_QUEUE_LEN;
        }
    }
    irq.tail = n;
}

static void irq_pump(void *opaque)
{
    CPUState *cs;
    unsigned i, best = SH7269_IRQ_QUEUE_LEN;
    int best_level = -1;
    bool prio = !irq.opt.fifo;

    if (!irq.cpu) {
        return;
    }
    cs = CPU(irq.cpu);

    if (!(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        irq.cur_valid = false;          /* the CPU took the last one */
    }

    /*
     * Present the highest-level pending request, not the oldest. SH-2A only
     * accepts a request above SR.IMASK; strict FIFO let a masked DEI (level 3)
     * block every CMI0 tick (level 8) queued behind it. A higher-level raise
     * preempts a standing request, which goes back in the queue, but only
     * while the CPU cannot take it: the vCPU accepts a request only after the
     * main loop drops the BQL, and the pump and the CMI0 timer expire in the
     * same pass, so a tick allowed to displace an unmasked DEI would do so
     * every pass and the NXS2 link task would time out on the lost transfer
     * end.
     */
    irq_compact();
    for (i = irq.head; i != irq.tail; i = (i + 1) % SH7269_IRQ_QUEUE_LEN) {
        if (!irq.q[i].used) {
            continue;
        }
        if (!prio) {
            best = i;
            break;
        }
        if ((int)irq.q[i].level > best_level) {
            best_level = irq.q[i].level;
            best = i;
        }
    }

    if (best != SH7269_IRQ_QUEUE_LEN &&
        (cs->interrupt_request & CPU_INTERRUPT_HARD) && prio &&
        irq.cur_valid && irq.q[best].level > irq.cur_level &&
        ((irq.cpu->env.sr & (1u << SR_BL)) ||
         irq.cur_level <= ((irq.cpu->env.sr >> 4) & 0xf))) {
        /* Preempt: the standing request goes back into the queue. */
        unsigned n = (irq.tail + 1) % SH7269_IRQ_QUEUE_LEN;

        if (n != irq.head) {
            irq.q[irq.tail] = (Sh7269Irq){ .vec = irq.cur_vec,
                                           .level = irq.cur_level,
                                           .used = true };
            irq.tail = n;
            irq.cur_valid = false;
            cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
        }
    }

    if (best != SH7269_IRQ_QUEUE_LEN &&
        !(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        Sh7269Irq *e = &irq.q[best];

        e->used = false;
        while (irq.head != irq.tail && !irq.q[irq.head].used) {
            irq.head = (irq.head + 1) % SH7269_IRQ_QUEUE_LEN;
        }
        irq.cpu->env.sh2a_irq_vector = e->vec;
        irq.cpu->env.sh2a_irq_level = e->level;
        irq.cur_vec = e->vec;
        irq.cur_level = e->level;
        irq.cur_valid = true;
        irq.presented++;
        irq.present_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        cpu_interrupt(cs, CPU_INTERRUPT_HARD);
        /* A vCPU spinning in a self-chained TB does not notice a new
         * request without a kick. */
        if (!irq.opt.no_kick) {
            qemu_cpu_kick(cs);
        }
        if (irq.opt.debug) {
            info_report("sh2a: present vector %u level %u at %" PRId64 " ms",
                        e->vec, e->level, irq.present_ns / 1000000);
        }
    }

    if (irq.cur_valid && (cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        /* Keep kicking until it is taken; a single kick can be lost. */
        if (!irq.opt.no_kick) {
            qemu_cpu_kick(cs);
        }

        /* Warn at most once a second, six times in all. SR shows why: BL
         * set, level <= IMASK, or never asked. */
        if (now - irq.present_ns > 1000000000LL &&
            now - irq.warn_ns > 1000000000LL && irq.warned_stuck < 6) {
            CPUSH4State *env = &irq.cpu->env;

            irq.warned_stuck++;
            irq.warn_ns = now;
            warn_report("sh2a: vector %u level %u presented at %" PRId64
                        " ms still not taken at %" PRId64 " ms"
                        " -- sr=0x%08x imask=%u bl=%u sleep=%u halted=%u"
                        " pc=0x%08x ireq=0x%x exit=%d",
                        irq.cur_vec, irq.cur_level,
                        irq.present_ns / 1000000, now / 1000000,
                        env->sr, (env->sr >> 4) & 0xf,
                        (env->sr >> SR_BL) & 1, env->in_sleep,
                        cs->halted, env->pc,
                        qatomic_read(&cs->interrupt_request),
                        qatomic_read(&cs->exit_request));
        }
    }

    /*
     * Keep pumping while anything is queued or a presented vector is not yet
     * taken. 10 us: at 100 us the queue overflowed.
     */
    if (irq.pump &&
        (irq.head != irq.tail ||
         (prio && irq.cur_valid &&
          (cs->interrupt_request & CPU_INTERRUPT_HARD)))) {
        timer_mod(irq.pump, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 10000);
    }
}

/* The queue is created on the first interrupt; a restored one is pumped at
 * once. */
static int irq_post_load(void *opaque, int version_id)
{
    if (!irq.pump) {
        irq.pump = timer_new_ns(QEMU_CLOCK_VIRTUAL, irq_pump, NULL);
    }
    if (irq.head != irq.tail || irq.cur_valid) {
        timer_mod(irq.pump, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    }
    return 0;
}

static const VMStateDescription vmstate_irq = {
    .name = "sh2a-irq",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = irq_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_BUFFER_UNSAFE(q, struct Sh7269IrqQueue, 0, sizeof(irq.q)),
        VMSTATE_UINT32(head, struct Sh7269IrqQueue),
        VMSTATE_UINT32(tail, struct Sh7269IrqQueue),
        VMSTATE_UINT16(cur_vec, struct Sh7269IrqQueue),
        VMSTATE_UINT8(cur_level, struct Sh7269IrqQueue),
        VMSTATE_BOOL(cur_valid, struct Sh7269IrqQueue),
        VMSTATE_END_OF_LIST()
    }
};

void sh7269_irq_raise(uint16_t vec, uint8_t level)
{
    unsigned i, next;

    /* Coalesce: hardware has one pending bit per source, not a FIFO. */
    for (i = irq.head; i != irq.tail; i = (i + 1) % SH7269_IRQ_QUEUE_LEN) {
        if (irq.q[i].used && irq.q[i].vec == vec) {
            return;
        }
    }

    irq_compact();
    next = (irq.tail + 1) % SH7269_IRQ_QUEUE_LEN;
    if (next == irq.head) {
        if (irq.dropped++ < 8) {
            warn_report("sh2a: interrupt queue full, dropping vector %u", vec);
        }
        return;
    }
    irq.q[irq.tail] = (Sh7269Irq){ .vec = vec, .level = level, .used = true };
    irq.tail = next;

    if (!irq.pump) {
        irq.pump = timer_new_ns(QEMU_CLOCK_VIRTUAL, irq_pump, NULL);
    }
    irq_pump(NULL);
}

void sh7269_irq_init(SuperHCPU *cpu, const Sh7269IrqOptions *opt)
{
    irq.cpu = cpu;
    if (opt) {
        irq.opt = *opt;
    }
    vmstate_register_any(NULL, &vmstate_irq, &irq);
}

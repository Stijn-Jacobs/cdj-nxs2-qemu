/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-2000NXS2 GUI processor -- Renesas SH7269 (SH-2A), big-endian.
 *
 * The deck's second CPU, which drives the 800x480 LCD. Its firmware is
 * section 1 of the .UPD. The image starts with a load table at +0x10 of
 * 12-byte [dest][x][size] records placing chunks at 0x1C000000 (SDRAM),
 * 0xFFF84000 (on-chip RAM), 0x0E500000 and 0x2FFFB000.
 *
 * The CPU is QEMU's SH-4 core built big-endian (sh4eb) plus the SH-2A 32-bit
 * instructions. SH-2A has no MMU, so MMUCR stays disabled.
 */
#include "sh7269gui.h"


/*
 * Interrupt queue. SH-2A delivery carries one vector in env.sh2a_irq_vector
 * and there is no INTC model to arbitrate, so sources queue here and a pump
 * presents them one at a time.
 */
struct Sh2aIrqQueue sh2a_irq;

/*
 * Acknowledge one source. A peripheral clearing its request must only clear
 * CPU_INTERRUPT_HARD if the vector on the pin is its own; otherwise it would
 * destroy another source's pending interrupt (e.g. a DMAC DEI presented while
 * the CMI0 handler runs).
 */
static void sh2a_irq_pump(void *opaque);

/* CDJ_GUI_IRQ_FIX=0: unconditional ack, FIFO order, no keep-alive. */
static bool sh2a_fix(void)
{
    static int fix = -1;

    if (fix < 0) {
        const char *e = getenv("CDJ_GUI_IRQ_FIX");

        fix = !(e && !strcmp(e, "0"));
    }
    return fix;
}

void sh2a_ack(SuperHCPU *cpu, uint16_t vec)
{
    CPUState *cs = CPU(cpu);

    if (!sh2a_fix()) {
        cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
        return;
    }

    if (!(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        return;                 /* already taken -- nothing to withdraw */
    }
    if (sh2a_irq.cur_valid && sh2a_irq.cur_vec != vec) {
        /* Another source's request is standing. */
        if (sh2a_irq.stolen++ < 8) {
            info_report("sh2a: refused ack of vector %u by %u",
                        sh2a_irq.cur_vec, vec);
        }
        return;
    }
    sh2a_irq.cur_valid = false;
    cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
    sh2a_irq_pump(NULL);        /* let anything queued behind it through */
}

/*
 * The pump presents the highest level first, so a request taken from the
 * middle of the ring leaves a hole that is only reclaimed once the head gets
 * there. A masked request at the head lets the holes behind it fill the ring,
 * and a dropped DEI4 kills the display link, so a full ring is squeezed
 * before anything is added to it.
 */
static void sh2a_irq_compact(void)
{
    unsigned i, n;

    if ((sh2a_irq.tail + 1) % SH2A_IRQ_QUEUE_LEN != sh2a_irq.head) {
        return;
    }
    n = sh2a_irq.head;
    for (i = sh2a_irq.head; i != sh2a_irq.tail;
         i = (i + 1) % SH2A_IRQ_QUEUE_LEN) {
        if (sh2a_irq.q[i].used) {
            sh2a_irq.q[n] = sh2a_irq.q[i];
            n = (n + 1) % SH2A_IRQ_QUEUE_LEN;
        }
    }
    sh2a_irq.tail = n;
}

static void sh2a_irq_pump(void *opaque)
{
    CPUState *cs;

    if (!sh2a_irq.cpu) {
        return;
    }
    cs = CPU(sh2a_irq.cpu);

    if (!(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        sh2a_irq.cur_valid = false;         /* the CPU took the last one */
    }

    /*
     * Present the highest-level pending request, not the oldest. SH-2A only
     * accepts a request above SR.IMASK; strict FIFO let a masked DEI (level 3)
     * block every CMI0 tick (level 8) queued behind it. A higher-level raise
     * preempts a standing request, which goes back in the queue, but only
     * while the CPU cannot take it: the vCPU accepts a request only after the
     * main loop drops the BQL, and the pump and the CMI0 timer expire in the
     * same pass, so a tick allowed to displace an unmasked DEI would do so
     * every pass and the link task would time out on the lost transfer end.
     */
    sh2a_irq_compact();
    {
        unsigned i, best = SH2A_IRQ_QUEUE_LEN;
        int best_level = -1;
        bool prio = sh2a_fix();

        for (i = sh2a_irq.head; i != sh2a_irq.tail;
             i = (i + 1) % SH2A_IRQ_QUEUE_LEN) {
            if (!sh2a_irq.q[i].used) {
                continue;
            }
            if (!prio) {
                best = i;
                break;                          /* strict FIFO */
            }
            if ((int)sh2a_irq.q[i].level > best_level) {
                best_level = sh2a_irq.q[i].level;
                best = i;
            }
        }

        if (best != SH2A_IRQ_QUEUE_LEN &&
            (cs->interrupt_request & CPU_INTERRUPT_HARD) && prio &&
            sh2a_irq.cur_valid &&
            sh2a_irq.q[best].level > sh2a_irq.cur_level &&
            ((sh2a_irq.cpu->env.sr & (1u << SR_BL)) ||
             sh2a_irq.cur_level <= ((sh2a_irq.cpu->env.sr >> 4) & 0xf))) {
            /* Preempt: the standing request goes back into the queue. */
            unsigned n = (sh2a_irq.tail + 1) % SH2A_IRQ_QUEUE_LEN;

            if (n != sh2a_irq.head) {
                sh2a_irq.q[sh2a_irq.tail] = (Sh2aIrq){
                    .vec = sh2a_irq.cur_vec,
                    .level = sh2a_irq.cur_level,
                    .used = true };
                sh2a_irq.tail = n;
                sh2a_irq.cur_valid = false;
                cpu_reset_interrupt(cs, CPU_INTERRUPT_HARD);
            }
        }

        if (best != SH2A_IRQ_QUEUE_LEN &&
            !(cs->interrupt_request & CPU_INTERRUPT_HARD)) {
            Sh2aIrq *e = &sh2a_irq.q[best];

            e->used = false;
            while (sh2a_irq.head != sh2a_irq.tail &&
                   !sh2a_irq.q[sh2a_irq.head].used) {
                sh2a_irq.head = (sh2a_irq.head + 1) % SH2A_IRQ_QUEUE_LEN;
            }
            sh2a_irq.cpu->env.sh2a_irq_vector = e->vec;
            sh2a_irq.cpu->env.sh2a_irq_level = e->level;
            sh2a_irq.cur_vec = e->vec;
            sh2a_irq.cur_level = e->level;
            sh2a_irq.cur_valid = true;
            sh2a_irq.presented++;
            sh2a_irq.present_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
            cpu_interrupt(cs, CPU_INTERRUPT_HARD);
            /* Kick the vCPU too: a vCPU spinning in a self-chained TB does
             * not notice a new request. CDJ_GUI_IRQ_KICK=0 disables. */
            {
                const char *k = getenv("CDJ_GUI_IRQ_KICK");

                if (!(k && !strcmp(k, "0"))) {
                    qemu_cpu_kick(cs);
                }
            }
            if (getenv("CDJ_GUI_IRQ_DEBUG")) {
                info_report("sh2a: present vector %u level %u at %" PRId64 " ms",
                            e->vec, e->level, sh2a_irq.present_ns / 1000000);
            }
        }
    }

    if (sh2a_irq.cur_valid &&
        (cs->interrupt_request & CPU_INTERRUPT_HARD)) {
        /* The presented vector is still standing. */
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        /* Keep kicking until it is taken; a single kick can be lost. */
        {
            const char *k = getenv("CDJ_GUI_IRQ_KICK");

            if (!(k && !strcmp(k, "0"))) {
                qemu_cpu_kick(cs);
            }
        }

        /* Warn at most once a second, six times in all. */
        if (now - sh2a_irq.present_ns > 1000000000LL &&
            now - sh2a_irq.warn_ns > 1000000000LL &&
            sh2a_irq.warned_stuck < 6) {
            /* SR shows why: BL set, level <= IMASK, or never asked. */
            CPUSH4State *env = &sh2a_irq.cpu->env;

            sh2a_irq.warned_stuck++;
            sh2a_irq.warn_ns = now;
            warn_report("sh2a: vector %u level %u presented at %" PRId64
                        " ms still not taken at %" PRId64 " ms"
                        " -- sr=0x%08x imask=%u bl=%u sleep=%u halted=%u"
                        " pc=0x%08x ireq=0x%x exit=%d",
                        sh2a_irq.cur_vec, sh2a_irq.cur_level,
                        sh2a_irq.present_ns / 1000000, now / 1000000,
                        env->sr, (env->sr >> 4) & 0xf,
                        (env->sr >> SR_BL) & 1, env->in_sleep,
                        CPU(sh2a_irq.cpu)->halted,
                        env->pc,
                        qatomic_read(&CPU(sh2a_irq.cpu)->interrupt_request),
                        qatomic_read(&CPU(sh2a_irq.cpu)->exit_request));
        }
    }

    /*
     * Keep pumping while anything is queued or a presented vector is not yet
     * taken. 10 us: at 100 us the queue overflowed.
     */
    if (sh2a_irq.pump &&
        (sh2a_irq.head != sh2a_irq.tail ||
         (sh2a_fix() && sh2a_irq.cur_valid &&
          (cs->interrupt_request & CPU_INTERRUPT_HARD)))) {
        timer_mod(sh2a_irq.pump,
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 10000);
    }
}

/* The queue is created on the first interrupt; a restored one is pumped at once. */
static int sh2a_irq_post_load(void *opaque, int version_id)
{
    sh2a_irq.cpu = SUPERH_CPU(first_cpu);
    if (!sh2a_irq.pump) {
        sh2a_irq.pump = timer_new_ns(QEMU_CLOCK_VIRTUAL, sh2a_irq_pump, NULL);
    }
    if (sh2a_irq.head != sh2a_irq.tail || sh2a_irq.cur_valid) {
        timer_mod(sh2a_irq.pump, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    }
    return 0;
}

static const VMStateDescription vmstate_sh2a_irq = {
    .name = "sh2a-irq",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = sh2a_irq_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_BUFFER_UNSAFE(q, struct Sh2aIrqQueue, 0, sizeof(sh2a_irq.q)),
        VMSTATE_UINT32(head, struct Sh2aIrqQueue),
        VMSTATE_UINT32(tail, struct Sh2aIrqQueue),
        VMSTATE_UINT16(cur_vec, struct Sh2aIrqQueue),
        VMSTATE_UINT8(cur_level, struct Sh2aIrqQueue),
        VMSTATE_BOOL(cur_valid, struct Sh2aIrqQueue),
        VMSTATE_END_OF_LIST()
    }
};

void sh2a_raise(SuperHCPU *cpu, uint16_t vec, uint8_t level)
{
    unsigned next;

    unsigned i;

    sh2a_irq.cpu = cpu;

    /* Coalesce: hardware has one pending bit per source, not a FIFO. */
    for (i = sh2a_irq.head; i != sh2a_irq.tail;
         i = (i + 1) % SH2A_IRQ_QUEUE_LEN) {
        if (sh2a_irq.q[i].used && sh2a_irq.q[i].vec == vec) {
            return;
        }
    }

    sh2a_irq_compact();
    next = (sh2a_irq.tail + 1) % SH2A_IRQ_QUEUE_LEN;
    if (next == sh2a_irq.head) {
        /* Full. */
        if (sh2a_irq.dropped++ < 8) {
            warn_report("sh2a: interrupt queue full, dropping vector %u", vec);
        }
        return;
    }
    sh2a_irq.q[sh2a_irq.tail] = (Sh2aIrq){ .vec = vec, .level = level,
                                           .used = true };
    sh2a_irq.tail = next;

    if (!sh2a_irq.pump) {
        sh2a_irq.pump = timer_new_ns(QEMU_CLOCK_VIRTUAL, sh2a_irq_pump, NULL);
    }
    sh2a_irq_pump(NULL);
}


#define GUI_SDRAM_BASE      0x0C000000
#define GUI_SDRAM_SIZE      (64 * MiB)      /* CS3 SDRAM                       */
#define GUI_OCRAM_BASE      0x1C000000      /* on-chip large-capacity RAM      */
#define GUI_OCRAM_SIZE      0x280000        /* 2.5 MB, manual table 47.2       */
/*
 * The image loads into the SDRAM itself: the firmware DMAs list thumbnails
 * between 0x0E5xxxxx buffers through the uncached 0x2C mirror, so a separate
 * RAM block here would leave the CPU and the DMAC looking at different bytes.
 */
#define GUI_IMAGE_BASE      0x0E500000
#define GUI_ONCHIP_BASE     0xFFF80000
/*
 * On-chip RAM stops at 0xFFFC0000, where the peripherals begin; a RAM region
 * there would shadow them. The load table only uses 0xFFF84000 and
 * 0xFFF88000, and VBR is 0xFFF82000.
 */
#define GUI_ONCHIP_SIZE     (256 * KiB)
#define GUI_LOADTAB_OFF     0x10

typedef struct Sh7269ResetData {
    SuperHCPU *cpu;
    uint32_t pc;
    uint32_t sp;
} Sh7269ResetData;

static void sh7269_reset(void *opaque)
{
    Sh7269ResetData *s = opaque;
    CPUSH4State *env = &s->cpu->env;

    cpu_reset(CPU(s->cpu));
    env->pc = s->pc;
    env->gregs[15] = s->sp;
    /* SH-2A has no MMU and runs privileged from reset. */
    env->sr = (1u << SR_MD);
    env->mmucr = 0;
}

/* The code segments the load table placed, for gui_find_code(). */
struct GuiCode gui_code[GUI_LOADTAB_MAX];
unsigned gui_code_n;

/*
 * Scatter the image per its load table: twenty 12-byte [dest][src][size]
 * records at 0x10..0x100, code from 0x100. Destinations include 0x1C000000,
 * 0x2FFFB000, 0x0FFECDE4, 0xFFF84000 and 0x0E500000. The meaning of fields 1
 * and 2 is not fully understood (the last record of each run of four holds
 * 0x30010, 0x30040, ... which look like links, not sizes), so the result is
 * a plausible scatter rather than an exact model of the format.
 */
static int sh7269_load_image(const uint8_t *img, size_t len)
{
    int applied = 0;
    int i;

    for (i = 0; i < GUI_LOADTAB_MAX; i++) {
        size_t off = GUI_LOADTAB_OFF + i * 12;
        uint32_t dest, src, size;

        if (off + 12 > len) {
            break;
        }
        dest = ldl_be_p(img + off);
        src  = ldl_be_p(img + off + 4);
        size = ldl_be_p(img + off + 8);

        /*
         * Field 1 is a source offset biased by 0x30000 (the image starts at
         * flash offset 0x30000). With the bias, the 257 literal pointers into
         * 0x1C000000 land on function prologues. Smaller values are left
         * as-is; record 15 is not understood.
         */
        if (src >= 0x30000) {
            src -= 0x30000;
        }

        if (size == 0) {
            continue;               /* padding entry */
        }
        if (src != 0 && (size_t)src + size > len) {
            info_report("sh7269: record %d src 0x%x size 0x%x runs past the "
                        "image -- table ends here", i, src, size);
            break;
        }

        if (src == 0) {
            g_autofree uint8_t *zero = g_malloc0(size);
            physical_memory_write(dest, zero, size);
            info_report("sh7269: zero-fill 0x%08x + 0x%08x", dest, size);
        } else {
            physical_memory_write(dest, img + src, size);
            /* on-chip RAM from 0xFFF80000 holds a data copy, not code */
            if (dest < GUI_ONCHIP_BASE) {
                gui_code[gui_code_n].dest = dest;
                gui_code[gui_code_n++].size = size;
            }
            info_report("sh7269: copy image+0x%06x -> 0x%08x size 0x%08x",
                        src, dest, size);
        }
        applied++;
    }
    return applied;
}

static void sh7269gui_init(MachineState *machine)
{
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *sdram = g_new(MemoryRegion, 1);
    MemoryRegion *sdram_mirror = g_new(MemoryRegion, 1);
    MemoryRegion *onchip = g_new(MemoryRegion, 1);
    Sh7269ResetData *reset_info;
    SuperHCPU *cpu;
    uint8_t *img;
    gsize len;
    uint32_t entry;

    cpu = SUPERH_CPU(cpu_create(machine->cpu_type));
    vmstate_register_any(NULL, &vmstate_sh2a_irq, &sh2a_irq);

    gui_mpoke_init();

    /* SH-2A is always privileged; without this the first LDC to SR drops
     * to user mode and the cache init at 0x0E51C4D2 faults. */
    cpu->env.features |= SH_FEATURE_SH2A;

    memory_region_init_ram(sdram, NULL, "sh7269.sdram", GUI_SDRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, GUI_SDRAM_BASE, sdram);

    /*
     * 0x1C000000 (cached) / 0x3C000000 (uncached) is the 2.5 MB on-chip
     * large-capacity RAM (manual table 47.2); the SPI buffers sit in its last
     * page at 0x3C27B000/0x3C27C000. CDJ_GUI_LEGACY_MAP=1 aliases them to
     * SDRAM instead.
     */
    {
        MemoryRegion *m3c = g_new0(MemoryRegion, 1);

        if (getenv("CDJ_GUI_LEGACY_MAP")) {
            memory_region_init_alias(sdram_mirror, NULL, "sh7269.sdram-1c",
                                     sdram, 0, GUI_SDRAM_SIZE);
            memory_region_init_alias(m3c, NULL, "sh7269.sdram-3c", sdram, 0,
                                     GUI_SDRAM_SIZE);
        } else {
            memory_region_init_ram(sdram_mirror, NULL, "sh7269.ocram",
                                   GUI_OCRAM_SIZE, &error_fatal);
            memory_region_init_alias(m3c, NULL, "sh7269.ocram-3c",
                                     sdram_mirror, 0, GUI_OCRAM_SIZE);
        }
        memory_region_add_subregion(sysmem, GUI_OCRAM_BASE, sdram_mirror);
        memory_region_add_subregion(sysmem, 0x3C000000, m3c);
    }

    memory_region_init_ram(onchip, NULL, "sh7269.onchip", GUI_ONCHIP_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, GUI_ONCHIP_BASE, onchip);

    /* Zero-filled load-table destinations around 0x0FFEC000 and 0x2FFFB000. */
    {
        MemoryRegion *r0 = g_new(MemoryRegion, 1);
        MemoryRegion *r1 = g_new(MemoryRegion, 1);

        memory_region_init_ram(r0, NULL, "sh7269.ram-0ff", 32 * MiB,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0x0FF00000, r0);
        memory_region_init_ram(r1, NULL, "sh7269.ram-2ff", 32 * MiB,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0x2FF00000, r1);
    }

    /* CS0: the GUI's boot flash. The firmware reads back into it (0x0,
     * 0x4300), so it must be backed. */
    {
        MemoryRegion *cs0 = g_new(MemoryRegion, 1);

        memory_region_init_ram(cs0, NULL, "sh7269.cs0", 16 * MiB,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0x00000000, cs0);
    }

    /*
     * RSPI at 0xE800E800: the MAIN <-> GUI link (SH2_RSPCK1 / SH2_SSL10 /
     * SH2_MOSI1 / SH2_MISO1 to MAIN's MSIOF1). Registers as initialised:
     *     +0x00 SPCR   +0x01 SSLP  +0x02 SPPCR  +0x03 SPSR (status)
     *     +0x04 SPDR   +0x0A SPBR (bit rate = 0x02)  +0x0B SPDCR (0x60)
     *     +0x10 SPCMD0 (16-bit, 0x0201)  +0x20 SPBFCR (0x32)
     * Storage only; CDJ_GUI_SPI_DEBUG=1 logs accesses.
     */
    /* On-chip RAM above the peripherals (0xFFFF0000-0xFFFFFFFF). */
    {
        MemoryRegion *hi = g_new(MemoryRegion, 1);

        memory_region_init_ram(hi, NULL, "sh7269.onchip-hi", 64 * KiB,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0xFFFF0000, hi);
    }

    rspi_init(sysmem);
    vdc_init(sysmem);
    vdcsys_init(sysmem, cpu);

    cmt_init(sysmem, cpu);
    portf_init(sysmem, cpu);

    spilink_init();
    lcd_init(sysmem, sdram);
    dmac_init(sysmem, cpu);

    /* Unmodelled peripheral blocks. */
    create_unimplemented_device("sh7269.cpg",   0xFFFE0000, 0x8000);
    create_unimplemented_device("sh7269.bsc",   0xFFFC0000, 0x1000);
    /* INTC ends at IPR12 (0xFFFE0C0C); the DMAC starts at 0xFFFE1000. */
    intc_init(sysmem);
    create_unimplemented_device("sh7269.scif",  0xE8007000, 0x1000);
    /*
     * Cache address/data arrays as plain RAM: no cache is modelled, and as
     * MMIO the firmware's frequent purges forced TB recompiles.
     * CDJ_GUI_CACHE_UNIMP=1 maps an unimplemented-device stub instead.
     */
    if (getenv("CDJ_GUI_CACHE_UNIMP")) {
        create_unimplemented_device("sh7269.cache", 0xF0000000, 0x1000000);
    } else {
        MemoryRegion *cache = g_new(MemoryRegion, 1);

        memory_region_init_ram(cache, NULL, "sh7269.cache-sink", 0x1000000,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0xF0000000, cache);
    }
    /* Placeholder; the firmware never references 0xFFFD0000. */
    create_unimplemented_device("sh7269.vdc-guess", 0xFFFD0000, 0x10000);

    if (!machine->kernel_filename) {
        error_report("sh7269gui: pass the unpacked GUI image with -kernel "
                     "(gui_decode.py output)");
        exit(1);
    }
    if (!g_file_get_contents(machine->kernel_filename, (gchar **)&img, &len,
                             NULL)) {
        error_report("sh7269gui: cannot read '%s'", machine->kernel_filename);
        exit(1);
    }

    /* Do what the boot ROM does: scatter the image per its table. */
    if (sh7269_load_image(img, len) == 0) {
        error_report("sh7269gui: load table produced no chunks");
        exit(1);
    }
    gui_clock_dt_init();
    gui_frame_ms_init();

    /*
     * CDJ_GUI_CS0_FLASH=1: also place the image in CS0 at 0x30000, its flash
     * offset (the first 0x30000 bytes, the boot ROM, are not in the image).
     */
    if (getenv("CDJ_GUI_CS0_FLASH")) {
        physical_memory_write(0x00030000, img, len);
        info_report("sh7269gui: CS0 flash image 0x%zx bytes at 0x00030000",
                    (size_t)len);
    }

    /*
     * Glyph resource window 0x0DF00000 + 0x57C099: six blobs declared by the
     * resource table at 0x0E598DC8 and pointed at by the font slots at
     * 0x0F682210. Nothing in the load table fills it.
     *
     * CDJ_GUI_FONTFILL=<byte>  fill the whole window with a constant.
     * CDJ_GUI_FONTBLOB=<path>  load real resource bytes at 0x0DF00000.
     */
    {
        const char *fill = getenv("CDJ_GUI_FONTFILL");
        const char *blob = getenv("CDJ_GUI_FONTBLOB");

        if (fill && *fill) {
            size_t span = 0x57C099;
            g_autofree uint8_t *buf = g_malloc(span);

            memset(buf, (int)(strtoul(fill, NULL, 0) & 0xFF), span);
            physical_memory_write(0x0DF00000, buf, span);
            info_report("sh7269gui: glyph window 0x0DF00000+0x%zx filled with "
                        "0x%02lx", span, strtoul(fill, NULL, 0) & 0xFF);
        }
        if (blob && *blob) {
            uint8_t *bd;
            gsize bl;

            if (!g_file_get_contents(blob, (gchar **)&bd, &bl, NULL)) {
                error_report("sh7269gui: cannot read font blob '%s'", blob);
                exit(1);
            }
            physical_memory_write(0x0DF00000, bd, bl);
            info_report("sh7269gui: glyph blob '%s' 0x%zx bytes at 0x0DF00000",
                        blob, (size_t)bl);
            g_free(bd);
        }
    }

    /*
     * CDJ_GUI_ARTBLOB=<path>: load the artwork resources at 0x0CD00000.
     * 0x0E517992 (resource lookup, 1435 records of 44 bytes) resolves pixels
     * at 0x0CD00000 + record[+0x20]; no load segment fills it. The archive is
     * at file offset 0x150000 of the unpacked GUI image. Capped at 0x1200000
     * so it cannot reach the glyph window.
     */
    {
        const char *art = getenv("CDJ_GUI_ARTBLOB");

        if (art && *art) {
            uint8_t *ad;
            gsize al;

            if (!g_file_get_contents(art, (gchar **)&ad, &al, NULL)) {
                error_report("sh7269gui: cannot read art blob '%s'", art);
                exit(1);
            }
            if (al > 0x1200000) {
                al = 0x1200000;         /* never touch the glyph window */
            }
            physical_memory_write(0x0CD00000, ad, al);
            info_report("sh7269gui: art blob '%s' 0x%zx bytes at 0x0CD00000",
                        art, (size_t)al);
            g_free(ad);
        }
    }

    /*
     * Header is [entry][payload start]: word 0 is the entry point (0x0E510790,
     * which starts by configuring the pin function controller), word 1 is
     * 0x000300D0. CDJ_GUI_ENTRY=<addr> overrides the entry.
     */
    entry = ldl_be_p(img);
    {
        const char *e = getenv("CDJ_GUI_ENTRY");

        if (e && *e) {
            entry = (uint32_t)strtoul(e, NULL, 0);
        }
    }

    reset_info = g_new0(Sh7269ResetData, 1);
    reset_info->cpu = cpu;
    reset_info->pc = entry;
    /* Top of SDRAM (not 0x1C..., which is on-chip RAM holding SPI buffers). */
    reset_info->sp = GUI_SDRAM_BASE + GUI_SDRAM_SIZE - 16;
    qemu_register_reset(sh7269_reset, reset_info);

    info_report("sh7269gui: %zu bytes at 0x%08x, entry 0x%08x, sp 0x%08x",
                (size_t)len, GUI_IMAGE_BASE, reset_info->pc, reset_info->sp);
    g_free(img);
}

static void sh7269gui_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-2000NXS2 GUI processor (Renesas SH7269 / SH-2A)";
    mc->init = sh7269gui_init;
    mc->default_cpu_type = TYPE_SH7785_CPU;   /* SH-4A core, built big-endian */
    mc->default_ram_size = 64 * MiB;
    mc->no_floppy = 1;
    mc->no_cdrom = 1;
    mc->no_parallel = 1;
}

DEFINE_MACHINE("sh7269gui", sh7269gui_machine_init)

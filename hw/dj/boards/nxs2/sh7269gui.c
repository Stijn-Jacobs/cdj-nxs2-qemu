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
    {
        /* CDJ_GUI_IRQ_FIX=0: unconditional ack, FIFO order; CDJ_GUI_IRQ_KICK=0:
         * no vCPU kick when presenting. */
        const char *fix = getenv("CDJ_GUI_IRQ_FIX");
        const char *kick = getenv("CDJ_GUI_IRQ_KICK");
        Sh7269IrqOptions irq = {
            .fifo = fix && !strcmp(fix, "0"),
            .no_kick = kick && !strcmp(kick, "0"),
            .debug = getenv("CDJ_GUI_IRQ_DEBUG") != NULL,
        };

        sh7269_irq_init(cpu, &irq);
    }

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

    /* On-chip RAM above the peripherals (0xFFFF0000-0xFFFFFFFF). */
    {
        MemoryRegion *hi = g_new(MemoryRegion, 1);

        memory_region_init_ram(hi, NULL, "sh7269.onchip-hi", 64 * KiB,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0xFFFF0000, hi);
    }

    /*
     * RSPI channel 1 at 0xE800E800: the MAIN <-> GUI link (SH2_RSPCK1 /
     * SH2_SSL10 / SH2_MOSI1 / SH2_MISO1 to MAIN's MSIOF1). Registers as
     * initialised: SPBR 0x02, SPDCR 0x60, SPCMD0 0x0201, SPBFCR 0x32. Its
     * registers are storage; the DMAC moves the data.
     */
    gui_rspi1 = sh7269_rspi_init(sysmem, 0xE800E800, 1, NULL);
    vdc_init(sysmem);
    vdcsys_init(sysmem, cpu);

    /*
     * The firmware's 1 ms RTOS tick, CMI0 at level 8 (IPR12 = 0x8000).
     * CDJ_GUI_CMT_SPEED=<percent> runs it faster than the hardware, and all
     * of the board's timing with it; the firmware redraws every ~30 ticks.
     * CDJ_GUI_CMT_OFF=1 leaves the timer unimplemented.
     */
    if (getenv("CDJ_GUI_CMT_OFF")) {
        create_unimplemented_device("sh7269.cmt", 0xFFFEC000, 0x1000);
    } else {
        const char *sp = getenv("CDJ_GUI_CMT_SPEED");
        Sh7269CmtOptions cmt = {
            .speed_pct = sp ? (unsigned)strtoul(sp, NULL, 0) : 100,
            .cmi0_level = 8,
            .debug = getenv("CDJ_GUI_CMT_DEBUG") != NULL,
        };

        sh7269_cmt_init(sysmem, &cmt);
    }
    /* Port F: the firmware read-modify-writes PFDR0's low byte about 382
     * times a second. CDJ_GUI_PORTF_OFF=1 leaves it unimplemented. */
    if (!getenv("CDJ_GUI_PORTF_OFF")) {
        sh7269_port_init(sysmem, "F");
    }

    spilink_init();
    lcd_init(sysmem, sdram);
    gui_dmac_init(sysmem, cpu);

    /* Unmodelled peripheral blocks. */
    create_unimplemented_device("sh7269.cpg",   0xFFFE0000, 0x8000);
    create_unimplemented_device("sh7269.bsc",   0xFFFC0000, 0x1000);
    sh7269_intc_init(sysmem);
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

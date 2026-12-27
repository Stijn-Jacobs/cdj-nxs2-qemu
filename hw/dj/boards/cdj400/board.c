/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 machine model (ColdFire MCF5249 / SCF5249VM140).
 *
 * Memory map (the CDJ-400's values, which are the defaults):
 *   0x00000000 - 0x001FFFFF  2 MB NOR Flash (IC101 S29AL016D, CS0)
 *   0x10000000 - 0x10017FFF  96 KB on-chip SRAM (64 KB SRAM1 + 32 KB SRAM0)
 *   0x31000000 - 0x32FFFFFF  32 MB SDRAM (IC102 K4S561632H)
 *   0x40000000 - 0x400007FF  MCF5249 MBAR1 (SIM, INTC, Timers, UARTs, QSPI)
 *   0x80000000 - 0x800003FF  MCF5249 MBAR2 (GPIO, Audio/IIS, 2nd INTC, PLLCR)
 *   0xC0000000 - 0xC000FFFF  CS1 Xilinx XC3S50 FPGA
 *   0xD0000000 - 0xD000FFFF  CS3 TD242LP USB OTG
 *
 * The other ColdFire decks on the same board code (the CDJ-800MK2) differ in
 * a few places, which are machine properties given on the command line
 * (-M cdj400,sdram-base=...,usb-chip=off); the SDRAM size is -m:
 *   sdram-base  where the SDRAM starts
 *   flash-size  size of the CS0 flash
 *   fpga-base   where the CS1 FPGA window starts
 *   usb-chip    whether a TD242LP sits on CS3
 *   dsp-chip    whether the DSP56371 hangs off the QSPI bus
 *   rx-words    16-bit words MAIN reads from the panel per packet (12)
 *   tx-words    16-bit words MAIN writes to the panel per frame (57)
 *   carriage-*  a loader carriage behind the FPGA drive word (+0x18): the input
 *               bit it moves, the travel time in ms and the drive words that
 *               take the input low and high
 *   gpio-high   MBAR2 GPIO input bits the board holds high: GPIO_READ (+0x00)
 *               in the low 32 bits, GPIO1_READ (+0xB0) in the high 32 (0)
 */
#include "mcf5249.h"
#include "cdj_getenv.h"
#include "dsp_shi.h"
#include "fpga.h"
#include "td242lp.h"
#include "qemu/error-report.h"
#include "qemu/notify.h"
#include "qemu/units.h"
#include "qapi/error.h"
#include "hw/core/boards.h"
#include "hw/core/loader.h"
#include "hw/block/flash.h"
#include "system/address-spaces.h"
#include "system/blockdev.h"
#include "system/qtest.h"
#include "system/reset.h"
#include "system/runstate.h"
#include "system/system.h"

#define CDJ400_FLASH_BASE   0x00000000
#define CDJ400_FLASH_SIZE   (2 * MiB)
#define CDJ400_SRAM_BASE    0x10000000
#define CDJ400_SRAM_SIZE    (96 * KiB)
#define CDJ400_SDRAM_BASE   0x31000000
#define CDJ400_SDRAM_SIZE   (32 * MiB)

/* What differs between the boards; the defaults are the CDJ-400's. */
typedef struct CDJ400Config {
    uint64_t sdram_base;
    uint64_t flash_size;
    uint64_t fpga_base;
    uint64_t rx_words;
    uint64_t tx_words;
    uint64_t gpio_high;
    uint64_t carriage_bit;
    uint64_t carriage_ms;
    uint64_t carriage_fall;
    uint64_t carriage_rise;
    bool usb_chip;
    bool dsp_chip;
} CDJ400Config;

static CDJ400Config cdj400_config = {
    .sdram_base = CDJ400_SDRAM_BASE,
    .flash_size = CDJ400_FLASH_SIZE,
    .fpga_base = CDJ400_FPGA_BASE,
    .rx_words = CDJ400_FPGA_RX_WORDS,
    .tx_words = CDJ400_FPGA_TX_WORDS,
    .gpio_high = 0,
    .carriage_bit = 64,
    .usb_chip = true,
    .dsp_chip = true,
};

typedef struct CDJ400Board {
    M68kCPU *cpu;
    DeviceState *soc;
    DeviceState *fpga;
    DeviceState *td242lp;
    Notifier exit_notifier;
} CDJ400Board;

static CDJ400Board cdj400_state;

static void cdj400_reset(void *opaque)
{
    CDJ400Board *b = opaque;
    CPUM68KState *env = &b->cpu->env;
    uint32_t init_sp = 0;
    uint32_t init_pc = 0;

    env->vbr = 0;
    env->mbar = MCF5249_MBAR1_BASE | 1;
    env->mbar2 = MCF5249_MBAR2_BASE | 1;
    env->rambar0 = 0x10010001;
    env->rambar1 = 0x10000201;

    address_space_read(&address_space_memory, CDJ400_FLASH_BASE,
                       MEMTXATTRS_UNSPECIFIED, &init_sp, 4);
    address_space_read(&address_space_memory, CDJ400_FLASH_BASE + 4,
                       MEMTXATTRS_UNSPECIFIED, &init_pc, 4);
    env->aregs[7] = be32_to_cpu(init_sp);
    env->pc = be32_to_cpu(init_pc);
}

static void cdj400_exit_report(Notifier *n, void *opaque)
{
    CDJ400Board *b = container_of(n, CDJ400Board, exit_notifier);
    CPUM68KState *env = &b->cpu->env;

    info_report("cdj400: exit pc=0x%08x sr=0x%04x vbr=0x%08x sp=0x%08x",
                env->pc, env->sr, env->vbr, env->aregs[7]);
    mcf5249_soc_exit_report(b->soc);
    cdj400_fpga_exit_report(b->fpga);
    if (b->td242lp) {
        cdj400_td242lp_dump_stats(b->td242lp);
    }
    if (cdj400_config.dsp_chip) {
        cdj400_dsp_shi_exit_report();
    }
}

static void cdj400_init(MachineState *machine)
{
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *sram = g_new(MemoryRegion, 1);
    M68kCPU *cpu;
    DriveInfo *dinfo;

    cpu = M68K_CPU(cpu_create(machine->cpu_type));
    cdj400_state.cpu = cpu;

    /* 2 MB CS0 NOR Flash (S29AL016D70TFI010: AMD 0x0001 / 0x22C4, 32x64 KB). */
    dinfo = drive_get(IF_PFLASH, 0, 0);
    if (!dinfo && !machine->kernel_filename && !qtest_enabled()) {
        error_report("cdj400: pass -drive if=pflash,format=raw,file=flash_cdj400.bin");
        exit(1);
    }
    pflash_cfi02_register(CDJ400_FLASH_BASE, "cdj400.flash",
                          cdj400_config.flash_size,
                          dinfo ? blk_by_legacy_dinfo(dinfo) : NULL,
                          64 * KiB, 1, 2,
                          0x0001, 0x22c4, 0x0000, 0x0000,
                          0x555, 0x2aa, 1);

    /* 96 KB contiguous on-chip SRAM (64 KB SRAM1 + 32 KB SRAM0). */
    memory_region_init_ram(sram, NULL, "cdj400.sram", CDJ400_SRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, CDJ400_SRAM_BASE, sram);

    /* SDRAM, 32 MB unless -m says otherwise. */
    memory_region_add_subregion(sysmem, cdj400_config.sdram_base, machine->ram);

    /* MCF5249 MBAR1 + MBAR2 peripherals + DSP56371 SHI peer. */
    cdj400_state.soc = mcf5249_soc_init(cpu, sysmem);
    mcf5249_soc_set_gpio_high(cdj400_state.soc, cdj400_config.gpio_high);
    if (cdj400_config.dsp_chip) {
        cdj400_dsp_shi_init(cdj400_state.soc);
    }

    /* CS1 XC3S50 FPGA & CS3 TD242LP USB OTG. */
    cdj400_state.fpga = cdj400_fpga_init(sysmem, cdj400_state.soc,
                                         cdj400_config.fpga_base,
                                         cdj400_config.rx_words,
                                         cdj400_config.tx_words,
                                         &(CDJ400Carriage) {
                                             .bit = cdj400_config.carriage_bit,
                                             .ms = cdj400_config.carriage_ms,
                                             .fall = cdj400_config.carriage_fall,
                                             .rise = cdj400_config.carriage_rise,
                                         });
    if (cdj400_config.usb_chip) {
        cdj400_state.td242lp = cdj400_td242lp_init(sysmem, cdj400_state.soc);
    }

    if (!dinfo && machine->kernel_filename) {
        if (load_image_targphys(machine->kernel_filename,
                                cdj400_config.sdram_base, machine->ram_size,
                                &error_fatal) < 0) {
            error_report("cdj400: could not load kernel '%s'",
                         machine->kernel_filename);
            exit(1);
        }
    }

    qemu_register_reset(cdj400_reset, &cdj400_state);
    cdj400_state.exit_notifier.notify = cdj400_exit_report;
    cdj_add_exit_report(&cdj400_state.exit_notifier);
}

static void cdj400_set_usb_chip(Object *obj, bool value, Error **errp)
{
    cdj400_config.usb_chip = value;
}

static bool cdj400_get_usb_chip(Object *obj, Error **errp)
{
    return cdj400_config.usb_chip;
}

static void cdj400_set_dsp_chip(Object *obj, bool value, Error **errp)
{
    cdj400_config.dsp_chip = value;
}

static bool cdj400_get_dsp_chip(Object *obj, Error **errp)
{
    return cdj400_config.dsp_chip;
}

static void cdj400_machine_init(MachineClass *mc)
{
    ObjectClass *oc = OBJECT_CLASS(mc);

    object_class_property_add_uint64_ptr(oc, "sdram-base",
                                         &cdj400_config.sdram_base,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "flash-size",
                                         &cdj400_config.flash_size,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "fpga-base",
                                         &cdj400_config.fpga_base,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "rx-words",
                                         &cdj400_config.rx_words,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "tx-words",
                                         &cdj400_config.tx_words,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "gpio-high",
                                         &cdj400_config.gpio_high,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "carriage-bit",
                                         &cdj400_config.carriage_bit,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "carriage-ms",
                                         &cdj400_config.carriage_ms,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "carriage-fall",
                                         &cdj400_config.carriage_fall,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_uint64_ptr(oc, "carriage-rise",
                                         &cdj400_config.carriage_rise,
                                         OBJ_PROP_FLAG_READWRITE);
    object_class_property_add_bool(oc, "usb-chip", cdj400_get_usb_chip,
                                   cdj400_set_usb_chip);
    object_class_property_add_bool(oc, "dsp-chip", cdj400_get_dsp_chip,
                                   cdj400_set_dsp_chip);
    mc->desc = "Pioneer CDJ-400 (MCF5249)";
    mc->init = cdj400_init;
    mc->default_cpu_type = M68K_CPU_TYPE_NAME("m5249");
    mc->default_ram_size = CDJ400_SDRAM_SIZE;
    mc->default_ram_id = "cdj400.sdram";
}

DEFINE_MACHINE("cdj400", cdj400_machine_init)

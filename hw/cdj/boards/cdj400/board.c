/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 machine model (ColdFire MCF5249 / SCF5249VM140).
 *
 * Memory map:
 *   0x00000000 - 0x001FFFFF  2 MB NOR Flash (IC101 S29AL016D, CS0)
 *   0x10000000 - 0x10017FFF  96 KB on-chip SRAM (64 KB SRAM1 + 32 KB SRAM0)
 *   0x31000000 - 0x32FFFFFF  32 MB SDRAM (IC102 K4S561632H)
 *   0x40000000 - 0x400007FF  MCF5249 MBAR1 (SIM, INTC, Timers, UARTs, QSPI)
 *   0x80000000 - 0x800003FF  MCF5249 MBAR2 (GPIO, Audio/IIS, 2nd INTC, PLLCR)
 *   0xC0000000 - 0xC000FFFF  CS1 Xilinx XC3S50 FPGA (bring-up stub)
 *   0xD0000000 - 0xD000FFFF  CS3 TD242LP USB OTG (bring-up stub)
 */
#include "mcf5249.h"
#include "dsp_shi.h"
#include "fpga.h"
#include "qemu/error-report.h"
#include "qemu/notify.h"
#include "qemu/units.h"
#include "qapi/error.h"
#include "hw/core/boards.h"
#include "hw/core/loader.h"
#include "hw/block/flash.h"
#include "hw/misc/unimp.h"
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
#define CDJ400_USB_BASE     0xd0000000
#define CDJ400_USB_SIZE     (64 * KiB)

typedef struct CDJ400Board {
    M68kCPU *cpu;
    DeviceState *soc;
    DeviceState *fpga;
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

    fprintf(stderr, "cdj400: exit pc=0x%08x sr=0x%04x vbr=0x%08x sp=0x%08x\n",
            env->pc, env->sr, env->vbr, env->aregs[7]);
    mcf5249_soc_exit_report(b->soc);
    cdj400_fpga_exit_report(b->fpga);
    cdj400_dsp_shi_exit_report();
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
    pflash_cfi02_register(CDJ400_FLASH_BASE, "cdj400.flash", CDJ400_FLASH_SIZE,
                          dinfo ? blk_by_legacy_dinfo(dinfo) : NULL,
                          64 * KiB, 1, 2,
                          0x0001, 0x22c4, 0x0000, 0x0000,
                          0x555, 0x2aa, 1);

    /* 96 KB contiguous on-chip SRAM (64 KB SRAM1 + 32 KB SRAM0). */
    memory_region_init_ram(sram, NULL, "cdj400.sram", CDJ400_SRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, CDJ400_SRAM_BASE, sram);

    /* 32 MB SDRAM at 0x31000000. */
    memory_region_add_subregion(sysmem, CDJ400_SDRAM_BASE, machine->ram);

    /* MCF5249 MBAR1 + MBAR2 peripherals + DSP56371 SHI peer. */
    cdj400_state.soc = mcf5249_soc_init(cpu, sysmem);
    cdj400_dsp_shi_init(cdj400_state.soc);

    /* CS1 XC3S50 FPGA & CS3 TD242LP USB OTG stub (logged via -d unimp). */
    cdj400_state.fpga = cdj400_fpga_init(sysmem);
    create_unimplemented_device("cdj400.td242lp", CDJ400_USB_BASE, CDJ400_USB_SIZE);

    if (!dinfo && machine->kernel_filename) {
        if (load_image_targphys(machine->kernel_filename, CDJ400_SDRAM_BASE,
                                CDJ400_SDRAM_SIZE, &error_fatal) < 0) {
            error_report("cdj400: could not load kernel '%s'",
                         machine->kernel_filename);
            exit(1);
        }
    }

    qemu_register_reset(cdj400_reset, &cdj400_state);
    cdj400_state.exit_notifier.notify = cdj400_exit_report;
    qemu_add_exit_notifier(&cdj400_state.exit_notifier);
}

static void cdj400_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-400 (MCF5249)";
    mc->init = cdj400_init;
    mc->default_cpu_type = M68K_CPU_TYPE_NAME("m5249");
    mc->default_ram_size = CDJ400_SDRAM_SIZE;
    mc->default_ram_id = "cdj400.sdram";
}

DEFINE_MACHINE("cdj400", cdj400_machine_init)

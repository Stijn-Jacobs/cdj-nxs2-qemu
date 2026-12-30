/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A board around a TI 66AK2G (Keystone II: a Cortex-A15 and a C66x). The chip
 * is SPRUHY8I's; what differs from board to board comes in as
 * properties, from the model's profile:
 *
 *   -M cdj-k2g,main=<image>,layout=<spec>,image-at=<offset>[,inputs=<pins>]
 *      [,flash=<part>][,panel=<spec>][,panel-idle=<at:value>+...]
 *      [,panel-answers=<bit:value>+...][,lcd=<turn>][,i2c=<chip>+...]
 *      [,audio=<hz>+...][,speed=1000][,stats=on][,hold-dsp=on]
 *      [,speakers=<port>.<serializer>][,faders=<uart>:<length>:<pin>]
 *      [,audio-apart=on]
 *
 * layout says where parts of the images lie in the serial flash, as
 * image:from:length:to joined by +, image being main, dsp, font, picture or
 * sample; without a length, all of it from there. A raw flash image given with
 * -drive if=mtd takes the place of all that and keeps what the firmware
 * writes.
 *
 * panel puts the front panel on an SPI unit, as unit:length:mark:head:ask:main:
 * the bytes in a frame, where 0x1234 goes in it (0: nowhere), its first two
 * bytes, the GPIO input (controller.pin) it asks on and the output that has
 * to rise and fall before it starts. The mark is two places, own/main, where
 * the main chip's frames have it elsewhere. With - for the input the panel
 * does not ask, and each rise of that output starts a frame, or each change of
 * it with :edges behind all else. :words before that if the frame is sent and
 * summed by halfwords. A board with more panels, up to three, names each next
 * one after a +; two that follow each other may watch the same output.
 * panel-idle are more halfwords of the first one's frame, and after a / of the
 * next one's;
 * panel-answers are the values it adds to its first halfword once the main
 * chip has set the bit of that number in its own. Chardevs with the ids
 * "panel", "panel2" and "panel3" are the panels' far ends: a whole frame from
 * there is what the panel reports from then on, all but its first halfword,
 * its mark and its sum, and the main chip's frames go there as they change.
 *
 * lcd is for a board with a screen on the display controller: how many
 * degrees clockwise the picture in memory has to be turned to stand upright,
 * 0 or 90.
 *
 * i2c are chips that are only set up and read back, as bus:address, and
 * :register:value for the register in which a chip names itself; a third
 * number behind it are the bits that clear themselves there.
 *
 * audio is the frames a second the board clocks each of the three audio ports
 * with, 0 or nothing where it does not. speakers is the serializer of a port
 * whose first two slots, left and right, are played on the host, when
 * CDJ_DSP_AUDIO asks for sound.
 *
 * faders is a board of its own for the faders, which sends frames of that many
 * bytes to a UART and pulls a GPIO input (controller.pin) low after each. What
 * is in them comes from outside, over a chardev with the id "faders"; frames
 * from before the firmware takes the pin's interrupt are lost.
 *
 * A chardev with the id "pins" moves GPIO inputs from outside, for what else
 * is on a board: a line for each change, "0.20=1".
 *
 * audio-apart puts the audio ports on virtual time instead of the DSP's.
 * hold-dsp is for tests: the ARM starts the DSP and nothing comes of it.
 *
 * image-at is the flash offset of the image the boot ROM starts: its size and
 * load address, big endian, then the code. The ROM itself is not here. Reset
 * does its part, and the one service boards call afterwards, running a
 * function in monitor mode (SPRUHY8I 4.5), is a few instructions at its
 * address.
 *
 * Memory map (SPRS932, "Memory Map Summary"): ROM at 0, MSMC RAM at
 * 0x0c000000, the DSP's L2 at 0x10800000, the flash window at 0x24000000,
 * DDR at 0x80000000. What nothing answers for below the DDR is reported once
 * a page and reads 0.
 */
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/bswap.h"
#include "qemu/cutils.h"
#include "qemu/error-report.h"
#include "qemu/timer.h"
#include "qapi/error.h"
#include "chardev/char.h"
#include "chardev/char-fe.h"
#include "hw/arm/machines-qom.h"
#include "hw/char/serial-mm.h"
#include "hw/core/boards.h"
#include "hw/core/cpu.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/split-irq.h"
#include "hw/intc/arm_gic.h"
#include "system/address-spaces.h"
#include "system/blockdev.h"
#include "system/reset.h"
#include "system/system.h"
#include "target/arm/cpu-qom.h"
#include "target/arm/cpu.h"
#include "target/arm/gtimer.h"
#include "am335x_edma.h"
#include "am335x_stub.h"
#include "am335x_uart_ext.h"
#include "cdj_mmio_trace.h"
#include "cdj_panel_chr.h"
#include "../common/i2c_regs.h"
#include "k2g.h"

#define PANELS          3
#define TYPE_K2G_MACHINE MACHINE_TYPE_NAME("cdj-k2g")
OBJECT_DECLARE_SIMPLE_TYPE(K2gMachine, K2G_MACHINE)

#define ROM_SIZE        0x40000
#define ROM_MONITOR     0x1000
#define MSMC_BASE       0x0c000000u
#define DSP_L2_BASE     0x10800000u
#define DSP_LOCAL       0x10000000u     /* what the DSP leaves out of it */
#define QSPI_DATA       0x24000000u
#define DDR_BASE        0x80000000u
#define PERIPHBASE      0x02560000u     /* the GIC is 0x1000 in */
#define GIC_IDS         512
#define OSC_HZ          24000000
#define STATS_MS        1000

struct K2gMachine {
    MachineState parent_obj;
    ARMCPU *cpu;
    DeviceState *gic, *edma[2], *gpio[2], *flash, *dsp;
    K2gSysctl *sysctl;
    K2gQspi *qspi;
    uint32_t flash_size;
    bool flash_kept;                    /* the contents came with -drive */
    char *image[5], *layout, *inputs, *flash_model, *audio, *speakers;
    char *panel, *panel_idle, *panel_answers, *faders, *lcd, *i2c;
    SSIBus *spi[4];
    uint32_t boot, speed;
    bool stats, hold_dsp, audio_apart;
    QEMUTimer *stats_timer;
    CharFrontend pins;
    char pins_line[32];
    unsigned pins_len;
};

static const char *const image_names[] = {
    "main", "dsp", "font", "picture", "sample"
};

/* An interrupt by its GIC ID */
static qemu_irq k2g_irq(K2gMachine *m, unsigned id)
{
    return qdev_get_gpio_in(m->gic, id - 32);
}

static SysBusDevice *k2g_map(DeviceState *dev, hwaddr base)
{
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    sysbus_realize_and_unref(sbd, &error_fatal);
    sysbus_mmio_map(sbd, 0, base);
    return sbd;
}

/* The flash as a programmer sees it, on the controller's bus */

/* The last byte of the ID is the size, as a power of two */
static uint32_t flash_ask_size(K2gMachine *m)
{
    uint8_t id = 0;

    qemu_irq_lower(m->qspi->cs);
    ssi_transfer(m->qspi->bus, 0x9f);
    for (int i = 0; i < 3; i++) {
        id = ssi_transfer(m->qspi->bus, 0);
    }
    qemu_irq_raise(m->qspi->cs);
    if (id < 0x14 || id > 0x1b) {
        error_report("k2g: a flash of size code 0x%x", id);
        exit(1);
    }
    return 1u << id;
}

static void flash_begin(K2gMachine *m, uint8_t op, uint8_t op4, uint32_t addr)
{
    bool wide = m->flash_size > 16 * MiB;

    qemu_irq_lower(m->qspi->cs);
    ssi_transfer(m->qspi->bus, wide ? op4 : op);
    for (int i = wide ? 24 : 16; i >= 0; i -= 8) {
        ssi_transfer(m->qspi->bus, addr >> i & 0xff);
    }
}

static void flash_program(K2gMachine *m, const uint8_t *image)
{
    for (uint32_t at = 0; at < m->flash_size; at += 256) {
        unsigned n = 0;

        while (n < 256 && image[at + n] == 0xff) {
            n++;
        }
        if (n == 256) {
            continue;                   /* erased already */
        }
        qemu_irq_lower(m->qspi->cs);
        ssi_transfer(m->qspi->bus, 0x06);
        qemu_irq_raise(m->qspi->cs);
        flash_begin(m, 0x02, 0x12, at);
        for (unsigned i = 0; i < 256; i++) {
            ssi_transfer(m->qspi->bus, image[at + i]);
        }
        qemu_irq_raise(m->qspi->cs);
    }
}

static void flash_read(K2gMachine *m, uint32_t addr, uint8_t *buf, uint32_t len)
{
    flash_begin(m, 0x03, 0x13, addr);
    for (uint32_t i = 0; i < len; i++) {
        buf[i] = ssi_transfer(m->qspi->bus, 0);
    }
    qemu_irq_raise(m->qspi->cs);
}

/* Put the images' parts where the layout has them */
static void k2g_fill_flash(K2gMachine *m)
{
    g_autofree uint8_t *flash = g_malloc(m->flash_size);
    g_auto(GStrv) parts = g_strsplit(m->layout ? m->layout : "", "+", 0);
    char *data[ARRAY_SIZE(image_names)] = { NULL };
    gsize len[ARRAY_SIZE(image_names)] = { 0 };

    memset(flash, 0xff, m->flash_size);
    for (char **p = parts; *p; p++) {
        g_auto(GStrv) f = g_strsplit(*p, ":", 0);
        uint64_t from, size, to;
        int n = -1;

        if (g_strv_length(f) == 4) {
            for (int i = 0; i < ARRAY_SIZE(image_names); i++) {
                n = !strcmp(f[0], image_names[i]) ? i : n;
            }
        }
        size = 0;
        if (n < 0 || qemu_strtou64(f[1], NULL, 0, &from) ||
            (*f[2] && qemu_strtou64(f[2], NULL, 0, &size)) ||
            qemu_strtou64(f[3], NULL, 0, &to)) {
            error_report("k2g: '%s' in the layout is not image:from:length:to",
                         *p);
            exit(1);
        }
        if (!m->image[n]) {
            continue;
        }
        if (!data[n]) {
            GError *err = NULL;

            if (!g_file_get_contents(m->image[n], &data[n], &len[n], &err)) {
                error_report("k2g: %s", err->message);
                exit(1);
            }
        }
        if (!*f[2] && from <= len[n]) {
            size = len[n] - from;
        }
        if (from > len[n] || size > len[n] - from ||
            to > m->flash_size || size > m->flash_size - to) {
            error_report("k2g: '%s' in the layout is past the end of the "
                         "image or of the flash", *p);
            exit(1);
        }
        memcpy(flash + to, data[n] + from, size);
    }
    flash_program(m, flash);
    for (int i = 0; i < ARRAY_SIZE(image_names); i++) {
        g_free(data[i]);
    }
}

/* What the boot ROM does: load the image and enter it, secure, in SVC mode */
static void k2g_reset(MachineState *machine, ResetType type)
{
    K2gMachine *m = K2G_MACHINE(machine);
    g_autofree uint8_t *code = NULL;
    uint8_t head[8];
    uint32_t size, addr;

    qemu_devices_reset(type);

    if (!m->image[0] && !m->flash_kept) {
        return;
    }
    flash_read(m, m->boot, head, sizeof(head));
    size = ldl_be_p(head);
    addr = ldl_be_p(head + 4);
    if (!size || size > MiB || addr < MSMC_BASE ||
        addr - MSMC_BASE > MiB - size) {
        error_report("k2g: no boot image at 0x%x in the flash (size 0x%x, "
                     "address 0x%x)", m->boot, size, addr);
        exit(1);
    }
    code = g_malloc(size);
    flash_read(m, m->boot + sizeof(head), code, size);
    address_space_write(&address_space_memory, addr, MEMTXATTRS_UNSPECIFIED,
                        code, size);
    cpu_set_pc(CPU(m->cpu), addr);
}

static void k2g_rom_init(MemoryRegion *sys)
{
    /* r0 is the function, r1 to r3 its arguments; it runs on the caller's
     * stack, and may leave SCR.NS set for what follows */
    static const uint32_t monitor[] = {
        0xe92d4030,     /* push {r4, r5, lr} */
        0xe10f4000,     /* mrs r4, cpsr */
        0xe1a0500d,     /* mov r5, sp */
        0xe1a0c000,     /* mov ip, r0 */
        0xe1a00001,     /* mov r0, r1 */
        0xe1a01002,     /* mov r1, r2 */
        0xe1a02003,     /* mov r2, r3 */
        0xf1020016,     /* cps #22 */
        0xe1a0d005,     /* mov sp, r5 */
        0xe12fff3c,     /* blx ip */
        0xe121f004,     /* msr cpsr_c, r4 */
        0xe8bd8030,     /* pop {r4, r5, pc} */
    };
    MemoryRegion *rom = g_new(MemoryRegion, 1);
    uint8_t *p;

    memory_region_init_rom(rom, NULL, "k2g.rom", ROM_SIZE, &error_fatal);
    memory_region_add_subregion(sys, 0, rom);
    p = memory_region_get_ram_ptr(rom);
    for (unsigned i = 0; i < ROM_SIZE; i += 4) {
        stl_le_p(p + i, 0xeafffffe);    /* anything else stops here */
    }
    for (unsigned i = 0; i < ARRAY_SIZE(monitor); i++) {
        stl_le_p(p + ROM_MONITOR + 4 * i, monitor[i]);
    }
}

static void k2g_cpu_init(K2gMachine *m)
{
    static const struct { int timer, ppi; } timers[] = {
        { GTIMER_PHYS, 30 }, { GTIMER_VIRT, 27 }, { GTIMER_HYP, 26 },
        { GTIMER_SEC, 29 },
    };
    Object *cpu = object_new(MACHINE(m)->cpu_type);
    SysBusDevice *sbd;

    /* The virtualization extension stays in. No board uses it, but without it
     * SCR.FW keeps non-secure code from clearing CPSR.F, and NORTi takes a set
     * F for "interrupts were off" and never switches tasks after a tick. */
    object_property_set_int(cpu, "reset-cbar", PERIPHBASE, &error_fatal);
    object_property_set_int(cpu, "cntfrq", OSC_HZ, &error_fatal);
    qdev_realize(DEVICE(cpu), NULL, &error_fatal);
    m->cpu = ARM_CPU(cpu);

    m->gic = qdev_new(TYPE_ARM_GIC);
    qdev_prop_set_uint32(m->gic, "revision", 2);
    qdev_prop_set_uint32(m->gic, "num-cpu", 1);
    qdev_prop_set_uint32(m->gic, "num-irq", GIC_IDS);
    qdev_prop_set_bit(m->gic, "has-security-extensions", true);
    /* boards run non-secure and use the interrupts without ever putting them
     * in group 1, so the ROM must have */
    ARM_GIC_COMMON(m->gic)->irq_reset_nonsecure = true;
    sbd = k2g_map(m->gic, PERIPHBASE + 0x1000);
    sysbus_mmio_map(sbd, 1, PERIPHBASE + 0x2000);
    sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(cpu), ARM_CPU_IRQ));
    sysbus_connect_irq(sbd, 1, qdev_get_gpio_in(DEVICE(cpu), ARM_CPU_FIQ));
    for (int i = 0; i < ARRAY_SIZE(timers); i++) {
        qdev_connect_gpio_out(DEVICE(cpu), timers[i].timer,
            qdev_get_gpio_in(m->gic, GIC_IDS - 32 + timers[i].ppi));
    }
}

/* The DSP's own RAM, seen by all at its global address */
static MemoryRegion *k2g_dsp_ram(MemoryRegion *sys, const char *name,
                                 uint32_t base, uint32_t size)
{
    MemoryRegion *mr = g_new(MemoryRegion, 1);

    memory_region_init_ram(mr, NULL, name, size, &error_fatal);
    memory_region_add_subregion(sys, base, mr);
    return mr;
}

static void k2g_dsp_init(K2gMachine *m, MemoryRegion *sys, MemoryRegion *msmc)
{
    static const struct { const char *name; uint32_t base, size; } own[] = {
        { "k2g.dsp-l2", DSP_L2_BASE, MiB },
        { "k2g.dsp-l1p", 0x10e00000, 32 * KiB },
        { "k2g.dsp-l1d", 0x10f00000, 32 * KiB },
    };
    DeviceState *sysctl = DEVICE(m->sysctl);
    K2gDsp *dsp;
    int n = 0;

    m->dsp = qdev_new(TYPE_K2G_DSP);
    dsp = K2G_DSP(m->dsp);
    for (int i = 0; i < ARRAY_SIZE(own); i++) {
        MemoryRegion *mr = k2g_dsp_ram(sys, own[i].name, own[i].base,
                                       own[i].size);

        for (int local = 0; local < 2; local++, n++) {
            dsp->ram[n].base = own[i].base - (local ? DSP_LOCAL : 0);
            dsp->ram[n].size = own[i].size;
            dsp->ram[n].host = memory_region_get_ram_ptr(mr);
        }
    }
    dsp->ram[n].base = MSMC_BASE;
    dsp->ram[n].size = MiB;
    dsp->ram[n++].host = memory_region_get_ram_ptr(msmc);
    dsp->ram[n].base = DDR_BASE;
    dsp->ram[n].size = MACHINE(m)->ram_size;
    dsp->ram[n].host = memory_region_get_ram_ptr(MACHINE(m)->ram);
    dsp->boot = &m->sysctl->cfg.regs[K2G_BOOTCFG_DSP_BOOT / 4];
    qdev_prop_set_uint32(m->dsp, "mhz", m->speed);
    qdev_prop_set_bit(m->dsp, "stats", m->stats);
    qdev_prop_set_bit(m->dsp, "hold", m->hold_dsp);
    qdev_prop_set_bit(m->dsp, "own-clock", !m->audio_apart);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(m->dsp), &error_fatal);
    sysbus_connect_irq(SYS_BUS_DEVICE(sysctl), 0,
        qdev_get_gpio_in_named(m->dsp, "event", K2G_DSP_EVT_IPC));
    sysbus_connect_irq(SYS_BUS_DEVICE(sysctl), 2,
        qdev_get_gpio_in_named(m->dsp, "run", 0));
}

/* speakers=port.serializer, once the ports are there */
static void k2g_speakers_init(K2gMachine *m)
{
    CdjHostAudioCfg cfg = {
        .env = "CDJ_DSP_AUDIO", .voice = "cdj-k2g", .label = "k2g",
        .source = "the DSP's audio port",
    };
    unsigned port, ser;
    K2gMcasp *s;
    char end;

    if (!m->speakers) {
        return;
    }
    if (sscanf(m->speakers, "%u.%u%c", &port, &ser, &end) != 2 || port > 2 ||
        ser >= K2G_MCASP_SERS || !K2G_DSP(m->dsp)->audio[port]->core.hz) {
        error_report("k2g: bad speakers '%s'", m->speakers);
        exit(1);
    }
    s = K2G_DSP(m->dsp)->audio[port];
    cfg.rate = s->core.hz;
    s->hears = true;
    s->heard = ser;
    s->speakers = cdj_host_audio_open(&cfg);
}

/* audio=hz+hz+hz: the audio ports and the clocks the board gives them. What
 * port n sends goes to the chardev audio<n>, if there is one. */
static void k2g_audio_init(K2gMachine *m)
{
    g_auto(GStrv) hz = g_strsplit(m->audio ? m->audio : "", "+", 0);
    unsigned given = g_strv_length(hz);

    if (given > 3) {
        error_report("k2g: three audio ports, not '%s'", m->audio);
        exit(1);
    }
    for (int i = 0; i < 3; i++) {
        /* McASP0 on the first DMA controller, the others on the second */
        static const int event[] = { 24, 48, 50 };
        g_autofree char *name = g_strdup_printf("audio%d", i);
        DeviceState *dev = qdev_new(TYPE_K2G_MCASP);
        DeviceState *edma = m->edma[i > 0];
        unsigned rate = 0;
        SysBusDevice *sbd;

        if (i < given && (qemu_strtoui(hz[i], NULL, 0, &rate) ||
                          rate > 192000)) {
            error_report("k2g: bad audio clock '%s'", hz[i]);
            exit(1);
        }
        if (!m->audio_apart) {
            K2G_MCASP(dev)->clock = &K2G_DSP(m->dsp)->time;
        }
        qdev_prop_set_uint32(dev, "hz", rate);
        if (qemu_chr_find(name)) {
            qdev_prop_set_chr(dev, "chardev", qemu_chr_find(name));
        }
        sbd = k2g_map(dev, 0x02340000 + 0x2000 * i);
        K2G_DSP(m->dsp)->audio[i] = K2G_MCASP(dev);
        sysbus_mmio_map(sbd, 1, 0x21804000 + 0x400 * i);
        qdev_connect_gpio_out_named(dev, "dma-tx", 0,
                                    qdev_get_gpio_in(edma, event[i]));
        qdev_connect_gpio_out_named(dev, "dma-rx", 0,
                                    qdev_get_gpio_in(edma, event[i] + 1));
    }
}

static void k2g_dma_init(K2gMachine *m)
{
    static const hwaddr base[] = { 0x02700000, 0x02728000 };

    for (int i = 0; i < 2; i++) {
        SysBusDevice *sbd;

        m->edma[i] = qdev_new(TYPE_AM335X_EDMA);
        qdev_prop_set_bit(m->edma[i], "trace", m->stats);
        qdev_prop_set_bit(m->edma[i], "regions", true);
        qdev_prop_set_uint32(m->edma[i], "param-sets", 512);
        sbd = k2g_map(m->edma[i], base[i]);
        K2G_DSP(m->dsp)->dma[i].base = base[i];
        K2G_DSP(m->dsp)->dma[i].edma = AM335X_EDMA(m->edma[i]);
        for (int r = 0; r < AM335X_EDMA_REGIONS; r++) {
            qemu_irq gic = k2g_irq(m, 232 + 8 * i + r);

            if (r == 0) {               /* the DSP has region 0 as well */
                DeviceState *both = qdev_new(TYPE_SPLIT_IRQ);

                qdev_prop_set_uint16(both, "num-lines", 2);
                qdev_realize_and_unref(both, NULL, &error_fatal);
                qdev_connect_gpio_out(both, 0, gic);
                qdev_connect_gpio_out(both, 1,
                    qdev_get_gpio_in_named(m->dsp, "event",
                                           K2G_DSP_EVT_EDMA0 + i));
                gic = qdev_get_gpio_in(both, 0);
            }
            sysbus_connect_irq(sbd, 1 + r, gic);
        }
    }
}

static void k2g_i2c_chips(K2gMachine *m, I2CBus *bus, unsigned number)
{
    g_auto(GStrv) chips = g_strsplit(m->i2c ? m->i2c : "", "+", 0);

    for (char **p = chips; *p; p++) {
        g_auto(GStrv) f = g_strsplit(*p, ":", 3);
        unsigned on, addr;
        I2CSlave *chip;

        if (!f[0] || !f[1] || qemu_strtoui(f[0], NULL, 0, &on) || on > 2 ||
            qemu_strtoui(f[1], NULL, 0, &addr) || addr > 0x7f) {
            error_report("k2g: bad i2c '%s'", *p);
            exit(1);
        }
        if (on != number) {
            continue;
        }
        chip = i2c_slave_new(TYPE_CDJ_I2C_REGS, addr);
        if (f[2]) {
            qdev_prop_set_string(DEVICE(chip), "preset", f[2]);
        }
        i2c_slave_realize_and_unref(chip, bus, &error_fatal);
    }
}

typedef struct K2gFaderPin {
    K2gGpioCore *gpio;
    unsigned pin;
} K2gFaderPin;

static bool k2g_faders_heard(void *opaque)
{
    K2gFaderPin *p = opaque;
    const K2gGpioGroup *g = &p->gpio->g[p->pin / 32];

    return p->gpio->binten >> p->pin / 16 & 1 &&
           (g->rising | g->falling) >> p->pin % 32 & 1;
}

/* What a UART hears: the fader board, or what -serial gives it */
static Chardev *k2g_uart_end(K2gMachine *m, unsigned number)
{
    Chardev *board = qemu_chr_find("faders");
    unsigned unit, len, c, pin;
    K2gFaderPin *p;
    int end = 0;

    if (!m->faders) {
        return serial_hd(number);
    }
    if (sscanf(m->faders, "%u:%u:%u.%u%n", &unit, &len, &c, &pin, &end) != 4 ||
        m->faders[end] || unit > 2 || !len || len > UART_FIFO_LENGTH || c > 1 ||
        pin >= (c ? 68 : 144)) {
        error_report("k2g: bad faders '%s'", m->faders);
        exit(1);
    }
    if (unit != number || !board) {
        return serial_hd(number);
    }
    p = g_new(K2gFaderPin, 1);
    p->gpio = &K2G_GPIO(m->gpio[c])->core;
    p->pin = pin;
    return panel_uart_new(board, len, qdev_get_gpio_in(m->gpio[c], pin),
                          k2g_faders_heard, p);
}

static void k2g_serial_init(K2gMachine *m, MemoryRegion *sys)
{
    for (int i = 0; i < 4; i++) {
        DeviceState *dev = qdev_new(TYPE_K2G_SPI);
        SysBusDevice *sbd = k2g_map(dev, 0x21805400 + 0x400 * i);
        DeviceState *edma = m->edma[i / 2];

        m->spi[i] = K2G_SPI(dev)->bus;
        sysbus_connect_irq(sbd, 0, k2g_irq(m, 96 + 2 * i));
        sysbus_connect_irq(sbd, 1, k2g_irq(m, 97 + 2 * i));
        qdev_connect_gpio_out_named(dev, "dma-tx", 0,
                                    qdev_get_gpio_in(edma, 4 + 2 * (i % 2)));
        qdev_connect_gpio_out_named(dev, "dma-rx", 0,
                                    qdev_get_gpio_in(edma, 5 + 2 * (i % 2)));
    }
    for (int i = 0; i < 3; i++) {
        hwaddr uart = 0x02530c00 + 0x400 * i;

        DeviceState *i2c = qdev_new(TYPE_K2G_I2C);

        sysbus_connect_irq(k2g_map(i2c, 0x02530000 + 0x400 * i), 0,
                           k2g_irq(m, 120 + i));
        k2g_i2c_chips(m, K2G_I2C(i2c)->bus, i);
        /* 192 MHz, half the UART PLL's 384, by 16 */
        serial_mm_init(sys, uart, 2, k2g_irq(m, 196 + i), 12000000,
                       k2g_uart_end(m, i), DEVICE_LITTLE_ENDIAN);
        k2g_map(qdev_new(TYPE_AM335X_UART_EXT), uart + 0x20);
    }
}

static void k2g_flash_init(K2gMachine *m)
{
    DriveInfo *drive = drive_get(IF_MTD, 0, 0);
    DeviceState *dev = qdev_new(TYPE_K2G_QSPI);
    SysBusDevice *sbd = k2g_map(dev, 0x02940000);

    sysbus_mmio_map(sbd, 1, QSPI_DATA);
    sysbus_connect_irq(sbd, 0, k2g_irq(m, 230));
    m->qspi = K2G_QSPI(dev);

    m->flash = qdev_new(m->flash_model ? m->flash_model : "w25q64");
    if (drive) {
        qdev_prop_set_drive(m->flash, "drive", blk_by_legacy_dinfo(drive));
        m->flash_kept = true;
    }
    ssi_realize_and_unref(m->flash, m->qspi->bus, &error_fatal);
    qdev_connect_gpio_out_named(dev, "cs", 0,
        qdev_get_gpio_in_named(m->flash, SSI_GPIO_CS, 0));
    qemu_irq_raise(m->qspi->cs);
    m->flash_size = flash_ask_size(m);
    if (!drive) {
        k2g_fill_flash(m);
    }
}

/* An input by its name, "controller.pin" and then what is in after, or NULL */
static qemu_irq k2g_input(K2gMachine *m, const char *name, const char *after)
{
    unsigned c, pin;
    int end = 0;

    if (sscanf(name, "%u.%u%n", &c, &pin, &end) != 2 ||
        strcmp(name + end, after) || c > 1 || pin >= (c ? 68 : 144)) {
        return NULL;
    }
    return qdev_get_gpio_in(m->gpio[c], pin);
}

static int k2g_pins_can_take(void *opaque)
{
    return 64;
}

static void k2g_pins_take(void *opaque, const uint8_t *buf, int len)
{
    K2gMachine *m = opaque;

    for (int i = 0; i < len; i++) {
        char *line = m->pins_line;

        if (buf[i] != '\n') {
            line[m->pins_len] = buf[i];
            m->pins_len = MIN(m->pins_len + 1, sizeof(m->pins_line) - 1);
            continue;
        }
        line[m->pins_len] = 0;
        m->pins_len = 0;
        if (k2g_input(m, line, "=1")) {
            qemu_irq_raise(k2g_input(m, line, "=1"));
        } else if (k2g_input(m, line, "=0")) {
            qemu_irq_lower(k2g_input(m, line, "=0"));
        } else {
            warn_report("k2g: '%s' moves no pin", line);
        }
    }
}

/* inputs=controller.pin+...: the pins the board holds high */
static void k2g_gpio_init(K2gMachine *m)
{
    g_auto(GStrv) pins = g_strsplit(m->inputs ? m->inputs : "", "+", 0);

    for (int i = 0; i < 2; i++) {
        SysBusDevice *sbd;

        m->gpio[i] = qdev_new(TYPE_K2G_GPIO);
        sbd = k2g_map(m->gpio[i], i ? 0x0260a000 : 0x02603000);
        for (int b = 0; b < (i ? 5 : 9); b++) {
            sysbus_connect_irq(sbd, b, k2g_irq(m, (i ? 474 : 464) + b));
        }
    }
    for (char **p = pins; *p; p++) {
        if (!k2g_input(m, *p, "")) {
            error_report("k2g: bad input '%s'", *p);
            exit(1);
        }
        qemu_irq_raise(k2g_input(m, *p, ""));
    }
    if (qemu_chr_find("pins")) {
        qemu_chr_fe_init(&m->pins, qemu_chr_find("pins"), &error_fatal);
        qemu_chr_fe_set_handlers(&m->pins, k2g_pins_can_take, k2g_pins_take,
                                 NULL, NULL, m, NULL, true);
    }
}

/* before: the panel ahead of it, which hands a shared pin of main's on */
static DeviceState *k2g_one_panel(K2gMachine *m, const char *spec,
                                  unsigned number, DeviceState *before)
{
    static const char *const names[PANELS] = {
        "front-panel", "panel2", "panel3"
    };
    g_auto(GStrv) idle = g_strsplit(m->panel_idle ? m->panel_idle : "", "/", 0);
    static const char *const wires[PANELS] = { "panel", "panel2", "panel3" };
    unsigned unit = 0, len = 0, mark = 0, mark_in = 0, head = 0;
    unsigned c = 0, pin = 0, mc = 0, mpin = 0;
    const char *rest = spec;
    DeviceState *dev;
    bool words, led, edges, good;
    int end = 0;

    good = sscanf(spec, "%i:%i:%i%n", (int *)&unit, (int *)&len, (int *)&mark,
                  &end) == 3;
    rest += end;
    end = 0;
    if (good && *rest == '/') {
        good = sscanf(rest, "/%i%n", (int *)&mark_in, &end) == 1;
        rest += end;
        end = 0;
    }
    led = good && sscanf(rest, ":%i:-:%u.%u%n", (int *)&head, &mc, &mpin,
                         &end) == 3;
    good = led || (good && sscanf(rest, ":%i:%u.%u:%u.%u%n", (int *)&head, &c,
                                  &pin, &mc, &mpin, &end) == 5);
    rest += end;
    words = good && g_str_has_prefix(rest, ":words");
    rest += words ? strlen(":words") : 0;
    edges = led && !strcmp(rest, ":edges");
    if (!good || (*rest && !edges) || unit > 3 ||
        head > 0xffff || c > 1 || pin >= (c ? 68 : 144) || mc > 1 ||
        mpin >= (mc ? 68 : 144)) {
        error_report("k2g: bad panel '%s'", spec);
        exit(1);
    }
    dev = qdev_new(TYPE_K2G_PANEL);
    object_property_add_child(OBJECT(m), names[number], OBJECT(dev));
    qdev_prop_set_bit(dev, "words", words);
    qdev_prop_set_bit(dev, "led", led);
    qdev_prop_set_bit(dev, "edges", edges);
    if (number < g_strv_length(idle)) {
        qdev_prop_set_string(dev, "idle", idle[number]);
    }
    if (!number && m->panel_answers) {
        qdev_prop_set_string(dev, "answers", m->panel_answers);
    }
    qdev_prop_set_uint32(dev, "length", len);
    qdev_prop_set_uint32(dev, "mark", mark);
    qdev_prop_set_uint32(dev, "mark-in", mark_in);
    qdev_prop_set_uint16(dev, "head", head);
    qdev_prop_set_bit(dev, "stats", m->stats);
    if (qemu_chr_find(wires[number])) {
        qdev_prop_set_chr(dev, "chardev", qemu_chr_find(wires[number]));
    }
    ssi_realize_and_unref(dev, m->spi[unit], &error_fatal);
    if (!led) {
        qdev_connect_gpio_out_named(dev, "request", 0,
                                    qdev_get_gpio_in(m->gpio[c], pin));
    }
    if (before && qdev_get_gpio_out_connector(m->gpio[mc], NULL, mpin)) {
        qdev_connect_gpio_out_named(before, "next", 0,
                                    qdev_get_gpio_in_named(dev, "main", 0));
    } else {
        qdev_connect_gpio_out(m->gpio[mc], mpin,
                              qdev_get_gpio_in_named(dev, "main", 0));
    }
    return dev;
}

static void k2g_panel_init(K2gMachine *m)
{
    g_auto(GStrv) specs = g_strsplit(m->panel ? m->panel : "", "+", 0);
    DeviceState *before = NULL;

    if (g_strv_length(specs) > PANELS) {
        error_report("k2g: more than %d panels '%s'", PANELS, m->panel);
        exit(1);
    }
    for (int i = 0; specs[i]; i++) {
        before = k2g_one_panel(m, specs[i], i, before);
    }
}

static void k2g_display_init(K2gMachine *m)
{
    DeviceState *dev = qdev_new(TYPE_K2G_DSS);
    unsigned turn = 0;

    if (m->lcd && (qemu_strtoui(m->lcd, NULL, 0, &turn) ||
                   (turn != 0 && turn != 90))) {
        error_report("k2g: bad lcd '%s'", m->lcd);
        exit(1);
    }
    qdev_prop_set_bit(dev, "screen", m->lcd);
    qdev_prop_set_bit(dev, "turned", turn == 90);
    sysbus_connect_irq(k2g_map(dev, 0x02540000), 0, k2g_irq(m, 279));
}

static void k2g_trace_window(MemoryRegion *sys, uint64_t base, uint64_t size)
{
    DeviceState *dev = qdev_new(TYPE_CDJ_MMIO_TRACE);

    qdev_prop_set_uint64(dev, "base", base);
    qdev_prop_set_uint64(dev, "size", size);
    qdev_prop_set_string(dev, "name", "k2g mmio");
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    memory_region_add_subregion_overlap(sys, base,
        sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0), -1000);
}

static void k2g_stats(void *opaque)
{
    K2gMachine *m = opaque;
    CPUState *cs = CPU(m->cpu);
    /* the timer the boards tick by: its deadline moves on while the
     * interrupt is served */
    ARMGenericTimer *tick = &m->cpu->env.cp15.c14_timer[GTIMER_PHYS];

    info_report("k2g: t=%.2fs tick=%" PRIu64 "/%u pc=0x%08" PRIx64
                " lr=0x%08x cpsr=0x%08x %s",
                qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) / 1000.0,
                tick->cval, (unsigned)tick->ctl,
                (uint64_t)CPU_GET_CLASS(cs)->get_pc(cs), m->cpu->env.regs[14],
                cpsr_read(&m->cpu->env),
                arm_is_secure(&m->cpu->env) ? "secure" : "non-secure");
    timer_mod(m->stats_timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + STATS_MS);
}

static void k2g_init(MachineState *machine)
{
    /* the PHY has trained the DDR by the time it is asked: PGSR0's done bits
     * and the PLL's lock, no error */
    static const Am335xStubQuirk phy_quirks[] = {
        { STUB_READ_SET, 0x10, 0x80000fff },
    };
    static const struct { const char *name; hwaddr base; uint64_t size; }
    stubs[] = {
        { "pll controller", 0x02310000, 0x1000 },
        { "edma0 tc0", 0x02760000, 0x1000 },
        { "edma0 tc1", 0x02768000, 0x1000 },
        { "edma1 tc0", 0x027b0000, 0x1000 },
        { "edma1 tc1", 0x027b8000, 0x1000 },
        { "emif", 0x21010000, 0x1000 },
    };
    K2gMachine *m = K2G_MACHINE(machine);
    MemoryRegion *sys = get_system_memory();
    MemoryRegion *msmc = g_new(MemoryRegion, 1);
    DeviceState *dev;
    SysBusDevice *sbd;

    if (!m->speed || m->speed > 4000) {
        error_report("k2g: speed is in MHz");
        exit(1);
    }
    memory_region_add_subregion(sys, DDR_BASE, machine->ram);
    memory_region_init_ram(msmc, NULL, "k2g.msmc", MiB, &error_fatal);
    memory_region_add_subregion(sys, MSMC_BASE, msmc);
    k2g_rom_init(sys);
    k2g_cpu_init(m);

    dev = qdev_new(TYPE_K2G_SYSCTL);
    qdev_prop_set_uint32(dev, "speed-mhz", m->speed);
    sbd = k2g_map(dev, 0x02620000);
    sysbus_mmio_map(sbd, 1, 0x02350000);
    sysbus_connect_irq(sbd, 1, k2g_irq(m, 33));
    m->sysctl = K2G_SYSCTL(dev);
    k2g_dsp_init(m, sys, msmc);

    for (int i = 0; i < 7; i++) {
        dev = qdev_new(TYPE_K2G_TIMER);
        /* CHIP_CLK1 / 6; the main PLL is taken to run at the part's speed */
        qdev_prop_set_uint32(dev, "hz", m->speed * 1000000ull / 6);
        sbd = k2g_map(dev, 0x02200000 + 0x10000 * i);
        sysbus_connect_irq(sbd, 0, k2g_irq(m, 48 + 2 * i));
        sysbus_connect_irq(sbd, 1, k2g_irq(m, 49 + 2 * i));
    }
    k2g_gpio_init(m);
    k2g_dma_init(m);
    k2g_audio_init(m);
    k2g_speakers_init(m);
    k2g_serial_init(m, sys);
    k2g_flash_init(m);
    k2g_panel_init(m);
    k2g_display_init(m);

    am335x_stub_new(sys, "ddr phy", 0x02329000, 0x1000, phy_quirks,
                    ARRAY_SIZE(phy_quirks));
    for (int i = 0; i < ARRAY_SIZE(stubs); i++) {
        am335x_stub_new(sys, stubs[i].name, stubs[i].base, stubs[i].size,
                        NULL, 0);
    }
    k2g_trace_window(sys, 0x01000000, 0x0b000000);
    k2g_trace_window(sys, 0x20000000, 0x04000000);

    if (m->stats) {
        m->stats_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, k2g_stats, m);
        timer_mod(m->stats_timer, STATS_MS);
    }
}

#define STR_PROP(name, field) \
static char *k2g_get_##name(Object *obj, Error **errp) \
{ \
    return g_strdup(K2G_MACHINE(obj)->field); \
} \
static void k2g_set_##name(Object *obj, const char *v, Error **errp) \
{ \
    g_free(K2G_MACHINE(obj)->field); \
    K2G_MACHINE(obj)->field = g_strdup(v); \
}

STR_PROP(main, image[0])
STR_PROP(dsp, image[1])
STR_PROP(font, image[2])
STR_PROP(picture, image[3])
STR_PROP(sample, image[4])
STR_PROP(layout, layout)
STR_PROP(inputs, inputs)
STR_PROP(flash, flash_model)
STR_PROP(panel, panel)
STR_PROP(panel_idle, panel_idle)
STR_PROP(panel_answers, panel_answers)
STR_PROP(faders, faders)
STR_PROP(lcd, lcd)
STR_PROP(i2c, i2c)
STR_PROP(audio, audio)
STR_PROP(speakers, speakers)

static bool k2g_get_stats(Object *obj, Error **errp)
{
    return K2G_MACHINE(obj)->stats;
}

static void k2g_set_stats(Object *obj, bool v, Error **errp)
{
    K2G_MACHINE(obj)->stats = v;
}

static bool k2g_get_hold_dsp(Object *obj, Error **errp)
{
    return K2G_MACHINE(obj)->hold_dsp;
}

static void k2g_set_hold_dsp(Object *obj, bool v, Error **errp)
{
    K2G_MACHINE(obj)->hold_dsp = v;
}

static bool k2g_get_audio_apart(Object *obj, Error **errp)
{
    return K2G_MACHINE(obj)->audio_apart;
}

static void k2g_set_audio_apart(Object *obj, bool v, Error **errp)
{
    K2G_MACHINE(obj)->audio_apart = v;
}

static void k2g_instance_init(Object *obj)
{
    K2gMachine *m = K2G_MACHINE(obj);

    m->speed = 1000;
    object_property_add_uint32_ptr(obj, "speed", &m->speed,
                                   OBJ_PROP_FLAG_READWRITE);
    object_property_set_description(obj, "speed",
        "The part's speed grade in MHz, 600 or 1000");
    object_property_add_uint32_ptr(obj, "image-at", &m->boot,
                                   OBJ_PROP_FLAG_READWRITE);
    object_property_set_description(obj, "image-at",
        "Flash offset of the image the boot ROM starts");
}

static void k2g_class_init(ObjectClass *oc, const void *data)
{
    static const char * const valid_cpu_types[] = {
        ARM_CPU_TYPE_NAME("cortex-a15"),
        NULL
    };
    static const struct {
        const char *name, *help;
        char *(*get)(Object *, Error **);
        void (*set)(Object *, const char *, Error **);
    } props[] = {
        { "main", "Image of the ARM's program", k2g_get_main, k2g_set_main },
        { "dsp", "Image of the DSP's program", k2g_get_dsp, k2g_set_dsp },
        { "font", "Image of the fonts", k2g_get_font, k2g_set_font },
        { "picture", "Image of the pictures",
          k2g_get_picture, k2g_set_picture },
        { "sample", "Image of the sounds", k2g_get_sample, k2g_set_sample },
        { "layout", "What lies where in the flash: image:from:length:to+...",
          k2g_get_layout, k2g_set_layout },
        { "inputs", "GPIO inputs the board holds high: controller.pin+...",
          k2g_get_inputs, k2g_set_inputs },
        { "flash", "The serial flash, a part QEMU knows (w25q64)",
          k2g_get_flash, k2g_set_flash },
        { "panel", "The front panel: SPI unit:length:mark:head:ask:main",
          k2g_get_panel, k2g_set_panel },
        { "panel-idle", "Halfwords of the panels' frames: at:value+.../...",
          k2g_get_panel_idle, k2g_set_panel_idle },
        { "panel-answers", "What the panel answers to the main chip's bits:"
          " bit:value+...", k2g_get_panel_answers, k2g_set_panel_answers },
        { "faders", "A fader board: UART:length of a frame:pin",
          k2g_get_faders, k2g_set_faders },
        { "lcd", "The screen, and how far its picture is turned: 0 or 90",
          k2g_get_lcd, k2g_set_lcd },
        { "i2c", "Chips on the I2C buses: bus:address[:register:value]+...",
          k2g_get_i2c, k2g_set_i2c },
        { "audio", "Frames a second on each audio port: hz+hz+hz",
          k2g_get_audio, k2g_set_audio },
        { "speakers", "What the host plays: audio port.serializer",
          k2g_get_speakers, k2g_set_speakers },
    };
    MachineClass *mc = MACHINE_CLASS(oc);

    mc->desc = "Board with a TI 66AK2G (Cortex-A15 and C66x)";
    mc->init = k2g_init;
    mc->reset = k2g_reset;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a15");
    mc->valid_cpu_types = valid_cpu_types;
    mc->default_ram_size = 256 * MiB;
    mc->default_ram_id = "k2g.ddr";
    mc->max_cpus = 1;
    for (int i = 0; i < ARRAY_SIZE(props); i++) {
        object_class_property_add_str(oc, props[i].name, props[i].get,
                                      props[i].set);
        object_class_property_set_description(oc, props[i].name,
                                              props[i].help);
    }
    object_class_property_add_bool(oc, "stats", k2g_get_stats, k2g_set_stats);
    object_class_property_set_description(oc, "stats",
        "Once a second report where the ARM is");
    object_class_property_add_bool(oc, "audio-apart", k2g_get_audio_apart,
                                   k2g_set_audio_apart);
    object_class_property_set_description(oc, "audio-apart",
        "The audio ports on virtual time, not on the DSP's");
    object_class_property_add_bool(oc, "hold-dsp", k2g_get_hold_dsp,
                                   k2g_set_hold_dsp);
    object_class_property_set_description(oc, "hold-dsp",
        "Debug: keep the DSP from running when the ARM lets it go");
}

static const TypeInfo k2g_info = {
    .name = TYPE_K2G_MACHINE,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(K2gMachine),
    .instance_init = k2g_instance_init,
    .class_init = k2g_class_init,
    .interfaces = arm_machine_interfaces,
};

static void k2g_register(void)
{
    type_register_static(&k2g_info);
}

type_init(k2g_register)

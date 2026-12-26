/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer XDJ-XZ mixer MCU: a Renesas SH7269 (SH-2A, big-endian) running
 * MIXER.bin from a 2 MB serial NOR flash on RSPI0. Machine sh7269mixer.
 *
 * -kernel is the flash image, MIXER.bin as the update carries it. The board
 * boots it as the chip does in serial-flash boot mode: the boot ROM copies
 * the start of the flash to the high-speed RAM at 0xFFF80000 and runs it.
 * That is the loader (its code and literals end at 0xFFF81C00): it reads
 * PG23 to pick the main header (flash 0x20000) or the updater's (0x2000),
 * and copies the image's records over RSPI0. The flash stays on RSPI0, where
 * the firmware reads the D810's boot image (flash 0x180000) and its
 * settings at run time; writes change this run's copy only.
 *
 * Memory: the 2.5 MB large on-chip RAM at 0x1C000000 (uncached mirror
 * 0x3C000000) and the high-speed RAM at 0xFFF80000. The image sets up no
 * SDRAM; its only external area is CS1, the D810's host port.
 *
 * What leaves the machine, by chardev id:
 *   scif3   the i.MX6 link, clocked synchronous slave: the wire as the
 *           i.MX6 clocks it, each byte most significant bit first, and
 *           only while the ready line PJ13 is low (both DMAs armed)
 *   scif4   the PANELM link, clocked synchronous master, 0x60 bytes each
 *           2 ms with PJ9 low around it
 *   aisboot the D810's SPI boot ROM on SCIF7 (master), c6747run -aisboot's
 *           protocol: PF0 is the D810's reset there and the ROM's ready
 *           line drives PC5. Without it SCIF7's bytes are the chardev
 *           scif7's, raw.
 *   hpi     the D810's host port on CS1, hpi1 protocol to c6747run; PF0 is
 *           its reset pin there when there is no aisboot
 *   p<port><bit>  any port pin, one byte '0'/'1' per edge (pj13, pc5, ...)
 *
 * Inside: the two codecs on IIC3 channel 0 (0x9A, 0x22) and the USB hub on
 * channel 2 (0x58), as register banks the firmware writes and reads back.
 */
#include "sh7269.h"
#include "chardev/char.h"
#include "hw/i2c/i2c.h"
#include "qemu/host-utils.h"
#include "uhpi_link.h"
#include "xdjxz.h"

#define MIXER_FLASH_SIZE    (2 * MiB)
#define MIXER_LRAM_BASE     0x1C000000
#define MIXER_LRAM_SIZE     0x280000    /* 2.5 MB, manual table 47.2 */
#define MIXER_HRAM_BASE     0xFFF80000
#define MIXER_HRAM_SIZE     (128 * KiB)
/* The serial-flash boot ROM copies the loader, which ends at 0xFFF81C00. */
#define MIXER_BOOT_COPY     0x2000

/* A 16 Mbit part; the firmware reads the ID (0x1C019BBC) but does not test
 * it. */
static const uint8_t mixer_flash_id[3] = { 0xEF, 0x40, 0x15 };

/* The D810's host port, on CS1 and its uncached address. */
static const UhpiConfig hpi_port = {
    "xdjxz.uhpi", 0x24000000, 0x04000000, true
};

static void mixer_reset(void *opaque)
{
    SuperHCPU *cpu = opaque;
    CPUSH4State *env = &cpu->env;

    cpu_reset(CPU(cpu));
    env->pc = MIXER_HRAM_BASE;
    env->mmucr = 0;
    /* SH-2A has no RB/BL; MD stays for the translator (see the CDJ-850). */
    env->sr &= ~((1u << SR_RB) | (1u << SR_BL));
}

static void mixer_ram(MemoryRegion *sysmem, const char *name, hwaddr base,
                      hwaddr size)
{
    MemoryRegion *r = g_new(MemoryRegion, 1);

    memory_region_init_ram(r, NULL, name, size, &error_fatal);
    memory_region_add_subregion(sysmem, base, r);
}

/*
 * The SSIF is not modelled, so it never requests a transfer: the audio DMAs
 * (DMARS 0x21 SSI0 transmit, 0x2B SSI2 receive, 0x2F SSI3 transmit, armed
 * by ssi_ini 0x1C01A76C) stay armed and never end, where running them at
 * once would flood DEI2-4.
 */
static uint32_t mixer_ssif_ready(void *opaque)
{
    return 0;
}

/*
 * The i.MX6 link. The i.MX6 shifts each byte most significant bit first,
 * the SCIF least significant first, so every byte crosses reversed (the
 * firmware reverses its frames itself, 0x1C013EAA). The i.MX6 clocks a
 * transfer only once PJ13 is low; what it sends before that waits in the
 * chardev.
 */
typedef struct {
    CharFrontend chr;
    Sh7269Scif *scif;
    GByteArray *answer;
    bool ready;
    int left;                   /* bytes of this PJ13-low window still due */
} PlayerLink;

/* The DMA channel moves 0x60 bytes, and the i.MX6 clocks no more than that
 * before PJ13 rises again. */
#define PLAYER_LINK_FRAME 0x60

static void player_link_send(void *opaque, uint8_t byte)
{
    PlayerLink *l = opaque;
    uint8_t wire = revbit8(byte);

    g_byte_array_append(l->answer, &wire, 1);
}

static int player_link_can_receive(void *opaque)
{
    PlayerLink *l = opaque;

    return l->ready ? l->left : 0;
}

static void player_link_receive(void *opaque, const uint8_t *buf, int size)
{
    PlayerLink *l = opaque;
    int i;

    for (i = 0; i < size; i++) {
        uint8_t byte = revbit8(buf[i]);

        sh7269_scif_receive(l->scif, &byte, 1);
    }
    l->left -= size;
    qemu_chr_fe_write_all(&l->chr, l->answer->data, l->answer->len);
    g_byte_array_set_size(l->answer, 0);
}

static void player_link_ready(void *opaque, int n, int level)
{
    PlayerLink *l = opaque;

    l->ready = !level;
    if (l->ready) {
        l->left = PLAYER_LINK_FRAME;
        qemu_chr_fe_accept_input(&l->chr);
    }
}

static void player_link_init(Sh7269Scif *scif, Sh7269Port *port, Chardev *chr)
{
    PlayerLink *l = g_new0(PlayerLink, 1);
    Sh7269ScifPeer peer = { player_link_send, l };

    l->scif = scif;
    l->answer = g_byte_array_new();
    sh7269_scif_set_peer(scif, &peer);
    qemu_chr_fe_init(&l->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&l->chr, player_link_can_receive,
                             player_link_receive, NULL, NULL, l, NULL, true);
    sh7269_port_connect(port, SH7269_PIN('J', 13),
                        qemu_allocate_irq(player_link_ready, l, 0));
}

static void mixer_init(MachineState *machine)
{
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *lram = g_new(MemoryRegion, 1);
    MemoryRegion *lram_mirror = g_new(MemoryRegion, 1);
    Sh7269CmtOptions cmt = { .speed_pct = 100 };
    SuperHCPU *cpu;
    Sh7269Dmac *dmac;
    Sh7269Rspi *rspi0;
    Sh7269Port *port;
    UhpiLink *hpi;
    Sh7269Scif *scif3, *scif7;
    Chardev *d810_boot, *player;
    I2CBus *iic;
    uint8_t *flash;
    gsize len;

    if (!machine->kernel_filename) {
        error_report("sh7269mixer: give the flash image, MIXER.bin, with "
                     "-kernel");
        exit(1);
    }
    if (!g_file_get_contents(machine->kernel_filename, (gchar **)&flash,
                             &len, NULL) || len > MIXER_FLASH_SIZE) {
        error_report("sh7269mixer: cannot read '%s' as a flash image of at "
                     "most 2 MB", machine->kernel_filename);
        exit(1);
    }
    flash = g_realloc(flash, MIXER_FLASH_SIZE);
    memset(flash + len, 0xff, MIXER_FLASH_SIZE - len);

    cpu = SUPERH_CPU(cpu_create(machine->cpu_type));
    sh7269_irq_init(cpu, NULL);

    memory_region_init_ram(lram, NULL, "sh7269.lram", MIXER_LRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, MIXER_LRAM_BASE, lram);
    memory_region_init_alias(lram_mirror, NULL, "sh7269.lram-uncached", lram,
                             0, MIXER_LRAM_SIZE);
    memory_region_add_subregion(sysmem, MIXER_LRAM_BASE | 0x20000000,
                                lram_mirror);
    mixer_ram(sysmem, "sh7269.hram", MIXER_HRAM_BASE, MIXER_HRAM_SIZE);
    /* The cache address and data arrays: no cache is modelled. */
    mixer_ram(sysmem, "sh7269.cache", 0xF0000000, 0x1000000);
    /* SSIF0-5 at 0xFFFF0000: status storage. The firmware's waits on them
     * are bounded (0x1C01AEC4). */
    mixer_ram(sysmem, "sh7269.ssif", 0xFFFF0000, 0x4000);

    sh7269_intc_init(sysmem);
    sh7269_cmt_init(sysmem, &cmt);
    dmac = sh7269_dmac_init(sysmem, cpu, NULL);
    port = sh7269_port_init(sysmem, "ABCDEFGHJ");
    {
        static const uint8_t ssif_dmars[] = { 0x21, 0x2B, 0x2F };
        Sh7269DmaPeer ssif = { mixer_ssif_ready, NULL };
        unsigned i;

        for (i = 0; i < ARRAY_SIZE(ssif_dmars); i++) {
            sh7269_dmac_peer(dmac, ssif_dmars[i], &ssif);
        }
    }

    rspi0 = sh7269_rspi_init(sysmem, 0xE800E000, 0, dmac);
    sh7269_spiflash_attach(rspi0, flash, MIXER_FLASH_SIZE, mixer_flash_id);

    scif3 = sh7269_scif_init(sysmem, 0xE8008800, 3, dmac, NULL);
    player = qemu_chr_find("scif3");
    if (player) {
        player_link_init(scif3, port, player);
    }
    sh7269_scif_init(sysmem, 0xE8009000, 4, dmac, qemu_chr_find("scif4"));
    d810_boot = qemu_chr_find("aisboot");
    scif7 = sh7269_scif_init(sysmem, 0xE800A800, 7, dmac,
                             d810_boot ? NULL : qemu_chr_find("scif7"));
    sh7269_mtu2_init(sysmem);
    sh7269_adc_init(sysmem);

    iic = sh7269_iic3_init(sysmem, 0xFFFEE000, 0);
    i2c_slave_create_simple(iic, TYPE_CDJ_I2C_REGS, 0x9A >> 1);
    i2c_slave_create_simple(iic, TYPE_CDJ_I2C_REGS, 0x22 >> 1);
    iic = sh7269_iic3_init(sysmem, 0xFFFEE800, 2);
    i2c_slave_create_simple(iic, TYPE_CDJ_I2C_REGS, 0x58 >> 1);

    hpi = uhpi_link_init(sysmem, &hpi_port, qemu_chr_find("hpi"));
    if (d810_boot) {
        AisbootLink *ais = aisboot_link_init(scif7, d810_boot,
            sh7269_port_input(port, SH7269_PIN('C', 5)));

        sh7269_port_connect(port, SH7269_PIN('F', 0),
                            aisboot_link_reset_pin(ais));
    } else {
        sh7269_port_connect(port, SH7269_PIN('F', 0),
                            uhpi_link_reset_pin(hpi));
    }
    sh7269_port_attach_chardevs(port);

    create_unimplemented_device("sh7269.cpg", 0xFFFE0000, 0x10000);
    create_unimplemented_device("sh7269.bsc", 0xFFFC0000, 0x2000);
    create_unimplemented_device("sh7269.periph", 0xE8000000, 0x20000);

    /* The boot ROM's copy of the loader, made again at every reset. */
    rom_add_blob_fixed("sh7269mixer.loader", flash, MIXER_BOOT_COPY,
                       MIXER_HRAM_BASE);
    qemu_register_reset(mixer_reset, cpu);
    info_report("sh7269mixer: %zu-byte flash image, loader at 0x%08x",
                (size_t)len, MIXER_HRAM_BASE);
}

static void sh7269mixer_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer XDJ-XZ mixer MCU (Renesas SH7269 / SH-2A)";
    mc->init = mixer_init;
    mc->default_cpu_type = TYPE_SH2A_CPU;
    mc->no_floppy = 1;
    mc->no_cdrom = 1;
    mc->no_parallel = 1;
}

DEFINE_MACHINE("sh7269mixer", sh7269mixer_machine_init)

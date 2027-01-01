/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The mixer MCU of the XDJ-XZ and the DJM-750MK2 and DJM-450: a Renesas
 * SH7269 (SH-2A, big-endian) running from a 2 MB serial NOR flash on RSPI0.
 * Machine sh7269mixer; the addresses below are the XDJ-XZ's MIXER.bin's
 * unless they name another player.
 *
 * -kernel (or main=) is the flash image: MIXER.bin as the XDJ-XZ's update
 * carries it, the sections of a DJM's laid out as in its flash. The board
 * boots it as the chip does in serial-flash boot mode: the boot ROM copies
 * the start of the flash to the high-speed RAM at 0xFFF80000 and runs it.
 * That is the loader (its code and literals end at 0xFFF81C00): it reads
 * PG23 to pick the main header (flash 0x20000) or the updater's (0x2000),
 * and copies the image's records over RSPI0. The flash stays on RSPI0, where
 * the firmware reads the D810's boot image (flash 0x180000) and its
 * settings at run time; writes change this run's copy only.
 *
 * A DJM-750MK2 has two of these chips, each a machine of its own: their
 * registers have the same addresses, and nothing is shared but wires. Both
 * run one loader, which reads PG0 for the program (high SH0, flash 0x90000;
 * low SH1, 0x110000) and PG26 for the updaters (high). high=pg0 straps SH0.
 * The wires between them are chardevs: scif7 to scif7 (SH0 clocks 100-byte
 * frames), and PJ27 of each to PC5, IRQ0, of the other. Its DSP hangs on
 * SH0's host port like the XDJ-XZ's, and is booted over it: the program waits
 * for PC7 to go low (1C08926E), the DSP's boot ROM saying with HINT that it is
 * ready (hint=pc7), before it reads the port.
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
 *   speakers  the master's sound, for the host to play at the rate fs=
 *   phones  the headphones' sound, the same way, on its audiodev "headphones"
 *   p<port><bit>  any port pin, one byte '0'/'1' per edge (pj13, pc5, ...)
 *
 * The audio ports (SSIF) are clocked from outside, by the frame rate fs=.
 * The DJM-750MK2's programs set them up as slaves and feed them by DMA, with
 * an interrupt at the end of each block (ssi_ini, SH0 0xFFF8E428, SH1
 * 0xFFF8E4E0). Without fs=, as on the XDJ-XZ (0x1C01A76C), no clock runs
 * and no block ends. Nothing is connected to them yet: silence comes in.
 *
 * Inside: the codecs on IIC3 channel 0 (iic0=, the XDJ-XZ's 0x9A and 0x22) and
 * the USB hub on channel 2 (0x58), as register banks the firmware writes and
 * reads back.
 */
#include "sh7269.h"
#include "cdj_speaker_chr.h"
#include "chardev/char.h"
#include "hw/i2c/i2c.h"
#include "qemu/cutils.h"
#include "qemu/host-utils.h"
#include "uhpi_link.h"
#include "xdjxz.h"

#define TYPE_SH7269_MIXER   MACHINE_TYPE_NAME("sh7269mixer")
OBJECT_DECLARE_SIMPLE_TYPE(Sh7269Mixer, SH7269_MIXER)

struct Sh7269Mixer {
    MachineState parent;
    char *main, *high, *iic0, *hint, *fs;
};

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

/* The host port of the D810 or C6747, on CS1 and its uncached address. */
static const UhpiConfig hpi_port = {
    "xdjxz.uhpi", 0x24000000, 0x04000000, true
};
/* The mixers whose SH0 loads the DSP through it: SH0 waits for most of its
 * reads there, so they go through memory shared with the DSP's program. The
 * D810 beside a player has its program from SCIF7 and stays on the socket,
 * where no drop-out in its sound was found; two of three starts with shared
 * memory had some. */
static const UhpiConfig hpi_port_shared = {
    "xdjxz.uhpi", 0x24000000, 0x04000000, true, .shared = true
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
 * The i.MX6 link. The i.MX6 shifts each byte most significant bit first,
 * the SCIF least significant first, so every byte crosses reversed (the
 * firmware reverses its frames itself, 0x1C013EAA). The i.MX6 clocks a
 * transfer only once PJ13 is low; what it sends before that waits in the
 * chardev.
 */
typedef struct {
    CharFrontend chr;
    Sh7269Scif *scif;
    Sh7269Dmac *dmac;
    GByteArray *answer;
    bool ready;
    int left;                   /* bytes of this PJ13-low window still due */
} PlayerLink;

/*
 * The i.MX6 clocks one packet for each time PJ13 goes low: as many bytes as
 * the firmware has just armed its receive DMA for. 0x60 in the mixer's
 * program, 0x410 in its updater (0x1C000F76).
 */
#define PLAYER_LINK_RX_DMARS ((0x20 + 3) << 2 | 2)      /* SCIF3 RXI */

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
        l->left = sh7269_dmac_left(l->dmac, PLAYER_LINK_RX_DMARS);
        qemu_chr_fe_accept_input(&l->chr);
    }
}

static void player_link_init(Sh7269Scif *scif, Sh7269Dmac *dmac,
                             Sh7269Port *port, Chardev *chr)
{
    PlayerLink *l = g_new0(PlayerLink, 1);
    Sh7269ScifPeer peer = { player_link_send, l };

    l->scif = scif;
    l->dmac = dmac;
    l->answer = g_byte_array_new();
    sh7269_scif_set_peer(scif, &peer);
    qemu_chr_fe_init(&l->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&l->chr, player_link_can_receive,
                             player_link_receive, NULL, NULL, l, NULL, true);
    sh7269_port_connect(port, SH7269_PIN('J', 13),
                        qemu_allocate_irq(player_link_ready, l, 0));
}

/* The board's straps: input pins it ties high. */
static void mixer_straps(Sh7269Port *port, const char *pins)
{
    g_auto(GStrv) names = g_strsplit(pins ? pins : "", "+", -1);
    unsigned i;

    for (i = 0; names[i]; i++) {
        int pin = sh7269_port_pin(names[i]);

        if (pin < 0) {
            error_report("sh7269mixer: high=%s names no pin p<port><bit>",
                         names[i]);
            exit(1);
        }
        sh7269_port_set_input(port, pin, true);
    }
}

/* Register banks on an I2C bus, at 8-bit addresses as firmware has them. */
static void mixer_i2c_regs(I2CBus *bus, const char *addrs)
{
    g_auto(GStrv) names = g_strsplit(addrs, "+", -1);
    unsigned i;

    for (i = 0; names[i] && strcmp(names[0], "none"); i++) {
        uint64_t addr;

        if (parse_uint_full(names[i], 16, &addr) || addr > 0xfe || addr & 1) {
            error_report("sh7269mixer: iic0=%s is no list of 8-bit write "
                         "addresses such as 0x9a+0x22", addrs);
            exit(1);
        }
        i2c_slave_create_simple(bus, TYPE_CDJ_I2C_REGS, addr >> 1);
    }
}

static uint32_t mixer_frame_rate(const char *fs)
{
    uint64_t hz = 0;

    if (fs && (parse_uint_full(fs, 10, &hz) || hz > 192000)) {
        error_report("sh7269mixer: fs=%s is no frame rate up to 192000",
                     fs);
        exit(1);
    }
    return hz;
}

static void mixer_init(MachineState *machine)
{
    Sh7269Mixer *m = SH7269_MIXER(machine);
    const char *image = m->main ? m->main : machine->kernel_filename;
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *lram = g_new(MemoryRegion, 1);
    MemoryRegion *lram_mirror = g_new(MemoryRegion, 1);
    Sh7269CmtOptions cmt = { .speed_pct = 100 };
    Sh7269SsifClocks audio = { .outside_fs = mixer_frame_rate(m->fs) };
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

    if (!image) {
        error_report("sh7269mixer: give the flash image with -kernel or "
                     "main=");
        exit(1);
    }
    if (!g_file_get_contents(image, (gchar **)&flash, &len, NULL) || len > MIXER_FLASH_SIZE) {
        error_report("sh7269mixer: cannot read '%s' as a flash image of at "
                     "most 2 MB", image);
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

    sh7269_intc_init(sysmem);
    sh7269_cmt_init(sysmem, &cmt);
    dmac = sh7269_dmac_init(sysmem, cpu, NULL);
    port = sh7269_port_init(sysmem, "ABCDEFGHJ");
    sh7269_ssif_init(sysmem, dmac, &audio);

    rspi0 = sh7269_rspi_init(sysmem, 0xE800E000, 0, dmac);
    sh7269_spiflash_attach(rspi0, flash, MIXER_FLASH_SIZE, mixer_flash_id);

    scif3 = sh7269_scif_init(sysmem, 0xE8008800, 3, dmac, NULL);
    player = qemu_chr_find("scif3");
    if (player) {
        player_link_init(scif3, dmac, port, player);
    }
    sh7269_scif_init(sysmem, 0xE8009000, 4, dmac, qemu_chr_find("scif4"));
    d810_boot = qemu_chr_find("aisboot");
    scif7 = sh7269_scif_init(sysmem, 0xE800A800, 7, dmac,
                             d810_boot ? NULL : qemu_chr_find("scif7"));
    sh7269_mtu2_init(sysmem);
    sh7269_adc_init(sysmem);

    iic = sh7269_iic3_init(sysmem, 0xFFFEE000, 0);
    mixer_i2c_regs(iic, m->iic0);
    iic = sh7269_iic3_init(sysmem, 0xFFFEE800, 2);
    i2c_slave_create_simple(iic, TYPE_CDJ_I2C_REGS, 0x58 >> 1);

    hpi = uhpi_link_init(sysmem, d810_boot ? &hpi_port : &hpi_port_shared,
                         qemu_chr_find("hpi"));
    if (d810_boot) {
        AisbootLink *ais = aisboot_link_init(scif7, d810_boot,
            sh7269_port_input(port, SH7269_PIN('C', 5)));

        sh7269_port_connect(port, SH7269_PIN('F', 0),
                            aisboot_link_reset_pin(ais));
    } else {
        sh7269_port_connect(port, SH7269_PIN('F', 0),
                            uhpi_link_reset_pin(hpi));
    }
    if (m->hint) {
        int pin = sh7269_port_pin(m->hint);

        if (pin < 0) {
            error_report("sh7269mixer: hint=%s is no pin p<port><bit>",
                         m->hint);
            exit(1);
        }
        uhpi_link_connect_hint(hpi, sh7269_port_input(port, pin));
    }
    sh7269_port_attach_chardevs(port);
    mixer_straps(port, m->high);
    if (audio.outside_fs) {
        cdj_speaker_chr_new(qemu_chr_find("speakers"), "sh7269mixer",
                            audio.outside_fs, "the mixer's master", NULL);
        cdj_speaker_chr_new(qemu_chr_find("phones"), "sh7269mixer headphones",
                            audio.outside_fs, "the mixer's headphones",
                            "headphones");
    }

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

#define MIXER_STR_PROP(field) \
static char *mixer_get_##field(Object *obj, Error **errp) \
{ \
    return g_strdup(SH7269_MIXER(obj)->field); \
} \
static void mixer_set_##field(Object *obj, const char *value, Error **errp) \
{ \
    g_free(SH7269_MIXER(obj)->field); \
    SH7269_MIXER(obj)->field = g_strdup(value); \
}

MIXER_STR_PROP(main)
MIXER_STR_PROP(high)
MIXER_STR_PROP(iic0)
MIXER_STR_PROP(hint)
MIXER_STR_PROP(fs)

static void mixer_instance_init(Object *obj)
{
    SH7269_MIXER(obj)->iic0 = g_strdup("0x9a+0x22");
}

static void mixer_class_init(ObjectClass *oc, const void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);

    mc->desc = "Pioneer mixer MCU (Renesas SH7269 / SH-2A)";
    mc->init = mixer_init;
    mc->default_cpu_type = TYPE_SH2A_CPU;
    mc->no_floppy = 1;
    mc->no_cdrom = 1;
    mc->no_parallel = 1;
    object_class_property_add_str(oc, "main", mixer_get_main, mixer_set_main);
    object_class_property_set_description(oc, "main",
        "The flash image, in place of -kernel");
    object_class_property_add_str(oc, "high", mixer_get_high, mixer_set_high);
    object_class_property_set_description(oc, "high",
        "Input pins the board ties high, p<port><bit> joined with +");
    object_class_property_add_str(oc, "iic0", mixer_get_iic0, mixer_set_iic0);
    object_class_property_set_description(oc, "iic0",
        "8-bit write addresses of the chips on IIC channel 0, joined with +, "
        "or none");
    object_class_property_add_str(oc, "hint", mixer_get_hint, mixer_set_hint);
    object_class_property_set_description(oc, "hint",
        "The input pin the DSP's host interrupt HINT is wired to");
    object_class_property_add_str(oc, "fs", mixer_get_fs,
                                  mixer_set_fs);
    object_class_property_set_description(oc, "fs",
        "Frames a second the board clocks the audio ports at; without it "
        "they stand still");
}

static const TypeInfo mixer_machine_info = {
    .name = TYPE_SH7269_MIXER,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(Sh7269Mixer),
    .instance_init = mixer_instance_init,
    .class_init = mixer_class_init,
};

static void mixer_machine_register(void)
{
    type_register_static(&mixer_machine_info);
}

type_init(mixer_machine_register)

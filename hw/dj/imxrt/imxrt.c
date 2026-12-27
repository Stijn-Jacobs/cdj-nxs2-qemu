/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * NXP i.MX RT10xx (Cortex-M7) machine, for the MCU firmware the players
 * carry: the XDJ-AZ's mixer, deck and panel controllers and the XDJ-XZ and
 * XDJ-RX3 jog-display CPUs.
 *
 *   -M imxrt10xx,part=1050 -kernel <image>
 *
 * The image is the flash from 0x60000000, as S-records (.mot, gzipped or
 * not) or a plain binary. It boots the way the ROM boots a FlexSPI NOR
 * image: the IVT at 0x60001000, its DCD run, then SP and PC from the vector
 * table the IVT's entry names. The ROM itself is not there.
 *
 * Memory map (RT1050/RT1060 reference manuals, "System Memory Map"):
 *   0x00000000  ITCM         FlexRAM; the image sets the ITCM/DTCM/OCRAM
 *   0x20000000  DTCM         split itself (IOMUXC_GPR17), so each window is
 *   0x20200000  OCRAM        mapped at the part's whole FlexRAM size
 *   0x40000000  peripherals  AIPS-1..4
 *   0x60000000  FlexSPI      XIP window onto the image
 *   0x70000000  FlexSPI2     RT1064 in-package flash
 *   0x80000000  SEMC         SDRAM, -m (32 MB by default)
 */
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/error-report.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "qapi/error.h"
#include "hw/arm/armv7m.h"
#include "hw/core/cpu.h"
#include "hw/arm/boot.h"
#include "hw/arm/machines-qom.h"
#include "hw/core/boards.h"
#include "hw/core/clock.h"
#include "hw/core/irq.h"
#include "hw/core/loader.h"
#include "hw/core/qdev-clock.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/display/imx6ul_lcdif.h"
#include "hw/gpio/imx_gpio.h"
#include "hw/timer/imx_gpt.h"
#include "chardev/char.h"
#include "chardev/char-fe.h"
#include "exec/translation-block.h"
#include "system/address-spaces.h"
#include "system/reset.h"
#include "system/system.h"
#include "imxrt.h"
#include "imxrt_image.h"

#define FLEXSPI_BASE  0x60000000u
#define FLEXSPI_SIZE  (64 * MiB)
#define FLEXSPI2_BASE 0x70000000u
#define ROM_BASE      0x00200000u
#define SDRAM_BASE    0x80000000u
#define CCM_BASE      0x400FC000u

typedef struct ImxrtPart {
    const char *name;
    uint32_t flexram, ocram2, flash2;
    uint32_t hz;
    unsigned irqs;
} ImxrtPart;

static const ImxrtPart imxrt_parts[] = {
    { "1010", 128 * KiB, 0, 0, 500000000, 80 },
    { "1020", 256 * KiB, 0, 0, 500000000, 160 },
    { "1050", 512 * KiB, 0, 0, 600000000, 160 },
    { "1060", 512 * KiB, 512 * KiB, 0, 600000000, 160 },
    { "1064", 512 * KiB, 512 * KiB, 4 * MiB, 600000000, 160 },
};

/* The Cortex-M7's DWT cycle counter, which the firmware's delays poll, and
 * DEMCR, whose TRCENA turns the DWT on. QEMU's M profile has neither. The
 * count runs at the core clock on the virtual clock. */
typedef struct ImxrtDwt {
    MemoryRegion mr, demcr_mr;
    uint32_t hz, ctrl, demcr;
    uint64_t start;             /* core cycles when the count was 0 */
    uint32_t stopped;           /* the count while CYCCNTENA is clear */
} ImxrtDwt;

#define TYPE_IMXRT_MACHINE MACHINE_TYPE_NAME("imxrt10xx")
OBJECT_DECLARE_SIMPLE_TYPE(ImxrtMachine, IMXRT_MACHINE)

struct ImxrtMachine {
    MachineState parent_obj;
    char *part, *high, *dsprom, *start, *gap;
    ARMv7MState armv7m;
    Clock *cpuclk, *refclk;
    MemoryRegion itcm, dtcm, ocram, rom, flexspi, flash2, lcdif_ctrl;
    DeviceState *gpio[5], *lpspi[4];
    qemu_irq high_pin;
    ImxrtDwt dwt;
    QEMUTimer *idle_timer;
    uint32_t idle_site;         /* where the WFI went, 0 before that */
    ImxrtRegs *ccm;
    uint32_t hz;
};

/* Status bits the SDK's clock and power code waits for: the PLL locks, the
 * DCDC and 24 MHz oscillator ready bits, the RTWDOG unlock. */
static const ImxrtRegRule ccm_analog_rules[] = {
    { 0x000, 1u << 31, 0 },     /* PLL_ARM LOCK      */
    { 0x010, 1u << 31, 0 },     /* PLL_USB1 LOCK     */
    { 0x020, 1u << 31, 0 },     /* PLL_USB2 LOCK     */
    { 0x030, 1u << 31, 0 },     /* PLL_SYS LOCK      */
    { 0x070, 1u << 31, 0 },     /* PLL_AUDIO LOCK    */
    { 0x0A0, 1u << 31, 0 },     /* PLL_VIDEO LOCK    */
    { 0x0E0, 1u << 31, 0 },     /* PLL_ENET LOCK     */
    { 0x150, 1u << 15, 0 },     /* MISC0 OSC_XTALOK  */
    { 0x270, 1u << 16, 0 },     /* XTALOSC24M LOWPWR_CTRL XTALOSC_PWRUP_STAT */
    { 0x110, 1u << 17, 0 },     /* PMU REG_1P1 OK_VDD1P1 */
    { 0x120, 1u << 17, 0 },     /* PMU REG_3P0 OK_VDD3P0 */
    { 0x130, 1u << 17, 0 },     /* PMU REG_2P5 OK_VDD2P5 */
    { 0 },
};

static const ImxrtRegRule ccm_rules[] = {
    { 0x008, 1u << 5, 0 },      /* CSR OSC_STABLE    */
    { 0x048, 0, 0xFFFFFFFF },   /* CDHIPR: no divider handshake pending */
    { 0 },
};

static const ImxrtRegInit ccm_init[] = {
    { 0x14, 0x000A8300 },       /* CBCDR reset: IPG = AHB / 4 */
    { 0 },
};

static const ImxrtRegRule dcdc_rules[] = {
    { 0x000, 1u << 31, 0 },     /* REG0 STS_DC_OK    */
    { 0 },
};

static const ImxrtRegRule rtwdog_rules[] = {
    { 0x000, 3u << 10, 0 },     /* CS ULK, RCS       */
    { 0 },
};

static const ImxrtRegRule ocotp_rules[] = {
    { 0x000, 0, 3u << 8 },      /* CTRL BUSY, ERROR  */
    { 0 },
};

static const ImxrtRegRule semc_rules[] = {
    { 0x03C, 1u << 0, 0 },      /* INTR IPCMDDONE    */
    { 0x040, 1u << 0, 0 },      /* STS0 IDLE         */
    { 0 },
};

static const ImxrtRegRule usb_rules[] = {
    { 0x818, 1u << 31, 0 },     /* USBNC OTG1 PHY_CTRL_0 UTMI_CLK_VLD */
    { 0x81C, 1u << 31, 0 },     /* USBNC OTG2 PHY_CTRL_0 UTMI_CLK_VLD */
    { 0 },
};

static const ImxrtRegInit ccm_analog_init[] = {
    { 0x000, 0x00013063 },      /* PLL_ARM as the ROM leaves it */
    { 0x030, 0x00012001 },      /* PLL_SYS, 528 MHz  */
    { 0x010, 0x00012000 },      /* PLL_USB1          */
    { 0 },
};

static const struct {
    uint32_t base, size;
    const char *name;
    bool sct;
    const ImxrtRegRule *rules;
    const ImxrtRegInit *init;
} imxrt_plain[] = {
    { 0x400D8000, 0x1000, "imxrt.ccm_analog", true, ccm_analog_rules, ccm_analog_init },
    { CCM_BASE, 0x4000, "imxrt.ccm", false, ccm_rules, ccm_init },
    { 0x40080000, 0x4000, "imxrt.dcdc", false, dcdc_rules, NULL },
    { 0x400F8000, 0x4000, "imxrt.src", false, NULL, NULL },
    { 0x400F4000, 0x4000, "imxrt.gpc", false, NULL, NULL },
    { 0x400AC000, 0x4000, "imxrt.iomuxc_gpr", false, NULL, NULL },
    { 0x401F8000, 0x4000, "imxrt.iomuxc", false, NULL, NULL },
    { 0x400A8000, 0x4000, "imxrt.iomuxc_snvs", false, NULL, NULL },
    { 0x400A4000, 0x4000, "imxrt.iomuxc_snvs_gpr", false, NULL, NULL },
    { 0x400B8000, 0x4000, "imxrt.wdog1", false, NULL, NULL },
    { 0x400D0000, 0x4000, "imxrt.wdog2", false, NULL, NULL },
    { 0x400BC000, 0x4000, "imxrt.rtwdog", false, rtwdog_rules, NULL },
    { 0x401F4000, 0x4000, "imxrt.ocotp", false, ocotp_rules, NULL },
    { 0x402F0000, 0x4000, "imxrt.semc", false, semc_rules, NULL },
    { 0x402E0000, 0x1000, "imxrt.usb", false, usb_rules, NULL },
};

/* NVIC lines and DMAMUX sources, RT1050/RT1060 reference manual tables. */
#define IRQ_DMA0      0         /* 0-15, each for channels n and n + 16 */
#define IRQ_DMA_ERROR 16
#define IRQ_LPUART1   20
#define IRQ_LPI2C1    28
#define IRQ_LPSPI1    32
#define IRQ_LCDIF     42
#define IRQ_PXP       44
#define IRQ_GPT1      100
#define IRQ_PIT       122
#define IRQ_ADC_ETC   118       /* 118-120, DONE0-2 */
#define IRQ_TMR1      133       /* 133-136 */

static const uint32_t lpspi_base[4] = {
    0x40394000, 0x40398000, 0x4039C000, 0x403A0000,
};
static const unsigned lpspi_dma_rx[4] = { 13, 77, 15, 79 };
static const unsigned lpuart_dma_rx[8] = { 3, 67, 5, 69, 7, 71, 9, 73 };
static const uint32_t gpio_base[5] = {
    0x401B8000, 0x401BC000, 0x401C0000, 0x401C4000, 0x400C0000,
};
static const unsigned gpio_irq[5] = { 80, 82, 84, 86, 88 };

/* CCM CBCDR and CSCMR1. The core runs on AHB_CLK_ROOT, so AHB is the part's
 * core clock; IPG divides it, and PERCLK divides IPG or the 24 MHz crystal. */
#define CCM_CBCDR  0x14
#define CCM_CSCMR1 0x1C

uint32_t imxrt_ipg_hz(void)
{
    ImxrtMachine *m = IMXRT_MACHINE(qdev_get_machine());

    return m->hz / (extract32(imxrt_regs_get(m->ccm, CCM_CBCDR), 8, 2) + 1);
}

uint32_t imxrt_perclk_hz(void)
{
    ImxrtMachine *m = IMXRT_MACHINE(qdev_get_machine());
    uint32_t cscmr1 = imxrt_regs_get(m->ccm, CCM_CSCMR1);
    uint32_t src = (cscmr1 & (1u << 6)) ? 24000000 : imxrt_ipg_hz();

    return src / (extract32(cscmr1, 0, 6) + 1);
}

/* The clock frequencies QEMU's i.MX GPT asks for: PERCLK, the 24 MHz
 * crystal and the 32 kHz RTC clock. */
#define TYPE_IMXRT_CLOCKS "imxrt.clocks"

static uint32_t imxrt_clock_hz(IMXCCMState *s, IMXClk clk)
{
    switch (clk) {
    case CLK_IPG:
    case CLK_IPG_HIGH: return imxrt_perclk_hz();
    case CLK_32k:      return CKIL_FREQ;
    case CLK_HIGH:     return 24000000;
    case CLK_HIGH_DIV: return 24000000 / 8;
    default:           return 0;
    }
}

static void imxrt_clocks_class_init(ObjectClass *oc, const void *data)
{
    IMX_CCM_CLASS(oc)->get_clock_frequency = imxrt_clock_hz;
}

static const TypeInfo imxrt_clocks_info = {
    .name = TYPE_IMXRT_CLOCKS,
    .parent = TYPE_IMX_CCM,
    .instance_size = sizeof(IMXCCMState),
    .class_init = imxrt_clocks_class_init,
};

/* DR_SET, DR_CLEAR and DR_TOGGLE (0x84-0x8C), which the RT1060's GPIO adds
 * to the i.MX GPIO QEMU models. */
typedef struct ImxrtGpioSct {
    MemoryRegion mr;
    hwaddr dr;
} ImxrtGpioSct;

static uint64_t gpio_sct_read(void *opaque, hwaddr off, unsigned size)
{
    return 0;
}

static void gpio_sct_write(void *opaque, hwaddr off, uint64_t val,
                           unsigned size)
{
    ImxrtGpioSct *g = opaque;
    uint32_t dr = address_space_ldl_le(&address_space_memory, g->dr,
                                       MEMTXATTRS_UNSPECIFIED, NULL);

    switch (off) {
    case 0x0: dr |= val; break;
    case 0x4: dr &= ~val; break;
    case 0x8: dr ^= val; break;
    }
    address_space_stl_le(&address_space_memory, g->dr, dr,
                         MEMTXATTRS_UNSPECIFIED, NULL);
}

static const MemoryRegionOps gpio_sct_ops = {
    .read = gpio_sct_read,
    .write = gpio_sct_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

/* A GPIO pin wired to the far end of a link, the ready or request line that
 * paces its frames: the chardev with id gpio<bank>.<bit> (GPIO1-GPIO5, as
 * the reference manual numbers them) carries one byte, '0' or '1', per edge,
 * out when the MCU drives the pin and in when the far end does. */
typedef struct ImxrtPin {
    CharFrontend chr;
    qemu_irq in;
    int level;
} ImxrtPin;

static void pin_out(void *opaque, int n, int level)
{
    ImxrtPin *p = opaque;
    uint8_t c;

    level = !!level;
    if (level == p->level) {
        return;
    }
    p->level = level;
    c = '0' + level;
    qemu_chr_fe_write_all(&p->chr, &c, 1);
}

static int pin_can_receive(void *opaque)
{
    return 1;
}

static void pin_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtPin *p = opaque;

    for (int i = 0; i < size; i++) {
        if (buf[i] == '0' || buf[i] == '1') {
            qemu_set_irq(p->in, buf[i] == '1');
        }
    }
}

static void imxrt_pins_attach(DeviceState *gpio, unsigned bank)
{
    for (unsigned bit = 0; bit < 32; bit++) {
        g_autofree char *id = g_strdup_printf("gpio%u.%u", bank, bit);
        Chardev *chr = qemu_chr_find(id);
        ImxrtPin *p;

        if (!chr) {
            continue;
        }
        p = g_new0(ImxrtPin, 1);
        p->in = qdev_get_gpio_in(gpio, bit);
        p->level = -1;
        qemu_chr_fe_init(&p->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&p->chr, pin_can_receive, pin_receive,
                                 NULL, NULL, p, NULL, true);
        qdev_connect_gpio_out(gpio, bit, qemu_allocate_irq(pin_out, p, 0));
    }
}

/* A key matrix the MCU scans: a shift register, fed by one pin and clocked by
 * another, drives the eight columns, and a key held on the driven column
 * pulls its row's pin low. The chardev with id
 * matrix<bank>.<data>.<clock>.<row>.<row> takes the keys held, a byte for
 * each row in turn, bit n for the column n clocks after the first. */
#define MATRIX_ROWS 2

typedef struct ImxrtMatrix {
    CharFrontend chr;
    qemu_irq row[MATRIX_ROWS];
    uint8_t held[MATRIX_ROWS];
    uint8_t columns;
    unsigned next;
    int data, clock;
} ImxrtMatrix;

static void matrix_data(void *opaque, int n, int level)
{
    ImxrtMatrix *x = opaque;

    x->data = !!level;
}

static void matrix_clock(void *opaque, int n, int level)
{
    ImxrtMatrix *x = opaque;

    if (level && !x->clock) {
        x->columns = x->columns << 1 | x->data;
        for (unsigned i = 0; i < MATRIX_ROWS; i++) {
            qemu_set_irq(x->row[i], !(x->held[i] & x->columns));
        }
    }
    x->clock = !!level;
}

static void matrix_receive(void *opaque, const uint8_t *buf, int size)
{
    ImxrtMatrix *x = opaque;

    for (int i = 0; i < size; i++) {
        x->held[x->next] = buf[i];
        x->next = (x->next + 1) % MATRIX_ROWS;
    }
}

static int imxrt_matrix_attach(Object *obj, void *opaque)
{
    ImxrtMachine *m = opaque;
    unsigned bank, data, clock, row[MATRIX_ROWS];
    ImxrtMatrix *x;
    DeviceState *gpio;

    if (sscanf(object_get_canonical_path_component(obj), "matrix%u.%u.%u.%u.%u",
               &bank, &data, &clock, &row[0], &row[1]) != 5 ||
        bank - 1 >= ARRAY_SIZE(m->gpio)) {
        return 0;
    }
    gpio = m->gpio[bank - 1];
    x = g_new0(ImxrtMatrix, 1);
    for (unsigned i = 0; i < MATRIX_ROWS; i++) {
        x->row[i] = qdev_get_gpio_in(gpio, row[i]);
    }
    qemu_chr_fe_init(&x->chr, CHARDEV(obj), &error_fatal);
    qemu_chr_fe_set_handlers(&x->chr, pin_can_receive, matrix_receive,
                             NULL, NULL, x, NULL, true);
    qdev_connect_gpio_out(gpio, data, qemu_allocate_irq(matrix_data, x, 0));
    qdev_connect_gpio_out(gpio, clock, qemu_allocate_irq(matrix_clock, x, 0));
    return 0;
}

/* eLCDIF CTRL and its SET/CLR/TOG aliases, in front of QEMU's eLCDIF: a
 * soft reset (SFTRST) gates the block's clock, so CLKGATE reads set while
 * SFTRST is, which the SDK's reset sequence waits for. */
#define LCDIF_SFTRST  (1u << 31)
#define LCDIF_CLKGATE (1u << 30)

static MemTxResult lcdif_ctrl_read(void *opaque, hwaddr off, uint64_t *data,
                                   unsigned size, MemTxAttrs attrs)
{
    MemTxResult r = memory_region_dispatch_read(opaque, off, data, MO_32,
                                                attrs);

    if (*data & LCDIF_SFTRST)
        *data |= LCDIF_CLKGATE;
    return r;
}

static MemTxResult lcdif_ctrl_write(void *opaque, hwaddr off, uint64_t data,
                                    unsigned size, MemTxAttrs attrs)
{
    return memory_region_dispatch_write(opaque, off, data, MO_32, attrs);
}

static const MemoryRegionOps lcdif_ctrl_ops = {
    .read_with_attrs = lcdif_ctrl_read,
    .write_with_attrs = lcdif_ctrl_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

static uint64_t dwt_now(ImxrtDwt *d)
{
    return muldiv64(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), d->hz,
                    NANOSECONDS_PER_SECOND);
}

static uint32_t dwt_count(ImxrtDwt *d)
{
    return (d->ctrl & 1) ? dwt_now(d) - d->start : d->stopped;
}

static void dwt_set_count(ImxrtDwt *d, uint32_t v)
{
    if (d->ctrl & 1)
        d->start = dwt_now(d) - v;
    else
        d->stopped = v;
}

static uint64_t dwt_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtDwt *d = opaque;

    switch (off) {
    case 0x000: return d->ctrl;
    case 0x004: return dwt_count(d);
    }
    return 0;
}

static void dwt_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtDwt *d = opaque;
    uint32_t count = dwt_count(d);

    switch (off) {
    case 0x000:
        d->ctrl = val;
        dwt_set_count(d, count);
        break;
    case 0x004:
        dwt_set_count(d, val);
        break;
    }
}

static const MemoryRegionOps dwt_ops = {
    .read = dwt_read,
    .write = dwt_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static uint64_t demcr_read(void *opaque, hwaddr off, unsigned size)
{
    return ((ImxrtDwt *)opaque)->demcr;
}

static void demcr_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ((ImxrtDwt *)opaque)->demcr = val;
}

static const MemoryRegionOps demcr_ops = {
    .read = demcr_read,
    .write = demcr_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

/*
 * An RTOS idle task that spins instead of sleeping costs a host core per
 * MCU. NORTi's idle task in these images either counts in a loop with no
 * exit, or counts down while it waits for a flag in RAM. Either loop can be
 * left only once an interrupt has run: it reads and writes nothing but RAM,
 * and its only exit tests a value it loaded from RAM. Once the core is seen
 * in such a loop, the loop's first instruction is replaced in RAM by WFI, so
 * the core sleeps there between interrupts; only the idle count differs. A
 * restarted firmware copies its code to RAM anew, so it is looked for again. A
 * periodic halt is not enough: with a 20 kHz timer interrupt (the XDJ-AZ deck
 * MCU's GPT1) the core would spin again after every interrupt. A loop that
 * polls a peripheral, or a delay loop counting down a register, never
 * matches.
 */
#define IDLE_CHECK_NS (1 * SCALE_MS)
#define IDLE_LOOP_MAX 12                /* halfwords */
#define THUMB_WFI     0xBF30
#define THUMB_NOP     0xBF00

typedef struct IdleInsn {
    unsigned len;               /* halfwords; 0: not allowed in an idle loop */
    int rd;                     /* register written, or -1 */
    int rn;                     /* load/store base or CMP operand, or -1 */
    uint32_t off;               /* load/store offset */
    bool load, store, cmp, branch, cond;
    uint32_t dest;              /* branch target */
} IdleInsn;

static IdleInsn idle_decode(const uint16_t *code, uint32_t addr)
{
    uint16_t op = code[0];
    IdleInsn in = { .len = 1, .rd = -1, .rn = -1 };

    if (op >= 0xE800) {
        switch (op & 0xFFF0) {
        case 0xF890: case 0xF990:           /* LDRB.W, LDRSB.W (imm12) */
        case 0xF8B0: case 0xF9B0:           /* LDRH.W, LDRSH.W */
        case 0xF8D0:                        /* LDR.W */
            in = (IdleInsn){ .len = 2, .load = true, .rn = op & 15,
                             .rd = code[1] >> 12, .off = code[1] & 0xFFF };
            return in;
        }
        in.len = 0;
        return in;
    }
    switch (op >> 11) {
    case 0x03:                              /* ADDS/SUBS (3-bit immediate) */
        if (op & 0x0400) {
            in.rd = op & 7;
            return in;
        }
        break;
    case 0x04: case 0x06: case 0x07:        /* MOVS, ADDS, SUBS (8-bit) */
        in.rd = op >> 8 & 7;
        return in;
    case 0x05:                              /* CMP (8-bit immediate) */
        in.cmp = true;
        in.rn = op >> 8 & 7;
        return in;
    case 0x0C: case 0x0D: case 0x0F: case 0x11:  /* STR, LDR, LDRB, LDRH */
        in.rn = op >> 3 & 7;
        in.off = (op >> 6 & 31) << (op >> 11 == 0x0F ? 0 : op >> 11 == 0x11 ? 1 : 2);
        if (op >> 11 == 0x0C) {
            in.store = true;
        } else {
            in.load = true;
            in.rd = op & 7;
        }
        return in;
    case 0x1A: case 0x1B:                   /* B<c> */
        if ((op >> 8 & 0xF) < 0xE) {
            in.branch = in.cond = true;
            in.dest = addr + 4 + (sextract32(op, 0, 8) << 1);
            return in;
        }
        break;
    case 0x1C:                              /* B */
        in.branch = true;
        in.dest = addr + 4 + (sextract32(op, 0, 11) << 1);
        return in;
    }
    if (op == THUMB_NOP)
        return in;
    in.len = 0;
    return in;
}

static bool idle_ram(CPUState *cs, int reg, uint32_t off)
{
    g_autoptr(GByteArray) buf = g_byte_array_new();
    MemoryRegionSection sec;
    bool ram;

    if (cs->cc->gdb_read_register(cs, buf, reg) != 4)
        return false;
    sec = memory_region_find(get_system_memory(), ldl_le_p(buf->data) + off, 4);
    ram = sec.mr && memory_region_is_ram(sec.mr);
    if (sec.mr)
        memory_region_unref(sec.mr);
    return ram;
}

/* The instruction of the idle loop pc is in that WFI may replace, or 0. */
static uint32_t idle_patch_site(CPUState *cs, uint32_t pc)
{
    uint16_t code[2 * IDLE_LOOP_MAX + 1];
    uint32_t at = pc - IDLE_LOOP_MAX * 2, start = 0, end = 0, a;
    uint32_t written = 0, feed = 0;
    IdleInsn in, prev = {}, prev2 = {};

    if (cpu_memory_rw_debug(cs, at, code, sizeof(code), false))
        return 0;
    for (size_t i = 0; i < ARRAY_SIZE(code); i++)
        code[i] = le16_to_cpu(code[i]);
#define CODE(addr) (&code[((addr) - at) / 2])

    /* The loop ends in the first branch back to at or before pc. */
    for (a = pc; a < at + 4 * IDLE_LOOP_MAX && !end; a += in.len * 2) {
        in = idle_decode(CODE(a), a);
        if (!in.len)
            return 0;
        if (in.branch && in.dest <= pc && in.dest >= at) {
            start = in.dest;
            end = a;
        }
    }
    if (!end || start == end)
        return 0;
    in = (IdleInsn){};
    for (a = start; a <= end; a += in.len * 2) {
        prev2 = prev;
        prev = in;
        in = idle_decode(CODE(a), a);
        if (!in.len)
            return 0;
        if (a < end && in.branch && (in.dest < start || in.dest > end))
            return 0;
        if ((in.load || in.store) && !idle_ram(cs, in.rn, in.off))
            return 0;
        if (in.rd >= 0)
            written |= 1u << in.rd;
        if (in.load)
            feed = a;
    }
    if (a != end + 2)
        return 0;
    for (a = start; a < end; a += idle_decode(CODE(a), a).len * 2) {
        in = idle_decode(CODE(a), a);
        if ((in.load || in.store) && (written >> in.rn & 1))
            return 0;
    }
    /* A conditional exit must test what the loop last loaded from RAM. */
    in = idle_decode(CODE(end), end);
    if (in.cond) {
        if (!prev.cmp || !prev2.load || prev2.rd != prev.rn)
            return 0;
    } else {
        feed = 0;
    }
#undef CODE
    return start == feed ? 0 : start;
}

static void idle_patch(CPUState *cs, run_on_cpu_data data)
{
    ImxrtMachine *m = data.host_ptr;
    uint32_t pc = cs->cc->get_pc(cs), site;
    uint16_t op, wfi[2] = { cpu_to_le16(THUMB_WFI), cpu_to_le16(THUMB_NOP) };

    /* Restarted with the WFI still in RAM: nothing to do once it is reached. */
    if (m->idle_site && pc - m->idle_site <= 4 &&
        !cpu_memory_rw_debug(cs, m->idle_site, &op, 2, false) && op == wfi[0]) {
        timer_del(m->idle_timer);
        return;
    }
    site = idle_patch_site(cs, pc);
    if (!site || cpu_memory_rw_debug(cs, site, &op, 2, false))
        return;
    if (cpu_memory_rw_debug(cs, site, wfi, le16_to_cpu(op) >= 0xE800 ? 4 : 2,
                            true))
        return;
    info_report("imxrt: idle loop at 0x%08x, now sleeping on WFI", site);
    m->idle_site = site;
    timer_del(m->idle_timer);
}

static void idle_check(void *opaque)
{
    ImxrtMachine *m = opaque;

    async_run_on_cpu(CPU(m->armv7m.cpu), idle_patch, RUN_ON_CPU_HOST_PTR(m));
    timer_mod(m->idle_timer,
              qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + IDLE_CHECK_NS);
}

static const ImxrtPart *imxrt_part(ImxrtMachine *m)
{
    for (size_t i = 0; i < ARRAY_SIZE(imxrt_parts); i++)
        if (!strcmp(m->part, imxrt_parts[i].name))
            return &imxrt_parts[i];
    return NULL;
}

/* The image file into the FlexSPI window: gzip undone, then S-records or a
 * binary from the first byte of the flash. Returns the image's end. */
static uint32_t imxrt_load_flash(const char *path, uint8_t *flash, size_t size)
{
    g_autoptr(GError) err = NULL;
    g_autofree gchar *raw = NULL;
    g_autofree uint8_t *unz = NULL;
    uint8_t *buf;
    gsize len;
    uint32_t hi;

    if (!g_file_get_contents(path, &raw, &len, &err)) {
        error_report("imxrt: %s", err->message);
        exit(1);
    }
    buf = (uint8_t *)raw;
    if (len >= 2 && buf[0] == 0x1F && buf[1] == 0x8B) {
        ssize_t n;

        unz = g_malloc(FLEXSPI_SIZE * 4);
        n = gunzip(unz, FLEXSPI_SIZE * 4, buf, len);
        if (n < 0) {
            error_report("imxrt: %s: bad gzip data", path);
            exit(1);
        }
        buf = unz;
        len = n;
    }
    if (imxrt_is_srec(buf, len)) {
        if (imxrt_srec_load((const char *)buf, len, FLEXSPI_BASE, flash, size,
                            &hi) <= 0) {
            error_report("imxrt: %s: bad S-record or one outside the "
                         "FlexSPI window", path);
            exit(1);
        }
        return hi;
    }
    if (len > size) {
        error_report("imxrt: %s is larger than the FlexSPI window", path);
        exit(1);
    }
    memcpy(flash, buf, len);
    return FLEXSPI_BASE + len;
}

static int imxrt_dcd_apply(void *opaque, const imxrt_dcd_op *op)
{
    AddressSpace *as = &address_space_memory;
    MemTxAttrs attrs = MEMTXATTRS_UNSPECIFIED;
    uint32_t v = 0;

    address_space_read(as, op->addr, attrs, &v, op->width);
    v = le32_to_cpu(v);
    switch (op->kind) {
    case IMXRT_DCD_WRITE: v = op->value; break;
    case IMXRT_DCD_SET:   v |= op->value; break;
    case IMXRT_DCD_CLEAR: v &= ~op->value; break;
    case IMXRT_DCD_CHECK: {
        uint32_t bits = v & op->value;
        bool ok = op->set ? (op->any ? bits != 0 : bits == op->value)
                          : (op->any ? bits != op->value : bits == 0);
        if (!ok)
            warn_report("imxrt: DCD check at 0x%08x (mask 0x%08x) not met, "
                        "read 0x%08x", op->addr, op->value, v);
        return 0;
    }
    }
    v = cpu_to_le32(v);
    address_space_write(as, op->addr, attrs, &v, op->width);
    return 0;
}

static void imxrt_boot(ImxrtMachine *m, const char *path)
{
    uint8_t *flash = memory_region_get_ram_ptr(&m->flexspi);
    imxrt_ivt ivt;
    uint32_t hi;

    memset(flash, 0xFF, FLEXSPI_SIZE);
    hi = imxrt_load_flash(path, flash, FLEXSPI_SIZE);
    memory_region_set_dirty(&m->flexspi, 0, FLEXSPI_SIZE);
    if (imxrt_ivt_find(flash, hi - FLEXSPI_BASE, FLEXSPI_BASE, 0, &ivt)) {
        error_report("imxrt: %s has no IVT at 0x%08x or 0x%08x, or its entry "
                     "is not a vector table", path, FLEXSPI_BASE + 0x1000,
                     FLEXSPI_BASE + 0x400);
        exit(1);
    }
    info_report("imxrt: image to 0x%08x, IVT at 0x%08x, vectors 0x%08x "
                "(SP 0x%08x PC 0x%08x)%s", hi, ivt.at, ivt.entry, ivt.sp,
                ivt.pc, ivt.dcd ? ", with DCD" : "");
    if (ivt.dcd) {
        if (ivt.dcd - FLEXSPI_BASE >= hi - FLEXSPI_BASE ||
            imxrt_dcd_walk(flash + (ivt.dcd - FLEXSPI_BASE),
                           hi - ivt.dcd, imxrt_dcd_apply, NULL) < 0) {
            error_report("imxrt: the DCD at 0x%08x is malformed", ivt.dcd);
            exit(1);
        }
    }
    /* A core without the Security Extension resets from the non-secure
     * VTOR. */
    qdev_prop_set_uint32(DEVICE(&m->armv7m), "init-nsvtor", ivt.entry);
}

static bool imxrt_is_pin(unsigned bank, unsigned bit)
{
    return bank - 1 < ARRAY_SIZE(gpio_base) && bit < 32;
}

/* dsprom=: the DSP's boot ROM on an LPSPI, and its ready line when named. */
static void imxrt_wire_dsprom(ImxrtMachine *m)
{
    unsigned spi, bank, bit;
    int n = sscanf(m->dsprom, "lpspi%u:gpio%u.%u", &spi, &bank, &bit);

    if ((n != 1 && n != 3) || spi - 1 >= ARRAY_SIZE(m->lpspi) ||
        (n == 3 && !imxrt_is_pin(bank, bit))) {
        error_report("imxrt: dsprom=%s is not lpspi<n> or lpspi<n>:gpio<bank>.<bit>", m->dsprom);
        exit(1);
    }
    if (imxrt_lpspi_boot_dsp(m->lpspi[spi - 1], memory_region_get_ram_ptr(&m->flexspi), FLEXSPI_SIZE)) {
        error_report("imxrt: dsprom=%s, but the image holds no DSP boot script", m->dsprom);
        exit(1);
    }
    if (n == 3)
        qdev_connect_gpio_out_named(m->lpspi[spi - 1], "dsp-ready", 0,
                                    qdev_get_gpio_in(m->gpio[bank - 1], bit));
}

/* start=: the MCU's ready output to an LPSPI slave, whose master's start line
 * comes back to an input. */
static void imxrt_wire_start(ImxrtMachine *m)
{
    unsigned spi, bank[2], bit[2];

    if (sscanf(m->start, "lpspi%u:gpio%u.%u:gpio%u.%u", &spi, &bank[0], &bit[0], &bank[1], &bit[1]) != 5 ||
        spi - 1 >= ARRAY_SIZE(m->lpspi) || !imxrt_is_pin(bank[0], bit[0]) || !imxrt_is_pin(bank[1], bit[1])) {
        error_report("imxrt: start=%s is not lpspi<n>:gpio<bank>.<bit>:gpio<bank>.<bit>", m->start);
        exit(1);
    }
    qdev_connect_gpio_out(m->gpio[bank[0] - 1], bit[0],
                          qdev_get_gpio_in_named(m->lpspi[spi - 1], "ready", 0));
    qdev_connect_gpio_out_named(m->lpspi[spi - 1], "start", 0,
                                qdev_get_gpio_in(m->gpio[bank[1] - 1], bit[1]));
}

/* gap=: the least time between two frames of an LPSPI slave's master. */
static void imxrt_set_slave_gap(ImxrtMachine *m, DeviceState *lpspi, unsigned n)
{
    unsigned spi, us;

    if (!m->gap)
        return;
    if (sscanf(m->gap, "lpspi%u:%u", &spi, &us) != 2 || spi - 1 >= ARRAY_SIZE(m->lpspi)) {
        error_report("imxrt: gap=%s is not lpspi<n>:<microseconds>", m->gap);
        exit(1);
    }
    if (spi == n)
        qdev_prop_set_uint64(lpspi, "gap-ns", (uint64_t)us * SCALE_US);
}

static void imxrt_init(MachineState *ms)
{
    ImxrtMachine *m = IMXRT_MACHINE(ms);
    const ImxrtPart *part = imxrt_part(m);
    MemoryRegion *sys = get_system_memory();
    DeviceState *armv7m, *dev, *clocks, *edma, *enc, *lpuart[8];

    if (!part) {
        error_report("imxrt: unknown part '%s' (1010, 1020, 1050, 1060 or "
                     "1064)", m->part);
        exit(1);
    }
    if (!ms->kernel_filename) {
        error_report("imxrt: no image; give the flash image with -kernel");
        exit(1);
    }

    memory_region_init_ram(&m->itcm, NULL, "imxrt.itcm", part->flexram,
                           &error_fatal);
    memory_region_add_subregion(sys, 0x00000000, &m->itcm);
    memory_region_init_ram(&m->dtcm, NULL, "imxrt.dtcm", part->flexram,
                           &error_fatal);
    memory_region_add_subregion(sys, 0x20000000, &m->dtcm);
    memory_region_init_ram(&m->ocram, NULL, "imxrt.ocram",
                           part->flexram + part->ocram2, &error_fatal);
    memory_region_add_subregion(sys, 0x20200000, &m->ocram);
    memory_region_init_rom(&m->rom, NULL, "imxrt.rom", 96 * KiB, &error_fatal);
    memory_region_add_subregion(sys, ROM_BASE, &m->rom);
    memory_region_init_rom(&m->flexspi, NULL, "imxrt.flexspi-xip",
                           FLEXSPI_SIZE, &error_fatal);
    memory_region_add_subregion(sys, FLEXSPI_BASE, &m->flexspi);
    if (part->flash2) {
        memory_region_init_rom(&m->flash2, NULL, "imxrt.flexspi2-xip",
                               part->flash2, &error_fatal);
        memory_region_add_subregion(sys, FLEXSPI2_BASE, &m->flash2);
    }
    if (strcmp(part->name, "1010"))
        memory_region_add_subregion(sys, SDRAM_BASE, ms->ram);

    imxrt_unmodelled_new(sys, 0x40000000, 4 * MiB);
    imxrt_flexspi_new(sys, 0x402A8000, &m->flexspi);
    for (size_t i = 0; i < ARRAY_SIZE(imxrt_plain); i++) {
        ImxrtRegs *r = imxrt_regs_new(sys, imxrt_plain[i].base,
                                      imxrt_plain[i].size, imxrt_plain[i].name,
                                      imxrt_plain[i].sct, imxrt_plain[i].rules,
                                      imxrt_plain[i].init);

        if (imxrt_plain[i].base == CCM_BASE)
            m->ccm = r;
    }
    m->hz = part->hz;

    /* SysTick's external reference is the 100 kHz the RT clock tree gives
     * it; the SDK runs SysTick from the core clock anyway. */
    m->cpuclk = clock_new(OBJECT(m), "cpuclk");
    clock_set_hz(m->cpuclk, part->hz);
    m->refclk = clock_new(OBJECT(m), "refclk");
    clock_set_hz(m->refclk, 100000);

    object_initialize_child(OBJECT(m), "armv7m", &m->armv7m, TYPE_ARMV7M);
    armv7m = DEVICE(&m->armv7m);
    qdev_prop_set_uint32(armv7m, "num-irq", part->irqs);
    qdev_prop_set_uint8(armv7m, "num-prio-bits", 4);
    /* The RT's Cortex-M7 has 16 MPU regions; QEMU's default is 8. */
    qdev_prop_set_uint32(armv7m, "mpu-ns-regions", 16);
    qdev_prop_set_string(armv7m, "cpu-type", ms->cpu_type);
    qdev_connect_clock_in(armv7m, "cpuclk", m->cpuclk);
    qdev_connect_clock_in(armv7m, "refclk", m->refclk);
    object_property_set_link(OBJECT(&m->armv7m), "memory", OBJECT(sys),
                             &error_abort);
    /* The image is in place, and its DCD has run, before the core comes
     * out of reset. */
    imxrt_boot(m, ms->kernel_filename);
    sysbus_realize(SYS_BUS_DEVICE(&m->armv7m), &error_fatal);
    /* The deck MCUs' firmware makes some 150,000 register accesses a second. */
    tcg_cflags_set(CPU(m->armv7m.cpu), CF_IO_ANYWHERE);

    m->dwt.hz = part->hz;
    memory_region_init_io(&m->dwt.mr, NULL, &dwt_ops, &m->dwt, "imxrt.dwt",
                          0x1000);
    memory_region_add_subregion(&m->armv7m.container, 0xE0001000, &m->dwt.mr);
    memory_region_init_io(&m->dwt.demcr_mr, NULL, &demcr_ops, &m->dwt,
                          "imxrt.demcr", 4);
    memory_region_add_subregion_overlap(&m->armv7m.container, 0xE000EDFC,
                                        &m->dwt.demcr_mr, 1);

    for (int i = 0; i < 8; i++) {
        dev = lpuart[i] = qdev_new(TYPE_IMXRT_LPUART);
        qdev_prop_set_chr(dev, "chardev", serial_hd(i));
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x40184000 + i * 0x4000);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, IRQ_LPUART1 + i));
    }
    edma = qdev_new(TYPE_IMXRT_EDMA);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(edma), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(edma), 0, 0x400E8000);
    sysbus_mmio_map(SYS_BUS_DEVICE(edma), 1, 0x400EC000);
    for (int i = 0; i < 16; i++)
        sysbus_connect_irq(SYS_BUS_DEVICE(edma), i,
                           qdev_get_gpio_in(armv7m, IRQ_DMA0 + i));
    sysbus_connect_irq(SYS_BUS_DEVICE(edma), 16,
                       qdev_get_gpio_in(armv7m, IRQ_DMA_ERROR));
    for (int i = 0; i < 8; i++)
        qdev_connect_gpio_out_named(lpuart[i], "dma-rx", 0,
                                    qdev_get_gpio_in(edma, lpuart_dma_rx[i]));

    /* An LPSPI's far end is the chardev with id lpspi1 to lpspi4. */
    for (int i = 0; i < 4; i++) {
        g_autofree char *id = g_strdup_printf("lpspi%d", i + 1);

        dev = m->lpspi[i] = qdev_new(TYPE_IMXRT_LPSPI);
        qdev_prop_set_chr(dev, "chardev", qemu_chr_find(id));
        imxrt_set_slave_gap(m, dev, i + 1);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, lpspi_base[i]);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, IRQ_LPSPI1 + i));
        qdev_connect_gpio_out_named(dev, "dma-rx", 0,
                                    qdev_get_gpio_in(edma, lpspi_dma_rx[i]));
        qdev_connect_gpio_out_named(dev, "dma-tx", 0,
                                    qdev_get_gpio_in(edma,
                                                     lpspi_dma_rx[i] + 1));
    }

    for (int i = 0; i < 4; i++) {
        dev = qdev_new(TYPE_IMXRT_LPI2C);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x403F0000 + i * 0x4000);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, IRQ_LPI2C1 + i));
    }

    /* The RT1050's eLCDIF is the i.MX6UL's. */
    dev = qdev_new(TYPE_IMX6UL_LCDIF);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x402B8000);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                       qdev_get_gpio_in(armv7m, IRQ_LCDIF));
    memory_region_init_io(&m->lcdif_ctrl, NULL, &lcdif_ctrl_ops,
                          sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0),
                          "imxrt.lcdif-ctrl", 0x10);
    memory_region_add_subregion_overlap(sys, 0x402B8000, &m->lcdif_ctrl, 1);

    dev = qdev_new(TYPE_IMXRT_PXP);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x402B4000);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                       qdev_get_gpio_in(armv7m, IRQ_PXP));

    dev = qdev_new(TYPE_IMXRT_PIT);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x40084000);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                       qdev_get_gpio_in(armv7m, IRQ_PIT));

    /* ENC1's encoder is the chardev with id enc1. The firmware that uses it
     * has XBAR1 carry its PHASEA to TMR1's counter 0 input as well. */
    enc = qdev_new(TYPE_IMXRT_ENC);
    qdev_prop_set_chr(enc, "chardev", qemu_chr_find("enc1"));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(enc), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(enc), 0, 0x403C8000);
    /* ENC2's, with id enc2: the OPUS-QUAD's deck MCU reads both. */
    dev = qdev_new(TYPE_IMXRT_ENC);
    qdev_prop_set_chr(dev, "chardev", qemu_chr_find("enc2"));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x403CC000);
    for (int i = 0; i < 4; i++) {
        dev = qdev_new(TYPE_IMXRT_QTMR);
        if (i == 0) {
            object_property_set_link(OBJECT(dev), "pin0", OBJECT(enc), &error_abort);
            qdev_connect_gpio_out_named(enc, "moved", 0, qdev_get_gpio_in_named(dev, "pin0-moved", 0));
        }
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x401DC000 + i * 0x4000);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, IRQ_TMR1 + i));
    }
    dev = qdev_new(TYPE_IMXRT_ADC);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x403B0000);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 1, 0x400C4000);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 2, 0x400C8000);
    for (int i = 0; i < 3; i++)
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), i,
                           qdev_get_gpio_in(armv7m, IRQ_ADC_ETC + i));

    clocks = qdev_new(TYPE_IMXRT_CLOCKS);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(clocks), &error_fatal);
    for (int i = 0; i < 2; i++) {
        dev = qdev_new(TYPE_IMX6_GPT);
        IMX_GPT(dev)->ccm = IMX_CCM(clocks);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x401EC000 + i * 0x4000);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, IRQ_GPT1 + i));
    }
    for (int i = 0; i < 5; i++) {
        ImxrtGpioSct *sct = g_new0(ImxrtGpioSct, 1);

        sct->dr = gpio_base[i];
        memory_region_init_io(&sct->mr, NULL, &gpio_sct_ops, sct,
                              "imxrt.gpio-sct", 0xC);
        memory_region_add_subregion(sys, gpio_base[i] + 0x84, &sct->mr);
        dev = m->gpio[i] = qdev_new(TYPE_IMX_GPIO);
        /* Pins 16 to 31 interrupt on a line of their own. */
        qdev_prop_set_bit(dev, "has-upper-pin-irq", true);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, gpio_base[i]);
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0,
                           qdev_get_gpio_in(armv7m, gpio_irq[i]));
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), 1,
                           qdev_get_gpio_in(armv7m, gpio_irq[i] + 1));
        imxrt_pins_attach(dev, i + 1);
    }
    object_child_foreach(object_resolve_path("/chardevs", NULL),
                         imxrt_matrix_attach, m);

    if (m->high) {
        unsigned bank, bit;

        if (sscanf(m->high, "gpio%u.%u", &bank, &bit) != 2 ||
            !imxrt_is_pin(bank, bit)) {
            error_report("imxrt: high=%s is no pin gpio<bank>.<bit>", m->high);
            exit(1);
        }
        m->high_pin = qdev_get_gpio_in(m->gpio[bank - 1], bit);
    }

    if (m->dsprom)
        imxrt_wire_dsprom(m);
    if (m->start)
        imxrt_wire_start(m);

    armv7m_load_kernel(m->armv7m.cpu, NULL, 0, 0);
    /* The reset starts it. */
    m->idle_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, idle_check, m);
}

static void imxrt_reset(MachineState *machine, ResetType type)
{
    ImxrtMachine *m = IMXRT_MACHINE(machine);

    qemu_devices_reset(type);
    /* The GPIO's own reset takes every input low. */
    qemu_set_irq(m->high_pin, 1);
    timer_mod(m->idle_timer,
              qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + IDLE_CHECK_NS);
}

static char *imxrt_get_high(Object *obj, Error **errp)
{
    return g_strdup(IMXRT_MACHINE(obj)->high);
}

static void imxrt_set_high(Object *obj, const char *value, Error **errp)
{
    ImxrtMachine *m = IMXRT_MACHINE(obj);

    g_free(m->high);
    m->high = g_strdup(value);
}

static char *imxrt_get_dsprom(Object *obj, Error **errp)
{
    return g_strdup(IMXRT_MACHINE(obj)->dsprom);
}

static void imxrt_set_dsprom(Object *obj, const char *value, Error **errp)
{
    ImxrtMachine *m = IMXRT_MACHINE(obj);

    g_free(m->dsprom);
    m->dsprom = g_strdup(value);
}

static char *imxrt_get_start(Object *obj, Error **errp)
{
    return g_strdup(IMXRT_MACHINE(obj)->start);
}

static void imxrt_set_start(Object *obj, const char *value, Error **errp)
{
    ImxrtMachine *m = IMXRT_MACHINE(obj);

    g_free(m->start);
    m->start = g_strdup(value);
}

static char *imxrt_get_gap(Object *obj, Error **errp)
{
    return g_strdup(IMXRT_MACHINE(obj)->gap);
}

static void imxrt_set_gap(Object *obj, const char *value, Error **errp)
{
    ImxrtMachine *m = IMXRT_MACHINE(obj);

    g_free(m->gap);
    m->gap = g_strdup(value);
}

static char *imxrt_get_part(Object *obj, Error **errp)
{
    return g_strdup(IMXRT_MACHINE(obj)->part);
}

static void imxrt_set_part(Object *obj, const char *value, Error **errp)
{
    ImxrtMachine *m = IMXRT_MACHINE(obj);

    g_free(m->part);
    m->part = g_strdup(value);
}

static void imxrt_instance_init(Object *obj)
{
    IMXRT_MACHINE(obj)->part = g_strdup("1050");
}

static void imxrt_class_init(ObjectClass *oc, const void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);
    static const char * const valid_cpu_types[] = {
        ARM_CPU_TYPE_NAME("cortex-m7"),
        NULL
    };

    mc->desc = "NXP i.MX RT10xx (Cortex-M7), booting a FlexSPI image";
    mc->init = imxrt_init;
    mc->reset = imxrt_reset;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-m7");
    mc->valid_cpu_types = valid_cpu_types;
    mc->default_ram_size = 32 * MiB;
    mc->default_ram_id = "imxrt.sdram";
    object_class_property_add_str(oc, "part", imxrt_get_part, imxrt_set_part);
    object_class_property_set_description(oc, "part",
        "The RT10xx part: 1010, 1020, 1050 (default), 1060 or 1064");
    object_class_property_add_str(oc, "high", imxrt_get_high, imxrt_set_high);
    object_class_property_set_description(oc, "high",
        "An input pin, gpio<bank>.<bit>, the board ties high");
    object_class_property_add_str(oc, "dsprom", imxrt_get_dsprom, imxrt_set_dsprom);
    object_class_property_set_description(oc, "dsprom",
        "The LPSPI, lpspi<n>, on which the machine answers as the boot ROM of the DSP the firmware boots; "
        ":gpio<bank>.<bit> adds that DSP's ready line, for when no program runs behind it");
    object_class_property_add_str(oc, "start", imxrt_get_start, imxrt_set_start);
    object_class_property_set_description(oc, "start",
        "lpspi<n>:<ready pin>:<start pin> of a slave whose master raises the second pin for each frame while the first is up");
    object_class_property_add_str(oc, "gap", imxrt_get_gap, imxrt_set_gap);
    object_class_property_set_description(oc, "gap",
        "lpspi<n>:<microseconds>, the least time on the MCU's clock from a frame of that slave's master to the next");
}

static const TypeInfo imxrt_machine_info = {
    .name = TYPE_IMXRT_MACHINE,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(ImxrtMachine),
    .instance_init = imxrt_instance_init,
    .class_init = imxrt_class_init,
    .interfaces = arm_machine_interfaces,
};

static void imxrt_machine_register(void)
{
    type_register_static(&imxrt_clocks_info);
    type_register_static(&imxrt_machine_info);
}

type_init(imxrt_machine_register)

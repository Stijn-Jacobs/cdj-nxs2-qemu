/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 I/O ports (manual section 43, 44). Each port is 0x20 bytes from
 * 0xFFFE3800 (A), port I does not exist, so J is at 0xFFFE3900:
 *
 *   +0x00..+0x0E  PxCR7..PxCR0   pin function, storage
 *   +0x10 PxIOR1  +0x12 PxIOR0   direction, 1 = output (pins 31:16, 15:0)
 *   +0x14 PxDR1   +0x16 PxDR0    data
 *   +0x18 PxPR1   +0x1A PxPR0    pin level, read-only
 *
 * PxCRn has four bits a pin, its function; which register holds a pin's is
 * the port's own (F skips some). A pin set to its IRQ function passes its
 * level on to the INTC.
 *
 * An output pin drives its data bit; PR reads that, and an input pin's
 * level as the board sets it (low when nothing drives it). Edges of the
 * output pins are counted and reported at exit, with the mean period, so a
 * heartbeat's rate can be read off a run.
 */
#include "sh7269.h"
#include "chardev/char.h"

#define SH7269_PORT_BASE    0xFFFE3800
#define PORT_SIZE           0x20
#define PORT_COUNT          10              /* A..J by letter */
#define PORT_IOR1           0x10
#define PORT_DR1            0x14
#define PORT_PR1            0x18

/* Pins with an interrupt function: the pin, the offset of its PxCRn and its
 * field there, and the function that is IRQn. The DJM-750MK2 has the edges of
 * its other SH7269 on PC5 and its panel's request line on PF17. */
static const struct {
    uint8_t pin, cr, shift, mode, irq;
} port_irqs[] = {
    { SH7269_PIN('C', 5),  0x0C, 4, 5, 0 },     /* PCCR1 */
    { SH7269_PIN('F', 17), 0x04, 4, 4, 5 },     /* PFCR5 */
};

typedef struct {
    Sh7269Port *s;
    MemoryRegion iomem;
    unsigned idx;
    uint16_t reg[PORT_SIZE / 2];
    uint32_t in;                            /* input pin levels */
    uint32_t out;                           /* output levels last driven */
    unsigned edges[32];
    int64_t first_ns[32], last_ns[32];
} PortBlock;

struct Sh7269Port {
    PortBlock *port[PORT_COUNT];
    qemu_irq out[PORT_COUNT][32];
    qemu_irq *in;                           /* PORT_COUNT * 32 */
    Notifier exit;
};

/* The 32 pins of a register pair, from the offset of its first half. */
static uint32_t port_pair(PortBlock *p, unsigned off)
{
    return (uint32_t)p->reg[off / 2] << 16 | p->reg[off / 2 + 1];
}

static void port_update(PortBlock *p)
{
    uint32_t ior = port_pair(p, PORT_IOR1), dr = port_pair(p, PORT_DR1);
    uint32_t level = dr & ior, changed = (level ^ p->out) & ior;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    unsigned bit;

    p->out = (p->out & ~ior) | level;
    for (bit = 0; bit < 32; bit++) {
        if (!(changed & (1u << bit))) {
            continue;
        }
        if (!p->edges[bit]++) {
            p->first_ns[bit] = now;
        }
        p->last_ns[bit] = now;
        qemu_set_irq(p->s->out[p->idx][bit], (level >> bit) & 1);
    }
}

static uint16_t port_reg(PortBlock *p, unsigned slot)
{
    if (slot >= PORT_PR1 / 2) {
        unsigned half = slot - PORT_PR1 / 2;            /* 0: PR1, 1: PR0 */
        uint32_t ior = port_pair(p, PORT_IOR1);
        uint32_t pr = (port_pair(p, PORT_DR1) & ior) | (p->in & ~ior);

        return half ? pr : pr >> 16;
    }
    return p->reg[slot];
}

static uint64_t port_read(void *opaque, hwaddr off, unsigned size)
{
    PortBlock *p = opaque;
    unsigned slot = off / 2;

    switch (size) {
    case 1:
        return (port_reg(p, slot) >> ((off & 1) ? 0 : 8)) & 0xff;
    case 4:
        return (uint32_t)port_reg(p, slot) << 16 | port_reg(p, slot + 1);
    default:
        return port_reg(p, slot);
    }
}

static void port_store(PortBlock *p, unsigned slot, uint16_t val)
{
    if (slot < PORT_PR1 / 2) {
        p->reg[slot] = val;
    }
}

static void port_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    PortBlock *p = opaque;
    unsigned slot = off / 2;

    switch (size) {
    case 1: {
        uint16_t cur = p->reg[slot];

        port_store(p, slot, (off & 1) ? (cur & 0xff00) | (val & 0xff)
                                      : (cur & 0x00ff) | (val & 0xff) << 8);
        break;
    }
    case 4:
        port_store(p, slot, val >> 16);
        port_store(p, slot + 1, val);
        break;
    default:
        port_store(p, slot, val);
        break;
    }
    port_update(p);
}

static const MemoryRegionOps port_ops = {
    .read = port_read,
    .write = port_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_port = {
    .name = "sh7269-port",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT16_ARRAY(reg, PortBlock, PORT_SIZE / 2),
        VMSTATE_UINT32(in, PortBlock),
        VMSTATE_UINT32(out, PortBlock),
        VMSTATE_END_OF_LIST()
    }
};

static void port_set_irq(void *opaque, int pin, int level)
{
    sh7269_port_set_input(opaque, pin, level);
}

void sh7269_port_set_input(Sh7269Port *s, unsigned pin, bool level)
{
    PortBlock *p = s->port[pin >> 5];

    if (p) {
        unsigned i;

        p->in = (p->in & ~(1u << (pin & 31))) | (uint32_t)level << (pin & 31);
        for (i = 0; i < ARRAY_SIZE(port_irqs); i++) {
            if (port_irqs[i].pin == pin) {
                unsigned mode = p->reg[port_irqs[i].cr / 2] >>
                                port_irqs[i].shift & 7;

                sh7269_intc_irq_pin(port_irqs[i].irq, level,
                                    mode == port_irqs[i].mode);
            }
        }
    }
}

int sh7269_port_pin(const char *name)
{
    char letter, end;
    unsigned bit;

    if (sscanf(name, "p%c%u%c", &letter, &bit, &end) != 2 || letter < 'a' ||
        letter > 'j' || letter == 'i' || bit > 31) {
        return -1;
    }
    return SH7269_PIN(letter - 32, bit);
}

qemu_irq sh7269_port_input(Sh7269Port *s, unsigned pin)
{
    return s->in[pin];
}

void sh7269_port_connect(Sh7269Port *s, unsigned pin, qemu_irq out)
{
    s->out[pin >> 5][pin & 31] = out;
}

/*
 * A pin wired out of the machine: the chardev with id p<port><bit> (pj13,
 * pf0) carries one byte, '0' or '1', per edge, out when the MCU drives the
 * pin and in when the far end does.
 */
typedef struct {
    CharFrontend chr;
    qemu_irq in;
    qemu_irq board;
    int level;
} PortLine;

static void line_out(void *opaque, int n, int level)
{
    PortLine *l = opaque;
    uint8_t c;

    qemu_set_irq(l->board, level);
    level = !!level;
    if (level == l->level) {
        return;
    }
    l->level = level;
    c = '0' + level;
    qemu_chr_fe_write_all(&l->chr, &c, 1);
}

static int line_can_receive(void *opaque)
{
    return 1;
}

static void line_receive(void *opaque, const uint8_t *buf, int size)
{
    PortLine *l = opaque;
    int i;

    for (i = 0; i < size; i++) {
        if (buf[i] == '0' || buf[i] == '1') {
            qemu_set_irq(l->in, buf[i] == '1');
        }
    }
}

void sh7269_port_attach_chardevs(Sh7269Port *s)
{
    unsigned i, bit;

    for (i = 0; i < PORT_COUNT; i++) {
        for (bit = 0; bit < 32 && s->port[i]; bit++) {
            g_autofree char *id = g_strdup_printf("p%c%u", 'a' + i, bit);
            Chardev *chr = qemu_chr_find(id);
            PortLine *l;

            if (!chr) {
                continue;
            }
            l = g_new0(PortLine, 1);
            l->in = s->in[i * 32 + bit];
            l->level = -1;
            qemu_chr_fe_init(&l->chr, chr, &error_fatal);
            qemu_chr_fe_set_handlers(&l->chr, line_can_receive, line_receive,
                                     NULL, NULL, l, NULL, true);
            /* A pin the board wired as well drives both. */
            l->board = s->out[i][bit];
            s->out[i][bit] = qemu_allocate_irq(line_out, l, 0);
        }
    }
}

static void port_dump(Notifier *n, void *unused)
{
    Sh7269Port *s = container_of(n, Sh7269Port, exit);
    unsigned i, bit;

    for (i = 0; i < PORT_COUNT; i++) {
        PortBlock *p = s->port[i];

        if (!p) {
            continue;
        }
        for (bit = 0; bit < 32; bit++) {
            if (p->edges[bit] > 1) {
                info_report("port: P%c%u %u edges, %.1f ms apart, %s at "
                            "exit", 'A' + i, bit, p->edges[bit],
                            (p->last_ns[bit] - p->first_ns[bit]) / 1e6 /
                            (p->edges[bit] - 1),
                            (p->out >> bit) & 1 ? "high" : "low");
            }
        }
    }
}

Sh7269Port *sh7269_port_init(MemoryRegion *sysmem, const char *ports)
{
    Sh7269Port *s = g_new0(Sh7269Port, 1);
    const char *c;

    s->in = qemu_allocate_irqs(port_set_irq, s, PORT_COUNT * 32);
    for (c = ports; *c; c++) {
        unsigned letter = *c - 'A';
        unsigned slot = *c < 'I' ? letter : letter - 1;
        PortBlock *p = g_new0(PortBlock, 1);
        g_autofree char *name = g_strdup_printf("sh7269.port%c", *c + 32);

        p->s = s;
        p->idx = letter;
        s->port[letter] = p;
        vmstate_register(NULL, letter, &vmstate_port, p);
        memory_region_init_io(&p->iomem, NULL, &port_ops, p, name, PORT_SIZE);
        /* priority 1: the CPG stub (0xFFFE0000 + 0x8000) covers this range */
        memory_region_add_subregion_overlap(sysmem, SH7269_PORT_BASE +
                                            slot * PORT_SIZE, &p->iomem, 1);
    }
    s->exit.notify = port_dump;
    qemu_add_exit_notifier(&s->exit);
    return s;
}

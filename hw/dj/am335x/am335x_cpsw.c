/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x Ethernet switch, CPSW (AM335x TRM, chapter 14), with its MDIO and
 * a 10/100 PHY on it.
 *
 * The CPU's port moves packets by descriptors of four words in the CPPI RAM:
 * the next one, the buffer, the buffer's offset and length, and the flags
 * with the packet's length. The CPU writes the first descriptor to a
 * channel's HDP; the DMA clears OWNER in the first descriptor of each packet
 * it has done, writes that packet's last descriptor to the channel's CP and
 * raises the interrupt, which the CPU takes back by writing the same value
 * to the CP. HDP is 0 once the DMA is at the end of a list.
 *
 * Of the switch there is one outside port, the one with a netdev, and every
 * frame goes between the two. The address table is not kept: a frame no entry
 * matches reaches the CPU as well. (The DJM-900NXS2's driver writes a single
 * entry, with its address the wrong way round, and none for broadcasts.) As a
 * netdev can be a bus where the player would have a switch in front, unicast
 * frames for others than the port's own address stay outside. Not modelled:
 * VLANs, priorities, rate limits, time stamps, statistics, teardown, and a
 * received frame spread over several buffers.
 */
#include "qemu/osdep.h"
#include "qemu/bswap.h"
#include "qemu/log.h"
#include "qapi/error.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/net/mii.h"
#include "migration/vmstate.h"
#include "net/eth.h"
#include "system/address-spaces.h"
#include "am335x_cpsw.h"

#define REG_SS_ID       0x0000
#define REG_SS_RESET    0x0008
#define REG_PORT1_SA    0x0220          /* its address, low and high; port 2's */
#define PORT_SIZE       0x100           /* follow */
#define REG_TX_CONTROL  0x0804
#define REG_RX_CONTROL  0x0814
#define REG_DMA_RESET   0x081c
#define REG_TX_STAT     0x0880          /* raw, masked, mask set, mask clear */
#define REG_RX_STAT     0x08a0
#define REG_DMA_STAT    0x08b0
#define REG_TX_HDP      0x0a00          /* a word for each channel */
#define REG_RX_HDP      0x0a20
#define REG_TX_CP       0x0a40
#define REG_RX_CP       0x0a60
#define REG_ALE_CONTROL 0x0d08
#define REG_ALE_TBLCTL  0x0d20
#define REG_ALE_PORTCTL 0x0d40          /* a word for each port */
#define REG_SL1         0x0d80          /* the MAC of port 1; port 2's follows */
#define SL_SIZE         0x40
#define SL_CONTROL      0x04
#define SL_RESET        0x0c
#define REG_MDIO_CONTROL 0x1004
#define REG_MDIO_ALIVE  0x1008
#define REG_MDIO_LINK   0x100c
#define REG_MDIO_LINKRAW 0x1010
#define REG_MDIO_LINKMASKED 0x1014
#define REG_MDIO_ACCESS0 0x1080         /* access and PHY select, twice */
#define REG_MDIO_PHYSEL0 0x1084
#define REG_WR_RESET    0x1204
#define REG_WR_RX_EN    0x1214
#define REG_WR_TX_EN    0x1218
#define REG_WR_MISC_EN  0x121c
#define REG_WR_RX_STAT  0x1244
#define REG_WR_TX_STAT  0x1248
#define REG_WR_MISC_STAT 0x124c
#define CPPI_RAM        0x2000
#define CPPI_RAM_SIZE   0x2000

#define SS_ID           0x00190112
#define ALE_ENABLE      (1u << 31)
#define ALE_CLEAR       (1u << 30)
#define ALE_BYPASS      (1u << 4)
#define ALE_WRITE       (1u << 31)
#define ALE_FORWARD     3               /* PORTCTL's port state */
#define SL_GMII_EN      (1u << 5)
#define MDIO_IDLE       (1u << 31)
#define MDIO_GO         (1u << 31)
#define MDIO_WRITE      (1u << 30)
#define MDIO_ACK        (1u << 29)
#define MDIO_LINKINT    (1u << 6)       /* of PHYSEL */
#define MISC_LINK       (1u << 1)

/* a descriptor's words, and the flags in the last one */
enum { DESC_NEXT, DESC_BUFFER, DESC_LENGTH, DESC_FLAGS, DESC_WORDS };
#define DESC_SOP        (1u << 31)
#define DESC_EOP        (1u << 30)
#define DESC_OWNER      (1u << 29)
#define DESC_EOQ        (1u << 28)
#define DESC_CRC        (1u << 26)      /* the packet ends in its CRC */
#define DESC_PORT_SHIFT 16
#define DESC_LEN_MASK   0x7ff

#define CRC_SIZE        4
#define FRAME_MIN       60              /* without the CRC */
#define FRAME_MAX       1518

static uint32_t *cpsw_reg(Am335xCpsw *s, hwaddr addr)
{
    return &s->regs[addr / 4];
}

/* The descriptor at a bus address, NULL when that is not in the CPPI RAM. */
static uint32_t *cpsw_desc(Am335xCpsw *s, uint32_t addr)
{
    uint32_t at = addr & (AM335X_CPSW_SIZE - 1);

    if (!addr || at < CPPI_RAM || (addr & 3) ||
        at > AM335X_CPSW_SIZE - 4 * DESC_WORDS) {
        return NULL;
    }
    return cpsw_reg(s, at);
}

static uint32_t cpsw_misc_stat(Am335xCpsw *s)
{
    bool on = *cpsw_reg(s, REG_MDIO_PHYSEL0) & MDIO_LINKINT;

    return on && (s->link_raw & 1) ? MISC_LINK : 0;
}

static void cpsw_update_irq(Am335xCpsw *s)
{
    qemu_set_irq(s->irq[CPSW_IRQ_RX],
                 !!(s->rx_pend & s->rx_mask & *cpsw_reg(s, REG_WR_RX_EN)));
    qemu_set_irq(s->irq[CPSW_IRQ_TX],
                 !!(s->tx_pend & s->tx_mask & *cpsw_reg(s, REG_WR_TX_EN)));
    qemu_set_irq(s->irq[CPSW_IRQ_MISC],
                 !!(cpsw_misc_stat(s) & *cpsw_reg(s, REG_WR_MISC_EN)));
}

/* ---- the port ----------------------------------------------------------- */

static bool cpsw_link(Am335xCpsw *s)
{
    return s->nic && !qemu_get_queue(s->nic)->link_down;
}

/* Whether frames pass between the CPU's port and the outside one. */
static bool cpsw_forwards(Am335xCpsw *s)
{
    uint32_t sl = *cpsw_reg(s, REG_SL1 + (s->port - 1) * SL_SIZE + SL_CONTROL);
    uint32_t host = *cpsw_reg(s, REG_ALE_PORTCTL);
    uint32_t outside = *cpsw_reg(s, REG_ALE_PORTCTL + 4 * s->port);

    return cpsw_link(s) && (sl & SL_GMII_EN) &&
           (*cpsw_reg(s, REG_ALE_CONTROL) & (ALE_ENABLE | ALE_BYPASS)) &&
           (host & 3) == ALE_FORWARD && (outside & 3) == ALE_FORWARD;
}

/* Whether this is the port's own address; the registers have its bytes from
 * the high one's low end on. */
static bool cpsw_is_own(Am335xCpsw *s, const uint8_t *mac)
{
    const uint32_t *sa = cpsw_reg(s, REG_PORT1_SA + (s->port - 1) * PORT_SIZE);

    return ldl_le_p(mac) == sa[1] && lduw_le_p(mac + 4) == (sa[0] & 0xffff);
}

static void cpsw_transmit(Am335xCpsw *s, int ch)
{
    uint32_t *hdp = cpsw_reg(s, REG_TX_HDP + 4 * ch);
    uint8_t frame[FRAME_MAX + CRC_SIZE];
    uint32_t *first = NULL;
    unsigned len = 0, limit = CPPI_RAM_SIZE / (4 * DESC_WORDS);

    if (!(*cpsw_reg(s, REG_TX_CONTROL) & 1)) {
        return;
    }
    while (*hdp && limit--) {
        uint32_t at = *hdp, *d = cpsw_desc(s, at);
        unsigned n;

        if (!d) {
            qemu_log_mask(LOG_GUEST_ERROR, "am335x-cpsw: descriptor at 0x%x\n",
                          at);
            *hdp = 0;
            break;
        }
        if (d[DESC_FLAGS] & DESC_SOP) {
            first = d;
            len = 0;
        }
        n = MIN(d[DESC_LENGTH] & 0xffff, sizeof(frame) - len);
        address_space_read(&address_space_memory,
                           d[DESC_BUFFER] + (d[DESC_LENGTH] >> 16),
                           MEMTXATTRS_UNSPECIFIED, frame + len, n);
        len += n;
        *hdp = d[DESC_NEXT];
        if (!(d[DESC_FLAGS] & DESC_EOP)) {
            continue;
        }
        if (first) {
            if ((first[DESC_FLAGS] & DESC_CRC) && len > CRC_SIZE) {
                len -= CRC_SIZE;
            }
            if (cpsw_forwards(s)) {
                qemu_send_packet(qemu_get_queue(s->nic), frame, len);
            }
            first[DESC_FLAGS] &= ~DESC_OWNER;
            first = NULL;
        }
        if (!*hdp) {
            d[DESC_FLAGS] |= DESC_EOQ;
        }
        *cpsw_reg(s, REG_TX_CP + 4 * ch) = at;
        s->tx_pend |= 1u << ch;
    }
    cpsw_update_irq(s);
}

/* The descriptor the next frame goes to, NULL when there is none to fill. */
static uint32_t *cpsw_rx_desc(Am335xCpsw *s)
{
    uint32_t *d = cpsw_desc(s, *cpsw_reg(s, REG_RX_HDP));

    return d && (d[DESC_FLAGS] & DESC_OWNER) ? d : NULL;
}

/*
 * A frame waits outside while the CPU has the next buffer. The chip calls
 * that a host error, which only a reset ends; a frame that comes
 * late does less harm.
 */
static bool cpsw_can_receive(NetClientState *nc)
{
    Am335xCpsw *s = qemu_get_nic_opaque(nc);

    return !(*cpsw_reg(s, REG_RX_CONTROL) & 1) || !cpsw_forwards(s) ||
           cpsw_rx_desc(s);
}

static ssize_t cpsw_receive(NetClientState *nc, const uint8_t *buf,
                            size_t size)
{
    Am335xCpsw *s = qemu_get_nic_opaque(nc);
    uint8_t frame[FRAME_MAX + CRC_SIZE] = { 0 };
    uint32_t *hdp = cpsw_reg(s, REG_RX_HDP), *d;
    size_t len = MAX(size, FRAME_MIN);

    /* A netdev that is a shared bus gives the CPU its own frames back; the
     * switch never sends one to the port it came from. */
    if (!(*cpsw_reg(s, REG_RX_CONTROL) & 1) || !cpsw_forwards(s) ||
        size < ETH_HLEN || size > FRAME_MAX || cpsw_is_own(s, buf + 6) ||
        !(is_multicast_ether_addr(buf) || cpsw_is_own(s, buf))) {
        return size;
    }
    d = cpsw_rx_desc(s);
    if (!d) {
        return 0;
    }
    if (len + CRC_SIZE > (d[DESC_LENGTH] & 0xffff)) {
        return size;
    }
    memcpy(frame, buf, size);
    stl_le_p(frame + len, ~net_crc32_le(frame, len));
    len += CRC_SIZE;
    address_space_write(&address_space_memory, d[DESC_BUFFER],
                        MEMTXATTRS_UNSPECIFIED, frame, len);
    d[DESC_LENGTH] = len;
    d[DESC_FLAGS] = DESC_SOP | DESC_EOP | DESC_CRC |
                    s->port << DESC_PORT_SHIFT | len;
    if (!d[DESC_NEXT]) {
        d[DESC_FLAGS] |= DESC_EOQ;
    }
    *cpsw_reg(s, REG_RX_CP) = *hdp;
    *hdp = d[DESC_NEXT];
    s->rx_pend |= 1;
    cpsw_update_irq(s);
    return size;
}

/* Take a frame that waited, now that something it waited for has changed. */
static void cpsw_rx_resume(Am335xCpsw *s)
{
    if (s->nic && cpsw_can_receive(qemu_get_queue(s->nic))) {
        qemu_flush_queued_packets(qemu_get_queue(s->nic));
    }
}

/* ---- MDIO and the PHY --------------------------------------------------- */

static void cpsw_phy_reset(Am335xCpsw *s)
{
    memset(s->phy, 0, sizeof(s->phy));
    s->phy[MII_BMCR] = MII_BMCR_AUTOEN | MII_BMCR_SPEED100 | MII_BMCR_FD;
    /* The driver tells which PHY it has by register 27 only, whose bit 15 is
     * the crossover switch of a LAN8710. This is that one's identity. */
    s->phy[MII_PHYID1] = 0x0007;
    s->phy[MII_PHYID2] = 0xc0f1;
    s->phy[MII_ANAR] = MII_ANAR_CSMACD | MII_ANAR_10 | MII_ANAR_10FD |
                       MII_ANAR_TX | MII_ANAR_TXFD;
}

static uint32_t cpsw_phy_read(Am335xCpsw *s, unsigned reg)
{
    switch (reg) {
    case MII_BMSR:
        return MII_BMSR_100TX_FD | MII_BMSR_100TX_HD | MII_BMSR_10T_FD |
               MII_BMSR_10T_HD | MII_BMSR_MFPS | MII_BMSR_AUTONEG |
               MII_BMSR_EXTCAP |
               (cpsw_link(s) ? MII_BMSR_LINK_ST | MII_BMSR_AN_COMP : 0);
    case MII_ANLPAR:
        return cpsw_link(s) ? MII_ANLPAR_ACK | MII_ANLPAR_CSMACD |
                              MII_ANLPAR_10 | MII_ANLPAR_10FD |
                              MII_ANLPAR_TX | MII_ANLPAR_TXFD : 0;
    default:
        return s->phy[reg];
    }
}

static void cpsw_phy_write(Am335xCpsw *s, unsigned reg, uint32_t val)
{
    if (reg == MII_BMCR && (val & MII_BMCR_RESET)) {
        cpsw_phy_reset(s);
    } else if (reg == MII_BMCR) {
        s->phy[reg] = val & ~MII_BMCR_ANRESTART;    /* done at once */
    } else {
        s->phy[reg] = val;
    }
}

/* A transfer on the MDIO, done by the time the CPU looks. */
static uint32_t cpsw_mdio(Am335xCpsw *s, uint32_t val)
{
    unsigned reg = val >> 21 & 0x1f, phy = val >> 16 & 0x1f;

    if (!(val & MDIO_GO)) {
        return val;
    }
    val &= ~(MDIO_GO | MDIO_ACK);
    if (phy != s->phy_addr) {
        return val | 0xffff;
    }
    if (val & MDIO_WRITE) {
        cpsw_phy_write(s, reg, val & 0xffff);
    } else {
        val = (val & ~0xffffu) | cpsw_phy_read(s, reg);
    }
    return val | MDIO_ACK;
}

static void cpsw_set_link(NetClientState *nc)
{
    Am335xCpsw *s = qemu_get_nic_opaque(nc);

    if ((*cpsw_reg(s, REG_MDIO_PHYSEL0) & 0x1f) == s->phy_addr) {
        s->link_raw |= 1;
    }
    cpsw_update_irq(s);
}

/* ---- registers ---------------------------------------------------------- */

static void cpsw_dma_reset(Am335xCpsw *s)
{
    *cpsw_reg(s, REG_TX_CONTROL) = 0;
    *cpsw_reg(s, REG_RX_CONTROL) = 0;
    memset(cpsw_reg(s, REG_TX_HDP), 0, 4 * 4 * AM335X_CPSW_CHANNELS);
    s->tx_pend = s->rx_pend = 0;
    s->tx_mask = s->rx_mask = s->dma_mask = 0;
}

/* The four registers of an interrupt group: raw, masked, set, clear. */
static uint32_t cpsw_group_read(uint32_t raw, uint32_t mask, unsigned word)
{
    return word == 0 ? raw : word == 1 ? raw & mask : mask;
}

static void cpsw_group_write(uint32_t *mask, unsigned word, uint32_t val)
{
    if (word == 2) {
        *mask |= val;
    } else if (word == 3) {
        *mask &= ~val;
    }
}

static uint64_t cpsw_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xCpsw *s = opaque;
    uint32_t linked = cpsw_link(s) ? 1u << s->phy_addr : 0;

    switch (addr) {
    case REG_SS_ID:
        return SS_ID;
    case REG_TX_STAT ... REG_TX_STAT + 0xf:
        return cpsw_group_read(s->tx_pend, s->tx_mask, addr / 4 % 4);
    case REG_RX_STAT ... REG_RX_STAT + 0xf:
        return cpsw_group_read(s->rx_pend, s->rx_mask, addr / 4 % 4);
    case REG_DMA_STAT ... REG_DMA_STAT + 0xf:
        return cpsw_group_read(0, s->dma_mask, addr / 4 % 4);
    case REG_MDIO_CONTROL:
        return s->regs[addr / 4] | MDIO_IDLE;
    case REG_MDIO_ALIVE:
        return 1u << s->phy_addr;
    case REG_MDIO_LINK:
        return linked;
    case REG_MDIO_LINKRAW:
        return s->link_raw;
    case REG_MDIO_LINKMASKED:
        return cpsw_misc_stat(s) ? 1 : 0;
    case REG_WR_RX_STAT:
        return s->rx_pend & s->rx_mask & *cpsw_reg(s, REG_WR_RX_EN);
    case REG_WR_TX_STAT:
        return s->tx_pend & s->tx_mask & *cpsw_reg(s, REG_WR_TX_EN);
    case REG_WR_MISC_STAT:
        return cpsw_misc_stat(s) & *cpsw_reg(s, REG_WR_MISC_EN);
    default:
        return s->regs[addr / 4];
    }
}

static void cpsw_write(void *opaque, hwaddr addr, uint64_t value,
                       unsigned size)
{
    Am335xCpsw *s = opaque;
    uint32_t val = value, *reg = cpsw_reg(s, addr);
    unsigned ch = addr / 4 % AM335X_CPSW_CHANNELS;

    switch (addr) {
    case REG_SS_RESET:
    case REG_WR_RESET:
    case REG_SL1 + SL_RESET:
    case REG_SL1 + SL_SIZE + SL_RESET:
        *reg = val & ~1u;                       /* self-clearing */
        break;
    case REG_DMA_RESET:
        if (val & 1) {
            cpsw_dma_reset(s);
        }
        break;
    case REG_TX_CONTROL:
        *reg = val;
        for (int i = 0; i < AM335X_CPSW_CHANNELS; i++) {
            cpsw_transmit(s, i);
        }
        break;
    case REG_TX_HDP ... REG_TX_HDP + 0x1f:
        *reg = val;
        cpsw_transmit(s, ch);
        break;
    case REG_TX_CP ... REG_TX_CP + 0x1f:
        if (val == *reg) {
            s->tx_pend &= ~(1u << ch);
        }
        break;
    case REG_RX_CP ... REG_RX_CP + 0x1f:
        if (val == *reg) {
            s->rx_pend &= ~(1u << ch);
        }
        break;
    case REG_TX_STAT ... REG_TX_STAT + 0xf:
        cpsw_group_write(&s->tx_mask, addr / 4 % 4, val);
        break;
    case REG_RX_STAT ... REG_RX_STAT + 0xf:
        cpsw_group_write(&s->rx_mask, addr / 4 % 4, val);
        break;
    case REG_DMA_STAT ... REG_DMA_STAT + 0xf:
        cpsw_group_write(&s->dma_mask, addr / 4 % 4, val);
        break;
    case REG_ALE_CONTROL:
        *reg = val & ~ALE_CLEAR;
        break;
    case REG_ALE_TBLCTL:
        *reg = val & ~ALE_WRITE;
        break;
    case REG_MDIO_LINKRAW:
    case REG_MDIO_LINKMASKED:
        s->link_raw &= ~val;
        break;
    case REG_MDIO_ACCESS0:
    case REG_MDIO_ACCESS0 + 8:
        *reg = cpsw_mdio(s, val);
        break;
    default:
        *reg = val;
    }
    cpsw_update_irq(s);
    cpsw_rx_resume(s);
}

static const MemoryRegionOps cpsw_ops = {
    .read = cpsw_read,
    .write = cpsw_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static NetClientInfo cpsw_net_info = {
    .type = NET_CLIENT_DRIVER_NIC,
    .size = sizeof(NICState),
    .can_receive = cpsw_can_receive,
    .receive = cpsw_receive,
    .link_status_changed = cpsw_set_link,
};

static void cpsw_reset(DeviceState *dev)
{
    Am335xCpsw *s = AM335X_CPSW(dev);

    memset(s->regs, 0, sizeof(s->regs));
    s->link_raw = 0;
    cpsw_dma_reset(s);
    cpsw_phy_reset(s);
    cpsw_update_irq(s);
}

static void cpsw_realize(DeviceState *dev, Error **errp)
{
    Am335xCpsw *s = AM335X_CPSW(dev);

    if (s->port != 1 && s->port != 2) {
        error_setg(errp, "am335x-cpsw: port must be 1 or 2");
        return;
    }
    memory_region_init_io(&s->iomem, OBJECT(s), &cpsw_ops, s,
                          TYPE_AM335X_CPSW, AM335X_CPSW_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    for (int i = 0; i < CPSW_IRQS; i++) {
        sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq[i]);
    }
    s->nic = qemu_new_nic(&cpsw_net_info, &s->conf, TYPE_AM335X_CPSW,
                          dev->id, &dev->mem_reentrancy_guard, s);
}

static const VMStateDescription vmstate_cpsw = {
    .name = TYPE_AM335X_CPSW,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, Am335xCpsw, AM335X_CPSW_SIZE / 4),
        VMSTATE_UINT32_ARRAY(phy, Am335xCpsw, AM335X_CPSW_PHY_REGS),
        VMSTATE_UINT32(tx_pend, Am335xCpsw),
        VMSTATE_UINT32(rx_pend, Am335xCpsw),
        VMSTATE_UINT32(tx_mask, Am335xCpsw),
        VMSTATE_UINT32(rx_mask, Am335xCpsw),
        VMSTATE_UINT32(dma_mask, Am335xCpsw),
        VMSTATE_UINT32(link_raw, Am335xCpsw),
        VMSTATE_END_OF_LIST()
    }
};

static const Property cpsw_props[] = {
    DEFINE_NIC_PROPERTIES(Am335xCpsw, conf),
    DEFINE_PROP_UINT32("port", Am335xCpsw, port, 1),
    DEFINE_PROP_UINT32("phy-addr", Am335xCpsw, phy_addr, 0),
};

static void cpsw_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = cpsw_realize;
    device_class_set_legacy_reset(dc, cpsw_reset);
    device_class_set_props(dc, cpsw_props);
    dc->vmsd = &vmstate_cpsw;
}

static const TypeInfo cpsw_info = {
    .name = TYPE_AM335X_CPSW,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xCpsw),
    .class_init = cpsw_class_init,
};

static void cpsw_register_types(void)
{
    type_register_static(&cpsw_info);
}

type_init(cpsw_register_types)

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * rtl8309n: the Realtek RTL8309N switch the XDJ-XZ's LINK ports sit behind,
 * as its driver in the player reaches it: registers over the Ethernet MAC's
 * MDIO bus, through SIOCGMIIREG/SIOCSMIIREG on the interface the row names.
 *
 * Register 31 of PHY address 8 selects what the others address: bit 15 set,
 * the PHYs' own MII registers; clear, MAC page <low byte>, a register file
 * per PHY address. PHYs 0-7 report link in BMSR (register 1, bit 2, with
 * auto-negotiation complete) for the ports listed in ports=, while the
 * interface exists; every other register reads back what was last written.
 *
 * The table of learned addresses is read through MAC page 15 of PHY 6: an
 * index written to register 18 with bits 12 (read) and 11 (go, clear again
 * once done) puts the entry's port in register 19 and its address in 20-22.
 * The index is a 9-bit hash of the address under two bits of way. The player
 * looks a linked player up there for the jack it is on, which gives it its
 * number: 3 on PHY 4, 4 on PHY 2.
 *
 * Row args: ports=<PHY numbers with a cable, comma-separated: the other
 *           players on the segment have one each in this order, as the player
 *           first looks them up, and those past the last share it>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <arpa/inet.h>
#include <linux/if_packet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <sys/socket.h>

#include "../standin.h"

#define PAGE_PHY 0x8000
#define PHYS 9
#define MAC_PAGES 18
#define BMSR 1
/* 100BASE-TX and 10BASE-T, full and half duplex, auto-negotiation able, extended registers. */
#define BMSR_ABILITY 0x7809
#define BMSR_LINK 0x0004
#define BMSR_ANEG_DONE 0x0020
#define TABLE_PHY 6
#define TABLE_PAGE 15
#define TABLE_INDEX 18
#define TABLE_READ 0x1000
#define TABLE_GO 0x0800
#define TABLE_PORT 19
#define TABLE_AGE 0x00C0    /* not zero: in use */
#define CPU_PORT 8
#define HASH_BITS 9
#define STATIONS 32

/* The ifreq the driver passes: the interface name, then mii_ioctl_data in place of the union. */
typedef struct {
    char name[16];
    uint16_t phy_id, reg_num, val_in, val_out;
} MiiReq;

static uint16_t page = PAGE_PHY;
static uint16_t phy_regs[PHYS][32];
static uint16_t mac_regs[MAC_PAGES][PHYS][32];
static unsigned cabled;
static int jacks[PHYS], njacks;
/* The addresses seen on the segment; port -1 until the player asks. */
static struct {
    uint8_t mac[6];
    int port;
} stations[STATIONS];
static int nstations, jacks_used;

/* The switch's ports are cabled to the link segment when the virtual machine
 * has its network card on it; the PHYs' link does not follow the card's
 * interface state. */
static int on_link(const char *ifname)
{
    char path[64];

    snprintf(path, sizeof(path), "/sys/class/net/%s", ifname);
    return access(path, F_OK) == 0;
}

static uint16_t *reg_at(unsigned phy, unsigned reg)
{
    if (page & PAGE_PHY) {
        return &phy_regs[phy][reg];
    }
    return (page & 0xFF) < MAC_PAGES ? &mac_regs[page & 0xFF][phy][reg] : NULL;
}

static void learn(const uint8_t *mac, int port)
{
    for (int i = 0; i < nstations; i++) {
        if (!memcmp(stations[i].mac, mac, 6)) {
            return;
        }
    }
    if (nstations < STATIONS) {
        memcpy(stations[nstations].mac, mac, 6);
        stations[nstations++].port = port;
    }
}

/* The sources of the frames the card has seen since the last call. */
static void learn_from(const char *ifname)
{
    static int fd = -1;
    struct sockaddr_ll from = { .sll_family = AF_PACKET, .sll_protocol = htons(ETH_P_ALL) };
    socklen_t len = sizeof(from);
    char byte;

    if (fd < 0) {
        from.sll_ifindex = if_nametoindex(ifname);
        if (!from.sll_ifindex || (fd = socket(AF_PACKET, SOCK_DGRAM | SOCK_CLOEXEC, 0)) < 0) {
            return;
        }
        if (bind(fd, (struct sockaddr *)&from, sizeof(from)) < 0) {
            close(fd);
            fd = -1;
            return;
        }
    }
    while (recvfrom(fd, &byte, 1, MSG_DONTWAIT, (struct sockaddr *)&from, &len) >= 0) {
        if (from.sll_halen == 6) {
            learn(from.sll_addr, from.sll_pkttype == PACKET_OUTGOING ? CPU_PORT : -1);
        }
        len = sizeof(from);
    }
}

static unsigned hash(const uint8_t *mac)
{
    uint64_t bits = 0;
    unsigned h = 0;

    for (int i = 0; i < 6; i++) {
        bits = bits << 8 | mac[i];
    }
    for (bits <<= 6; bits; bits >>= HASH_BITS) {
        h ^= bits & ((1 << HASH_BITS) - 1);
    }
    return h;
}

static void read_table(unsigned index)
{
    uint16_t *regs = mac_regs[TABLE_PAGE][TABLE_PHY];
    unsigned way = index >> HASH_BITS & 3;

    memset(&regs[TABLE_PORT], 0, 4 * sizeof(*regs));
    for (int i = 0; i < nstations; i++) {
        const uint8_t *mac = stations[i].mac;

        if (hash(mac) != (index & ((1 << HASH_BITS) - 1)) || way--) {
            continue;
        }
        if (stations[i].port < 0 && njacks) {
            stations[i].port = jacks[jacks_used];
            jacks_used += jacks_used < njacks - 1;
        }
        regs[TABLE_PORT] = TABLE_AGE | stations[i].port << 2;
        regs[TABLE_PORT + 1] = mac[5] << 8 | mac[4];
        regs[TABLE_PORT + 2] = mac[3] << 8 | mac[2];
        regs[TABLE_PORT + 3] = mac[1] << 8 | mac[0];
        return;
    }
}

static int rtl8309n_mii(const StandinRow *row, unsigned long req, void *arg)
{
    MiiReq *m = arg;
    unsigned phy = m->phy_id, reg = m->reg_num;
    uint16_t *at;
    char ports[64] = "";

    if (!cabled && standin_arg(row, "ports", ports, sizeof(ports))) {
        for (char *p = strtok(ports, ","); p; p = strtok(NULL, ",")) {
            jacks[njacks] = strtoul(p, NULL, 0);
            cabled |= 1u << jacks[njacks++];
        }
    }
    if (phy >= PHYS || reg > 31) {
        return -1;
    }
    learn_from(row->path);
    if (phy == 8 && reg == 31) {
        if (req == SIOCSMIIREG) {
            page = m->val_in;
        } else {
            m->val_out = page;
        }
        return 0;
    }
    at = reg_at(phy, reg);
    if (req == SIOCSMIIREG) {
        if (at) {
            *at = m->val_in;
        }
        if (at == &mac_regs[TABLE_PAGE][TABLE_PHY][TABLE_INDEX] && (*at & TABLE_GO)) {
            if (*at & TABLE_READ) {
                read_table(*at);
            }
            *at &= ~TABLE_GO;
        }
        return 0;
    }
    if ((page & PAGE_PHY) && reg == BMSR && phy < 8) {
        m->val_out = BMSR_ABILITY;
        if ((cabled >> phy & 1) && on_link(row->path)) {
            m->val_out |= BMSR_LINK | BMSR_ANEG_DONE;
        }
        return 0;
    }
    m->val_out = at ? *at : 0;
    return 0;
}

const StandinKind standin_rtl8309n = {
    .kind = "rtl8309n",
    .mii = rtl8309n_mii,
};

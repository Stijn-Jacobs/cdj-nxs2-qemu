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
 * Row args: ports=<PHY numbers with a cable, comma-separated>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../standin.h"

#define PAGE_PHY 0x8000
#define PHYS 9
#define MAC_PAGES 18
#define BMSR 1
/* 100BASE-TX and 10BASE-T, full and half duplex, auto-negotiation able, extended registers. */
#define BMSR_ABILITY 0x7809
#define BMSR_LINK 0x0004
#define BMSR_ANEG_DONE 0x0020

/* The ifreq the driver passes: the interface name, then mii_ioctl_data in place of the union. */
typedef struct {
    char name[16];
    uint16_t phy_id, reg_num, val_in, val_out;
} MiiReq;

static uint16_t page = PAGE_PHY;
static uint16_t phy_regs[PHYS][32];
static uint16_t mac_regs[MAC_PAGES][PHYS][32];
static unsigned cabled;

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

static int rtl8309n_mii(const StandinRow *row, unsigned long req, void *arg)
{
    MiiReq *m = arg;
    unsigned phy = m->phy_id, reg = m->reg_num;
    uint16_t *at;
    char ports[64] = "";

    if (!cabled && standin_arg(row, "ports", ports, sizeof(ports))) {
        for (char *p = strtok(ports, ","); p; p = strtok(NULL, ",")) {
            cabled |= 1u << strtoul(p, NULL, 0);
        }
    }
    if (phy >= PHYS || reg > 31) {
        return -1;
    }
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

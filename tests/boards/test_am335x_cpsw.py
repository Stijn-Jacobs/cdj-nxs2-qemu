# SPDX-License-Identifier: GPL-2.0-or-later
"""The AM335x's Ethernet switch (am335x_cpsw.c, built on its own), driven as the DJM-900NXS2's main drives it: the same
set-up, a list of 16 buffers that closes on itself, and its interrupt routines' acknowledgements."""
import os
import re
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DJ = os.path.join(os.path.dirname(os.path.dirname(HERE)), "hw", "dj")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
SHIM = r"""
#ifndef SHIM_H
#define SHIM_H
#include "qemu_min.h"
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define ETH_HLEN 14
#define DEFINE_NIC_PROPERTIES(...) { 0 }
enum { NET_CLIENT_DRIVER_NIC };
typedef struct NetClientState { bool link_down; void *opaque; } NetClientState;
typedef struct NICState { NetClientState nc; } NICState;
typedef struct { int unused; } NICConf;
typedef struct NetClientInfo {
    int type;
    size_t size;
    bool (*can_receive)(NetClientState *);
    ssize_t (*receive)(NetClientState *, const uint8_t *, size_t);
    void (*link_status_changed)(NetClientState *);
} NetClientInfo;
NICState *new_nic(NetClientInfo *info, void *opaque);
#define qemu_new_nic(info, conf, model, name, guard, opaque) new_nic(info, opaque)
#define qemu_get_queue(n) (&(n)->nc)
#define qemu_get_nic_opaque(nc) ((nc)->opaque)
ssize_t qemu_send_packet(NetClientState *nc, const uint8_t *buf, int size);
void qemu_flush_queued_packets(NetClientState *nc);
static inline bool is_multicast_ether_addr(const uint8_t *a) { return a[0] & 1; }
static inline uint32_t ldl_le_p(const void *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static inline uint32_t lduw_le_p(const void *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static inline void stl_le_p(void *p, uint32_t v) { memcpy(p, &v, 4); }
static inline uint32_t net_crc32_le(const uint8_t *p, int len)
{
    uint32_t crc = ~0u;

    while (len--) {
        crc ^= *p++;
        for (int i = 0; i < 8; i++) {
            crc = crc >> 1 ^ (crc & 1 ? 0xedb88320 : 0);
        }
    }
    return crc;
}
enum { MII_BMCR, MII_BMSR, MII_PHYID1, MII_PHYID2, MII_ANAR, MII_ANLPAR };
enum {
    MII_BMCR_RESET = 1 << 15, MII_BMCR_SPEED100 = 1 << 13, MII_BMCR_AUTOEN = 1 << 12, MII_BMCR_ANRESTART = 1 << 9,
    MII_BMCR_FD = 1 << 8,
    MII_BMSR_100TX_FD = 1 << 14, MII_BMSR_100TX_HD = 1 << 13, MII_BMSR_10T_FD = 1 << 12, MII_BMSR_10T_HD = 1 << 11,
    MII_BMSR_MFPS = 1 << 6, MII_BMSR_AN_COMP = 1 << 5, MII_BMSR_AUTONEG = 1 << 3, MII_BMSR_LINK_ST = 1 << 2,
    MII_BMSR_EXTCAP = 1,
    MII_ANAR_TXFD = 1 << 8, MII_ANAR_TX = 1 << 7, MII_ANAR_10FD = 1 << 6, MII_ANAR_10 = 1 << 5, MII_ANAR_CSMACD = 1,
    MII_ANLPAR_ACK = 1 << 14, MII_ANLPAR_TXFD = 1 << 8, MII_ANLPAR_TX = 1 << 7, MII_ANLPAR_10FD = 1 << 6,
    MII_ANLPAR_10 = 1 << 5, MII_ANLPAR_CSMACD = 1,
};
#endif
"""
MAIN = r"""
#include "am335x_cpsw.h"
#define BASE    0x4a100000u
#define RAM     0x80000000u
#define RX(i)   (0x2100 + 16 * ((i) & 15))
#define TX(i)   (0x2000 + 16 * ((i) & 15))
int address_space_memory;
static const TypeInfo *type;
static DeviceState *dev;
static NetClientInfo *net;
static NICState nic;
static uint8_t ram[0x10000];
static int level[3];
static struct { uint8_t data[1600]; int len; } wire[64];        /* outside, not taken yet */
static int waiting;

void type_register_static(const TypeInfo *info) { type = info; }
NICState *new_nic(NetClientInfo *info, void *opaque) { net = info; nic.nc.opaque = opaque; return &nic; }
void address_space_read(int *as, hwaddr a, int attrs, void *buf, hwaddr n) { memcpy(buf, ram + (a - RAM), n); }
void address_space_write(int *as, hwaddr a, int attrs, const void *buf, hwaddr n) { memcpy(ram + (a - RAM), buf, n); }
static void line(void *opaque, int n, int l) { level[n] = l; }
static uint32_t rd(unsigned at) { return dev->mmio->ops->read(dev->mmio->opaque, at, 4); }
static void wr(unsigned at, uint32_t v) { dev->mmio->ops->write(dev->mmio->opaque, at, v, 4); }

static void hex(const char *what, const uint8_t *p, int len)
{
    printf("%s %d ", what, len);
    for (int i = 0; i < len; i++) {
        printf("%02x", p[i]);
    }
    puts("");
}

ssize_t qemu_send_packet(NetClientState *nc, const uint8_t *buf, int size) { hex("sent", buf, size); return size; }

/* the net layer: a frame waits while the device cannot receive, or takes none of it */
void qemu_flush_queued_packets(NetClientState *nc)
{
    static bool busy;

    while (!busy && waiting && net->can_receive(nc)) {
        busy = true;
        ssize_t took = net->receive(nc, wire[0].data, wire[0].len);
        busy = false;
        if (!took) {
            break;
        }
        memmove(wire, wire + 1, --waiting * sizeof(wire[0]));
    }
}

static uint32_t mdio(uint32_t access)
{
    wr(0x1080, 0x80000000u | access);
    return rd(0x1080);
}

/* 0x800443cc: resets, the port's address, the switch, the DMA, the interrupts */
static void set_up(void)
{
    static const uint8_t mac[6] = { 2, 0, 0, 0, 0, 0x21 };

    for (int i = 0; i < 16; i++) {
        wr(RX(i), BASE + RX(i + 1));
        wr(RX(i) + 4, RAM + 0x800 * i);
        wr(RX(i) + 8, 0x640);
        wr(RX(i) + 12, 0x20000000);
    }
    static const unsigned resets[] = { 0x81c, 0xdcc, 8, 0x1204 };
    for (int i = 0; i < 4; i++) {
        wr(resets[i], 1);
        if (rd(resets[i])) {
            printf("reset %x stays\n", resets[i]);
        }
    }
    wr(0x1004, 0x4000003e);
    wr(0x324, mac[0] | mac[1] << 8 | mac[2] << 16 | (uint32_t)mac[3] << 24);
    wr(0x320, mac[4] | mac[5] << 8);
    wr(0xd40, 3);
    wr(0xd48, 3);
    wr(0xd08, 0x40000000);
    wr(0xd08, 0x80000000);
    wr(0xa20, BASE + RX(0));
    wr(0x804, 1);
    wr(0x814, 1);
    wr(0x888, 1);
    wr(0x8a8, 1);
    wr(0x1084, 0x40);
    wr(0x8b8, 2);
    wr(0x1214, 1);
    wr(0x1218, 1);
    wr(0x121c, 6);
}

/* 0x800784e0 and the port's MAC control after it: on when the PHY has a link */
static void link_task(void)
{
    uint32_t bmsr = mdio(1 << 21) & 0xffff, partner = mdio(5 << 21) & 0xffff;
    bool up = bmsr & 4;

    printf("link %d partner %x\n", up, partner);
    wr(0xdc4, up ? 0x8021 : 0);
}

/* 0x800450b0: every buffer the DMA is done with is read and given back */
static void receive_task(void)
{
    static unsigned at;

    if (level[CPSW_IRQ_RX]) {
        wr(0xa60, rd(0xa60));
        wr(0x894, 1);
    }
    for (; !(rd(RX(at) + 12) & 0x20000000); at++) {
        uint32_t flags = rd(RX(at) + 12);

        if ((flags & 0xc4000000u) != 0xc4000000u) {
            printf("bad flags %x\n", flags);
        }
        hex("got", ram + (rd(RX(at) + 4) - RAM), (flags & 0x7ff) - 4);
        wr(RX(at) + 8, 0x640);
        wr(RX(at) + 12, 0x20000000);
    }
}

/* 0x80044148: one buffer a packet, and the next one after the last's interrupt */
static void transmit(int len, int fill)
{
    static unsigned at;

    memset(ram + 0xc000, fill, len);
    wr(TX(at), 0);
    wr(TX(at) + 4, RAM + 0xc000);
    wr(TX(at) + 8, len);
    wr(TX(at) + 12, 0xe0000000u | len);
    wr(0xa00, BASE + TX(at));
    printf("hdp %x flags %x irq %d", rd(0xa00), rd(TX(at) + 12) >> 28, level[CPSW_IRQ_TX]);
    wr(0xa40, rd(0xa40));
    wr(0x894, 2);
    printf(" then %d\n", level[CPSW_IRQ_TX]);
    at++;
}

static void outside(const char *addresses, int len, int fill)
{
    uint8_t *f = wire[waiting].data;

    memset(f, fill, len);
    for (int i = 0; i < 12; i++) {
        sscanf(addresses + 2 * i, "%2hhx", f + i);
    }
    wire[waiting++].len = len;
    qemu_flush_queued_packets(&nic.nc);
}

/* argv: s set up, l the link task, r the receive task, u/d the cable in or out, t<len> a packet sent,
 * b/m/x<len> a frame from outside to all, to the mixer, to another, o<len> the mixer's own come back */
int main(int argc, char **argv)
{
    static DeviceClass dc;

    dev = calloc(1, type->instance_size + 4096);
    AM335X_CPSW(dev)->port = 2;
    type->class_init((ObjectClass *)&dc, NULL);
    dc.realize(dev, NULL);
    for (int i = 0; i < dev->nirq; i++) {
        *dev->irq[i] = qemu_allocate_irq(line, NULL, i);
    }
    dc.reset(dev);
    for (int i = 1; i < argc; i++) {
        int len = atoi(argv[i] + 1);

        switch (argv[i][0]) {
        case 's': set_up(); break;
        case 'l': link_task(); break;
        case 'r': receive_task(); break;
        case 'u': case 'd':
            nic.nc.link_down = argv[i][0] == 'd';
            net->link_status_changed(&nic.nc);
            printf("misc %d", level[CPSW_IRQ_MISC]);
            wr(0x1010, 1);
            printf(" then %d\n", level[CPSW_IRQ_MISC]);
            break;
        case 't': transmit(len, i); break;
        case 'b': outside("ffffffffffff" "020000000001", len, i); break;
        case 'm': outside("020000000021" "020000000001", len, i); break;
        case 'x': outside("020000000002" "020000000001", len, i); break;
        case 'o': outside("ffffffffffff" "020000000021", len, i); break;
        }
    }
    printf("waiting %d rx irq %d\n", waiting, level[CPSW_IRQ_RX]);
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    if CC is None:
        pytest.skip("no C compiler")
    tmp = tmp_path_factory.mktemp("cpsw")
    names = set()
    for ext in (".c", ".h"):
        with open(os.path.join(DJ, "am335x", "am335x_cpsw" + ext), encoding="utf-8") as f:
            names |= set(re.findall(r'#include "([a-z]+/[^"]+)"', f.read()))
    for name in names:
        path = tmp / "inc" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#include "shim.h"\n')
    (tmp / "inc" / "shim.h").write_text(SHIM)
    (tmp / "main.c").write_text(MAIN)
    subprocess.run([CC, "-w", "-I", str(tmp / "inc"), "-I", os.path.join(HERE, "fixtures"), "-I", os.path.join(DJ, "am335x"),
                    "-o", str(tmp / "cpsw"), str(tmp / "main.c"), os.path.join(DJ, "am335x", "am335x_cpsw.c")], check=True)
    return tmp / "cpsw"


def run(exe, *steps):
    return subprocess.run([str(exe), *steps], check=True, capture_output=True, text=True, timeout=60).stdout.splitlines()


def frame(to, sender, length, fill, padded=None):
    return "got %d %s%s%s%s" % (padded or length, to, sender, "%02x" % fill * (length - 12), "00" * ((padded or length) - length))


ALL, MIXER, DECK = "ff" * 6, "020000000021", "020000000001"
IDLE = "waiting 0 rx irq 0"
UP = "link 1 partner 41e1"


def test_a_packet_goes_out_and_its_interrupt_is_taken_back(exe):
    assert run(exe, "s", "l", "t60", "t1514") == [
        UP,
        "sent 60 " + "03" * 60, "hdp 0 flags d irq 1 then 0",
        "sent 1514 " + "04" * 1514, "hdp 0 flags d irq 1 then 0",
        IDLE]


def test_frames_come_in_for_the_mixer_and_for_all_but_not_for_others_nor_its_own(exe):
    assert run(exe, "s", "l", "b60", "m1514", "x60", "o60", "r") == [
        UP, frame(ALL, DECK, 60, 3), frame(MIXER, DECK, 1514, 4), IDLE]


def test_a_short_frame_is_as_long_as_on_the_wire(exe):
    assert run(exe, "s", "l", "b42", "r") == [UP, frame(ALL, DECK, 42, 3, padded=60), IDLE]


def test_frames_wait_when_all_buffers_are_the_mains(exe):
    out = run(exe, "s", "l", *["b60"] * 20)
    assert out == [UP, "waiting 4 rx irq 1"]
    out = run(exe, "s", "l", *["b60"] * 20, "r", "r", *["b60"] * 20, "r", "r")
    assert out[1:-1] == [frame(ALL, DECK, 60, n) for n in [*range(3, 23), *range(25, 45)]]
    assert out[-1] == IDLE


def test_nothing_passes_before_the_set_up_or_without_a_link(exe):
    assert run(exe, "b60", "s", "b60", "l", "r") == [UP, IDLE]
    assert run(exe, "s", "d", "l", "b60", "t60", "r", "u", "l", "b60", "r") == [
        "misc 1 then 0", "link 0 partner 0", "hdp 0 flags d irq 1 then 0",
        "misc 1 then 0", UP, frame(ALL, DECK, 60, 9), IDLE]

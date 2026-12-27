# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2 main's two frames on McSPI0, the panel's and the SH's, made the way its program makes them: the board's
own tables and stand-in and the real GPIO, EDMA and McSPI models, built on their own (fixtures/qemu_min.h). The transfer
sets are the ones the program writes. Both frames must arrive whole however soon after a register write the DMA runs."""
import os
import re
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DJ = os.path.join(os.path.dirname(os.path.dirname(HERE)), "hw", "dj")
MODELS = ("am335x_gpio", "am335x_edma", "am335x_mcspi")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
MAIN = r"""
#define RAM     0x80200000u
#define SPI     0x48030000u
#define EDMA    0x49000000u
static uint8_t ram[0x1000];
static bool at_once;                    /* the DMA runs inside the write, or once the CPU waits */
static const TypeInfo *types[8];
static int ntypes, nbhs;
static QEMUBH *bhs[8];
static DeviceState *spi, *edma;
static DjmSh sh;
static uint8_t heard[2][SH_FRAME];
static unsigned nheard[2];
int address_space_memory;

void type_register_static(const TypeInfo *info) { types[ntypes++] = info; }
QEMUBH *qemu_bh_new(void (*fn)(void *), void *opaque)
{
    QEMUBH *b = calloc(1, sizeof(*b));

    *b = (QEMUBH){ fn, opaque, false };
    return bhs[nbhs++] = b;
}
static void run_bhs(void)
{
    for (bool any = true; any;) {
        any = false;
        for (int i = 0; i < nbhs; i++) {
            if (bhs[i]->due) {
                bhs[i]->due = false;
                bhs[i]->fn(bhs[i]->opaque);
                any = true;
            }
        }
    }
}
static DeviceState *device(const char *type, DeviceClass *dc)
{
    for (int i = 0; i < ntypes; i++) {
        if (!strcmp(types[i]->name, type)) {
            DeviceState *d = calloc(1, types[i]->instance_size);

            types[i]->class_init((ObjectClass *)dc, NULL);
            dc->realize(d, NULL);
            return d;
        }
    }
    abort();
}
static MemoryRegion *at(hwaddr a) { return a >> 12 == SPI >> 12 ? spi->mmio : a >> 16 == EDMA >> 16 ? edma->mmio : NULL; }
void address_space_read(int *as, hwaddr a, int attrs, void *buf, hwaddr n)
{
    MemoryRegion *mr = at(a);
    uint64_t v = mr ? mr->ops->read(mr->opaque, a & 0xffff & (mr == spi->mmio ? 0xfff : ~0u), 4) : 0;

    memcpy(buf, mr ? (void *)&v : &ram[a - RAM], n);
}
void address_space_write(int *as, hwaddr a, int attrs, const void *buf, hwaddr n)
{
    MemoryRegion *mr = at(a);
    uint64_t v = 0;

    if (!mr) {
        memcpy(&ram[a - RAM], buf, n);
        return;
    }
    memcpy(&v, buf, n);
    mr->ops->write(mr->opaque, a & 0xffff & (mr == spi->mmio ? 0xfff : ~0u), v, 4);
}
static uint32_t rd(uint32_t a) { uint32_t v; address_space_read(NULL, a, 0, &v, 4); return v; }
static void wr(uint32_t a, uint32_t v)
{
    address_space_write(NULL, a, 0, &v, 4);
    if (at_once) {
        run_bhs();
    }
}
static void panel_xfer(void *opaque, uint32_t w, unsigned bits)
{
    unsigned i = nheard[0]++;

    heard[0][i % SH_FRAME] = w;
    am335x_mcspi_receive((void *)spi, 0, bits == 8 ? 0x40 + i : 0xee);
}
static void sh_xfer(void *opaque, uint32_t w, unsigned bits)
{
    heard[1][nheard[1]++ % SH_FRAME] = w;
    am335x_mcspi_receive((void *)spi, 1, bits == 8 ? djm_sh_byte(&sh) : 0xee);
}
/* one exchange: the two sets, the DMA bits on, and off again as each side reports its end */
static bool exchange(int ch, const uint32_t sets[16])
{
    uint32_t conf = SPI + 0x12c + 0x14 * ch, tx = 1u << (16 + 2 * ch), rx = tx << 1, left = tx | rx;

    for (int i = 0; i < 16; i++) {
        wr(EDMA + 0x40c0 + 0x40 * ch + 4 * i, sets[i]);
    }
    wr(EDMA + 0x1030, tx | rx);
    wr(conf, rd(conf) | 1u << 15);
    wr(conf, rd(conf) | 1u << 14);
    for (int turns = 0; left && turns < 1000; turns++) {
        run_bhs();
        uint32_t done = rd(EDMA + 0x1068) & left;

        if (done & tx) {
            wr(conf, rd(conf) & ~(1u << 14));
        }
        if (done & rx) {
            wr(conf, rd(conf) & ~(1u << 15));
        }
        wr(EDMA + 0x1070, done);
        left &= ~done;
    }
    return !left;
}
static const uint32_t panel_sets[16] = {
    0x110000, 0x80200100, 0x600001, 0x48030138, 0x00001, 0x605fe0, 0, 1,
    0x111000, 0x4803013c, 0x600001, 0x80200200, 0x10000, 0x605fe0, 0, 1,
};
/* the bytes of each 16-bit word the other way round: a B index of -1, and 3 on to the next word */
static const uint32_t sh_sets[16] = {
    0x112000, 0x80200301, 0x20001, 0x4803014c, 0x0000ffff, 0x25fe0, 0x00003, 0x40,
    0x113000, 0x48030150, 0x20001, 0x80200401, 0xffff0000, 0x25fe0, 0x30000, 0x40,
};
static void irq_none(void *opaque, int n, int level) { }

int main(int argc, char **argv)
{
    static const uint8_t pins[][2] = { { 1, 19 }, { 1, 23 }, { 2, 19 }, { 2, 24 }, { 3, 4 } };
    DeviceClass gc = { 0 }, sc = { 0 }, ec = { 0 };
    Am335xMcspiPeer panel_peer = { panel_xfer, NULL, NULL }, sh_peer = { sh_xfer, NULL, NULL };

    at_once = argc > 1;
    printf("pins");
    for (int i = 0; i < ARRAY_SIZE(pins); i++) {
        DeviceState *g = device(TYPE_AM335X_GPIO, &gc);

        AM335X_GPIO(g)->oe_reset = gpios[pins[i][0]].inputs;
        gc.reset(g);
        for (int level = 1; level >= 0; level--) {
            qemu_set_irq(g->in[pins[i][1]], level);
            printf(" %d", (int)(g->mmio->ops->read(g->mmio->opaque, 0x138, 4) >> pins[i][1] & 1));
        }
    }
    spi = device(TYPE_AM335X_MCSPI, &sc);
    edma = device(TYPE_AM335X_EDMA, &ec);
    AM335X_EDMA(edma)->param_sets = AM335X_EDMA_PARAMS;    /* the property's default */
    sc.reset(spi);
    ec.reset(edma);
    *edma->irq[0] = qemu_allocate_irq(irq_none, NULL, 0);
    for (int ch = 0; ch < 2; ch++) {
        spi->out[0][ch] = edma->in[16 + 2 * ch];
        spi->out[1][ch] = edma->in[17 + 2 * ch];
        wr(EDMA + 0x140 + 8 * ch, (6 + 2 * ch) << 5);
        wr(EDMA + 0x144 + 8 * ch, (7 + 2 * ch) << 5);
    }
    for (int i = 0; i < ARRAY_SIZE(boot_writes); i++) {
        wr(boot_writes[i].addr, boot_writes[i].value);
    }
    am335x_mcspi_set_peer((void *)spi, 0, &panel_peer);
    am335x_mcspi_set_peer((void *)spi, 1, &sh_peer);
    djm_sh_fill(&sh);
    for (int i = 0; i < SH_FRAME; i++) {
        ram[0x100 + i] = 0x80 ^ i;
        ram[0x300 + i] = i;
    }
    for (int round = 0; round < 3; round++) {
        nheard[0] = nheard[1] = sh.pos = 0;
        memset(heard, 0, sizeof(heard));
        memset(ram + 0x200, 0, 0x100);
        memset(ram + 0x400, 0, 0x100);
        bool panel = exchange(0, panel_sets), other = exchange(1, sh_sets);

        printf("\nround %d %u %d %u", panel, nheard[0], other, nheard[1]);
        for (int k = 0; k < 4; k++) {
            const uint8_t *p[] = { heard[0], ram + 0x200, heard[1], ram + 0x400 };

            printf(" ");
            for (int i = 0; i < SH_FRAME; i++) {
                printf("%02x", p[k][i]);
            }
        }
    }
    puts("");
}
"""


def build(tmp):
    """The test's program: the models, and out of the board its tables and the SH's stand-in."""
    names = set()
    for m in MODELS:
        for ext in (".c", ".h"):
            with open(os.path.join(DJ, "am335x", m + ext), encoding="utf-8") as f:
                names |= set(re.findall(r'#include "([a-z]+/[^"]+)"', f.read()))
    for name in names:
        path = tmp / "inc" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#include "qemu_min.h"\n')
    with open(os.path.join(DJ, "boards", "djm900nxs2", "djm900nxs2.c"), encoding="utf-8") as f:
        src = f.read()
    code = [src[src.index(a):src.index(b)] for a, b in (("/* GPIO0-3: base", "/* McSPI0 and McSPI1"),
                                                      ("/* What the first-boot", "/* The dsp's host port"),
                                                      ("#define SH_FRAME", "#define SH_CHANNEL"))]
    main = tmp / "main.c"
    main.write_text("".join('#include "%s.h"\n' % m for m in MODELS) + "\n".join(code) + MAIN)
    exe = tmp / "links"
    subprocess.run([CC, "-w", "-I", str(tmp / "inc"), "-I", os.path.join(HERE, "fixtures"), "-I", os.path.join(DJ, "common"), "-I", os.path.join(DJ, "am335x"),
                    "-o", str(exe), str(main)] + [os.path.join(DJ, "am335x", m + ".c") for m in MODELS], check=True)
    return exe


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    if CC is None:
        pytest.skip("no C compiler")
    return build(tmp_path_factory.mktemp("links"))


def run(exe, *args):
    out = subprocess.run([str(exe), *args], check=True, capture_output=True, text=True, timeout=60).stdout.splitlines()
    rounds = [line.split() for line in out[1:]]
    return out[0].split()[1:], [([int(x) for x in r[1:5]], [bytes.fromhex(x) for x in r[5:]]) for r in rounds]


def test_the_lines_the_main_listens_to_are_inputs(exe):
    levels, _ = run(exe)
    assert levels == ["1", "0"] * 5


@pytest.mark.parametrize("when", ([], ["at once"]), ids=("dma after the write", "dma inside the write"))
def test_both_frames_arrive_whole(exe, when):
    _, rounds = run(exe, *when)
    assert len(rounds) == 3
    for (panel_done, panel_words, sh_done, sh_words), (to_panel, from_panel, to_sh, from_sh) in rounds:
        assert (panel_done, panel_words, sh_done, sh_words) == (1, 0x60, 1, 0x80)
        assert to_panel[:0x60] == bytes(0x80 ^ i for i in range(0x60))
        assert from_panel == bytes(0x40 + i for i in range(0x60)) + bytes(0x20)
        assert to_sh == bytes(i ^ 1 for i in range(0x80))
        # what the main asks of the SH's answer: the sum, the name bit, and the 2 that ends the start-up
        total = sum(from_sh)
        while total >> 8:
            total = (total & 0xFF) + (total >> 8)
        assert total == 0xFF
        assert from_sh[0] & 1 and int.from_bytes(from_sh[6:8], "little") == 2

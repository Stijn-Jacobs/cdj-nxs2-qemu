# SPDX-License-Identifier: GPL-2.0-or-later
"""The i.MX RT boot-image reader (hw/cdj/imxrt/imxrt_image.c) on synthetic
FlexSPI images: S-records and a binary placed in the flash window, the IVT
found at 0x1000 or 0x400 with its boot data and the vector table's SP and PC,
the DCD's writes and checks in order, and the images it has to refuse. Skips
when there is no C compiler."""
import os
import shutil
import struct
import subprocess

import pytest

from helpers import path

MAIN = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "imxrt_image.h"

#define BASE 0x60000000u
#define SIZE 0x10000u

static int show(void *opaque, const imxrt_dcd_op *op)
{
    printf("dcd %d %u %08x %08x %d %d %u\n", op->kind, op->width, op->addr,
           op->value, op->set, op->any, op->count);
    return 0;
}

/* Prints the IVT of the image file argv[1] (S-records or a binary) and its
 * DCD; exits 1 when the loader or the IVT search refuses it. */
int main(int argc, char **argv)
{
    static uint8_t file[1 << 20], flash[SIZE];
    FILE *f = fopen(argv[1], "rb");
    size_t len = fread(file, 1, sizeof(file), f);
    uint32_t hi = BASE + len;
    imxrt_ivt ivt;

    fclose(f);
    memset(flash, 0xFF, sizeof(flash));
    if (imxrt_is_srec(file, len)) {
        int n = imxrt_srec_load((const char *)file, len, BASE, flash, SIZE, &hi);
        if (n <= 0)
            return 1;
        printf("records %d end %08x\n", n, hi);
    } else {
        memcpy(flash, file, len < SIZE ? len : SIZE);
    }
    if (imxrt_ivt_find(flash, hi - BASE, BASE, 0, &ivt))
        return 1;
    printf("ivt %08x entry %08x boot %08x+%x sp %08x pc %08x\n", ivt.at,
           ivt.entry, ivt.start, ivt.length, ivt.sp, ivt.pc);
    if (ivt.dcd && imxrt_dcd_walk(flash + (ivt.dcd - BASE), hi - ivt.dcd,
                                  show, NULL) < 0)
        return 1;
    return 0;
}
"""

BASE = 0x60000000


def image(ivt_off=0x1000, pc=0x60002409, dcd=b"", self_ptr=None):
    """A flash image: FCFB tag, IVT, boot data, optional DCD, vectors."""
    img = bytearray(b"\xff" * 0x2100)
    img[0:4] = b"FCFB"
    at = BASE + ivt_off
    dcd_at = at + 0x30 if dcd else 0
    img[ivt_off:ivt_off + 32] = struct.pack(
        "<8I", 0x412000D1, BASE + 0x2000, 0, dcd_at, at + 0x20,
        self_ptr if self_ptr is not None else at, 0, 0)
    img[ivt_off + 0x20:ivt_off + 0x2C] = struct.pack("<3I", BASE, 0x200000, 0)
    img[ivt_off + 0x30:ivt_off + 0x30 + len(dcd)] = dcd
    img[0x2000:0x2008] = struct.pack("<2I", 0x20008000, pc)
    return bytes(img)


def dcd(*cmds):
    body = b"".join(cmds)
    return bytes([0xD2]) + struct.pack(">H", 4 + len(body)) + b"\x41" + body


def write(flags, *pairs):
    body = b"".join(struct.pack(">2I", a, v) for a, v in pairs)
    return bytes([0xCC]) + struct.pack(">H", 4 + len(body)) + bytes([flags]) + body


def check(flags, addr, mask, count=None):
    body = struct.pack(">2I", addr, mask) + (struct.pack(">I", count) if count is not None else b"")
    return bytes([0xCF]) + struct.pack(">H", 4 + len(body)) + bytes([flags]) + body


def srec(data, base=BASE, chunk=32):
    """S3 records of data at base, with an S0 header and an S7 end."""
    def rec(kind, addr_bytes, payload):
        body = bytes([len(addr_bytes) + len(payload) + 1]) + addr_bytes + payload
        return "S%s%s%02X" % (kind, body.hex().upper(), 0xFF - (sum(body) & 0xFF))
    lines = [rec("0", b"\0\0", b"UPDv1:")]
    for i in range(0, len(data), chunk):
        lines.append(rec("3", struct.pack(">I", base + i), data[i:i + chunk]))
    lines.append(rec("7", struct.pack(">I", base), b""))
    return ("\r\n".join(lines) + "\r\n").encode()


@pytest.fixture(scope="module")
def boot(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("imxrt")
    prog = d / "imxrt_main.c"
    prog.write_text(MAIN, encoding="utf-8")
    exe = d / ("imxrt.exe" if os.name == "nt" else "imxrt")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    src = path("hw", "cdj", "imxrt")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", "-I", src, str(prog),
                        os.path.join(src, "imxrt_image.c"), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        pytest.fail("cannot compile the image reader:\n" + r.stderr[-3000:])

    def run(data):
        """The reader's lines, or None when it refuses the image."""
        img = d / "image.bin"
        img.write_bytes(data)
        r = subprocess.run([str(exe), str(img)], capture_output=True, text=True, env=env)
        return r.stdout.splitlines() if r.returncode == 0 else None
    return run


def test_binary_ivt_and_vectors(boot):
    assert boot(image()) == [
        "ivt 60001000 entry 60002000 boot 60000000+200000 sp 20008000 pc 60002409"]


def test_ivt_at_0x400(boot):
    assert boot(image(ivt_off=0x400))[0].startswith("ivt 60000400 entry 60002000")


def test_srecords_give_the_same_image(boot):
    out = boot(srec(image()))
    assert out[0] == "records %d end %08x" % (0x2100 // 32, BASE + 0x2100)
    assert out[1:] == boot(image())


def test_dcd_in_order(boot):
    d = dcd(write(0x04, (0x402F0000, 0x10000004), (0x402F0004, 0x80000019)),
            write(0x1C, (0x400FC068, 0x00C00000)),
            write(0x0C, (0x400FC06C, 0x3)),
            check(0x1C, 0x402F003C, 0x1, 100),
            check(0x04, 0x402F0040, 0x1),
            b"\xC0\x00\x04\x00")
    assert boot(image(dcd=d))[1:] == [
        "dcd 0 4 402f0000 10000004 0 0 0",
        "dcd 0 4 402f0004 80000019 0 0 0",
        "dcd 2 4 400fc068 00c00000 0 0 0",
        "dcd 1 4 400fc06c 00000003 0 0 0",
        "dcd 3 4 402f003c 00000001 1 1 100",
        "dcd 3 4 402f0040 00000001 0 0 0",
    ]


@pytest.mark.parametrize("data", [
    image(pc=0x60002408),                        # reset handler not Thumb
    image(self_ptr=BASE + 0x2000),               # IVT self pointer elsewhere
    image()[:0x1000] + b"\0" * 0x1100,           # no IVT tag
    image(dcd=dcd(write(0x03, (0x402F0000, 1)))),  # 3-byte write width
    image(dcd=b"\xD2\x00\x40\x41"),              # DCD longer than the image says
], ids=["arm-pc", "self", "no-ivt", "width", "dcd-length"])
def test_refuses_malformed(boot, data):
    assert boot(data) is None


@pytest.mark.parametrize("bad", ["checksum", "outside"])
def test_refuses_bad_srecords(boot, bad):
    text = srec(image()).decode()
    if bad == "checksum":
        line = text.splitlines()[1]
        text = text.replace(line, line[:-2] + ("00" if line[-2:] != "00" else "01"), 1)
    else:
        text = srec(b"\0" * 16, base=0x70000000).decode()
    assert boot(text.encode()) is None

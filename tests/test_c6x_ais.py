# SPDX-License-Identifier: GPL-2.0-or-later
"""The TI AIS boot-image parser (hw/cdj/c6x/c66x_ais.c) on synthetic scripts:
a SectionLoad, SectionFill, Set and FunctionExec ahead of a JumpClose, CRC
requests skipped, and the malformed scripts it has to refuse. Skips when there
is no C compiler."""
import os
import shutil
import struct
import subprocess

import pytest

from helpers import path

MAIN = r"""
#include <stdio.h>
#include <stdlib.h>
#include "c66x_ais.h"

/* Prints the script in the file argv[1], one command per line, after the
 * offset c66x_ais_find gives; exits 1 when the parser refuses it. */
int main(int argc, char **argv)
{
    static uint8_t buf[1 << 16];
    FILE *f = fopen(argv[1], "rb");
    size_t len = fread(buf, 1, sizeof(buf), f);
    long at = c66x_ais_find(buf, len);
    c66x_ais ais;

    fclose(f);
    if (at < 0 || c66x_ais_parse(&ais, buf + at, len - at))
        return 1;
    printf("at %ld entry %08x crc %u\n", at, ais.entry, ais.crc_requests);
    for (unsigned i = 0; i < ais.ncmds; i++) {
        const c66x_ais_cmd *c = &ais.cmds[i];
        printf("%d %08x %x", c->kind, c->addr, c->size);
        for (unsigned a = 0; a < c->nargs; a++)
            printf(" %x", c->arg[a]);
        for (unsigned b = 0; c->kind == C66X_AIS_LOAD && b < c->size; b++)
            printf(" %02x", c->data[b]);
        printf("\n");
    }
    return 0;
}
"""

MAGIC = 0x41504954
LOAD, CRC, ENABLE_CRC, JUMP_CLOSE, SET, FILL, EXEC = (
    0x58535901, 0x58535902, 0x58535903, 0x58535906, 0x58535907, 0x5853590A, 0x5853590D)


def words(*w):
    return struct.pack("<%dI" % len(w), *w)


def section(addr, data):
    pad = b"\0" * (-len(data) % 4)
    return words(LOAD, addr, len(data)) + data + pad


GOOD = (words(MAGIC)
        + words(EXEC, 2 << 16, 0x13000202, 0x401EC)
        + words(SET, 2, 0x01C14188, 5, 0)
        + words(ENABLE_CRC)
        + section(0x11805000, bytes([1, 2, 3, 4, 5, 6]))
        + words(CRC, 0x12345678, 0xFFFFFFE8)
        + words(FILL, 0x80000000, 0x100, 2, 0xDEADBEEF)
        + words(JUMP_CLOSE, 0x1181F760))


@pytest.fixture(scope="module")
def parse(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("ais")
    prog = d / "ais_main.c"
    prog.write_text(MAIN, encoding="utf-8")
    exe = d / ("ais.exe" if os.name == "nt" else "ais")
    env = dict(os.environ, TMP=str(d), TEMP=str(d), TMPDIR=str(d))
    env["PATH"] = os.path.dirname(os.path.abspath(cc)) + os.pathsep + env.get("PATH", "")
    c6x = path("hw", "cdj", "c6x")
    r = subprocess.run([cc, "-pipe", "-std=gnu11", "-O1", "-I", c6x, str(prog),
                        os.path.join(c6x, "c66x_ais.c"), "-o", str(exe)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        pytest.fail("cannot compile the AIS parser:\n" + r.stderr[-3000:])

    def run(image):
        """The parsed script's lines, or None when the parser refuses it."""
        img = d / "image.bin"
        img.write_bytes(image)
        r = subprocess.run([str(exe), str(img)], capture_output=True, text=True, env=env)
        return r.stdout.splitlines() if r.returncode == 0 else None
    return run


def test_commands_in_order(parse):
    assert parse(GOOD) == [
        "at 0 entry 1181f760 crc 1",
        "3 00000000 0 13000202 401ec",
        "2 01c14188 0 2 5 0",
        "0 11805000 6 01 02 03 04 05 06",
        "1 80000000 100 2 deadbeef",
    ]


def test_found_behind_other_data(parse):
    out = parse(b"\xff" * 0x40 + GOOD)
    assert out[0] == "at 64 entry 1181f760 crc 1"
    assert out[1:] == parse(GOOD)[1:]


@pytest.mark.parametrize("image", [
    GOOD[:-4],                                   # the jump target cut off
    GOOD[:-8],                                   # no jump at all
    words(MAGIC, LOAD, 0x11800000, 0x100) + b"\0" * 8,   # section past the end
    words(MAGIC, 0x58535999),                    # unknown command
    words(MAGIC, EXEC, 9 << 16, 0, JUMP_CLOSE, 0),  # more arguments than 8
], ids=["cut-jump", "no-jump", "short-section", "unknown", "exec-args"])
def test_refuses_malformed(parse, image):
    assert parse(image) is None


def test_refuses_more_than_63_commands(parse):
    sets = words(SET, 2, 0x01C14000, 0, 0)
    assert parse(words(MAGIC) + sets * 63 + words(JUMP_CLOSE, 0)) is not None
    assert parse(words(MAGIC) + sets * 64 + words(JUMP_CLOSE, 0)) is None

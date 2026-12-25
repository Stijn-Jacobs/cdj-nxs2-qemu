# SPDX-License-Identifier: GPL-2.0-or-later
"""The cache model (scripts/cache/sh_cache.c) on a program of its own.

By FruityLemonade for the CDJ-850's SH-2A; this is the SH-4A version. A
hand-assembled program runs on the CDJ-2000NXS2's board, turns the caches on
and makes each kind of mistake once, at its own pc, beside the right way of
doing the same thing. The plugin has to name exactly the mistakes.

Needs a built qemu-system-sh4 (MAIN_QEMU) and the plugin (CDJ_CACHE_PLUGIN,
else it is built here); skipped without them.
"""
import os
import re
import shutil
import struct
import subprocess
import time

import pytest

from helpers import path

BASE = 0xA8000000               # the image, uncached
ENTRY = 0x800                   # where the board starts it
P1, P2 = 0x88100000, 0xA8100000  # scratch RAM through the caches, and past them
CCR = 0xFF00001C
SAR = 0xFE008020
RTS, NOP = 0x000B, 0x0009


class Asm:
    """As much SH-4A as the program needs: literals go to one pool behind the
    code, labels keep the pcs the plugin should name."""

    def __init__(self):
        self.words, self.lits, self.labels = [], [], {}

    def pc(self):
        return BASE + ENTRY + 2 * len(self.words)

    def w(self, *words):
        self.words += words

    def label(self, name):
        self.labels[name] = self.pc()

    def li(self, n, value):
        self.lits.append((len(self.words), value))
        self.w(0xD000 | n << 8)

    def store(self, value, addr):
        self.li(0, value)
        self.li(1, addr)
        self.w(0x2102)          # mov.l r0,@r1

    def load(self, addr, name=None):
        self.li(1, addr)
        if name:
            self.label(name)
        self.w(0x6012)          # mov.l @r1,r0

    def cache(self, op, addr):
        self.li(3, addr)
        self.w({"ocbi": 0x0393, "ocbp": 0x03A3, "ocbwb": 0x03B3, "icbi": 0x03E3}[op])

    def call(self, addr):
        self.li(1, addr)
        self.w(0x410B, NOP)     # jsr @r1

    def image(self):
        self.w(0xAFFE, NOP)     # bra .
        if len(self.words) % 2:
            self.w(NOP)
        words, pool = list(self.words), []
        for at, value in self.lits:
            if value not in pool:
                pool.append(value)
            disp = (len(words) - (at & ~1) - 2) // 2 + pool.index(value)
            assert disp < 256, "a literal is out of reach"
            words[at] |= disp
        return bytes(ENTRY) + struct.pack("<%dH" % len(words), *words) + struct.pack("<%dI" % len(pool), *pool)


def caches_on(a):
    a.store(0x808, CCR)
    a.store(0x105, CCR)


def code(first, second):
    return second << 16 | first


def emulator():
    qemu = os.environ.get("MAIN_QEMU", "")
    if not os.path.isfile(qemu):
        pytest.skip("no MAIN_QEMU")
    return qemu


def plugin(tmp_path):
    built = os.environ.get("CDJ_CACHE_PLUGIN")
    if built:
        return built
    if not shutil.which(os.environ.get("CC", "cc")) or not shutil.which("pkg-config"):
        pytest.skip("no C compiler or pkg-config")
    out = str(tmp_path / "sh_cache.so")
    if subprocess.run(["bash", path("scripts", "cache", "build_plugin.sh"), out]).returncode:
        pytest.skip("the plugin does not build here")
    return out


def run(tmp_path, a):
    """{(kind, pc)} of the report, and the report."""
    qemu, so = emulator(), plugin(tmp_path)
    image, out = tmp_path / "main.bin", tmp_path / "cache.txt"
    image.write_bytes(a.image())
    p = subprocess.Popen([qemu, "-M", "cdj2000nxs2", "-kernel", str(image), "-display", "none", "-monitor", "none",
                          "-serial", "none", "-plugin",
                          "%s,chip=%s,out=%s" % (so, path("scripts", "cache", "sh7724.ini"), out)],
                         cwd=str(tmp_path), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    time.sleep(5)
    p.terminate()
    log = p.communicate(timeout=30)[1].decode("latin-1")
    assert out.is_file(), log
    text = out.read_text()
    return {(k, int(pc, 16)) for k, pc in re.findall(r"^finding (\S+) pc=0x(\w+)", text, re.M)}, text + log


def test_each_mistake_is_named_at_its_pc(tmp_path):
    a = Asm()
    caches_on(a)
    # a cached line, then the same word written past the cache
    a.load(P1)
    a.store(0x55, P2)
    a.load(P1, "stale-read")
    # a dirty line, then the word read past the cache
    a.store(0x66, P1 + 0x100)
    a.load(P2 + 0x100, "uncached-stale")
    # a dirty line dropped without write-back
    a.store(0x77, P1 + 0x200)
    a.cache("ocbi", P1 + 0x200)
    a.load(P1 + 0x200, "lost-store")
    # a dirty line written back over a newer word beside it
    a.store(0x78, P1 + 0x300)
    a.store(0x79, P2 + 0x304)
    a.li(3, P1 + 0x300)
    a.label("clobber")
    a.w(0x03A3)
    # DMA from a dirty line
    a.store(0x7A, P1 + 0x400)
    a.store(P1 + 0x400 & 0x1FFFFFFF, SAR)
    a.store(P1 + 0x500 & 0x1FFFFFFF, SAR + 4)
    a.store(4, SAR + 8)
    a.li(0, 0x5411)             # longwords, both addresses count up, DE
    a.li(1, SAR + 12)
    a.label("dma-stale")
    a.w(0x2102)
    # a routine that ran, then rewritten without icbi
    a.store(code(RTS, NOP), P2 + 0x800)
    a.call(P1 + 0x800)
    a.store(code(RTS, 0xE501), P2 + 0x800)
    a.call(P1 + 0x800)
    # a routine written through the cache and never written back
    a.store(code(RTS, NOP), P1 + 0x900)
    a.call(P1 + 0x900)
    # the same two mistakes, when the lines happen to be replaced in between
    a.store(code(RTS, NOP), P1 + 0xA00)
    for way in range(1, 6):
        a.load(P1 + 0xA00 + 0x2000 * way)
    a.call(P1 + 0xA00)
    a.store(code(RTS, NOP), P2 + 0xB00)
    a.call(P1 + 0xB00)
    a.store(code(RTS, 0xE501), P2 + 0xB00)
    for way in range(1, 6):
        a.store(code(RTS, NOP), P2 + 0xB00 + 0x2000 * way)
        a.call(P1 + 0xB00 + 0x2000 * way)
    a.call(P1 + 0xB00)
    got, text = run(tmp_path, a)
    want = {(k, a.labels[k]) for k in ("stale-read", "uncached-stale", "lost-store", "clobber", "dma-stale")}
    want |= {("stale-code", P1 + 0x800), ("code-not-in-mem", P1 + 0x900),
             ("no-write-back", P1 + 0xA00), ("no-icbi", P1 + 0xB00)}
    assert got == want, text
    assert "WARNING" not in text


def test_the_right_way_is_quiet(tmp_path):
    a = Asm()
    caches_on(a)
    # written back, then read past the cache; dropped, then read again
    for op in ("ocbp", "ocbwb"):
        a.store(0x66, P1 + 0x100)
        a.cache(op, P1 + 0x100)
        a.load(P2 + 0x100)
    a.cache("ocbi", P1 + 0x100)
    a.store(0x67, P2 + 0x100)
    a.load(P1 + 0x100)
    # a dropped store that is written again
    a.store(0x68, P1 + 0x200)
    a.cache("ocbi", P1 + 0x200)
    a.store(0x69, P2 + 0x200)
    a.load(P1 + 0x200)
    # more lines of one set than it has ways: the replaced ones are written back
    for way in range(6):
        a.store(way + 1, P1 + 0x300 + 0x2000 * way)
    a.load(P2 + 0x300)
    a.load(P1 + 0x300)
    # code changed through the cache, and past it
    a.store(code(RTS, NOP), P1 + 0x800)
    a.cache("ocbp", P1 + 0x800)
    a.cache("icbi", P1 + 0x800)
    a.call(P1 + 0x800)
    a.store(code(RTS, 0xE501), P2 + 0x800)
    a.cache("ocbi", P1 + 0x800)
    a.cache("icbi", P1 + 0x800)
    a.call(P1 + 0x800)
    # the same in the other bank of r0-r7: stc sr,r8; xor r9,r8; ldc r8,sr
    a.li(9, 0x20000000)
    a.w(0x0802, 0x289A, 0x480E)
    a.store(0x6A, P1 + 0x500)
    a.cache("ocbp", P1 + 0x500)
    a.load(P2 + 0x500)
    got, text = run(tmp_path, a)
    assert got == set(), text
    assert "WARNING" not in text
    assert len(re.findall(r"^upkeep ", text, re.M)) >= 8

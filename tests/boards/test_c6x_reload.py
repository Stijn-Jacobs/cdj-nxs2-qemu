# SPDX-License-Identifier: GPL-2.0-or-later
"""The C6x loop buffer's reload (SPMASKR), UNPKHU2 and the ends of compiled loops.

The expected numbers are TI's: SPRUFE8 7.9.6 (the reload rules), example 7-11
with the cycles of figure 7-8, table 7-4 (SPLOOPD's bias), and SPRUGH7 4.317.
The programs are written as words here and read back through the decoder, so a
wrong word shows as a wrong instruction. Skips when there is no C compiler."""
import ctypes
import os
import shutil
import subprocess
import sys
from ctypes import CFUNCTYPE, POINTER, Structure, byref, c_int, c_uint, c_uint8, c_uint32, c_uint64, c_void_p

import pytest

from helpers import path

C6X = path("hw/dj/c6x")
BASE, X, H, OUT = 0x00800000, 0x00810000, 0x00811000, 0x40000000
ILC, RILC, IER, ISTP, CSR = 0xD, 0xE, 4, 5, 1
STOP_IDLE, IRQ = 1, 4

READ = CFUNCTYPE(c_uint32, c_void_p, c_uint32, c_uint)
WRITE = CFUNCTYPE(None, c_void_p, c_uint32, c_uint32, c_uint)
FETCH = CFUNCTYPE(c_int, c_void_p, c_uint32, POINTER(c_uint8))


class Bus(Structure):
    _fields_ = [("opaque", c_void_p), ("read", READ), ("write", WRITE)]


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc or not shutil.which("pkg-config"):
        pytest.skip("no C compiler or pkg-config")
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "gmodule-2.0"], capture_output=True, text=True)
    if flags.returncode:
        pytest.skip("no gmodule-2.0")
    so = tmp_path_factory.mktemp("c6x") / "libc66x.so"
    core = [n for n in sorted(os.listdir(C6X)) if n.startswith("c66x_") and n.endswith(".c")]
    subprocess.run([cc, "-std=gnu11", "-O1", "-fPIC", "-shared", "-ffp-contract=off", "-frounding-math", "-pthread",
                    "-I.", *core, "-o", str(so), "-lm", *flags.stdout.split()],
                   cwd=C6X, check=True, capture_output=True, text=True)
    if os.name == "nt":
        os.add_dll_directory(os.path.dirname(os.path.abspath(cc)))     # glib's
    return bind(so)


def bind(so):
    """The core library `so`, with its functions' types."""
    c = ctypes.CDLL(str(so))
    c.c66x_new.restype = c_void_p
    for name, args in (("new", [POINTER(Bus)]), ("free", [c_void_p]), ("reset", [c_void_p, c_uint32]),
                       ("map_ram", [c_void_p, c_uint32, c_uint32, c_void_p]),
                       ("step", [c_void_p, c_uint64, POINTER(c_uint64)]), ("set_irq", [c_void_p, c_int, c_int]),
                       ("get_reg", [c_void_p, c_uint]), ("set_reg", [c_void_p, c_uint, c_uint32]),
                       ("set_creg", [c_void_p, c_uint, c_uint32]), ("get_cycle", [c_void_p]),
                       ("decode", [FETCH, c_void_p, c_uint32, c_void_p, ctypes.c_char_p, c_uint])):
        getattr(c, "c66x_" + name).argtypes = args
    c.c66x_get_reg.restype = c_uint32
    c.c66x_get_cycle.restype = c_uint64
    c.path = str(so)
    return c


# A register is its number, B0 being 32; the field is 5 bits and the side a bit of the unit.
def A(n): return n
def B(n): return 32 + n


COND = {None: 0, B(0): 1 << 29, A(0): 6 << 29}


def ls(op, side, reg, base):                       # *base++
    return (reg & 31) << 23 | (base & 31) << 18 | 1 << 13 | 0xB << 9 | (reg >> 5) << 1 | side << 7 | op << 4 | 4


def unit_l(op, side, dst, src1, src2, x=0):
    return (dst & 31) << 23 | (src2 & 31) << 18 | (src1 & 31) << 13 | x << 12 | op << 5 | 6 << 2 | side << 1


def unit_d(op, side, dst, src1, src2):
    return (dst & 31) << 23 | (src2 & 31) << 18 | (src1 & 31) << 13 | op << 7 | 0x10 << 2 | side << 1


def mvk(side, dst, v): return (dst & 31) << 23 | (v & 0xFFFF) << 7 | 0xA << 2 | side << 1
def mvc(ctrl, src): return ctrl << 23 | (src & 31) << 18 | 0xE8 << 2 | 2
def nop(n): return n - 1 << 13
def sploop(ii, delayed=0): return ii - 1 << 23 | 0x38000 | delayed << 13
def spkernel(field=0): return field << 22 | 0x34000
def spmaskr(units=0): return units << 18 | 0x32000


MPY_X = lambda dst, a, b: (dst & 31) << 23 | (b & 31) << 18 | (a & 31) << 13 | 1 << 12 | 0x19 << 7
LDH, LDHU, STH = 4, 0, 5
IDLE = 0x1E000
B_IRP = 0x1800E2


def assemble(packets):
    """(words, labels) of [label or [(predicate, word or a branch's (label, side, nops)), ...], ...]"""
    at, labels, flat = 0, {}, []
    for p in packets:
        if isinstance(p, str):
            labels[p] = at
            continue
        flat += [(at + i, cond, w, i + 1 < len(p)) for i, (cond, w) in enumerate(p)]
        at += len(p)
    words = []
    for i, cond, w, parallel in flat:
        if isinstance(w, tuple):
            label, side, nops = w
            w = ((labels[label] - (i & ~7)) & 0xFFF) << 16 | nops << 13 | 0x48 << 2 | side << 1
        words.append(w | COND[cond] | parallel)
    return words, labels


def _(*words):
    return [w if isinstance(w, tuple) and len(w) == 2 else (None, w) for w in words]


class Machine:
    """A core with a program and 128 KB of memory; halfword stores to OUT are kept with their cycle."""

    def __init__(self, lib, packets):
        self.lib, self.stores = lib, []
        words, self.labels = assemble(packets)
        self.ram = (c_uint8 * 0x20000)()
        self.put(BASE, words, 4)
        self.bus = Bus(None, READ(lambda *a: 0),
                       WRITE(lambda o, a, v, n: self.stores.append((lib.c66x_get_cycle(self.core), a, v & 0xFFFF))))
        self.core = lib.c66x_new(byref(self.bus))
        lib.c66x_map_ram(self.core, BASE, len(self.ram), self.ram)
        lib.c66x_reset(self.core, BASE)

    def put(self, addr, values, size):
        data = b"".join((v & (1 << 8 * size) - 1).to_bytes(size, "little") for v in values)
        ctypes.memmove(ctypes.addressof(self.ram) + addr - BASE, data, len(data))

    def regs(self, **values):
        for name, v in values.items():
            self.lib.c66x_set_reg(self.core, int(name[1:]) + 32 * (name[0] == "b"), v)

    def reg(self, r):
        return self.lib.c66x_get_reg(self.core, r)

    def creg(self, r, v):
        self.lib.c66x_set_creg(self.core, r, v)

    def run(self, cycles=1000000):
        return self.lib.c66x_step(self.core, cycles, byref(c_uint64()))


def text(lib, words):
    data = b"".join(w.to_bytes(4, "little") for w in words)
    data += bytes(-len(data) % 32)

    def fetch(_o, addr, out):
        if addr + 32 > len(data):
            return -1
        ctypes.memmove(out, data[addr:addr + 32], 32)
        return 0

    buf, insn, out = ctypes.create_string_buffer(128), ctypes.create_string_buffer(8192), []
    aligned = ctypes.addressof(insn) + 63 & ~63
    for i in range(len(words)):
        lib.c66x_decode(FETCH(fetch), None, 4 * i, aligned, buf, 128)
        out.append(" ".join(buf.value.decode().split()))
    return out


# Example 7-11: y[j] += x[i+j] * h[i], 32 by 32. A4 x, B4 h, A6 y, B0 the outer count.
# Three slips of the print are put right: h is restored from its copy, not copied
# again; the outer code's SUB of B0 is in the packet figure 7-8 puts it in; and the
# product has a register of its own (A2 is the next iteration's x in that cycle).
FIR = [
    _(mvc(ILC, B(0))),
    _(nop(3)),
    _((B(0), sploop(2)), mvc(RILC, B(0)), unit_d(0x13, 1, B(0), 1, B(0)), mvk(0, A(5), 62),
      unit_l(2, 1, B(5), 0, B(4)), unit_l(7, 0, A(7), A(7), A(7))),
    _(ls(LDH, 0, A(2), A(4)), ls(LDH, 1, B(2), B(4))),
    _(nop(4)),
    _(MPY_X(A(3), A(2), B(2))),
    _(nop(1)),
    _(spkernel(), unit_l(3, 0, A(7), A(3), A(7))),
    "outer",
    _(unit_d(0x11, 0, A(4), A(5), A(4)), unit_d(0x12, 1, B(4), 0, B(5))),
    _(spmaskr()),
    _((B(0), ("outer", 0, 4)), (B(0), unit_d(0x13, 1, B(0), 1, B(0)))),
    _(ls(STH, 0, A(7), A(6)), mvk(0, A(7), 0)),
    _(nop(5)),
    _(IDLE),
]
FIR_TEXT = """mvc .S2 b0,ilc
nop 3
[b0] sploop 2
mvc .S2 b0,rilc
sub .D2 b0,1,b0
mvk .S1 62,a5
add .L2 0,b4,b5
sub .L1 a7,a7,a7
ldh .D1T1 *a4++(2),a2
ldh .D2T2 *b4++(2),b2
nop 4
mpy .M1X a2,b2,a3
nop 1
spkernel 0,0
add .L1 a3,a7,a7
sub .D1 a4,a5,a4
add .D2 b5,0,b4
spmaskr
[b0] bnop .S1 0x40,4
[b0] sub .D2 b0,1,b0
sth .D1T1 a7,*a6++(2)
mvk .S1 0,a7
nop 5
idle"""


def fir(lib, n=32):
    # the MVK is x's way back, 62 bytes in the example's 32 by 32
    m = Machine(lib, [p if isinstance(p, str) else [(c, mvk(0, A(5), 2 * n - 2) if w == mvk(0, A(5), 62) else w)
                                                    for c, w in p] for p in FIR])
    x, h = [(i * 7919 + 13) % 401 - 200 for i in range(2 * n)], [(i * 104729 + 5) % 301 - 150 for i in range(n)]
    m.put(X, x, 2)
    m.put(H, h, 2)
    m.regs(a4=X, b4=H, a6=OUT, b0=n)
    want = [(OUT + 2 * j, sum(x[i + j] * h[i] for i in range(n)) & 0xFFFF) for j in range(n)]
    return m, want


def test_the_words_are_the_manuals_program(lib):
    # the epilog's first packet is word 15; the branch says it as an address
    words, labels = assemble(FIR)
    assert labels["outer"] == 15
    assert text(lib, words) == FIR_TEXT.replace("0x40", "0x%x" % (4 * labels["outer"])).split("\n")


def test_a_nested_loop_reloads_as_the_manuals_example(lib):
    m, want = fir(lib)
    assert m.run() == STOP_IDLE
    assert [(a, v) for _c, a, v in m.stores] == want
    # Figure 7-8: 32 iterations of 2 cycles, SUB, SPMASKR, and the body again.
    assert {b[0] - a[0] for a, b in zip(m.stores, m.stores[1:])} == {2 * 32 + 2}


def test_an_interrupted_nested_loop_gives_the_same_result(lib):
    # 7.13: the loop drains, the handler runs, and its return starts the loop again.
    entered = 0
    for at in range(20, 220, 3):
        m, want = fir(lib)
        m.put(BASE + 0x400 + 0x20 * IRQ, assemble([_(unit_l(2, 0, A(15), 1, A(15))), _(B_IRP), _(nop(5))])[0], 4)
        for reg, v in ((ISTP, BASE + 0x400), (IER, 2 | 1 << IRQ), (CSR, 1)):
            m.creg(reg, v)
        m.run(at)
        lib.c66x_set_irq(m.core, IRQ, 1)
        lib.c66x_set_irq(m.core, IRQ, 0)
        assert m.run() == STOP_IDLE
        assert [(a, v) for _c, a, v in m.stores] == want, at
        entered += m.reg(A(15))
    assert entered == len(range(20, 220, 3))


def copy(units=0, predicate=A(0), delay=8, outer=None):
    """A halfword copy as the DJM-900NXS2's second DSP shapes its loops: 24 cycles
    long, one iteration in 4, the reload 20 cycles into the epilog. A20 counts."""
    return [
        _(nop(4)),
        _((predicate, sploop(4, delayed=1)), mvc(ILC, B(9))),
        _(ls(LDHU, 0, A(17), A(3))),
        _(nop(4)),
        _(unit_l(2, 1, B(7), 0, A(17), 1)),
        _(ls(STH, 1, B(7), B(6))),
        _(nop(9)),
        _(nop(7)),
        _(spkernel(delay), unit_l(2, 0, A(20), 1, A(20))),
        "outer",
        *(outer or [_(nop(3)), _(spmaskr(units))]),
        _(nop(9)),
        _(nop(5)),
        _((A(0), ("outer", 1, 5)), (A(0), unit_d(0x13, 0, A(0), 1, A(0)))),
        _(nop(9)),
        _(nop(9)),
        _(nop(9)),
        _(IDLE),
    ]


def run_copy(lib, outer, ilc, rilc, **shape):
    m = Machine(lib, copy(**shape))
    m.put(X, range(1, 400), 2)
    m.regs(a0=outer, a3=X, a20=0, b6=OUT, b9=ilc)
    m.creg(RILC, rilc)
    assert m.run() == STOP_IDLE
    return m


def test_a_delay_longer_than_the_epilog_is_ignored(lib):
    assert "spkernel 4,0" in text(lib, assemble(copy())[0])
    assert "spkernel 8,0" in text(lib, assemble(copy(delay=4))[0])
    m = run_copy(lib, 5, 5, 6, delay=4)
    starts = [m.stores[6 + 6 * k][0] for k in range(5)]
    # 7.9.4: fetch comes back with the end of the 20-cycle epilog, not after 32.
    assert {b - a for a, b in zip(starts, starts[1:])} == {4 * 6 + 20 + 4}


@pytest.mark.parametrize("rilc", [0, 1, 2, 3, 5, 6, 7, 20])
def test_rilc_is_the_count_of_each_reloaded_loop(lib, rilc):
    # Table 7-4: SPLOOPD at ii 4 runs ILC + 1 iterations; 7.9.6.2: a reload RILC.
    outer, ilc = 5, 5
    m = run_copy(lib, outer, ilc, rilc)
    total = ilc + 1 + outer * rilc
    assert m.reg(A(20)) == total
    assert [(a, v) for _c, a, v in m.stores] == [(OUT + 2 * i, i + 1) for i in range(total)]
    if rilc >= 6:                                  # as many as the body has stages: 7.9.4's delay of 4 stages
        starts = [m.stores[ilc + 1 + k * rilc][0] for k in range(outer)]
        assert {b - a for a, b in zip(starts, starts[1:])} == {4 * rilc + 16 + 4}


def test_spmaskr_masks_the_draining_loop(lib):
    # It lands on the last cycle of each epilog, where the buffer has only the count (.L1).
    assert run_copy(lib, 5, 5, 6, units=1).reg(A(20)) == 6 + 5 * 6 - 6


def test_spmaskr_without_a_reload_is_no_more_than_a_mask(lib):
    # After a loop with no predicate, and (the second pass) outside any loop.
    m = run_copy(lib, 1, 5, 9, predicate=None)
    assert m.reg(A(20)) == 6 and len(m.stores) == 6


def test_unpkhu2_extends_with_zeros(lib):
    for low in (0xD6, 0x3C8):                       # .L and .S
        word = 4 << 23 | 1 << 18 | 6 << 13 | low << 2
        assert text(lib, [word])[0].split()[0] == "unpkhu2"
        m = Machine(lib, [_(word), _(IDLE)])
        m.regs(a1=0x8001FFFE)
        assert m.run() == STOP_IDLE
        assert (m.reg(A(5)), m.reg(A(4))) == (0x8001, 0xFFFE)


def test_the_generator_leaves_reload_instructions_to_the_interpreter():
    import dsp_jitgen
    for name in ("spkernelr", "spmaskr"):
        insn = type("Insn", (), {"name": name, "fop": None, "isbranch": 0})()
        assert dsp_jitgen.loop_insn_ok(None, insn) == "control flow " + name


@pytest.mark.skipif(os.name == "nt", reason="the generator needs MSYS2's Python to load the core library")
def test_a_compiled_nested_loop_agrees_with_the_interpreter(lib, tmp_path, monkeypatch, capfd):
    def runs():
        out = []
        for n in (2, 3, 4, 9, 32):                 # below 4 a loop ends before its last stage starts
            m, want = fir(lib, n)
            assert m.run() == STOP_IDLE
            assert [(a, v) for _c, a, v in m.stores] == want
            out.append((m.stores, lib.c66x_get_cycle(m.core)))
            compiled.append(lib.c66x_jit_cycles(m.core))
            lib.c66x_free(m.core)                  # writes the profile, the last over the others
        return out

    compiled = []
    lib.c66x_jit_cycles.argtypes, lib.c66x_jit_cycles.restype = [c_void_p], c_uint64
    plain, err = with_a_module(lib, tmp_path, monkeypatch, runs, compiled.clear)
    assert "not compiled: conditional loop" in err
    assert runs() == plain
    assert compiled[-1] > 1000, capfd.readouterr().err


def with_a_module(lib, where, monkeypatch, runs, before=lambda: None, *options):
    """What runs() gives interpreted, and the generator's words; the module made from it is in use from here on."""
    monkeypatch.delenv("C66X_JIT", raising=False)
    monkeypatch.setenv("C66X_JIT_PROFILE", str(where))
    plain = runs()
    monkeypatch.delenv("C66X_JIT_PROFILE")
    gen = subprocess.run([sys.executable, os.path.join(C6X, "tools/dsp_jitgen.py"), str(where), str(where / "m"),
                          "--lib", lib.path, "--min", "1", "--kmin", "1", "--lmin", "1", "--drain", "--loops", "4",
                          "--jobs", "1", *options], capture_output=True, text=True)
    assert gen.returncode == 0, gen.stderr
    monkeypatch.setenv("C66X_JIT", str(where / "m.so"))
    before()
    return plain, gen.stderr


# The outer code of "stall" stalls: its MV reads across the register files what the
# packet before it wrote. In "overlap" the reload comes while the body still drains.
STALLING = [_(nop(3)), _(unit_l(2, 0, A(9), 1, A(9))), _(unit_l(2, 1, B(8), 0, A(9), 1)), _(spmaskr())]
RELOADS = {
    "manual": None,
    "copy": {},
    "long delay": {"delay": 4},
    "stall": {"outer": STALLING},
    "overlap": {"delay": 1, "units": 1},
}


@pytest.mark.skipif(os.name == "nt", reason="the generator needs MSYS2's Python to load the core library")
@pytest.mark.parametrize("shape", RELOADS)
def test_a_compiled_reload_agrees_with_the_interpreter(lib, tmp_path, monkeypatch, shape):
    kernel = []
    lib.c66x_jit_cycles.argtypes, lib.c66x_jit_cycles.restype = [c_void_p], c_uint64

    def machine(outer, ilc, rilc):
        if shape == "manual":
            return fir(lib)[0]
        m = Machine(lib, copy(**RELOADS[shape]))
        m.put(X, range(1, 2000), 2)
        m.regs(a0=outer, a3=X, a9=0, a20=0, b6=OUT, b9=ilc)
        m.creg(RILC, rilc)
        return m

    def state(m):
        return m.stores, lib.c66x_get_cycle(m.core), [m.reg(r) for r in range(64)]

    def runs():
        out = []
        for rilc in (0, 1, 5, 6, 7, 8, 40):        # the last one's profile is kept
            for ilc in (5, 9, 20):
                m = machine(9, ilc, rilc)
                assert m.run() == STOP_IDLE
                out.append(state(m))
                kernel.append(lib.c66x_jit_cycles(m.core))
                lib.c66x_free(m.core)
        return out

    def pieces():
        """Ended by its cycle budget and interrupted, at every cycle of a stretch."""
        out = []
        for at in range(60, 330):
            m = machine(3, 12, 20)
            m.run(at)
            seen = state(m)
            m.run()
            out.append((seen, state(m)))
            lib.c66x_free(m.core)
            m = machine(3, 12, 20)
            m.put(BASE + 0x400 + 0x20 * IRQ, assemble([_(unit_l(2, 0, A(15), 1, A(15))), _(B_IRP), _(nop(5))])[0], 4)
            for reg, v in ((ISTP, BASE + 0x400), (IER, 2 | 1 << IRQ), (CSR, 1)):
                m.creg(reg, v)
            m.run(at)
            lib.c66x_set_irq(m.core, IRQ, 1)
            lib.c66x_set_irq(m.core, IRQ, 0)
            m.run()
            out.append(state(m))
            lib.c66x_free(m.core)
        return out

    plain_pieces = pieces()
    plain, _err = with_a_module(lib, tmp_path, monkeypatch, runs)
    del kernel[:]
    assert runs() == plain
    without = kernel[:]
    where = tmp_path / "reloads"
    where.mkdir()
    plain, err = with_a_module(lib, where, monkeypatch, runs, kernel.clear, "--reloads")
    assert "reload not compiled" not in err
    assert runs() == plain
    assert pieces() == plain_pieces
    # Nine reloads of at least 20 cycles that the kernel alone leaves to the interpreter.
    assert kernel[-1] > without[-1] + 9 * 20


# Six stages of 2 cycles with a 10-cycle epilog. Fetch is back 6 cycles into it, so the
# packets behind the loop read and store the sum while its last iterations still add to it;
# the MV crosses the register files and stalls where the sum was written the cycle before.
# A lead of 3 makes the body a cycle shorter: six samples then end the loop after fetch
# went off and before the kernel. It has no MV: a stall in an epilog drops what the loop
# buffer issues that cycle, here an ADD. Three passes: the core enters compiled code from a
# packet's second run on.
def summing(lead):
    return [
        "pass",
        _(mvc(ILC, B(0))),
        _(nop(3)),
        _(sploop(2)),
        _(nop(lead)),
        _(ls(LDH, 0, A(2), A(4))),
        _(nop(4)),
        _(MPY_X(A(3), A(2), B(2))),
        _(nop(1)),
        _(spkernel(), unit_l(3, 0, A(7), A(3), A(7))),
        _(unit_d(0x10, 0, A(10), A(7), A(9))),
        _(unit_l(2, 1, B(8), 0, A(7), 1) if lead == 4 else nop(1)),
        _(ls(STH, 0, A(7), A(6))),
        _(nop(2)),
        _(ls(STH, 0, A(7), A(6))),
        _(nop(9)),
        _(ls(STH, 0, A(7), A(6))),
        _((A(0), ("pass", 1, 5)), (A(0), unit_d(0x13, 0, A(0), 1, A(0)))),
        _(nop(9)),
        _(IDLE),
    ]


def run_sum(lib, lead, n, irq_at=None):
    """(registers, stores, cycle, cycles run compiled) of the sum over 3 times n samples."""
    m = Machine(lib, summing(lead))
    m.put(BASE + 0x400 + 0x20 * IRQ, assemble([_(unit_l(2, 0, A(15), 1, A(15))), _(B_IRP), _(nop(5))])[0], 4)
    for reg, v in ((ISTP, BASE + 0x400), (IER, 2 | 1 << IRQ), (CSR, 1)):
        m.creg(reg, v)
    m.put(X, range(3, 200), 2)
    m.regs(a0=2, a4=X, a6=OUT, a7=0, a9=1000, a15=0, b0=n, b2=5)
    if irq_at is not None:
        m.run(irq_at)
        lib.c66x_set_irq(m.core, IRQ, 1)
        lib.c66x_set_irq(m.core, IRQ, 0)
    assert m.run() == STOP_IDLE
    assert m.stores[-1][2] == sum(5 * v for v in range(3, 3 + 3 * n)) & 0xFFFF
    out = [m.reg(r) for r in range(64)], m.stores, lib.c66x_get_cycle(m.core), lib.c66x_jit_cycles(m.core)
    lib.c66x_free(m.core)                          # writes the profile
    return out


@pytest.mark.skipif(os.name == "nt", reason="the generator needs MSYS2's Python to load the core library")
@pytest.mark.parametrize("lead", [4, 3])
@pytest.mark.parametrize("trained", [40, 2], ids=["reaches its kernel", "ends before it"])
def test_loop_ends_compiles_more_and_changes_no_result(lib, tmp_path, monkeypatch, trained, lead):
    lib.c66x_jit_cycles.argtypes, lib.c66x_jit_cycles.restype = [c_void_p], c_uint64
    monkeypatch.setenv("C66X_JIT_PROFILE", str(tmp_path))
    run_sum(lib, lead, trained)
    monkeypatch.delenv("C66X_JIT_PROFILE")
    # An interrupt later than that waits out the last branch, and IDLE comes first.
    runs = [(n, at) for n in (1, 2, 3, 5, 6, 7, 40) for at in [None, *range(4, run_sum(lib, lead, n)[2] - 16)]]
    want = [run_sum(lib, lead, *r)[:3] for r in runs]
    assert {w[0][A(15)] for w in want} == {0, 1}   # with and without the interrupt

    def compiled(name, *flags):
        gen = subprocess.run([sys.executable, os.path.join(C6X, "tools/dsp_jitgen.py"), str(tmp_path),
                              str(tmp_path / name), "--lib", lib.path, "--min", "1", "--cold", "1", "--lmin", "1",
                              "--loops", "4", "--jobs", "1", *flags], capture_output=True, text=True)
        assert gen.returncode == 0, gen.stderr
        monkeypatch.setenv("C66X_JIT", str(tmp_path / (name + ".so")))
        got = [run_sum(lib, lead, *r) for r in runs]
        assert [g[:3] for g in got] == want
        return gen.stderr, got[runs.index((trained, None))][3]

    loop = "loop 0x%08x: " % (BASE + 4 * 2)
    log, without = compiled("plain")
    assert (loop in log) == (trained == 40)
    log, with_ends = compiled("ends", "--loop-ends")
    assert loop in log
    assert with_ends > without

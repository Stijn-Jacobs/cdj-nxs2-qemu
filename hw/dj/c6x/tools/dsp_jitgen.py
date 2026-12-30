#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""dsp_jitgen -- compile hot C66x code into native regions (a block compiler).

Input: a profile directory written by the core under C66X_JIT_PROFILE (the
packet counts, the idle head and the mapped RAM). Output: one C file of
regions and the shared object gcc builds from it, loaded by the core with
C66X_JIT=<so>.

A region reproduces the interpreter's fast loop (fast_cycles in c66x_step.c,
fop_run and exec_insn in c66x_exec.c) cycle for cycle, with the pipeline resolved at compile
time: every write's landing cycle, the branches in flight and the NOP cycles
are part of a static state, so a write lands as an assignment instead of going
through the ring. What is dynamic -- a conditional instruction, a conditional
branch -- is a flag the code tests; a conditional branch landing forks the
state. States are explored from the root packet and merged when they repeat, so
loops close. Instructions without a native form run the interpreter's own
handler with their writes captured (the shape of those writes is asked of the
core at generation time and checked at run time).

A region exits where the static state cannot follow: a branch to a value not
known at compile time (unless it lands with nothing in flight where a clean
state is compiled, which a module enters directly), a packet it cannot
compile, the end of the budget, an interrupt, code being dropped. A stall is
compiled, under the condition of the write it waits on. Exits before a cycle's
commit put every write and branch in flight back where the interpreter keeps
them; exits after it (an interrupt a control-register write made deliverable)
also hand over the commit's stall mask and set jit_committed.

Exactness is checked by replaying a DSP recording under the interpreter and
under the module (scripts/dev/test/dsp_native_replay.py).

usage: dsp_jitgen.py <profile dir> <out prefix> [--roots N] [--min N] [--nodes N]
"""
import argparse
import functools
import ctypes
import mmap
import os
import re
import shlex
import subprocess
import sys

# Bumped whenever the generated C changes what a module computes (not when it only
# changes speed or size); launcher/dsp_module.py stamps it beside an installed
# module, and start-up refuses a module built by another version.
GENERATOR_VERSION = 4

# Bumped whenever the generated C only gets faster or smaller; start-up still
# loads an older module and offers to build the faster one.
GENERATOR_REVISION = 7

HERE = os.path.dirname(os.path.abspath(__file__))
CORE_DIR = os.path.dirname(HERE)

OPK_CONST, OPK_REG, OPK_PAIR, OPK_MEM, OPK_CTRL, OPK_ADDR = 1, 2, 3, 4, 5, 6
OPK_ILC = 10
WK_REG, WK_CTRL = 0, 1
CR_ILC = 0xd
CR_FADCR, CR_FMCR = 0x12, 0x14
MAX_QUEUE = 7          # NBR - 1: never let a region reach the interpreter's overflow trap
PRE_CYCLES = 17        # WQ_SLOTS + 1: writes scheduled before entry land within this many cycles
MAX_KNOWN = 4          # registers with a compile-time value carried in the state
KNOWN_AGE = 3          # ... for this many commits after the write that made it known
CHAIN_DEPTH = 24       # a region hands over to another root only this many cycles in
CAP_MAX = 16           # C66X_JIT_CAP
RET_REG = 35           # B3, the return-address register of the TI C6000 calling convention
WIDE_MEM = False      # opt-in paired RAM accesses; preserve the default output
NEAREST = False       # --nearest: float ops compiled for round-to-nearest only
# the module is compiled with the same float semantics as the core
JIT_CFLAGS = ["-std=gnu11", "-fPIC", "-fvisibility=hidden", "-ffp-contract=off", "-frounding-math",
              "-march=native", "-w"]

# c->jit_exit[] slots, printed by the core
(EXIT_STUB, EXIT_DYNPC, EXIT_UNCOMPILABLE, EXIT_QUEUE, EXIT_NODES, EXIT_BUDGET, EXIT_GEN, EXIT_IRQ,
 EXIT_POSTIRQ, EXIT_STALL, EXIT_CHAIN) = range(11)

INT_OPS = {"mvk", "mvkh", "addk", "mv", "addkpc", "add", "sub", "and", "or", "xor",
           "cmpeq", "cmpgt", "cmplt", "cmpgtu", "cmpltu", "shl", "shr", "shru", "ext", "extu"}
FLOAT_OPS = {"addsp": "+", "subsp": "-", "mpysp": "*"}
# handlers that change control flow or the loop buffer: never captured
NO_CAPTURE = {"b", "bnop", "callp", "bdec", "bpos", "idle", "swe", "swenr", "sploop", "sploopd",
              "sploopw", "spkernel", "spkernelr", "spmask", "spmaskr"}


def u32(v):
    return "0x%08xu" % (v & 0xffffffff)


# --------------------------------------------------------------------------
# packets, from the core's own decoder

class Rec:
    pass


def parse_fields(tokens):
    d = {}
    for i in range(0, len(tokens) - 1, 2):
        v = tokens[i + 1]
        try:
            d[tokens[i]] = int(v, 0)
        except ValueError:
            d[tokens[i]] = v
    return d


class Decoder:
    def __init__(self, prof_dir, lib):
        self.lib = ctypes.CDLL(lib)
        self.lib.c66x_new.restype = ctypes.c_void_p
        self.lib.c66x_new.argtypes = [ctypes.c_void_p]
        self.lib.c66x_map_ram.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        for fn in (self.lib.c66x_jit_describe, self.lib.c66x_jit_shape, self.lib.c66x_jit_describe_insn):
            fn.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t]
            fn.restype = ctypes.c_int
        os.environ.pop("C66X_JIT", None)
        os.environ.pop("C66X_JIT_PROFILE", None)
        # With natives on, the core marks each native kernel's loop head special,
        # so no region roots there or runs through it and the deck enters the
        # native form, several times faster than compiled code. Natives off in
        # the caller's environment would build a module that shadows them.
        os.environ["C66X_NATIVE"] = "1"
        self.core = self.lib.c66x_new(None)
        self.maps, self.prof, self.idle_head, self.kerns = [], [], 0, []
        self.have = set()          # roots an already loaded module compiles
        # several profile directories (comma-separated) add up their counts; the
        # RAM and maps are the first one's
        dirs = prof_dir.split(",")
        prof, kerns = {}, {}
        for n, d in enumerate(dirs):
            for line in open(os.path.join(d, "profile.txt")):
                t = line.split()
                if t[0] == "idle_head" and n == 0:
                    self.idle_head = int(t[1], 0)
                elif t[0] == "map" and n == 0:
                    self.maps.append((int(t[1], 0), int(t[2], 0), int(t[3])))
                elif t[0] == "kern":
                    # kern addr kind ii dynlen creg cz cycles | body0 addrs | body1 addrs ...
                    k = Rec()
                    k.addr, k.kind, k.ii, k.dynlen = int(t[1], 0), int(t[2]), int(t[3]), int(t[4])
                    k.creg, k.cz, k.cycles = int(t[5]), int(t[6]), int(t[7])
                    k.body = [[int(x, 0) for x in part.split()] for part in " ".join(t[8:]).split("|")[1:]]
                    k.short = False
                    sig = (k.addr, k.kind, k.ii, k.dynlen, k.creg, k.cz, tuple(map(tuple, k.body)))
                    if sig in kerns:
                        kerns[sig].cycles += k.cycles
                    else:
                        kerns[sig] = k
                elif t[0] == "have":
                    self.have.add(int(t[1], 0))
                elif t[0] == "prof":
                    pc, a, b = int(t[1], 0), int(t[2]), int(t[3])
                    old = prof.get(pc, (0, 0))
                    prof[pc] = (old[0] + a, old[1] + b)
        self.prof = [(pc, a, b) for pc, (a, b) in prof.items()]
        self.kerns = list(kerns.values())
        prof_dir = dirs[0]
        self.bufs, self.mms = {}, []
        for base, size, hid in self.maps:
            if hid not in self.bufs:
                # mapped copy-on-write: a runtime batch writes only its code pages
                # into a sparse file of the full size
                f = open(os.path.join(prof_dir, "ram_%u.bin" % hid), "rb")
                mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_COPY)
                self.mms.append(mm)
                self.bufs[hid] = (ctypes.c_uint8 * size).from_buffer(mm)
            self.lib.c66x_map_ram(self.core, base, size, ctypes.addressof(self.bufs[hid]))
        self.pcache, self.scache = {}, {}
        self.out = ctypes.create_string_buffer(1 << 16)

    def bytes32(self, addr):
        for base, size, hid in self.maps:
            if base <= addr and addr + 32 <= base + size:
                return bytes(self.bufs[hid][addr - base:addr - base + 32])
        return None

    def packet(self, pc):
        if pc in self.pcache:
            return self.pcache[pc]
        pk = None
        if self.lib.c66x_jit_describe(self.core, pc, self.out, len(self.out)) > 0:
            pk = Rec()
            pk.insns = []
            for line in self.out.value.decode().splitlines():
                t = line.split()
                if t[0] == "pk":
                    pk.pc = int(t[1], 0)
                    pk.__dict__.update(parse_fields(t[2:]))
                elif t[0] == "in":
                    ins = Rec()
                    ins.addr = int(t[1], 0)
                    ins.__dict__.update(parse_fields(t[2:]))
                    ins.ops = []
                    pk.insns.append(ins)
                elif t[0] == "op":
                    op = Rec()
                    op.__dict__.update(parse_fields(t[1:]))
                    pk.insns[-1].ops.append(op)
        self.pcache[pc] = pk
        return pk

    def insn(self, addr):
        if ("i", addr) not in self.pcache:
            ins = None
            if self.lib.c66x_jit_describe_insn(self.core, addr, self.out, len(self.out)) > 0:
                for line in self.out.value.decode().splitlines():
                    t = line.split()
                    if t[0] == "in":
                        ins = Rec()
                        ins.addr = int(t[1], 0)
                        ins.__dict__.update(parse_fields(t[2:]))
                        ins.ops = []
                    elif t[0] == "op":
                        op = Rec()
                        op.__dict__.update(parse_fields(t[1:]))
                        ins.ops.append(op)
            self.pcache[("i", addr)] = ins
        return self.pcache[("i", addr)]

    def shape(self, addr):
        """(stop, [(delay, kind, idx)]) of the instruction's scheduled writes."""
        if addr not in self.scache:
            r = None
            if self.lib.c66x_jit_shape(self.core, addr, self.out, len(self.out)) > 0:
                lines = self.out.value.decode().splitlines()
                h = lines[0].split()
                ws = [tuple(int(x) for x in l.split()[1:]) for l in lines[1:]]
                r = (int(h[3]), int(h[1]), ws)
            self.scache[addr] = r
        return self.scache[addr]


# --------------------------------------------------------------------------
# what a region compiles

@functools.lru_cache(maxsize=None)
def handler_number(name):
    """A handler's number in c66x_priv.h's enum hid (the profile records kinds by number)."""
    src = open(os.path.join(CORE_DIR, "c66x_priv.h")).read()
    body = src[src.index("enum hid {") + len("enum hid {"):]
    body = body[:body.index("};")]
    names = []
    for line in body.splitlines():
        line = line.split("/*")[0]
        names += [x.strip().split("=")[0].strip() for x in line.split(",") if x.strip()]
    return names.index(name)


def reads_late(ins):
    """The decoder's c66x_insn.late"""
    return any(o.kind == OPK_PAIR and o.size != 5 and o.rw == 1 and o.high_first > 1 for o in ins.ops)


def run_order(items):
    """A cycle's (instruction, packet) pairs in the order its code runs them, and
    the first store. The interpreter holds a cycle's stores to its end only so
    that its loads read the old values; running every other instruction first
    and then the stores, each group in its own order, lands the same bytes in
    the same order while each store lands as it runs (store_now) instead of
    queueing through the core. Late readers follow the instructions whose
    writes they may see, as the interpreter's run_late has it."""
    h_store = handler_number("H_STORE")
    stores = [it for it in items if it[0].fop == "store" or it[0].handler == h_store]
    late = [it for it in items if reads_late(it[0])]
    rest = [it for it in items if it not in stores and it not in late]
    return rest + late + stores, (stores[0][0] if stores else None)


def native(ins):
    f = ins.fop
    if f == "nop" or f in INT_OPS or f in FLOAT_OPS:
        return True
    if f in ("load", "store"):
        return ins.mfast != 0
    if f == "branch":
        return ins.ops[0].kind in (OPK_REG, OPK_ADDR)
    if f == "callp":
        return ins.ops[1].kind == OPK_REG
    if ins.name in ("bdec", "bpos"):
        return ins.ops[0].kind in (OPK_CONST, OPK_ADDR) and ins.ops[1].kind == OPK_REG
    return False


def writes_rounding(dec, addr):
    """True when a --nearest module must leave the instruction to the interpreter:
    it writes FADCR or FMCR, which hold the rounding fields its float ops assume."""
    sh = dec.shape(addr)
    return NEAREST and sh is not None and any(k == WK_CTRL and i in (CR_FADCR, CR_FMCR) for _, k, i in sh[2])


def compilable(dec, pk):
    """Why a packet cannot be compiled, or None."""
    if pk is None:
        return "undecodable"
    if not pk.cacheable:
        return "not cacheable"
    if pk.special:
        return "sploop family or native kernel head"
    if dec.idle_head and pk.pc == dec.idle_head:
        return "idle head"
    for ins in pk.insns:
        if native(ins):
            continue
        if ins.name in NO_CAPTURE:
            return "handler " + ins.name
        sh = dec.shape(ins.addr)
        if sh is None or sh[0] != 0:
            return "handler %s traps" % ins.name
        if sh[1] > CAP_MAX:
            return "handler %s writes too much" % ins.name
        if writes_rounding(dec, ins.addr):
            return "handler %s writes the rounding mode" % ins.name
    return None


def profile_counts(dirs, kind, key, count):
    """The counts of a profile's lines of one kind, added up over the profile
    directories (joined by commas): {key(fields): count}."""
    total = {}
    for d in dirs.split(","):
        with open(os.path.join(d, "profile.txt")) as f:
            for line in f:
                t = line.split()
                if t[0] == kind:
                    total[key(t)] = total.get(key(t), 0) + int(t[count])
    return total


def queued_counts(dirs):
    """How often each packet ran with one branch in flight: {(pc, cycles left, target): runs}."""
    return profile_counts(dirs, "qprof", lambda t: (int(t[1], 16), int(t[2]), int(t[3], 16)), 4)


def fill_store(ins):
    """(base, size, writeback mode, offset, source, source high half) of an
    unconditional store of a register by the inline RAM path, or None."""
    ops = ins.ops
    dw = ins.mfast & 0x40
    if ins.fop != "store" or ins.cond_reg >= 0 or not ins.mfast or ops[0].kind != (OPK_PAIR if dw else OPK_REG):
        return None
    return (ops[1].reg, 8 if dw else ins.mfast & 7, (ins.mfast >> 4) & 3, ins.ea_delta, ops[0].reg,
            ops[0].reg_hi if dw else None)


def fill_ok(stores, counter=None):
    """At most two stores, of registers the loop never writes."""
    if not 0 < len(stores) <= 2:
        return False
    written = ([counter] if counter is not None else []) + [st[0] for st in stores if st[2]]
    sources = [st[4] for st in stores] + [st[5] for st in stores if st[5] is not None]
    return len(set(written)) == len(written) and RET_REG not in written and not set(sources) & set(written)


@functools.lru_cache(maxsize=None)
def _store_loop(dec, pc):
    pk = dec.packet(pc)
    if pk is None or pk.load or pk.xnops:
        return None
    counter, stores, branches = None, [], []
    for ins in pk.insns:
        ops = ins.ops
        if ins.fop == "nop":
            continue
        if ins.fop == "branch" and ops[0].kind == OPK_ADDR and ops[0].val & 0xffffffff == pc and ins.cond_z == 0:
            branches.append(ins.cond_reg)
            continue
        if ins.fop == "add" and ops[0].kind == OPK_CONST and ops[0].val == -1:
            src, dst = ops[1], ops[2]
        elif ins.fop == "sub" and ops[1].kind == OPK_CONST and ops[1].val == 1:
            src, dst = ops[0], ops[2]
        elif fill_store(ins):
            stores.append(fill_store(ins))
            continue
        else:
            return None
        if (counter is not None or src.kind != OPK_REG or src.reg != dst.reg or ins.cond_reg != dst.reg
                or ins.cond_z != 0):
            return None
        counter = dst.reg
    if counter is None or branches != [counter] or not fill_ok(stores, counter):
        return None
    return counter, stores


def store_loop(dec, pk):
    """(counter, stores) when the packet is a whole loop that only stores
    registers it never writes, through pointers it steps by a constant, and
    branches back to itself while it counts a register down -- a fill. Each
    store is fill_store's tuple."""
    return _store_loop(dec, pk.pc)


# --------------------------------------------------------------------------
# static pipeline state
#
# Taken at the top of a cycle, before its commit. Values live in positional
# variables so equal shapes share code (a compile-time constant value is a
# literal and needs none):
#   ring  : writes landing `land` cycles from now (0 = this commit), in commit
#           order;  r<i> value, rf<i> flag
#   imm   : last cycle's delay-0 writes, committed after the ring;  m<j>, mf<j>
#   queue : branches in flight, oldest first;  bt<k> dynamic target, bf<k> flag
#   known : registers whose committed value is a compile-time constant
#   ret   : (--ret-predict) B3's committed value when a constant return address
#           put it there and nothing has written, stored or branched through B3
#           since; a branch through B3 carries it as the queue entry's "tpred"
# A flag exists only when the write or branch was conditional. ret and tpred
# join the key only when set, so without --ret-predict the module is unchanged.

class State:
    __slots__ = ("pc", "mcnop", "queue", "ring", "imm", "pre", "known", "pc_expr", "ret", "pred")

    def __init__(self, pc, mcnop, queue, ring, imm, pre, known, ret=None):
        self.pc, self.mcnop, self.queue, self.ring, self.imm, self.pre = pc, mcnop, queue, ring, imm, pre
        self.known = known
        self.pc_expr = None
        self.ret = ret
        self.pred = None          # the predicted value of pc_expr, when pc is dynamic

    def key(self):
        k = (self.pc, self.mcnop,
             tuple((q["rem"], q["tconst"], q["flag"] is not None) + ((q["tpred"],) if q.get("tpred") is not None else ())
                   for q in self.queue),
             tuple((w["land"], w["kind"], w["idx"], w["flag"] is not None, w["const"]) for w in self.ring),
             tuple((w["kind"], w["idx"], w["flag"] is not None, w["const"]) for w in self.imm),
             self.pre, tuple(sorted(self.known.items())))
        return k if self.ret is None else k + (self.ret,)


def guarded(flag, stmt):
    return ("if (%s) " % flag if flag else "") + stmt


class RegionGen:
    # Where the code keeps the cycle count and how it calls into the core. A
    # lean module (ModuleGen) keeps the count in a local, cyc, written back
    # before every call into the core and every return (JIT_CALL, leave()),
    # and writes exec_pc and branch_block lazily (mark()).
    cyc = "c->cycle"
    api = "JIT_API(c)"
    lean = False

    def __init__(self, dec, root, max_nodes, uid, sites, roots=frozenset()):
        self.dec = dec
        self.root = root
        self.max_nodes = max_nodes
        self.name = "region_%08x_%d" % (root, uid)
        self.sites = sites        # shared: (pc, reason) per counted exit site
        self.cur_pc = root
        self.depth = {0: 0}       # label -> cycles from the root when first reached
        self.cur_depth = 0
        self.roots = roots        # every root in the module: a clean state there chains to it
        self.labels = {}
        self.work = []
        self.body = []
        self.deps = set()
        self.tmp = 0
        self.maxv = {"r": 0, "m": 0, "b": 0}
        self.captured = []        # instruction addresses a region runs through exec_capture
        self.cold = []            # exit stubs, emitted after every state's code
        self.kernel = False
        self.ins_name = "ins"     # the array of captured instruction pointers
        self.ret_cap = 0          # --ret-predict: return addresses carried into one pc (0 = off)
        self.ret_seen = {}        # pc -> return addresses already carried into it
        self.cur_ret = None       # B3's tracked value during the cycle being emitted
        self.cur_ring = []        # writes in flight from earlier cycles, after this cycle's commit
        self.cur_pre = 0          # writes scheduled before entry may still be in the core's ring
        self.cur_new = ([], [])   # this cycle's writes so far: ring, delay-0
        self.cycle_start = 0      # where the cycle being emitted begins in self.body
        self.in_root = False      # ... and whether it is a root's (entered with the called flag set)
        self.cur_label = 0
        self.after_packet = False # the cycle's packet has been emitted (mark)
        self.pkt_of = {}          # label -> (pc, branched) of the packet its cycle runs, None for a NOP cycle

    def t(self):
        self.tmp += 1
        return "t%d" % self.tmp

    def emit(self, s):
        self.body.append(s)

    def mem_tail(self):
        """The last arguments of a load or store: what its slow path tells the core."""
        return "%s, %s" % (self.cyc, u32(self.cur_pc) if self.lean else "c->exec_pc")

    def mark(self, what):
        """A lean module's lazy exec_pc and branch_block, resolved by functions()
        once every state's values on entry are known: i the cycle's values on
        entry, o after its packet, pc only exec_pc on entry, bb the packet's
        branch_block update where it cannot be known."""
        return "\x02%d:%s\x02" % (self.cur_label, what)

    def leave(self):
        return "c->cycle = cyc; return;" if self.lean else "return;"

    def called(self):
        """Whether the cycle emitted so far can have called into the core: only
        then can the next state find code dropped or an interrupt raised."""
        return any(tok in line for line in self.body[self.cycle_start:]
                   for tok in ("JIT_CALL(", "JIT_API(", "jit_load", "jit_store", "jit_pre_commit"))

    def count(self, ind, why, site=None):
        self.emit(ind + "c->jit_exit[%d]++;" % why)
        if site is not None:
            self.sites.append(site)
            self.emit(ind + "jit_site_n[%d]++;" % (len(self.sites) - 1))

    # --- exits
    def put_back(self, st, pc_expr, ind, ring_after_commit=False):
        e = self.emit
        if self.lean:
            e(ind + "c->cycle = cyc;")       # wq_slot counts from it
        if not self.kernel:
            e(ind + "c->pc = %s; c->mcnop = %d; c->nbr = 0;" % (pc_expr, st.mcnop))
        for q in st.queue:
            tgt = u32(q["tconst"]) if q["tconst"] is not None else q["tvar"]
            e(ind + guarded(q["flag"], "c->br[c->nbr++] = (pend_branch){ %d, %s };" % (q["rem"], tgt)))
        for w in st.ring:
            if ring_after_commit and w["land"] == 0:
                continue
            e(ind + guarded(w["flag"], "{ unsigned s = wq_slot(c, %d); c->wq[s][c->wqn[s]++] = (wq_ent){ %d, %d, 0, %s }; }"
                            % (w["land"] - 1, w["kind"], w["idx"], w["val"])))
        e(ind + "c->imm_n = 0;")
        if not ring_after_commit:
            for w in st.imm:
                e(ind + guarded(w["flag"], "c->imm[c->imm_n++] = (wq_ent){ %d, %d, 0, %s };"
                                % (w["kind"], w["idx"], w["val"])))

    def materialize(self, st, pc_expr, ind, why, site=None):
        self.count(ind, why, site)
        if self.lean:
            self.emit(ind + self.mark("o" if self.after_packet else "i"))
        self.put_back(st, pc_expr, ind)
        self.emit(ind + self.leave())

    # --- a state reached: jump to its code, or exit where it cannot run compiled
    def transition(self, st, ind="    "):
        if st.pc is None:
            if st.pred is not None and self.worth_predicting(st.pred):
                # Behind the compare this is exactly a constant branch landing at
                # st.pred; a miss exits as any computed branch does.
                self.emit(ind + "if (__builtin_expect(%s == %s, 1)) {" % (st.pc_expr, u32(st.pred)))
                self.transition(State(st.pred, st.mcnop, st.queue, st.ring, st.imm, st.pre, {}), ind + "    ")
                self.emit(ind + "}")
            self.dispatch(st, ind)
            self.materialize(st, st.pc_expr, ind, EXIT_DYNPC,
                             (self.cur_pc, "dynamic pc pre%d q%d r%d m%d mc%d" % (
                                 st.pre, len(st.queue), len(st.ring), len(st.imm), st.mcnop)))
            return
        if st.ret is not None:
            seen = self.ret_seen.setdefault(st.pc, set())
            if st.ret not in seen and len(seen) >= self.ret_cap:
                # a callee reached from many call sites: share its states, stop predicting
                st = State(st.pc, st.mcnop, st.queue, st.ring, st.imm, st.pre, st.known)
            else:
                seen.add(st.ret)
        if st.mcnop == 0:
            why = compilable(self.dec, self.dec.packet(st.pc))
            if why:
                self.materialize(st, u32(st.pc), ind, EXIT_UNCOMPILABLE, (st.pc, why))
                return
        if (st.pc != self.root and st.pc in self.roots and not st.queue and st.mcnop == 0
                and not st.known and self.cur_depth + 1 >= CHAIN_DEPTH):
            # another region starts here and nothing in flight stops it from being
            # entered: hand over instead of compiling that code twice
            self.materialize(st, u32(st.pc), ind, EXIT_CHAIN)
            return
        if len(st.queue) > MAX_QUEUE:
            self.materialize(st, u32(st.pc), ind, EXIT_QUEUE)
            return
        key = st.key()
        if key not in self.labels:
            if len(self.labels) >= self.max_nodes:
                self.materialize(st, u32(st.pc), ind, EXIT_NODES, (st.pc, "node limit"))
                return
            self.labels[key] = len(self.labels)
            pos = self.positional(st)
            self.maxv["r"] = max(self.maxv["r"], len(pos.ring))
            self.maxv["m"] = max(self.maxv["m"], len(pos.imm))
            self.maxv["b"] = max(self.maxv["b"], len(pos.queue))
            self.work.append((self.labels[key], pos))
            self.depth[self.labels[key]] = self.cur_depth + 1
        self.moves(st, ind)
        self.emit(ind + self.goto(self.labels[key], self.lean and (self.in_root or self.called())))

    def moves(self, st, ind):
        """A state's values into the variables its code keeps them in."""
        assigns = []
        for i, w in enumerate(st.ring):
            if w["const"] is None:
                assigns.append(("r%d" % i, w["val"], "uint32_t"))
            if w["flag"]:
                assigns.append(("rf%d" % i, w["flag"], "uint8_t"))
        for j, w in enumerate(st.imm):
            if w["const"] is None:
                assigns.append(("m%d" % j, w["val"], "uint32_t"))
            if w["flag"]:
                assigns.append(("mf%d" % j, w["flag"], "uint8_t"))
        for k, q in enumerate(st.queue):
            if q["tconst"] is None:
                assigns.append(("bt%d" % k, q["tvar"], "uint32_t"))
            if q["flag"]:
                assigns.append(("bf%d" % k, q["flag"], "uint8_t"))
        assigns = [a for a in assigns if a[0] != a[1]]
        if assigns:
            self.emit(ind + "{ " + " ".join("%s _%s = %s;" % (ty, d, s) for d, s, ty in assigns)
                      + " " + " ".join("%s = _%s;" % (d, d) for d, s, ty in assigns) + " }")

    def goto(self, label, check=False):
        return "goto L%d;" % label

    def dispatch(self, st, ind):
        pass

    def worth_predicting(self, pc):
        return True

    def worth_carrying(self, ret):
        return True

    @staticmethod
    def positional(st):
        ring = [dict(w, val=(u32(w["const"]) if w["const"] is not None else "r%d" % i),
                     flag=("rf%d" % i if w["flag"] else None)) for i, w in enumerate(st.ring)]
        imm = [dict(w, val=(u32(w["const"]) if w["const"] is not None else "m%d" % j),
                    flag=("mf%d" % j if w["flag"] else None)) for j, w in enumerate(st.imm)]
        queue = [dict(q, tvar=(None if q["tconst"] is not None else "bt%d" % k),
                      flag=("bf%d" % k if q["flag"] else None)) for k, q in enumerate(st.queue)]
        return State(st.pc, st.mcnop, queue, ring, imm, st.pre, dict(st.known), st.ret)

    # --- one cycle
    def cycle(self, label, st, root=False):
        e = self.emit
        self.cur_pc = st.pc
        self.cur_depth = self.depth.get(label, 0)
        self.cycle_start = len(self.body)
        self.in_root = root
        self.cur_label = label
        self.after_packet = False
        self.pkt_of[label] = None
        pk = self.dec.packet(st.pc) if st.mcnop == 0 else None
        e("L%d: ; /* pc 0x%08x mcnop %d pre %d q%d r%d m%d known %d */" % (
            label, st.pc, st.mcnop, st.pre, len(st.queue), len(st.ring), len(st.imm), len(st.known)))
        known = dict(st.known)
        # A stale ret costs a missed prediction, never a wrong landing (it is only
        # ever compared), so writes landing from before entry need not clear it.
        ret = st.ret
        ring = [dict(w) for w in st.ring]
        post_used = False
        if not root:
            e("    if (__builtin_expect(%s >= end, 0)) { c->jit_exit[%d]++; goto X%d; }" % (self.cyc, EXIT_BUDGET, label))
            if not self.lean:
                # a lean module tests this where a cycle that called hands over (goto)
                e("    if (__builtin_expect(JIT_CALLED(c), 0) && jit_called(c, gen)) goto X%d;" % label)
            # the commit: writes from before entry, this cycle's ring slot, last cycle's delay-0 writes
            ctrl = []
            if st.pre:
                e("    %suint8_t pc%d = jit_pre_commit(c);" % ("c->cycle = cyc; " + self.mark("pc") if self.lean else "",
                                                       label))
                ctrl.append("pc%d" % label)
                known = {}
            for w in [w for w in st.ring if w["land"] == 0] + st.imm:
                if w["kind"] == WK_REG:
                    e("    " + guarded(w["flag"], "c->reg[%d] = %s;" % (w["idx"], w["val"])))
                    known.pop(w["idx"], None)
                    if w["const"] is not None and not w["flag"]:
                        known[w["idx"]] = (w["const"], 0)
                    if w["idx"] == RET_REG:
                        ret = (w["const"] if self.ret_cap and not w["flag"] and w["const"] is not None
                               and self.worth_carrying(w["const"]) else None)
                else:
                    if self.lean:
                        e("    " + self.mark("pc"))
                    e("    " + guarded(w["flag"], "%s->ctrl_write(c, %d, %s);" % (self.api, w["idx"], w["val"])))
                    ctrl.append(w["flag"] or "1")
            if ctrl:
                e("    if (__builtin_expect((%s) && irq_possible(c) && pending_interrupt(c), 0)) { c->jit_exit[%d]++; goto P%d; }"
                  % (" || ".join(ctrl), EXIT_POSTIRQ, label))
                post_used = True
            ring = [dict(w) for w in st.ring if w["land"] > 0]
            if pk is not None:
                hits = [w for w in st.imm if w["kind"] == WK_REG and (pk.xmask >> w["idx"]) & 1]
                if any(not w["flag"] for w in hits):
                    e("    c->st.stalls++; c->wq_base--; %s++;" % self.cyc)
                    self.transition(State(st.pc, st.mcnop, [dict(q) for q in st.queue], ring, [], st.pre,
                                          self.trim(known), ret))
                    self.stubs(label, st, post_used)
                    return
                if hits:
                    # The same stall cycle as above, taken when the condition
                    # of a write it waits on held.
                    e("    if (__builtin_expect(%s, 0)) {" % " || ".join(w["flag"] for w in hits))
                    e("        c->st.stalls++; c->wq_base--; %s++;" % self.cyc)
                    self.transition(State(st.pc, st.mcnop, [dict(q) for q in st.queue], [dict(w) for w in ring], [],
                                          st.pre, self.trim(known), ret), "        ")
                    e("    }")
                elif not st.pre and not ring:
                    self.fill_batch(pk, st, known)
        pre = max(st.pre - 1, 0)
        new_ring, new_imm = [], []
        queue = [dict(q) for q in st.queue]
        if st.mcnop > 0:
            mcnop, next_pc = st.mcnop - 1, st.pc
        else:
            # A lean module writes exec_pc only for a call into the core and
            # leaves branch_block to the exits and the hand-overs (mark).
            at = len(self.body)
            if not self.lean:
                e("    c->exec_pc = %s;" % u32(pk.pc))
            order, first_store = run_order([(ins, pk) for ins in pk.insns])
            self.cur_ret = ret
            self.cur_ring, self.cur_pre = ring, st.pre
            for ins, _ in order:
                if ins is first_store:
                    e("    c->store_now = 1;")
                self.deps.add(ins.addr & ~31)
                self.insn(ins, pk, new_ring, new_imm, queue, known)
            ret = self.cur_ret
            if first_store is not None:
                e("    c->store_now = 0;")
            if not self.lean:
                e("    c->branch_block = %s;" % ("5" if pk.branched else "c->branch_block ? c->branch_block - 1 : 0"))
            else:
                if any("JIT_CALL(" in line for line in self.body[at:]):
                    self.body.insert(at, "    c->exec_pc = %s;" % u32(pk.pc))
                if not pk.branched:
                    e("    " + self.mark("bb"))
                self.pkt_of[label] = (pk.pc, pk.branched)
                self.after_packet = True
            mcnop, next_pc = pk.xnops, pk.next
        e("    %s++;" % self.cyc)
        for w in ring:
            w["land"] -= 1
        ring = ring + new_ring
        for q in queue:
            q["rem"] -= 1
        self.land(queue, ring, new_imm, next_pc, mcnop, pre, self.trim(known), "    ", ret)
        self.stubs(label, st, post_used)

    def fill_batch(self, pk, st, known):
        """In the steady state of a store_loop packet -- five taken branches back to
        it in flight, nothing else pending -- run as many of its cycles as the
        counter and the budget allow in one go. The cycle itself then runs as
        compiled."""
        loop = store_loop(self.dec, pk)
        if (loop is None or [q["rem"] for q in st.queue] != [1, 2, 3, 4, 5]
                or any(q["tconst"] != pk.pc for q in st.queue)):
            return
        counter, stores = loop
        if counter in known:
            return
        self.emit_fill([q["flag"] for q in st.queue if q["flag"]], "c->reg[%d]" % counter, stores, known, "")

    def emit_fill(self, flags, count, stores, known, after):
        """Run fn_ cycles of a fill at once, fn_ no more than the count register
        allows (each cycle decrements it and needs it nonzero first) and short of
        the budget. Every cycle in between would have passed the same checks:
        nothing a fill does can raise an interrupt, change code or reach another
        unit, so the checks at the next cycle stand for all of them."""
        if any(st[0] in known for st in stores if st[2]):
            return
        e = self.emit
        e("    %s{" % ("if (%s) " % " && ".join(flags) if flags else ""))
        ind = "        "
        e(ind + "uint64_t fn_ = end - %s - 1;" % self.cyc)
        e(ind + "if (%s < fn_) fn_ = %s;" % (count, count))
        sts = []
        for b, n, wb, d, src, hi in stores:
            first = "c->reg[%d]" % b if wb == 2 else "c->reg[%d] + %s" % (b, u32(d))
            sts.append("{ %s, %s, c->reg[%d], %s, %d }" % (first, u32(d if wb else 0), src,
                                                          "c->reg[%d]" % hi if hi is not None else "0", n))
        e(ind + "if (fn_ >= 8 && jit_fill(c, fn_, (const jit_fill_st[]){ %s }, %d)) {" % (", ".join(sts), len(sts)))
        ups = ["%s -= (uint32_t)fn_;" % count]
        ups += ["c->reg[%d] += (uint32_t)fn_ * %s;" % (st[0], u32(st[3])) for st in stores if st[2]]
        e(ind + "    " + " ".join(ups) + " %s += fn_;" % self.cyc + after)
        e(ind + "}")
        e("    }")

    @staticmethod
    def trim(known):
        """Age the known constants by one commit; known maps reg -> (value, age)."""
        aged = {r: (v, a + 1) for r, (v, a) in known.items() if a + 1 < KNOWN_AGE}
        while len(aged) > MAX_KNOWN:
            aged.pop(next(iter(aged)))
        return aged

    def stubs(self, label, st, post_used):
        hot, self.body = self.body, self.cold
        self._stubs(label, st, post_used)
        self.body = hot

    def _stubs(self, label, st, post_used):
        if not self.root_label(label):
            self.emit("X%d: ;" % label)
            if self.lean:
                self.emit("    " + self.mark("i"))
            self.put_back(st, u32(st.pc), "    ")
            self.emit("    " + self.leave())
        if post_used:
            # after the commit: the ring slot and the delay-0 writes have landed
            self.emit("P%d: ;" % label)
            bits = [("(%s ? %s : 0)" % (w["flag"], "0x%xull" % (1 << w["idx"])) if w["flag"] else "0x%xull" % (1 << w["idx"]))
                    for w in st.imm if w["kind"] == WK_REG]
            self.emit("    c->wmask = %s; c->jit_committed = 1;" % (" | ".join(bits) if bits else "0"))
            if self.lean:
                self.emit("    " + self.mark("i"))
            self.put_back(st, u32(st.pc), "    ", ring_after_commit=True)
            self.emit("    " + self.leave())

    def root_label(self, label):
        return label == 0

    def land(self, queue, ring, imm, next_pc, mcnop, pre, known, ind, ret=None):
        """land_branches: the oldest branch present lands when its slots ran out."""
        if not queue or (queue[0]["rem"] > 0 and queue[0]["flag"] is None):
            self.transition(State(next_pc, mcnop, queue, ring, imm, pre, dict(known), ret), ind)
            return
        q0, rest = queue[0], queue[1:]

        def present(ind2):
            if q0["rem"] <= 0:
                st = State(q0["tconst"], 0, rest, ring, imm, pre, dict(known), ret)
                if q0["tconst"] is None:
                    st.pc_expr = q0["tvar"]
                    st.pred = q0.get("tpred")
                self.transition(st, ind2)
            else:
                self.transition(State(next_pc, mcnop, [dict(q0, flag=None)] + rest, ring, imm, pre, dict(known), ret),
                                ind2)

        if q0["flag"] is None:
            present(ind)
            return
        self.emit(ind + "if (%s) {" % q0["flag"])
        present(ind + "    ")
        self.emit(ind + "} else {")
        self.land(rest, ring, imm, next_pc, mcnop, pre, known, ind + "    ", ret)
        self.emit(ind + "}")

    # --- instructions
    def late_read(self, reg, cyc):
        """exec_insn's c66x_late_read: the register as read at E<cyc>, with the
        writes this region holds that land by then, in the order they land"""
        x = ("(%sc66x_late_read(c, %d, %d))" % ("c->cycle = cyc, " if self.lean else "", reg, cyc) if self.cur_pre
             else "c->reg[%d]" % reg)
        new_ring, new_imm = self.cur_new
        timed = ([(w["land"], w) for w in self.cur_ring] + [(1, w) for w in new_imm]
                 + [(w["land"] + 1, w) for w in new_ring])
        for when, w in sorted(timed, key=lambda tw: tw[0]):
            if when <= cyc - 1 and w["kind"] == WK_REG and w["idx"] == reg:
                x = "(%s ? (uint32_t)%s : %s)" % (w["flag"], w["val"], x) if w["flag"] else "(uint32_t)%s" % w["val"]
        return x

    def insn(self, ins, pk, ring, imm, queue, known):
        e = self.emit
        f = ins.fop
        self.cur_new = (ring, imm)
        if f == "nop":
            return
        ops = ins.ops
        flag = None
        if ins.cond_reg >= 0:
            flag = self.t()
            e("    uint8_t %s = (c->reg[%d] == 0) == %d;" % (flag, ins.cond_reg, ins.cond_z))

        def reg(i):
            return "c->reg[%d]" % ops[i].reg

        def val(i):
            return reg(i) if ops[i].kind == OPK_REG else u32(ops[i].val)

        def sval(i):
            return "(int32_t)" + reg(i) if ops[i].kind == OPK_REG else "(int32_t)%d" % ops[i].val

        def push(delay, kind, idx, v, const=None):
            w = {"kind": kind, "idx": idx, "val": u32(const) if const is not None else v, "flag": flag,
                 "const": const}
            if delay == 0:
                imm.append(w)
            else:
                w["land"] = delay
                ring.append(w)

        def kreg(i):
            return known[ops[i].reg][0] if ops[i].kind == OPK_REG and ops[i].reg in known else None

        if not native(ins):
            self.capture(ins, pk, flag, push)
            return

        if ins.name in ("bdec", "bpos"):
            # exec_insn's H_BDEC/H_BPOS: branch while the register is not
            # negative; bdec also decrements it, under the same test
            taken = self.t()
            e("    uint8_t %s = %s(int32_t)%s >= 0;" % (taken, flag + " && " if flag else "", reg(1)))
            flag = taken
            queue.append({"rem": 6, "tconst": ops[0].val & 0xffffffff, "tvar": None, "flag": flag})
            if ins.name == "bdec":
                v = self.t()
                e("    uint32_t %s = %s - 1u;" % (v, reg(1)))
                push(ops[1].low_first - 1, WK_REG, ops[1].reg, v)
            return

        if f in INT_OPS:
            a, b = val(0), (val(1) if len(ops) > 1 else "0")
            sa, sb = sval(0), (sval(1) if len(ops) > 1 else "0")
            dst, const = 2, None
            if f == "mvk":
                x, dst, const = u32(ops[0].val), 1, ops[0].val & 0xffffffff
            elif f == "mvkh":
                x, dst = "((%s & 0xffffu) | (%s & 0xffff0000u))" % (reg(1), u32(ops[0].val)), 1
                if kreg(1) is not None:
                    const = (kreg(1) & 0xffff) | (ops[0].val & 0xffff0000)
            elif f == "addk":
                x, dst = "(%s + %s)" % (reg(1), u32(ops[0].val)), 1
                if kreg(1) is not None:
                    const = (kreg(1) + ops[0].val) & 0xffffffff
            elif f == "mv":
                x, dst, const = a, 1, kreg(0)
            elif f == "addkpc":
                x, dst, const = u32(ops[0].val), 1, ops[0].val & 0xffffffff
            elif f == "add":
                x = "(%s + %s)" % (a, b)
            elif f == "sub":
                x = "(%s - %s)" % (a, b)
            elif f == "and":
                x = "(%s & %s)" % (a, b)
            elif f == "or":
                x = "(%s | %s)" % (a, b)
            elif f == "xor":
                x = "(%s ^ %s)" % (a, b)
            elif f == "cmpeq":
                x = "(uint32_t)(%s == %s)" % (sa, sb)
            elif f == "cmpgt":
                x = "(uint32_t)(%s > %s)" % (sa, sb)
            elif f == "cmplt":
                x = "(uint32_t)(%s < %s)" % (sa, sb)
            elif f == "cmpgtu":
                x = "(uint32_t)(%s > %s)" % (a, b)
            elif f == "cmpltu":
                x = "(uint32_t)(%s < %s)" % (a, b)
            elif f == "shl":
                x = "(((%s) & 0x3f) > 31 ? 0u : (%s) << ((%s) & 0x3f))" % (b, a, b)
            elif f == "shr":
                x = "(uint32_t)(%s >> (((%s) & 0x3f) > 31 ? 31 : ((%s) & 0x3f)))" % (sa, b, b)
            elif f == "shru":
                x = "(((%s) & 0x3f) > 31 ? 0u : (%s) >> ((%s) & 0x3f))" % (b, a, b)
            elif f == "ext":
                x, dst = "(uint32_t)((int32_t)(%s << %d) >> %d)" % (a, ops[1].val & 31, ops[2].val & 31), 3
            elif f == "extu":
                x, dst = "((%s << %d) >> %d)" % (a, ops[1].val & 31, ops[2].val & 31), 3
            v = None
            if const is None:
                v = self.t()
                e("    uint32_t %s = %s;" % (v, x))
            push(0, WK_REG, ops[dst].reg, v, const)
            return

        if f in FLOAT_OPS:
            v = self.t()
            e("    uint32_t %s = jit_fop(c, %d, %d, %s, %s, '%s');" % (
                v, ins.unit, ins.side, reg(0), reg(1), FLOAT_OPS[f]))
            push(ops[2].low_first - 1, WK_REG, ops[2].reg, v)
            return

        if f == "branch":
            k = kreg(0) if ops[0].kind == OPK_REG else ops[0].val & 0xffffffff
            if k is None:
                tv = self.t()
                e("    uint32_t %s = %s;" % (tv, reg(0)))
                q = {"rem": 6, "tconst": None, "tvar": tv, "flag": flag}
                if ops[0].reg == RET_REG and self.cur_ret is not None:
                    q["tpred"], self.cur_ret = self.cur_ret, None
                queue.append(q)
            else:
                queue.append({"rem": 6, "tconst": k, "tvar": None, "flag": flag})
            return

        if f == "callp":
            queue.append({"rem": 6, "tconst": ops[0].val & 0xffffffff, "tvar": None, "flag": flag})
            push(ops[1].low_first - 1, WK_REG, ops[1].reg, None, pk.next)
            return

        mf = ins.mfast
        n, sx, wb, dw = mf & 7, mf & 8, (mf >> 4) & 3, mf & 0x40
        if f == "load":
            b, d = ops[0].reg, ops[1]
            v = self.t()
            e("    uint32_t %s = 0;" % v)
            body = ["uint32_t base = c->reg[%d], ea = base + %s;" % (b, u32(ins.ea_delta))]
            if wb:
                wv = self.t()
                e("    uint32_t %s = c->reg[%d] + %s;" % (wv, b, u32(ins.ea_delta)))
                push(0, WK_REG, b, wv)
                if wb == 2:
                    body.append("ea = base;")
            body.append("%s = jit_load(c, ea, %d, %s);" % (v, n, self.mem_tail()))
            if sx:
                body.append("%s = (uint32_t)(%s)%s;" % (v, "int8_t" if n == 1 else "int16_t", v))
            e("    " + guarded(flag, "{ " + " ".join(body) + " }"))
            push(d.low_first - 1, WK_REG, d.reg, v)
            return

        if f == "store":
            b, s = ops[1].reg, ops[0]
            if RET_REG in (s.reg, s.reg_hi if dw else -1):
                self.cur_ret = None     # B3 saved: a non-leaf callee, not worth copying per caller
            body = ["uint32_t base = c->reg[%d], ea = base + %s, v = c->reg[%d];" % (b, u32(ins.ea_delta), s.reg)]
            if wb:
                wv = self.t()
                e("    uint32_t %s = c->reg[%d] + %s;" % (wv, b, u32(ins.ea_delta)))
                push(0, WK_REG, b, wv)
                if wb == 2:
                    body.append("ea = base;")
            if dw and WIDE_MEM:
                body.append("jit_store64(c, ea, v, c->reg[%d], %s);" % (s.reg_hi, self.mem_tail()))
            elif dw:
                body.append("uint32_t hi = c->reg[%d]; jit_store(c, ea, v, 4, %s); jit_store(c, ea + 4, hi, 4, %s);"
                            % (s.reg_hi, self.mem_tail(), self.mem_tail()))
            else:
                body.append("jit_store(c, ea, v, %d, %s);" % (n, self.mem_tail()))
            e("    " + guarded(flag, "{ " + " ".join(body) + " }"))
            return
        raise AssertionError(f)

    # --- exec_insn handlers compiled natively; the writes follow the shape the
    # core reported, so their timing is the interpreter's by construction
    def handler_native(self, ins, pk, flag, push):
        e = self.emit
        ops = ins.ops
        H = handler_number
        hd = ins.handler
        last = ins.nops - 1
        rmask = regmask = constmask = 0
        for i, o in enumerate(ops):
            if o.kind in (OPK_CONST, OPK_ADDR) or (o.rw in (1, 3) and o.kind != OPK_MEM):
                rmask |= 1 << i
                if o.kind == OPK_REG:
                    regmask |= 1 << i
                elif o.kind == OPK_CONST:
                    constmask |= 1 << i

        def v(i):
            o = ops[i]
            if not (rmask >> i) & 1:
                return None
            if (regmask >> i) & 1:
                return "(uint64_t)c->reg[%d]" % o.reg
            if (constmask >> i) & 1:
                return "(uint64_t)(int64_t)%d" % o.val
            if o.kind == OPK_PAIR:
                hi = ("(c->reg[%d] & 0xff)" % o.reg_hi if o.size == 5
                      else self.late_read(o.reg_hi, o.high_first) if o.rw == 1 and o.high_first > 1
                      else "c->reg[%d]" % o.reg_hi)
                return "(((uint64_t)%s << 32) | c->reg[%d])" % (hi, o.reg)
            if o.kind == OPK_ADDR:
                return "(uint64_t)%s" % u32(o.val)
            return None

        def sv(i):
            """exec_insn's sv(): the operand's value, signed by its size"""
            o = ops[i]
            if o.kind == OPK_CONST or o.size == 8:
                return "(int64_t)%s" % v(i)
            if o.size == 5:
                return "jit_sext40(%s)" % v(i)
            return "(int64_t)(int32_t)%s" % v(i)

        def uv(i):
            o = ops[i]
            if o.size == 5:
                return "(%s & 0xffffffffffull)" % v(i)
            if o.size == 8:
                return v(i)
            return "(uint64_t)(uint32_t)%s" % v(i)

        def wlist(o):
            if o.kind == OPK_REG:
                return [(o.low_first - 1, WK_REG, o.reg)]
            if o.kind == OPK_PAIR:
                return [(o.low_first - 1, WK_REG, o.reg), (o.high_first - 1, WK_REG, o.reg_hi)]
            if o.kind == OPK_CTRL:
                d = 3 if o.crlo in (0xd, 0xe) else 1 if o.crlo in (0x2, 0x3) else 0
                return [(d, WK_CTRL, o.crlo)]
            if o.kind == OPK_ILC:
                return [(3, WK_CTRL, CR_ILC)]
            return None

        def values(o, x):
            """write_op's split of a value into its writes"""
            if o.kind == OPK_PAIR:
                hi = "((uint32_t)((%s) >> 32) & 0xff)" % x if o.size == 5 else "(uint32_t)((%s) >> 32)" % x
                return ["(uint32_t)(%s)" % x, hi]
            return ["(uint32_t)(%s)" % x]

        stop, n, ws = self.dec.shape(ins.addr)
        mode = None
        pre_ws = []
        dst = None
        sets_cr = False    # the handler sets CSR.SAT/SSR, so it may only run when its condition holds
        if hd in (H("H_ADDA"), H("H_SUBA")) and v(0) and v(1):
            x = "(uint64_t)(uint32_t)((uint32_t)%s %s ((uint32_t)%s << %d))" % (
                v(0), "+" if hd == H("H_ADDA") else "-", v(1), ins.sub)
            dst = ops[last]
        elif hd in (H("H_DADDSP"), H("H_DSUBSP"), H("H_DMPYSP")) and v(0) and v(1):
            opch = "+" if hd == H("H_DADDSP") else "-" if hd == H("H_DSUBSP") else "*"
            x = "jit_dsp(c, %d, %d, %s, %s, '%s')" % (ins.unit, ins.side, v(0), v(1), opch)
            dst = ops[2]
        elif hd in (H("H_CMPEQSP"), H("H_CMPGTSP"), H("H_CMPLTSP")) and v(0) and v(1):
            opch = "==" if hd == H("H_CMPEQSP") else ">" if hd == H("H_CMPGTSP") else "<"
            x = "(uint64_t)(jit_u2f((uint32_t)%s) %s jit_u2f((uint32_t)%s))" % (v(0), opch, v(1))
            dst = ops[2]
        elif hd == H("H_ROTL") and v(0) and v(1):
            x = "(uint64_t)jit_rotl((uint32_t)%s, (uint32_t)%s)" % (v(0), v(1))
            dst = ops[2]
        elif hd == H("H_BITR") and v(0):
            x = "(uint64_t)jit_bitr((uint32_t)%s)" % v(0)
            dst = ops[1]
        elif hd in (H("H_INTSP"), H("H_INTSPU")) and v(0):
            x = "(uint64_t)jit_intsp(c, %d, %d, (uint32_t)%s, %d)" % (ins.unit, ins.side, v(0), hd == H("H_INTSP"))
            dst = ops[1]
        elif hd == H("H_SPDP") and v(0):
            x = "jit_d2u((double)jit_u2f((uint32_t)%s))" % v(0)
            dst = ops[1]
        elif hd == H("H_DPSP") and v(0):
            x = "(uint64_t)jit_dpsp(c, %d, %d, %s)" % (ins.unit, ins.side, v(0))
            dst = ops[1]
        elif hd == H("H_CMPYSP") and ops[0].kind == OPK_PAIR and ops[1].kind == OPK_PAIR:
            # four writes to a register quad, which wlist() cannot describe
            q = ops[2]
            quad = [(q.low_first - 1, WK_REG, q.reg + k) for k in range(4)]
            if [tuple(w) for w in ws] != quad or stop != 0:
                return False
            r = self.t()
            a, b = ops[0].reg, ops[1].reg
            e("    uint32_t %s[4];" % r)
            e("    jit_cmpysp(c, %d, %d, c->reg[%d], c->reg[%d], c->reg[%d], c->reg[%d], %s);"
              % (ins.unit, ins.side, a, a + 1, b, b + 1, r))
            for k, (d, kind, idx) in enumerate(quad):
                t = self.t()
                e("    uint32_t %s = %s[%d];" % (t, r, k))
                push(d, kind, idx, t)
            return True
        elif hd == H("H_DMV") and v(0) and v(1):
            x = "(((uint64_t)(uint32_t)%s << 32) | (uint32_t)%s)" % (v(0), v(1))
            dst = ops[2]
        elif hd in (H("H_DADD"), H("H_DSUB"), H("H_DSADD"), H("H_DSSUB")) and v(0) and v(1):
            # a constant src1 is used for both halves
            a = ("0x%08x%08xull" % ((ops[0].val & 0xffffffff,) * 2) if ops[0].kind == OPK_CONST else v(0))
            op = {H("H_DADD"): 0, H("H_DSUB"): 1, H("H_DSADD"): 2, H("H_DSSUB"): 3}[hd]
            x = "jit_dadd(c, %d, %s, %s, %d)" % (ins.unit, a, v(1), op)
            sets_cr = op >= 2
            dst = ops[2]
        elif hd == H("H_SSHL") and v(0) and v(1):
            x = "(uint64_t)jit_sshl(c, %d, (uint32_t)%s, (uint32_t)%s)" % (ins.unit, v(0), v(1))
            sets_cr = True
            dst = ops[2]
        elif hd == H("H_SPINT") and v(0):
            x = "(uint64_t)(uint32_t)jit_f_to_i32(c, jit_u2f((uint32_t)%s), jit_rmode(c, %d, %d))" % (
                v(0), ins.unit, ins.side)
            dst = ops[1]
        elif hd == H("H_DSPINT") and v(0):
            x = "jit_dspint(c, %d, %d, %s)" % (ins.unit, ins.side, v(0))
            dst = ops[1]
        elif hd in (H("H_DINTSP"), H("H_DINTSPU")) and v(0):
            x = "jit_dintsp(c, %d, %d, %s, %d)" % (ins.unit, ins.side, v(0), hd == H("H_DINTSP"))
            dst = ops[1]
        elif hd == H("H_ABSSP") and v(0):
            x = "(uint64_t)((uint32_t)%s & 0x7fffffffu)" % v(0)
            dst = ops[1]
        elif hd == H("H_MVD") and v(0):
            x = v(0)
            dst = ops[1]
        elif hd in (H("H_SET"), H("H_CLR")) and ins.nops == 4 and v(0):
            csta, cstb = ops[1].val & 31, ops[2].val & 31
            if cstb < csta:
                x = "(uint64_t)(uint32_t)%s" % v(0)
            else:
                w = cstb - csta + 1
                m = ((0xffffffff if w >= 32 else (1 << w) - 1) << csta) & 0xffffffff
                x = ("(uint64_t)((uint32_t)%s & %s)" % (v(0), u32(~m & 0xffffffff)) if hd == H("H_CLR")
                     else "(uint64_t)((uint32_t)%s | %s)" % (v(0), u32(m)))
            dst = ops[last]
        elif hd == H("H_MPY16") and v(1) and (v(0) or ops[0].kind == OPK_CONST):
            sub = ins.sub
            x1 = u32(ops[0].val) if ops[0].kind == OPK_CONST else "(uint32_t)%s" % v(0)
            x2 = "(uint32_t)%s" % v(1)

            def field(xv, high, unsigned):
                if high:
                    return "(int64_t)(uint16_t)((%s) >> 16)" % xv if unsigned else "(int64_t)(int16_t)((%s) >> 16)" % xv
                return "(int64_t)(uint16_t)(%s)" % xv if unsigned else "(int64_t)(int16_t)(%s)" % xv
            x = "(uint64_t)(%s * %s)" % (field(x1, sub & 1, sub & 4), field(x2, (sub >> 1) & 1, sub & 8))
            dst = ops[2]
        elif hd in (H("H_MPYLI"), H("H_MPYHI")) and v(0) and v(1):
            x16 = v(1) if ins.sub else v(0)
            x32 = v(0) if ins.sub else v(1)
            f = ("(int64_t)(int16_t)((uint32_t)%s >> 16)" % x16 if hd == H("H_MPYHI")
                 else "(int64_t)(int16_t)(uint32_t)%s" % x16)
            x = "(uint64_t)(%s * (int64_t)(int32_t)%s)" % (f, x32)
            dst = ops[2]
        elif hd in (H("H_LOAD"), H("H_STORE")):
            mo = ops[0] if hd == H("H_LOAD") else ops[1]
            if mo.kind != OPK_MEM or (mo.mem_mode & ~4) not in (0, 1, 8, 9, 10, 11):
                return False
            mode = mo.mem_mode
            if (mode & ~4) >= 8:
                pre_ws = [(0, WK_REG, mo.reg)]
            if hd == H("H_LOAD"):
                dst = ops[1]
                if dst.kind not in (OPK_REG, OPK_PAIR):
                    return False
            else:
                if ops[0].kind not in (OPK_REG, OPK_PAIR):
                    return False
        elif hd == H("H_MVC"):
            src = ops[0]
            if src.kind == OPK_CTRL:
                x = "(uint64_t)%s->ctrl_read(c, %d, %s)" % (self.api, src.crlo, u32(ins.addr & ~31))
            elif src.kind == OPK_REG:
                x = "(uint64_t)c->reg[%d]" % src.reg
            else:
                return False
            dst = ops[1]
        elif hd in (H("H_ADD"), H("H_SUB")) and v(0) and v(1):
            x = "(uint64_t)(%s %s %s)" % (sv(0), "+" if hd == H("H_ADD") else "-", sv(1))
            dst = ops[last]
        elif hd in (H("H_ADDU"), H("H_SUBU")) and v(0) and v(1):
            x = "(%s %s %s)" % (uv(0), "+" if hd == H("H_ADDU") else "-", uv(1))
            dst = ops[last]
        elif hd in (H("H_AND"), H("H_ANDN"), H("H_OR"), H("H_XOR")) and v(0) and v(1):
            # C66x pair forms apply a scst5 to both 32-bit halves
            p = ("0x%08x%08xull" % ((ops[0].val & 0xffffffff,) * 2)
                 if ops[0].kind == OPK_CONST and ops[2].size == 8 else v(0))
            x = {H("H_AND"): "(%s & %s)", H("H_ANDN"): "(%s & ~%s)", H("H_OR"): "(%s | %s)",
                 H("H_XOR"): "(%s ^ %s)"}[hd] % (p, v(1))
            dst = ops[2]
        elif hd == H("H_SUBC") and v(0) and v(1):
            x = "(uint64_t)jit_subc((uint32_t)%s, (uint32_t)%s)" % (v(0), v(1))
            dst = ops[2]
        elif hd == H("H_LMBD") and v(0) and v(1):
            x = "(uint64_t)jit_lmbd((uint32_t)%s, (uint32_t)%s)" % (v(0), v(1))
            dst = ops[2]
        elif hd in (H("H_PACK2"), H("H_PACKH2"), H("H_PACKHL2"), H("H_PACKLH2"), H("H_PACKH4"), H("H_PACKL4")) \
                and v(0) and v(1):
            fn = {H("H_PACK2"): "pack2", H("H_PACKH2"): "packh2", H("H_PACKHL2"): "packhl2",
                  H("H_PACKLH2"): "packlh2", H("H_PACKH4"): "packh4", H("H_PACKL4"): "packl4"}[hd]
            x = "(uint64_t)jit_%s((uint32_t)%s, (uint32_t)%s)" % (fn, v(0), v(1))
            dst = ops[2]
        elif hd in (H("H_EXT"), H("H_EXTU"), H("H_SET"), H("H_CLR")) and v(0) \
                and (ins.nops == 4 or (ins.nops == 3 and v(1))):
            fields = ("%d, %d" % (ops[1].val & 31, ops[2].val & 31) if ins.nops == 4
                      else "((uint32_t)%s >> 5) & 31, (uint32_t)%s & 31" % (v(1), v(1)))
            op = {H("H_EXT"): 0, H("H_EXTU"): 1, H("H_SET"): 2, H("H_CLR"): 3}[hd]
            x = "(uint64_t)jit_field((uint32_t)%s, %s, %d)" % (v(0), fields, op)
            dst = ops[last]
        elif hd == H("H_MPY32") and v(0) and v(1):
            x = "jit_mpy32((uint32_t)%s, (uint32_t)%s, %d)" % (v(0), v(1), ins.sub)
            dst = ops[2]
        elif hd in (H("H_ADDDP"), H("H_SUBDP"), H("H_MPYDP"), H("H_MPYSPDP"), H("H_MPYSP2DP")) and v(0) and v(1):
            op = {H("H_ADDDP"): "+", H("H_SUBDP"): "-"}.get(hd, "*")
            kind = 1 if hd == H("H_MPYSPDP") else 2 if hd == H("H_MPYSP2DP") else 0
            x = "jit_dpop(c, %d, %d, %s, %s, '%s', %d)" % (ins.unit, ins.side, v(0), v(1), op, kind)
            dst = ops[2]
        elif hd in (H("H_CMPEQDP"), H("H_CMPGTDP"), H("H_CMPLTDP")) and v(0) and v(1):
            opch = "==" if hd == H("H_CMPEQDP") else ">" if hd == H("H_CMPGTDP") else "<"
            x = "(uint64_t)(jit_u2d(%s) %s jit_u2d(%s))" % (v(0), opch, v(1))
            dst = ops[2]
        elif hd == H("H_ABSDP") and v(0):
            x = "(%s & 0x7fffffffffffffffull)" % v(0)
            dst = ops[1]
        elif hd in (H("H_INTDP"), H("H_INTDPU")) and v(0):
            x = "jit_d2u((double)(%s)%s)" % ("int32_t" if hd == H("H_INTDP") else "uint32_t", v(0))
            dst = ops[1]
        elif hd == H("H_DPINT") and v(0):
            x = "(uint64_t)(uint32_t)jit_f_to_i32(c, jit_u2d(%s), jit_rmode(c, %d, %d))" % (v(0), ins.unit, ins.side)
            dst = ops[1]
        elif hd in (H("H_SPTRUNC"), H("H_DPTRUNC")) and v(0):
            src = "jit_u2f((uint32_t)%s)" % v(0) if hd == H("H_SPTRUNC") else "jit_u2d(%s)" % v(0)
            x = "(uint64_t)(uint32_t)jit_f_to_i32(c, %s, 1)" % src
            dst = ops[1]
        elif hd == H("H_RCPSP") and v(0):
            x = "(uint64_t)jit_recip(c, %s, 0)" % v(0)
            dst = ops[1]
        elif hd == H("H_RCPDP") and v(0):
            x = "jit_recip(c, %s, 1)" % v(0)
            dst = ops[1]
        elif hd == H("H_RSQRSP") and v(0):
            x = "(uint64_t)jit_recip(c, %s, 2)" % v(0)
            dst = ops[1]
        elif hd == H("H_RSQRDP") and v(0):
            x = "jit_recip(c, %s, 3)" % v(0)
            dst = ops[1]
        elif hd == H("H_QMPYSP") and ops[0].kind == OPK_PAIR and ops[1].kind == OPK_PAIR:
            # four writes to a register quad, as for H_CMPYSP
            q = ops[2]
            quad = [(q.low_first - 1, WK_REG, q.reg + k) for k in range(4)]
            if [tuple(w) for w in ws] != quad or stop != 0:
                return False
            r = self.t()
            a, b = ops[0].reg, ops[1].reg
            e("    uint32_t %s[4];" % r)
            e("    jit_qmpysp(c, %d, %d, &c->reg[%d], &c->reg[%d], %s);" % (ins.unit, ins.side, a, b, r))
            for k, (d, kind, idx) in enumerate(quad):
                t = self.t()
                e("    uint32_t %s = %s[%d];" % (t, r, k))
                push(d, kind, idx, t)
            return True
        else:
            return False

        expect = list(pre_ws) + (wlist(dst) or [None] if dst is not None else [])
        if None in expect or [tuple(w) for w in ws] != expect or stop != 0:
            return False

        if hd in (H("H_LOAD"), H("H_STORE")):
            mo = ops[0] if hd == H("H_LOAD") else ops[1]
            off = ("c->reg[%d] * %du" % (mo.mem_offreg, mo.mem_scale) if mode & 4
                   else "%s" % u32((mo.val * mo.mem_scale) & 0xffffffff))
            m = mode & ~4
            wv = self.t()
            sign = "-" if m in (0, 8, 10) else "+"
            e("    uint32_t %s = c->reg[%d] %s %s;" % (wv, mo.reg, sign, off))
            ea = wv if m in (0, 1, 8, 9) else "c->reg[%d]" % mo.reg
            if pre_ws:
                push(0, WK_REG, mo.reg, wv)
            if hd == H("H_LOAD"):
                sub = ins.sub
                val = self.t()
                e("    uint64_t %s = 0;" % val)
                cy = self.mem_tail()
                if sub != 5:
                    rd = {0: "(uint64_t)jit_load(c, %s, 4, %s)", 1: "(uint64_t)(uint32_t)(int8_t)jit_load(c, %s, 1, %s)",
                          2: "(uint64_t)jit_load(c, %s, 1, %s)", 3: "(uint64_t)(uint32_t)(int16_t)jit_load(c, %s, 2, %s)",
                          4: "(uint64_t)jit_load(c, %s, 2, %s)"}[sub] % (ea, cy)
                if sub == 5 and WIDE_MEM:
                    e("    " + guarded(flag, "%s = jit_load64(c, %s, %s);" % (val, ea, cy)))
                elif sub == 5:
                    e("    " + guarded(flag, "{ uint32_t ea_ = %s; %s = (uint64_t)jit_load(c, ea_, 4, %s); "
                                            "%s |= (uint64_t)jit_load(c, ea_ + 4, 4, %s) << 32; }"
                                      % (ea, val, cy, val, cy)))
                else:
                    e("    " + guarded(flag, "%s = %s;" % (val, rd)))
                for (d, k, idx), xv in zip(wlist(dst), values(dst, val)):
                    t = self.t()
                    e("    uint32_t %s = %s;" % (t, xv))
                    push(d, k, idx, t)
            else:
                src = ops[0]
                sv = ("(((uint64_t)%s << 32) | c->reg[%d])" % (
                    "(c->reg[%d] & 0xff)" % src.reg_hi if src.size == 5 else "c->reg[%d]" % src.reg_hi, src.reg)
                      if src.kind == OPK_PAIR else "(uint64_t)c->reg[%d]" % src.reg)
                sub = ins.sub
                cy = self.mem_tail()
                if sub == 5 and WIDE_MEM:
                    body = "{ uint64_t v_ = %s; jit_store64(c, %s, (uint32_t)v_, (uint32_t)(v_ >> 32), %s); }" % (
                        sv, ea, cy)
                elif sub == 5:
                    body = ("{ uint64_t v_ = %s; uint32_t ea_ = %s; jit_store(c, ea_, (uint32_t)v_, 4, %s); "
                            "jit_store(c, ea_ + 4, (uint32_t)(v_ >> 32), 4, %s); }" % (sv, ea, cy, cy))
                else:
                    sz = 1 if sub == 1 else 2 if sub == 3 else 4
                    body = "jit_store(c, %s, (uint32_t)%s, %d, %s);" % (ea, sv, sz, cy)
                e("    " + guarded(flag, body))
            return True

        val = self.t()
        if hd == H("H_MVC") or sets_cr:
            e("    uint64_t %s = 0;" % val)
            e("    " + guarded(flag, "%s = %s;" % (val, x)))
        else:
            e("    uint64_t %s = %s;" % (val, x))
        for (d, k, idx), xv in zip(wlist(dst), values(dst, val)):
            t = self.t()
            e("    uint32_t %s = %s;" % (t, xv))
            push(d, k, idx, t)
        return True

    def capture(self, ins, pk, flag, push):
        """The interpreter's handler, its writes captured and landed statically."""
        if self.handler_native(ins, pk, flag, push):
            return
        stop, n, ws = self.dec.shape(ins.addr)
        k = len(self.captured)
        self.captured.append(ins.addr)
        cap = self.t()
        e = self.emit
        e("    c66x_jit_cap %s;" % cap)
        call = ("if (__builtin_expect(%s->exec_capture(c, %s[%d], %s, &%s) != 0 || %s.n != %d, 0)) "
                "jit_fatal(c, 0x%08x, %s.n, %d);" % (self.api, self.ins_name, k, u32(pk.next), cap, cap, n, ins.addr,
                                                     cap, n))
        e("    " + guarded(flag, "{ " + call + " }"))
        for i, (delay, kind, idx) in enumerate(ws):
            v = self.t()
            e("    uint32_t %s = %s.e[%d].val;" % (v, cap, i))
            push(delay, kind, idx, v)

    # --- the whole region
    def generate(self):
        st = State(self.root, 0, [], [], [], PRE_CYCLES, {})
        self.labels[st.key()] = 0
        self.cycle(0, st, root=True)
        done = {0}
        while self.work:
            label, st = self.work.pop()
            if label in done:
                continue
            done.add(label)
            self.cycle(label, st)
        decl = ["static void %s_run(c66x_core *c, uint64_t end)" % self.name, "{"]
        decl.append("    uint64_t gen = c->code_gen;")
        self.declare(decl)
        return "\n".join(decl + self.body + self.cold + ["}", self.entry_point()]), len(self.labels)

    def entry_point(self):
        """The function the core calls: the body, then round-to-nearest for the core."""
        return ("void %s(c66x_core *c, uint64_t end)\n{\n    JIT_RM(c) = 0;\n    %s_run(c, end);\n    jit_round(c, 0);\n}"
                % (self.name, self.name))

    def declare(self, decl):
        if self.captured:
            decl.append("    static const uint32_t ins_addr[] = { %s };" % ", ".join(u32(a) for a in self.captured))
            decl.append("    static c66x_insn *ins[%d];" % len(self.captured))
            decl.append("    static c66x_core *ins_core;")
            decl.append("    static uint64_t ins_gen;")
            decl.append("    if (ins_core != c || ins_gen != gen) {")
            decl.append("        for (unsigned i = 0; i < %d; i++) ins[i] = JIT_API(c)->insn_at(c, ins_addr[i]);" % len(self.captured))
            decl.append("        ins_core = c; ins_gen = gen;")
            decl.append("    }")
        for i in range(self.maxv["r"]):
            decl.append("    uint32_t r%d = 0; uint8_t rf%d = 0;" % (i, i))
        for i in range(self.maxv["m"]):
            decl.append("    uint32_t m%d = 0; uint8_t mf%d = 0;" % (i, i))
        for i in range(self.maxv["b"]):
            decl.append("    uint32_t bt%d = 0; uint8_t bf%d = 0;" % (i, i))


# --------------------------------------------------------------------------
# a whole module: one state graph for every root
#
# States are keyed the same way whichever root reaches them, so code shared by
# many roots is compiled once. After exploration the states are cut, in the
# order they were found, into functions of FN_NODES states (gcc's time grows
# faster than a function's size); a jump into another function hands the target
# back to jit_run, which enters it, with the target state's pending values in
# c->jit_xs. Calling it directly instead would look like a tail call but is not
# compiled as one -- see jit_run for what that cost.

FN_NODES = 1500
COLD = 20000                          # profile count below which a packet's states are left to the interpreter
XS_R, XS_M, XS_B = 0, 32, 48          # c->jit_xs slots of r<i>, m<j>, bt<k> (and their flags)
DISPATCHED = 1 << 31                  # jit_fn entry numbers of clean states entered by jit_dispatch


class ModuleGen(RegionGen):
    cyc = "cyc"
    api = "JIT_CALL(c)"
    lean = True

    def __init__(self, dec, sites, per_root, max_total):
        RegionGen.__init__(self, dec, 0, max_total, 0, sites)
        self.per_root = per_root
        self.max_total = max_total
        self.ins_name = "jit_ins"
        self.code = {}            # label -> lines of its cycle
        self.cold_of = {}         # label -> lines of its exit stubs
        self.pos_of = {}          # label -> the positional state it starts from
        self.entries = {}         # root pc -> label
        self.entry_labels = set()
        self.node_deps = {}       # label -> fetch packets its cycle decoded
        self.prof_n = {pc: n for pc, n, nf in dec.prof}
        self.cold_min = COLD
        self.fn_nodes = FN_NODES
        self.fn_deps = []
        self.cold = []
        self.clean = True         # export clean states as entries (c15)
        self.dispatch_called = False  # --dispatch-called
        self.clean_entries = {}   # pc -> label of its clean state
        self.qentries = {}        # pc -> (label, rem, target): roots entered with one branch in flight (c16)

    def goto(self, label, check=False):
        # resolved by functions(): a jump inside the function or a hop out of it;
        # check: the cycle may have called into the core, so test what that can change
        return "\x01%d%s|%d|%s\x01" % (label, "c" if check else "", self.cur_label,
                                        "o" if self.after_packet else "i")

    def dispatch(self, st, ind):
        """A computed branch landing with nothing in flight: enter the clean
        state at its target here, as the core would right after the exit. After
        a call into the core, once the checks the next state begins with pass
        (code dropped, interrupt), nothing the core checks before entering a
        region can have changed."""
        if self.clean and not (st.queue or st.ring or st.imm or st.mcnop or st.pre):
            if self.dispatch_called:
                # A call into the core in the cycle just run leaves the called flag set;
                # what the core checks after the exit is what jit_called tests first.
                self.emit(ind + "if ((!JIT_CALLED(c) || !jit_called(c, gen)) && jit_dispatch(c, %s)) { %s %s }"
                          % (st.pc_expr, self.mark("o" if self.after_packet else "i"), self.leave()))
            else:
                self.emit(ind + "if (!JIT_CALLED(c) && jit_dispatch(c, %s)) { %s %s }"
                          % (st.pc_expr, self.mark("o" if self.after_packet else "i"), self.leave()))

    def root_label(self, label):
        return label in self.entry_labels

    def worth_predicting(self, pc):
        """A predicted landing that would only exit cold is code for nothing."""
        return (self.prof_n.get(pc, 0) >= self.cold_min or pc in self.entries
                or State(pc, 0, [], [], [], 0, {}).key() in self.labels)

    def worth_carrying(self, ret):
        """Copy a callee per caller only for a caller that runs as often as a root must."""
        return self.prof_n.get(ret, 0) >= self.ret_min

    def transition(self, st, ind="    "):
        if (st.pc is not None and st.pc in self.dec.have and not st.queue and st.mcnop == 0
                and st.key() not in self.labels):
            self.materialize(st, u32(st.pc), ind, EXIT_CHAIN)
            return
        if (st.pc is not None and st.mcnop == 0 and self.prof_n.get(st.pc, 0) < self.cold_min
                and st.key() not in self.labels):
            self.materialize(st, u32(st.pc), ind, EXIT_UNCOMPILABLE, (st.pc, "cold"))
            return
        if len(st.ring) > XS_M - XS_R or len(st.imm) > XS_B - XS_M:
            self.materialize(st, u32(st.pc) if st.pc is not None else st.pc_expr, ind, EXIT_NODES,
                             (self.cur_pc, "node limit (pending writes)"))
            return
        RegionGen.transition(self, st, ind)

    def add_root(self, pc):
        st = State(pc, 0, [], [], [], PRE_CYCLES, {})
        key = st.key()
        if key in self.labels:
            self.entries[pc] = self.labels[key]
            return
        if len(self.labels) >= self.max_total:
            return
        label = len(self.labels)
        self.labels[key] = label
        self.entries[pc] = label
        self.entry_labels.add(label)
        self.pos_of[label] = st
        self.max_nodes = min(self.max_total, len(self.labels) + self.per_root)
        self.work.append((label, st))
        # Its clean twin: entered instead when nothing is pending in the
        # interpreter, so the root's warm-up states are skipped.
        if self.clean:
            self.push_clean(pc)
        self.drain()

    def add_qroot(self, pc, rem, target):
        """A root entered with exactly one branch in flight: rem slots left, a known target."""
        q = {"rem": rem, "tconst": target, "tvar": None, "flag": None}
        st = State(pc, 0, [q], [], [], PRE_CYCLES, {})
        key = st.key()
        if key in self.labels:
            self.qentries[pc] = (self.labels[key], rem, target)
            return
        if len(self.labels) >= self.max_total:
            return
        label = len(self.labels)
        self.labels[key] = label
        self.qentries[pc] = (label, rem, target)
        self.entry_labels.add(label)
        self.pos_of[label] = st
        self.max_nodes = min(self.max_total, len(self.labels) + self.per_root)
        self.work.append((label, st))
        self.drain()

    def push_clean(self, pc):
        twin = State(pc, 0, [], [], [], 0, {})
        if twin.key() in self.labels or len(self.labels) >= self.max_total:
            return False
        tl = len(self.labels)
        self.labels[twin.key()] = tl
        self.pos_of[tl] = twin
        self.depth[tl] = 0
        self.work.append((tl, twin))
        return True

    def add_clean_root(self, pc):
        """A root entered only through its clean state: no warm-up chain."""
        self.max_nodes = min(self.max_total, len(self.labels) + self.per_root)
        if self.push_clean(pc):
            self.drain()

    def drain(self):
        while self.work:
            lab, pst = self.work.pop()
            if lab in self.code:
                continue
            self.pos_of[lab] = pst
            self.body, self.cold, self.deps = [], [], set()
            self.cycle(lab, pst, root=lab in self.entry_labels)
            self.code[lab], self.cold_of[lab], self.node_deps[lab] = self.body, self.cold, self.deps

    @staticmethod
    def xs_vars(pst):
        """(variable, value slot, flag?) for every positional variable a state names."""
        out = []
        for i, w in enumerate(pst.ring):
            if w["const"] is None:
                out.append(("r%d" % i, XS_R + i, False))
            if w["flag"]:
                out.append(("rf%d" % i, XS_R + i, True))
        for j, w in enumerate(pst.imm):
            if w["const"] is None:
                out.append(("m%d" % j, XS_M + j, False))
            if w["flag"]:
                out.append(("mf%d" % j, XS_M + j, True))
        for k, q in enumerate(pst.queue):
            if q["tconst"] is None:
                out.append(("bt%d" % k, XS_B + k, False))
            if q["flag"]:
                out.append(("bf%d" % k, XS_B + k, True))
        return out

    @staticmethod
    def is_clean(key):
        if len(key) != 7:
            return False          # one caller's copy of a callee (--ret-predict) is never an entry
        pc, mcnop, queue, ring, imm, pre, known = key
        return pc is not None and not mcnop and not queue and not ring and not imm and not pre and not known

    # --- exec_pc and branch_block, written lazily
    #
    # Each is, on entry to a state, either a constant ('c', v) the code knows
    # and has not necessarily written, or ('d', u) held exactly in the core (for
    # branch_block, u bounds it). A state entered from outside its function has
    # the core's values; a hand-over to such a state, and every exit, writes the
    # constants. branch_block counts down per packet from the 5 a branch sets,
    # so it is a constant again at most five packets after any entry.

    @staticmethod
    def meet(a, b, bound):
        if a is None or a == b:
            return b
        if b is None:
            return a
        return ("d", max(a[1], b[1]) if bound else 0)

    def lazy_out(self, src, ph):
        """exec_pc and branch_block after state src's cycle (o) or on its entry (i)."""
        pcv, bbv = self.pc_in.get(src), self.bb_in.get(src)
        if ph == "i" or self.pkt_of[src] is None:
            return pcv, bbv
        pc, branched = self.pkt_of[src]
        if branched:
            return ("c", pc), ("c", 5)
        if bbv is None:
            return ("c", pc), None
        if bbv[0] == "c":
            return ("c", pc), ("c", max(bbv[1] - 1, 0))
        return ("c", pc), ("c", 0) if bbv[1] <= 1 else ("d", bbv[1] - 1)

    def solve_lazy(self, entries, edges):
        self.pc_in = {l: ("d", 0) for l in entries}
        self.bb_in = {l: ("d", 5) for l in entries}
        changed = True
        while changed:
            changed = False
            for src, ph, tgt in edges:
                pcv, bbv = self.lazy_out(src, ph)
                npc = self.meet(self.pc_in.get(tgt), pcv, False)
                nbb = self.meet(self.bb_in.get(tgt), bbv, True)
                if npc != self.pc_in.get(tgt) or nbb != self.bb_in.get(tgt):
                    self.pc_in[tgt], self.bb_in[tgt] = npc, nbb
                    changed = True

    @staticmethod
    def lazy_stores(pcv, bbv):
        out = ""
        if pcv is not None and pcv[0] == "c":
            out += "c->exec_pc = %s; " % u32(pcv[1])
        if bbv is not None and bbv[0] == "c":
            out += "c->branch_block = %d; " % bbv[1]
        return out

    def resolve_mark(self, m):
        lab, what = m.group(1).split(":")
        lab = int(lab)
        if what == "pc":
            return self.lazy_stores(self.pc_in.get(lab), None)
        if what == "bb":
            bbv = self.bb_in.get(lab)
            return ("c->branch_block = c->branch_block ? c->branch_block - 1 : 0;"
                    if bbv is not None and bbv[0] == "d" and bbv[1] > 1 else "")
        return self.lazy_stores(*self.lazy_out(lab, what))

    def edge_stores(self, src, ph, tgt):
        """What a hand-over from src to tgt writes: the constants tgt does not know."""
        pcv, bbv = self.lazy_out(src, ph)
        tpc, tbb = self.pc_in.get(tgt), self.bb_in.get(tgt)
        return self.lazy_stores(pcv if tpc is not None and tpc[0] == "d" else None,
                                bbv if tbb is not None and tbb[0] == "d" else None)

    def functions(self):
        """C source of every function, and the name of the function each entry lives in."""
        nlab = len(self.labels)
        if self.clean:
            self.clean_entries = {key[0]: lab for key, lab in self.labels.items()
                                  if lab in self.code and self.is_clean(key) and key[0] != self.dec.idle_head}
        nfn = (nlab + self.fn_nodes - 1) // self.fn_nodes
        fn_of = lambda lab: lab // self.fn_nodes
        edge_re = re.compile("\x01(\\d+)(c?)\\|(\\d+)\\|([io])\x01")
        mark_re = re.compile("\x02([^\x02]*)\x02")
        edges = [(int(m.group(3)), m.group(4), int(m.group(1)))
                 for l in self.code for line in self.code[l] for m in edge_re.finditer(line)]
        entries = (set(self.entry_labels) | set(self.clean_entries.values())
                   | {lab for lab, _, _ in self.qentries.values()}
                   | {tgt for src, _, tgt in edges if fn_of(src) != fn_of(tgt)})
        self.solve_lazy(entries, edges)
        cross = [set() for _ in range(nfn)]
        out = []
        for f in range(nfn):
            labs = [l for l in range(f * self.fn_nodes, min(nlab, (f + 1) * self.fn_nodes)) if l in self.code]
            body = []
            for l in labs:
                for line in self.code[l]:
                    if "\x02" in line:
                        line = mark_re.sub(self.resolve_mark, line)
                    if "\x01" in line:
                        m = edge_re.search(line)
                        pre, post = line[:m.start()], line[m.end():]
                        check, tgt = m.group(2) == "c", int(m.group(1))
                        pre += self.edge_stores(int(m.group(3)), m.group(4), tgt)
                        if fn_of(tgt) == f:
                            line = pre + ("if (__builtin_expect(JIT_CALLED(c), 0) && jit_called(c, gen)) goto X%d; "
                                          % tgt if check else "") + "goto L%d;" % tgt + post
                        else:
                            # the entry in the other function tests the called flag
                            cross[fn_of(tgt)].add(tgt)
                            saves = " ".join("c->jit_xs.%s[%d] = %s;" % ("f" if fl else "v", slot, var)
                                             for var, slot, fl in self.xs_vars(self.pos_of[tgt]))
                            line = pre + "{ %s jit_hop_fn = %d; jit_hop_entry = %d; %s }" % (
                                saves, fn_of(tgt), tgt, self.leave()) + post
                    body.append(line)
            cold = [mark_re.sub(self.resolve_mark, line) for l in labs for line in self.cold_of[l]]
            out.append((labs, body, cold))
        sources = []
        clean_labels = set(self.clean_entries.values())
        for f, (labs, body, cold) in enumerate(out):
            head = ["void jit_fn%d(c66x_core *c, uint64_t end, unsigned entry, uint64_t gen)" % f, "{",
                    "    uint64_t cyc = c->cycle;"]
            for i in range(32):
                head.append("    uint32_t r%d = 0; uint8_t rf%d = 0;" % (i, i))
            for i in range(16):
                head.append("    uint32_t m%d = 0; uint8_t mf%d = 0;" % (i, i))
            for i in range(8):
                head.append("    uint32_t bt%d = 0; uint8_t bf%d = 0;" % (i, i))
            head.append("    switch (entry) {")
            # The called flag is tested where a state is entered from outside
            # this function: jit_run sets it, and a hop may follow a call.
            called = "if (__builtin_expect(JIT_CALLED(c), 0) && jit_called(c, gen)) goto X%d; "
            for l in labs:
                if l in self.entry_labels:
                    head.append("    case %d: goto L%d;" % (l, l))
                elif l in clean_labels:
                    head.append("    case %d: %sgoto L%d;" % (l, called % l, l))
                elif l in cross[f]:
                    loads = " ".join("%s = c->jit_xs.%s[%d];" % (var, "f" if fl else "v", slot)
                                     for var, slot, fl in self.xs_vars(self.pos_of[l]))
                    head.append("    case %d: %s if (__builtin_expect(!(jit_vf%d.core == c && jit_vf%d.gen == "
                                "c->code_gen + 1), 0) && !jit_verify_fn%d(c)) goto X%d; %sgoto L%d;"
                                % (l, loads, f, f, f, l, called % l, l))
                if l in clean_labels and l not in self.entry_labels:
                    # jit_dispatch: entered from compiled code, so checked as a hop is
                    head.append("    case %du: if (__builtin_expect(!(jit_vf%d.core == c && jit_vf%d.gen == "
                                "c->code_gen + 1), 0) && !jit_verify_fn%d(c)) goto X%d; goto L%d;"
                                % (l | DISPATCHED, f, f, f, l, l))
            head.append("    default: return;")
            head.append("    }")
            deps = sorted(set().union(*(self.node_deps[l] for l in labs)))
            self.fn_deps.append(deps)
            blob = b"".join(self.dec.bytes32(d) or b"\0" * 32 for d in deps)
            pre = ["const uint32_t jit_da%d[] = { %s };" % (f, ", ".join(u32(d) for d in deps) or "0"),
                   "const uint8_t jit_db%d[] = { %s };" % (f, ", ".join(str(x) for x in blob) or "0"),
                   "c66x_jit_verified jit_vf%d;" % f,
                   "static int jit_verify_fn%d(c66x_core *c)" % f,
                   "{",
                   "    if (!JIT_API(c)->verify(c, jit_da%d, jit_db%d, %d)) return 0;" % (f, f, len(deps)),
                   "    jit_vf%d.core = c; jit_vf%d.gen = c->code_gen + 1;" % (f, f),
                   "    return 1;",
                   "}"]
            sources.append("\n".join(pre + head + body + cold + ["}"]))
        return sources, nfn


# --------------------------------------------------------------------------
# SPLOOP kernels
#
# spl_fast_cycles in steady state: each cycle commits, samples the SPLOOPW
# condition register, runs the loop buffer's instructions for its body offset
# (oldest iteration first), flushes its stores and, every ii cycles, passes a
# stage boundary. No stall and no interrupt test happen between boundaries. The
# state is keyed by the offset instead of a pc.

H_SPLOOPW = None   # filled from the profile's kind numbers at run time (see KernelGen.boundary)


def dispatch_table(mg):
    """jit_dispatch: the clean state at a pc, as an open-addressed table of
    (pc, function, entry), as jit_run enters a hop."""
    targets = [(pc, lab) for pc, lab in sorted(mg.clean_entries.items()) if lab not in mg.entry_labels]
    size = 1
    while size < 2 * len(targets):
        size *= 2
    slots = [None] * size
    for pc, lab in targets:
        s = ((pc >> 2) * 2654435761) % (1 << 32) % size
        while slots[s] is not None:
            s = (s + 1) % size
        slots[s] = (pc, lab // mg.fn_nodes, lab | DISPATCHED)
    rows = ["    { %s, %d, %du }," % (u32(t[0]), t[1], t[2]) if t else "    { 0xffffffffu, 0, 0 }," for t in slots]
    return DISPATCH % ("\n".join(rows), size - 1)


def kernel_compilable(dec, k):
    if k.dynlen > 48 or k.ii == 0 or len(k.body) != k.dynlen:
        return "shape"
    for part in k.body:
        for addr in part:
            ins = dec.insn(addr)
            if ins is None:
                return "undecodable"
            if ins.fop in ("branch", "callp") or ins.name in NO_CAPTURE:
                return "control flow in the body"
            if native(ins):
                continue
            sh = dec.shape(addr)
            if sh is None or sh[0] != 0 or sh[1] > CAP_MAX or writes_rounding(dec, addr):
                return "handler %s" % ins.name
    return None


class KernelGen(RegionGen):
    """The steady kernel, or (drain=True) the cycles after the last iteration
    started, while program-memory fetch is still off: iteration k's stage j runs
    only while k <= last_iter, so the instruction list of a drain cycle depends on
    the body offset and on how many stages have drained. State d counts those:
    d = (cycle - t0) / ii - last_iter, from 1 to nstage - 1."""

    def __init__(self, dec, k, max_nodes, uid, sites, kind_w, drain=False):
        RegionGen.__init__(self, dec, k.addr, max_nodes, uid, sites)
        self.k = k
        self.kernel = True
        self.drain = drain
        self.kind_w = kind_w      # the handler number of SPLOOPW
        self.name = ("drain_%08x_%d" if drain else "kernel_%08x_%d") % (k.addr, uid)
        self.lists = []
        nstage = (k.dynlen + k.ii - 1) // k.ii
        self.nstage = nstage
        for d in range(1, nstage) if drain else [0]:
            for o in range(k.ii):
                lst = []
                if k.dynlen <= k.ii:
                    if not drain and o < k.dynlen:
                        lst = list(k.body[o])
                else:
                    for j in range(nstage - 1, d - 1, -1):
                        bo = o + j * k.ii
                        if bo < k.dynlen:
                            lst.extend(k.body[bo])
                self.lists.append([dec.insn(a) for a in lst])

    def transition(self, st, ind="    "):
        key = st.key()
        if key not in self.labels:
            if len(self.labels) >= self.max_nodes:
                self.materialize(st, "0", ind, EXIT_NODES)
                return
            self.labels[key] = len(self.labels)
            pos = self.positional(st)
            self.maxv["r"] = max(self.maxv["r"], len(pos.ring))
            self.maxv["m"] = max(self.maxv["m"], len(pos.imm))
            self.maxv["b"] = max(self.maxv["b"], len(pos.queue))
            self.work.append((self.labels[key], pos))
        self.moves(st, ind)
        self.emit(ind + "goto L%d;" % self.labels[key])

    def commit(self, label, st, known):
        """The top of a cycle: may it still run, then the writes that land in it."""
        e = self.emit
        e("    if (__builtin_expect(c->cycle >= end, 0)) { c->jit_exit[%d]++; goto X%d; }" % (EXIT_BUDGET, label))
        e("    if (__builtin_expect(c->code_gen != gen, 0)) { c->jit_exit[%d]++; goto X%d; }" % (EXIT_GEN, label))
        if st.pre:
            e("    c66x_jit_pre_commit(c);")
            known = {}
        for w in [w for w in st.ring if w["land"] == 0] + st.imm:
            if w["kind"] == WK_REG:
                e("    " + guarded(w["flag"], "c->reg[%d] = %s;" % (w["idx"], w["val"])))
                known.pop(w["idx"], None)
                if w["const"] is not None and not w["flag"]:
                    known[w["idx"]] = (w["const"], 0)
            else:
                e("    " + guarded(w["flag"], "JIT_API(c)->ctrl_write(c, %d, %s);" % (w["idx"], w["val"])))
        return known

    def committed(self, label, st):
        """The way out behind a cycle's commit, for the core to run the cycle itself."""
        self.emit("P%d: ;" % label)
        bits = [("(%s ? %s : 0)" % (w["flag"], "0x%xull" % (1 << w["idx"])) if w["flag"] else "0x%xull" % (1 << w["idx"]))
                for w in st.imm if w["kind"] == WK_REG]
        self.emit("    c->wmask = %s; c->jit_committed = 1;" % (" | ".join(bits) if bits else "0"))
        self.put_back(st, "0", "    ", ring_after_commit=True)
        self.emit("    return;")

    def issue(self, st, buf, pm, ring, queue, known):
        """The loop buffer's instructions and the packet beside them: the cycle's new writes."""
        e = self.emit
        new_ring, new_imm = [], []
        dummy = Rec()
        dummy.next = 0
        pm_ins = [ins for ins in (pm.insns if pm else []) if ins.name not in LOOP_SKIP and ins.name != "spmaskr"]
        order, first_store = run_order([(ins, dummy) for ins in buf] + [(ins, pm) for ins in pm_ins])
        if st.mcnop:
            e("    c->mcnop = %d;" % (st.mcnop - 1))
        if pm is not None:
            e("    c->exec_pc = %s; c->pc = %s;" % (u32(pm.pc), u32(pm.next)))
        self.cur_ring, self.cur_pre = ring, st.pre
        for ins, owner in order:
            if ins is first_store:
                e("    c->store_now = 1;")
            self.deps.add(ins.addr & ~31)
            self.insn(ins, owner, new_ring, new_imm, queue, known)
        if pm is not None:
            for ins in pm.insns:
                self.deps.add(ins.addr & ~31)
        if first_store is not None:
            e("    c->store_now = 0;")
        e("    if (c->npst) JIT_API(c)->flush_stores(c);")
        if pm is not None:
            e("    c->branch_block = %s;" % ("5" if pm.branched else "c->branch_block ? c->branch_block - 1 : 0"))
            if pm.xnops:
                e("    if (c->mcnop < %d) c->mcnop = %d;" % (pm.xnops, pm.xnops))
        return new_ring, new_imm

    def cycle(self, label, st, root=False):
        e = self.emit
        k = self.k
        off = st.pc
        e("L%d: ; /* offset %d pre %d r%d m%d */" % (label, off, st.pre, len(st.ring), len(st.imm)))
        known = dict(st.known)
        if not root:
            known = self.commit(label, st, known)
        ring = [dict(w) for w in st.ring if (root or w["land"] > 0)]
        if k.creg >= 0:
            e("    c->cond_hist[c->cycle & 7] = c->reg[%d];" % k.creg)
        new_ring, new_imm = [], []
        lst = self.lists[off]
        nnat = sum(1 for ins in lst if native(ins))
        if nnat:
            e("    c->st.insns += %d;" % nnat)
        dummy = Rec()
        dummy.next = 0
        order, first_store = run_order([(ins, dummy) for ins in lst])
        self.cur_ring, self.cur_pre = ring, st.pre
        for ins, _ in order:
            if ins is first_store:
                e("    c->store_now = 1;")
            self.deps.add(ins.addr & ~31)
            self.insn(ins, dummy, new_ring, new_imm, [], known)
        if first_store is not None:
            e("    c->store_now = 0;")
        e("    if (c->npst) JIT_API(c)->flush_stores(c);")
        for w in ring:
            w["land"] -= 1
        ring = ring + new_ring
        if self.drain:
            # the lists run offset-major, so the next cycle -- next offset, and
            # the next d when the offset wraps -- is always the next list
            nxt_id = off + 1
            nxt = State(nxt_id, 0, [], ring, new_imm, max(st.pre - 1, 0), self.trim(known))
            # every cycle of a terminated loop ends in the interpreter's
            # spl_end_cycle, which is where the loop goes inactive
            e("    JIT_API(c)->spl_end_cycle(c);")
            e("    c->cycle++;")
            e("    if (__builtin_expect(!c->spl.active, 0)) {")
            self.count("        ", EXIT_STUB, (k.addr, "drain ends"))
            self.put_back(nxt, "0", "        ")
            e("        return;")
            e("    }")
            if nxt_id >= len(self.lists):
                self.count("    ", EXIT_STUB, (k.addr, "drain runs out"))
                self.put_back(nxt, "0", "    ")
                e("    return;")
            else:
                self.transition(nxt)
            if not root:
                hot, self.body = self.body, self.cold
                self.emit("X%d: ;" % label)
                self.put_back(st, "0", "    ")
                self.emit("    return;")
                self.body = hot
            return
        nxt = State((off + 1) % k.ii, 0, [], ring, new_imm, max(st.pre - 1, 0), self.trim(known))
        if off == k.ii - 1:
            if k.kind == self.kind_w:
                fast = "((c->cond_hist[(c->cycle - 3) & 7] == 0) == %d)" % k.cz
                step = ""
            else:
                fast = "c->cr[CR_ILC] != 0"
                step = "c->cr[CR_ILC]--; "
            e("    if (__builtin_expect(%s && !(irq_possible(c) && pending_interrupt(c)), 1)) {" % fast)
            e("        %sc->spl.last_iter = (int)((c->cycle - c->spl.t0 + 1) / %d);" % (step, k.ii))
            e("    } else {")
            e("        JIT_API(c)->spl_end_cycle(c);")
            self.reloads(nxt)
            e("        if (!c->spl.active || c->spl.terminated || c->spl.abrupt) {")
            e("            c->cycle++;")
            self.count("            ", EXIT_STUB, (k.addr, "kernel ends"))
            self.put_back(nxt, "0", "            ")
            e("            return;")
            e("        }")
            e("    }")
        e("    c->cycle++;")
        self.transition(nxt)
        if not root:
            hot, self.body = self.body, self.cold
            self.emit("X%d: ;" % label)
            self.put_back(st, "0", "    ")
            self.emit("    return;")
            self.body = hot

    def reloads(self, nxt):
        """Code for a kernel's end that is not the loop's (NestGen)."""

    def generate(self):
        k = self.k
        entries = []
        for off in range(len(self.lists)):
            st = State(off, 0, [], [], [], PRE_CYCLES, {})
            self.labels[st.key()] = len(self.labels)
            entries.append(self.labels[st.key()])
            self.work.append((self.labels[st.key()], st))
        entry_set = set(entries)
        done = set()
        while self.work:
            label, st = self.work.pop()
            if label in done:
                continue
            done.add(label)
            if label in entry_set:
                # entered after this cycle's commit
                self.body.append("E%d: ;" % label)
                self.cycle(label, st, root=True)
            else:
                self.cycle(label, st)
        decl = ["static void %s_run(c66x_core *c, uint64_t end)" % self.name, "{"]
        decl.append("    uint64_t gen = c->code_gen;")
        self.declare(decl)
        if self.drain:
            decl.append("    unsigned d_ = (unsigned)((c->cycle - c->spl.t0) / %d - (uint64_t)c->spl.last_iter);" % k.ii)
            decl.append("    if (d_ < 1 || d_ > %d) return;" % (self.nstage - 1))
            decl.append("    switch ((unsigned)((c->cycle - c->spl.t0) %% %d) + %d * (d_ - 1)) {" % (k.ii, k.ii))
        else:
            decl.append("    switch ((unsigned)((c->cycle - c->spl.t0) %% %d)) {" % k.ii)
        for off, label in enumerate(entries):
            decl.append("    case %d: goto E%d;" % (off, label))
        decl.append("    }")
        return "\n".join(decl + self.body + self.cold + ["}", self.entry_point()]), len(self.labels)


class NestGen(KernelGen):
    """A nested loop's kernel, and from its end through the outer code and the
    reload back into it (SPRUFE8 7.9.6): with a short inner loop most of its time
    is there. State pc is the kernel's offset, or a tuple:
      ("E", n, on, pc)          n cycles after the last iteration started; fetch
                                is on from n = on, at pc
      ("R", r, n0, held, pc)    r cycles into the reloaded body, the invocation
                                before it draining at n = r + n0; held: the outer
                                loop's branch has landed and fetch is off
    c->spl and c->rl are kept as the interpreter keeps them, so any cycle can go
    back to it, and does where the code is not the shape above: the last pass of
    the outer loop, a count that runs out before every stage has started."""

    def __init__(self, dec, k, max_nodes, uid, sites, kind_w, kind_sploop):
        KernelGen.__init__(self, dec, k, max_nodes, uid, sites, kind_w)
        self.kind_sploop = kind_sploop
        self.outer = {}
        self.why = self.plan()

    def plan(self):
        dec, k = self.dec, self.k
        if k.creg < 0 or k.kind == self.kind_w:
            return "not a nested loop"
        if k.dynlen <= k.ii:
            return "one stage"
        pk0 = dec.packet(k.addr)
        if pk0 is None or pk0.pc != k.addr:
            return "sploop packet"
        why, rows, body, self.fd, _, self.post_pc = loading(dec, pk0, k.ii)
        if why:
            return why
        if [list(b) for b in body] != [list(b) for b in k.body]:
            return "body differs from the recorded one"
        # the delay and where fetch goes on are read from the loading packets
        self.deps |= {ins.addr & ~31 for row in rows if row["pm"] for ins in row["pm"].insns}
        return None

    def reloads(self, nxt):
        # c->pc is a branch's target after the first reload, not always the code behind the loop
        self.emit("        if (c->spl.loading == SPL_EPILOG && c->rl.wait && c->pc == %s) {" % u32(self.post_pc))
        self.emit("            c->cycle++;")
        self.transition(State(("E", 0, self.fd, self.post_pc), 0, [], [dict(w) for w in nxt.ring], nxt.imm, nxt.pre,
                              nxt.known), "            ")
        self.emit("        }")

    def packet(self, st):
        """(the packet the outer code issues in this state or None, why it cannot run compiled or None)"""
        if st.mcnop or (st.pc[0] == "E" and st.pc[1] < st.pc[2]) or (st.pc[0] == "R" and (st.pc[3] or st.pc[1] >= self.k.dynlen)):
            return None, None
        pc = st.pc[-1]
        if pc not in self.outer:
            self.outer[pc] = self.outer_packet(pc)
        return self.outer[pc]

    def outer_packet(self, pc):
        pm = fetched(self.dec, pc) if pc != self.dec.idle_head else None
        if pm is None:
            return None, "outer packet"
        names = {ins.name for ins in pm.insns}
        for ins in pm.insns:
            if ins.name == "spmaskr" or (ins.fop == "branch" and ins.ops[0].kind != OPK_REG):
                continue
            why = "nested sploop" if ins.name in LOOP_SKIP - {"spmask"} else loop_insn_ok(self.dec, ins)
            if why:
                return None, "outer packet: " + why
        if "spmaskr" in names and "mvc" in names:
            return None, "outer packet: mvc beside spmaskr"      # it may read the count the reload sets
        return pm, None

    def buffered(self, st, mask):
        """What the loop buffer issues, as spl_nested_insns has it: the oldest iteration first."""
        ii, dynlen = self.k.ii, self.k.dynlen
        n = st.pc[1] if st.pc[0] == "E" else st.pc[1] + st.pc[2]
        at = [o for o in range(n + ii * self.nstage, n, -ii) if o < dynlen]
        if st.pc[0] == "R":
            r = st.pc[1]
            at += [r - i * ii for i in range(r // ii + 1) if r - i * ii < dynlen]
        insns = [self.dec.insn(a) for o in at for a in self.k.body[o]]
        return [ins for ins in insns if ins.unit < 0 or not (mask >> ins.unit) & 1]

    def put_back(self, st, pc_expr, ind, ring_after_commit=False):
        if isinstance(st.pc, tuple):
            self.emit(ind + "c->mcnop = %d;" % st.mcnop)
        KernelGen.put_back(self, st, pc_expr, ind, ring_after_commit)

    def transition(self, st, ind="    "):
        if isinstance(st.pc, tuple):
            why = self.packet(st)[1]
            if st.queue and st.queue[0]["rem"] <= 1 and (st.pc[0] == "E" or st.pc[1] + 1 >= self.k.dynlen):
                why = "a branch out of the loop"
            if why:
                self.count(ind, EXIT_STUB, (self.k.addr, why))
                self.put_back(st, "0", ind)
                self.emit(ind + "return;")
                return
        KernelGen.transition(self, st, ind)

    def cycle(self, label, st, root=False):
        if not isinstance(st.pc, tuple):
            KernelGen.cycle(self, label, st, root)
            return
        e = self.emit
        k = self.k
        ii, reloading, at = k.ii, st.pc[0] == "R", st.pc[1]
        pm = self.packet(st)[0]
        reload = pm is not None and not reloading and any(ins.name == "spmaskr" for ins in pm.insns)
        boundary = reloading and (at + 1) % ii == 0
        e("L%d: ; /* %s mcnop %d pre %d q%d r%d m%d */" % (label, " ".join(str(x) for x in st.pc[:-1]), st.mcnop, st.pre,
                                                         len(st.queue), len(st.ring), len(st.imm)))
        known = self.commit(label, st, dict(st.known))
        ring = [dict(w) for w in st.ring if w["land"] > 0]
        hits = [w for w in st.imm if pm is not None and w["kind"] == WK_REG and (pm.xmask >> w["idx"]) & 1]
        # a stall cycle issues nothing and skips the end of the loop's cycle too
        stalls_out = hits and reloading and (boundary or at + 1 >= k.dynlen)
        tests = []
        if stalls_out:
            tests += [w["flag"] or "1" for w in hits]
        if reload:
            tests.append("c->cr[CR_RILC] == 0")
        if boundary:
            tests.append("c->cr[CR_ILC] == 0")
            if at >= k.dynlen:
                tests.append("(irq_possible(c) && pending_interrupt(c))")
        if tests:
            e("    if (__builtin_expect(%s, 0)) { c->jit_exit[%d]++; goto P%d; }" % (" || ".join(tests), EXIT_STUB, label))
        e("    c->cond_hist[c->cycle & 7] = c->reg[%d];" % k.creg)
        always = any(not w["flag"] for w in hits)
        if hits and not stalls_out:
            e("    if (%s) {" % ("1" if always else " || ".join(w["flag"] for w in hits)))
            e("        c->st.stalls++; c->wq_base--; c->cycle++;")
            self.transition(State((st.pc[0], at + 1) + st.pc[2:], 0, [dict(q) for q in st.queue], [dict(w) for w in ring],
                                  [], st.pre, self.trim(known)), "        ")
            e("    }")
        if not always:
            self.go_on(st, pm, reload, boundary, ring, known)
        hot, self.body = self.body, self.cold
        self.emit("X%d: ;" % label)
        self.put_back(st, "0", "    ")
        self.emit("    return;")
        if tests:
            self.committed(label, st)
        self.body = hot

    def go_on(self, st, pm, reload, boundary, ring, known):
        """The rest of a cycle that does not stall."""
        e = self.emit
        k = self.k
        reloading, at, pc = st.pc[0] == "R", st.pc[1], st.pc[-1]
        mask = 0
        for ins in pm.insns if pm else []:
            if ins.name in ("spmask", "spmaskr") and ins.ops:
                mask |= ins.ops[0].val
        queue = [dict(q) for q in st.queue]
        new_ring, new_imm = self.issue(st, self.buffered(st, mask), pm, ring, queue, known)
        mcnop = max(st.mcnop - 1, 0)
        if pm is not None:
            pc, mcnop = pm.next, pm.xnops
        if reload:
            e("    c->rl = (spl_reload){ .old_last = c->spl.last_iter, .old_t0 = c->spl.t0 };")
            e("    c->spl.t0 = c->spl.drain_start = c->cycle + 1; c->spl.loading = SPL_RELOADING; c->spl.kind = %d;"
              % self.kind_sploop)
            e("    c->spl.terminated = 0; c->spl.last_iter = 0; c->cr[CR_ILC] = c->cr[CR_RILC] - 1;")
            to = ("R", 0, at + 1, False, pc)
        elif not reloading:
            on = st.pc[2]
            if at + 1 >= k.dynlen - k.ii and on > at + 1:
                on = at + 1                 # fetch does not wait out a delay longer than the epilog
                e("    c->spl.drain_start = c->cycle + 1 - c->spl.fetch_delay;")
            to = ("E", at + 1, on, pc)
        else:
            if boundary:
                e("    c->cr[CR_ILC]--; c->spl.last_iter = %d;" % ((at + 1) // k.ii))
            if at + 1 == k.dynlen:
                e("    c->spl.resumed = 0; c->spl.loading = SPL_LOADED;")
            to = ("R", at + 1) + st.pc[2:-1] + (pc,)
        for w in ring:
            w["land"] -= 1
        ring = ring + new_ring
        for q in queue:
            q["rem"] -= 1
        pre, known = max(st.pre - 1, 0), self.trim(known)

        def on_to(to, mcnop, queue, ind):
            e(ind + "c->cycle++;")
            if to[0] == "R" and to[1] == self.nstage * k.ii and not mcnop and not queue:
                to = 0                      # every stage runs: the kernel again
            elif to[0] == "R" and to[1] >= self.nstage * k.ii:
                nxt = State(to, mcnop, queue, ring, new_imm, pre, known)
                self.count(ind, EXIT_STUB, (k.addr, "reload into the kernel"))
                self.put_back(nxt, "0", ind)
                e(ind + "return;")
                return
            self.transition(State(to, mcnop, queue, [dict(w) for w in ring], new_imm, pre, dict(known)), ind)

        if not queue or queue[0]["rem"] > 0:
            on_to(to, mcnop, queue, "    ")
            return
        # the outer loop's branch lands: the loop waits at its target with fetch off
        q0, rest = queue[0], queue[1:]
        ind = "    "
        if q0["flag"]:
            e("    if (%s) {" % q0["flag"])
            ind = "        "
        e(ind + "c->pc = %s; c->mcnop = 0; c->spl.loading = SPL_RELOADING_HELD; c->branch_block = 0;" % u32(q0["tconst"]))
        on_to(to[:3] + (True, 0), 0, rest, ind)
        if q0["flag"]:
            e("    }")
            on_to(to, mcnop, rest, "    ")


# --------------------------------------------------------------------------
# whole SPLOOP invocations (c16, ABI 11)
#
# A short hot loop spends ~40% of every call outside the steady state a kernel
# serves: the loading cycles run in the general loop, the ramp and the drain in
# spl_fast_cycles' generic path. A loop function runs the whole invocation from
# the SPLOOP execute packet: cycle -1 is that packet (spl_start), cycles 0.. load
# the body (the program-memory packet plus the buffered iterations, as the
# general loop runs them), the ramp follows until every stage is running, then
# the steady kernel with the ILC test at each stage boundary, then the drain
# until program fetch comes back. c->spl is kept as the interpreter keeps it, so
# the function can hand over at the top of any cycle: an ILC reaching zero before
# the steady state, an interrupt at a stage boundary, a possible stall.
#
# State pc is a tuple: ("L", r) loading/ramp cycle r, ("S", o) steady offset o,
# ("D", j) drain/refill cycle j after the last iteration started.

PM_REFILL = 6          # c66x_core_int.h
# SPKERNELR and SPMASKR belong to a nested loop's reload, which NestGen or the
# interpreter runs: not skipped, a loop with one in its body is refused as control flow.
LOOP_SKIP = {"sploop", "sploopd", "sploopw", "spkernel", "spmask"}


def loop_insn_ok(dec, ins):
    """Why an instruction of the loop's program-memory packets cannot run compiled, or None."""
    if ins.name in LOOP_SKIP or ins.fop == "nop":
        return None
    if ins.fop in ("branch", "callp") or ins.isbranch or ins.name in NO_CAPTURE:
        return "control flow %s" % ins.name
    if native(ins):
        return None
    sh = dec.shape(ins.addr)
    if sh is None or sh[0] != 0 or sh[1] > CAP_MAX or writes_rounding(dec, ins.addr):
        return "handler %s" % ins.name
    return None


def fetched(dec, pc):
    """The packet program memory issues at pc, or None."""
    pm = dec.packet(pc)
    if pm is None or pm.cacheable:
        return pm
    # a packet across two fetch packets is never cached, so the description
    # leaves its shape out: the general loop derives the stall mask and NOP
    # cycles from the instructions
    pm.xnops = max([ins.xnops for ins in pm.insns] or [0])
    pm.branched = any(ins.isbranch for ins in pm.insns)
    pm.xmask = 0
    for ins in pm.insns:
        for op in ins.ops:
            if op.xpath and op.rw != 2:
                pm.xmask |= 1 << op.reg
                if op.kind == OPK_PAIR:
                    pm.xmask |= 1 << op.reg_hi
    return pm


def loading(dec, pk0, ii):
    """The loading of the loop behind the SPLOOP packet pk0, cycle by cycle, as
    (why not, cycles, body, fetch delay, NOP cycles left, next pc)."""
    mc, pc, fd = pk0.xnops, pk0.next, 0
    rows, body, kernel = [], [], False
    while not kernel:
        if len(rows) >= 48:
            return "no spkernel", None, None, 0, 0, 0
        row = {"pm": None, "mc": mc, "pc": pc, "mask": 0}
        rec = []
        if mc > 0:
            mc -= 1
        else:
            pm = row["pm"] = fetched(dec, pc)
            if pm is None:
                return "loading packet 0x%08x" % pc, None, None, 0, 0, 0
            for ins in pm.insns:
                why = loop_insn_ok(dec, ins)
                if why:
                    return "loading packet 0x%08x: %s" % (pc, why), None, None, 0, 0, 0
                if ins.name == "spmask" and ins.ops:
                    row["mask"] |= ins.ops[0].val
            for ins in pm.insns:
                if ins.name == "spkernel":
                    kernel = True
                    if len(ins.ops) >= 2:
                        fd = ins.ops[0].val * ii + ins.ops[1].val
                elif (ins.name not in ("spmask", "bnop", "nop") and len(rec) < 8
                      and not (ins.unit >= 0 and (row["mask"] >> ins.unit) & 1)):
                    rec.append(ins.addr)
            pc, mc = pm.next, pm.xnops
        rows.append(row)
        body.append(rec)
    return None, rows, body, fd, mc, pc


def short_loop(dec, pc, runs):
    """A loop the profile has no kernel of: its runs end before every stage has
    started, so its description comes from the code. None where that says no."""
    pk0 = dec.packet(pc)
    if pk0 is None or not pk0.insns or pk0.insns[0].name not in ("sploop", "sploopd"):
        return None
    head = pk0.insns[0]
    k = Rec()
    k.addr, k.kind, k.ii, k.creg, k.cz = pc, head.handler, head.ops[0].val, head.cond_reg, head.cond_z
    why, _, k.body, _, _, _ = loading(dec, pk0, k.ii)
    if why:
        return None
    k.dynlen, k.cycles, k.short = len(k.body), runs * len(k.body), True
    return k


class LoopGen(KernelGen):
    def __init__(self, dec, k, max_nodes, uid, sites, kind_w, kind_sploop, overlap=False):
        KernelGen.__init__(self, dec, k, max_nodes, uid, sites, kind_w)
        self.name = "loop_%08x_%d" % (k.addr, uid)
        self.kind_sploop = kind_sploop
        self.overlap = overlap
        self.steady = self.lists              # KernelGen's d = 0 lists, by offset
        self.why = None
        self.plan()

    def reject(self, why):
        if self.why is None:
            self.why = why

    def after_loop(self, pc):
        """The packet at pc where the drain can run it beside the last iterations, or None."""
        pm = fetched(self.dec, pc) if pc != self.dec.idle_head else None
        if pm is None or any(ins.name in LOOP_SKIP or loop_insn_ok(self.dec, ins) for ins in pm.insns):
            return None
        return pm

    def plan(self):
        """Simulate the invocation's static part as the interpreter runs it."""
        dec, k = self.dec, self.k
        ii, nstage = k.ii, self.nstage
        if k.creg >= 0:
            return self.reject("conditional loop")
        if k.kind == self.kind_w:
            return self.reject("sploopw")
        if k.dynlen <= ii:
            return self.reject("one stage")
        pk0 = dec.packet(k.addr)
        if pk0 is None or pk0.pc != k.addr or not pk0.cacheable:
            return self.reject("sploop packet")
        for ins in pk0.insns:
            why = loop_insn_ok(dec, ins)
            if why:
                return self.reject("sploop packet: " + why)
        self.pk0 = pk0
        why, rows, body, fd, mc, pc = loading(dec, pk0, ii)
        if why:
            return self.reject(why)
        dynlen = len(body)
        if dynlen != k.dynlen or [list(b) for b in body] != [list(b) for b in k.body]:
            return self.reject("body differs from the recorded one")
        self.rows, self.body_addrs, self.fd, self.post_pc = rows, body, fd, pc
        cycles = [{"pm": row["pm"], "buf": self.issued(r, r // ii), "mc": row["mc"], "pc": row["pc"]}
                  for r, row in enumerate(rows)]
        # the ramp: loading done, not every stage running yet. A SPLOOPD's first
        # three cycles' stage boundaries skip the ILC test (early3), so a loop
        # whose steady state would start sooner keeps static cycles until then.
        lend = nstage * ii
        while k.kind != self.kind_sploop and lend < 3:
            lend += ii
        for r in range(dynlen, lend):
            top_mc = mc
            if mc > 0:
                mc -= 1
            cycles.append({"pm": None, "buf": self.issued(r, r // ii), "mc": top_mc, "pc": pc})
        if mc:
            return self.reject("nop cycles into the steady state")
        self.cycles = cycles
        self.epilog = k.dynlen - ii
        delay = min(fd, self.epilog)
        # Drain cycle at which program fetch is back. The SPKERNEL fetch delay only
        # holds while the loop is active, and the loop goes idle at the end of the
        # epilog, so a delay longer than the epilog (the C674x image's SPKERNEL 16,0
        # on a two-stage loop) ends there, plus the refill (spl_pm_enabled).
        self.je = delay + PM_REFILL
        self.delay = delay
        # The iterations that started last are m = nstage - 1 counted from the ramp's
        # first cycle; any later end issues the same.
        self.drain = self.ending(nstage * ii, nstage - 1, self.je + nstage * ii, 0, pc)
        self.ends = [self.drain]
        if k.short:
            self.early = {}
            for m in range(lend // ii):
                r = (m + 1) * ii
                resume = r + delay + (PM_REFILL if r >= dynlen and r + delay > dynlen else 0)
                top = cycles[r] if r < len(cycles) else {"mc": 0, "pc": pc}
                self.early[m] = self.ending(r, m, resume, top["mc"], top["pc"])
            self.ends += self.early.values()

    def issued(self, r, last):
        """What the loop buffer issues at cycle r when iteration last was the last to start, the oldest first."""
        mask = self.rows[r]["mask"] if r < len(self.rows) else 0
        out = []
        for kk in range(1, min(r // self.k.ii, last) + 1):
            if r - kk * self.k.ii < len(self.body_addrs):
                for a in self.body_addrs[r - kk * self.k.ii]:
                    ins = self.dec.insn(a)
                    if not (ins.unit >= 0 and (mask >> ins.unit) & 1):
                        out.append(ins)
        return out

    def ending(self, r, last, resume, mc, pc):
        """The cycles from r on, after iteration last was the last to start: the
        rest of the loading, the iterations running out, and program fetch from
        cycle resume on. With overlap the packets after the loop that issue beside
        its last iterations are compiled too, up to one that has to run on its own."""
        dynlen = len(self.rows)
        end = last * self.k.ii + dynlen
        out = Rec()
        out.cycles = []
        while r < resume or (self.overlap and r < end):
            top_mc, top_pc, pm = mc, pc, None
            if mc > 0:
                mc -= 1
            elif r < dynlen or r >= resume:
                pm = self.rows[r]["pm"] if r < dynlen else self.after_loop(pc)
                if pm is None:
                    break
                pc, mc = pm.next, pm.xnops
            out.cycles.append({"pm": pm, "buf": self.issued(r, last), "mc": top_mc, "pc": top_pc,
                               "loaded": r == dynlen - 1, "done": r + 1 == end})
            r += 1
        out.pc, out.mc = pc, mc
        return out

    def put_back(self, st, pc_expr, ind, ring_after_commit=False):
        self.emit(ind + "c->mcnop = %d;" % st.mcnop)
        RegionGen.put_back(self, st, pc_expr, ind, ring_after_commit)

    def exit_now(self, st, why, site, ind="    "):
        self.count(ind, why, site)
        self.put_back(st, "0", ind)
        self.emit(ind + "return;")

    def follow(self, phase, idx, ring, imm, pre, known, ind):
        """On to cycle idx of a way the loop ends, or back to the core behind its last."""
        way = self.drain if phase == "D" else self.early[phase]
        if idx < len(way.cycles):
            self.transition(State((phase, idx), way.cycles[idx]["mc"], [], ring, imm, pre, known), ind)
        else:
            self.exit_now(State((phase, idx), way.mc, [], ring, imm, pre, known), EXIT_STUB,
                          (self.k.addr, "loop hands back"), ind)

    def cycle(self, label, st, root=False):
        e = self.emit
        k = self.k
        ii = k.ii
        phase, idx = st.pc
        e("L%d: ; /* %s %d mcnop %d pre %d r%d m%d */" % (label, phase, idx, st.mcnop, st.pre, len(st.ring), len(st.imm)))
        known = dict(st.known)
        post_used = False
        if phase == "L":
            c = self.cycles[idx]
            pm, buf = c["pm"], c["buf"]
        elif phase == "S":
            pm, buf = None, self.steady[idx]
        else:
            way = self.drain if phase == "D" else self.early[phase]
            c = way.cycles[idx]
            pm, buf = c["pm"], c["buf"]
        boundary = (phase == "L" and (idx + 1) % ii == 0) or (phase == "S" and idx == ii - 1)
        early3 = phase == "L" and k.kind != self.kind_sploop and idx + 1 <= 3
        if not root:
            known = self.commit(label, st, known)
            tests = []
            if pm is not None:
                hits = [w for w in st.imm if w["kind"] == WK_REG and (pm.xmask >> w["idx"]) & 1]
                if any(not w["flag"] for w in hits):
                    tests.append("1")
                tests += [w["flag"] for w in hits if w["flag"]]
            if boundary and phase == "L" and not early3 and not k.short:
                tests.append("c->cr[CR_ILC] == 0")        # ends before the steady state
            if boundary and (phase == "S" or idx >= k.dynlen - 1):
                tests.append("(irq_possible(c) && pending_interrupt(c))")   # may drain for an interrupt
            if tests:
                e("    if (__builtin_expect(%s, 0)) { c->jit_exit[%d]++; goto P%d; }"
                  % (" || ".join(tests), EXIT_STUB, label))
                post_used = True
            if phase == "S" and ii == 1 and buf and not st.pre and all(w["land"] == 0 for w in st.ring):
                # a one-cycle kernel of stores alone: each cycle is an iteration
                stores = [fill_store(ins) for ins in buf]
                if all(stores) and fill_ok(stores):
                    self.emit_fill([], "c->cr[CR_ILC]", stores, known,
                                   " c->spl.last_iter = (int)(c->cycle - c->spl.t0);")
        ring = [dict(w) for w in st.ring if (root or w["land"] > 0)]
        new_ring, new_imm = self.issue(st, buf, pm, ring, [], known)
        for w in ring:
            w["land"] -= 1
        ring = ring + new_ring
        pre = max(st.pre - 1, 0)
        kn = self.trim(known)
        if phase == "L":
            if idx == k.dynlen - 1:
                e("    c->spl.loading = 0; c->spl.dynlen = %d; c->spl.fetch_delay = %d; c->spl.kernel_cycle = c->cycle;"
                  % (k.dynlen, self.fd))
            if boundary and k.short and not early3:
                m = idx // ii
                e("    if (c->cr[CR_ILC] == 0) {")
                e("        c->spl.terminated = 1; c->spl.drain_start = c->cycle + 1;")
                if idx + 1 >= k.dynlen and idx + 1 + self.delay > k.dynlen:     # fetch was off
                    e("        c->pm_resume_at = c->cycle + %d;" % (1 + self.delay + PM_REFILL))
                e("        c->cycle++;")
                self.follow(m, 0, ring, new_imm, pre, kn, "        ")
                e("    }")
            if boundary:
                e("    %sc->spl.last_iter = %d;" % ("" if early3 else "c->cr[CR_ILC]--; ", (idx + 1) // ii))
            e("    c->cycle++;")
            if idx + 1 < len(self.cycles):
                nc = self.cycles[idx + 1]
                self.transition(State(("L", idx + 1), nc["mc"], [], ring, new_imm, pre, kn))
            else:
                self.transition(State(("S", 0), 0, [], ring, new_imm, pre, kn))
        elif phase == "S":
            if idx == ii - 1:
                e("    if (__builtin_expect(c->cr[CR_ILC] != 0, 1)) {")
                e("        c->cr[CR_ILC]--; c->spl.last_iter = (int)((c->cycle - c->spl.t0 + 1) / %d);" % ii)
                e("        c->cycle++;")
                self.transition(State(("S", 0), 0, [], ring, new_imm, pre, kn), "        ")
                e("    } else {")
                e("        c->spl.terminated = 1; c->spl.drain_start = c->cycle + 1;")
                e("        { uint64_t en_ = c->spl.drain_start + %d; if (en_ > c->spl.kernel_cycle + 1) c->pm_resume_at = en_ + %d; }"
                  % (self.delay, PM_REFILL))
                e("        c->cycle++;")
                self.follow("D", 0, ring, new_imm, pre, kn, "        ")
                e("    }")
            else:
                e("    c->cycle++;")
                self.transition(State(("S", idx + 1), 0, [], ring, new_imm, pre, kn))
        else:
            if c["loaded"]:
                e("    c->spl.loading = 0; c->spl.dynlen = %d; c->spl.fetch_delay = %d; c->spl.kernel_cycle = c->cycle;"
                  % (k.dynlen, self.fd))
            if c["done"]:
                e("    c->spl.active = 0; c->cr[CR_TSR] &= ~TSR_SPLX;")
            e("    c->cycle++;")
            self.follow(phase, idx + 1, ring, new_imm, pre, kn, "    ")
        if not root:
            hot, self.body = self.body, self.cold
            self.emit("X%d: ;" % label)
            self.put_back(st, "0", "    ")
            self.emit("    return;")
            if post_used:
                self.committed(label, st)
            self.body = hot

    def root_cycle(self):
        """Cycle -1: the SPLOOP execute packet, entered after its commit."""
        e = self.emit
        k, pk0 = self.k, self.pk0
        e("    if (c->cr[CR_TSR] & TSR_SPLX) return;")
        if k.kind == self.kind_sploop:
            e("    if (c->cr[CR_ILC] == 0) return;           /* the interpreter's initial_term path */")
            e("    c->cr[CR_ILC]--;")
        e("    c->exec_pc = %s; c->pc = %s;" % (u32(pk0.pc), u32(pk0.next)))
        e("    {")
        e("        spl_state *s = &c->spl;")
        e("        s->active = 1; s->kind = %d; s->ii = %d; s->creg = -1; s->cz = %d; s->addr = %s;"
          % (k.kind, k.ii, k.cz, u32(k.addr)))
        e("        s->t0 = c->cycle + 1; s->loading = 1; s->dynlen = 0; s->fetch_delay = 0; s->last_iter = 0;")
        e("        s->terminated = 0; s->int_drain = 0; s->abrupt = 0; s->initial_term = 0; s->resumed = 0;")
        e("        s->drain_start = 0; s->kernel_cycle = 0; s->pos_cycle = 0; s->pos_t0 = 0; s->pos_k = 0;")
        e("        s->pos_off = 0; s->pos_ii = 0; s->steady_built = 0; s->kr_checked = 0; s->kregion = NULL;")
        for r, rec in enumerate(self.body_addrs):
            parts = ["s->body[%d].n = %d;" % (r, len(rec))]
            for q, a in enumerate(rec):
                parts.append("s->body[%d].insn[%d] = %s[%d];" % (r, q, self.ins_name, len(self.captured)))
                self.captured.append(a)
            e("        " + " ".join(parts))
        e("    }")
        e("    c->cr[CR_TSR] |= TSR_SPLX; c->st.sploops++;")
        new_ring, new_imm = [], []
        known = {}
        pm_ins = [ins for ins in pk0.insns if ins.name not in LOOP_SKIP]
        order, first_store = run_order([(ins, pk0) for ins in pm_ins])
        self.cur_ring, self.cur_pre = [], PRE_CYCLES
        for ins, _ in order:
            if ins is first_store:
                e("    c->store_now = 1;")
            self.insn(ins, pk0, new_ring, new_imm, [], known)
        for ins in pk0.insns:
            self.deps.add(ins.addr & ~31)
        if first_store is not None:
            e("    c->store_now = 0;")
        e("    if (c->npst) JIT_API(c)->flush_stores(c);")
        e("    c->branch_block = %s;" % ("5" if pk0.branched else "c->branch_block ? c->branch_block - 1 : 0"))
        if pk0.xnops:
            e("    c->mcnop = %d;" % pk0.xnops)
        e("    c->cycle++;")
        self.transition(State(("L", 0), self.cycles[0]["mc"], [], new_ring, new_imm, PRE_CYCLES - 1, self.trim(known)))

    def generate(self):
        self.root_cycle()
        done = set()
        while self.work:
            label, st = self.work.pop()
            if label in done:
                continue
            done.add(label)
            self.cycle(label, st)
        decl = ["static void %s_run(c66x_core *c, uint64_t end)" % self.name, "{"]
        decl.append("    uint64_t gen = c->code_gen;")
        self.declare(decl)
        return "\n".join(decl + self.body + self.cold + ["}", self.entry_point()]), len(self.labels)


def plan_loops(dec, a):
    """The loops to compile whole, the most cycles first."""
    kind_sp = handler_number("H_SPLOOP")
    gens, seen = [], set()
    kerns = sorted(dec.kerns, key=lambda k: -k.cycles)
    if a.loop_ends:
        # a loop packet itself is not in the profile; the packet that falls into it is
        known, short = {k.addr for k in kerns}, {}
        for pc, n, _ in dec.prof:
            pk = dec.packet(pc)
            if pk is not None and n >= max(a.cold, 1) and pk.next not in known:
                short[pk.next] = max(short.get(pk.next, 0), n)
        kerns += filter(None, (short_loop(dec, pc, short[pc]) for pc in sorted(short, key=lambda pc: (-short[pc], pc))))
    for uid, k in enumerate(kerns):
        if k.cycles < a.lmin or len(gens) >= a.loops:
            break
        ins0 = dec.insn(k.addr)
        if a.loop_only and k.addr not in a.loop_only:
            continue
        if k.addr in seen or ins0 is None or ins0.handler != k.kind or kernel_compilable(dec, k):
            continue
        lg = LoopGen(dec, k, a.lnodes, 5000 + uid, None, a.kind_w, kind_sp, a.loop_ends)
        if lg.why:
            print("loop 0x%08x (%d cycles) not compiled: %s" % (k.addr, k.cycles, lg.why), file=sys.stderr)
            continue
        seen.add(k.addr)
        gens.append(lg)
    return gens


# One generated function per FN_NODES states, and the compiled control flow
# crosses between them freely: the DSP's hot code is a loop whose body spans two
# of them, so a run hops back and forth for as long as the cycle budget lasts.
# Each jit_fn reserves kilobytes of frame for its spilled state, so letting them
# call one another -- even in tail position, which no compiler here turns into a
# jump at these sizes -- grows the stack by about 16 KB per hop. QEMU runs the
# DSP on a thread of its own, and macOS gives that 512 KB: some 30 hops in, the
# stack hits its guard page, and the fault leaves the DSP's run_lock held, which
# takes the BQL and the whole deck down with it. c6xreplay never saw it because
# it steps the core from main(), on an 8 MB stack.
#
# So a hop is not a call. The function records where to go and returns, and
# jit_run enters the next one from the entry wrapper's frame, leaving exactly
# one jit_fn frame on the stack however far the compiled code travels.
HOP_RUN = r'''_Thread_local int jit_hop_fn = -1;
_Thread_local unsigned jit_hop_entry;

static void jit_run(c66x_core *c, uint64_t end, int fn, unsigned entry, uint64_t gen)
{
    JIT_RM(c) = 0;
    JIT_CALLED(c) = 1;
    for (;;) {
        jit_hop_fn = -1;
        jit_fns[fn](c, end, entry, gen);
        if (jit_hop_fn < 0)
            break;
        fn = jit_hop_fn;
        entry = jit_hop_entry;
    }
    jit_round(c, 0);
}'''

DISPATCH = r'''
static const struct { uint32_t pc; int fn; unsigned entry; } jit_dtab[] = {
%s
};

/* A computed branch landing with nothing in flight, entered as a hop when a
 * clean state is compiled at its target: what the core does after the exit,
 * minus the exit. No hooked packet is entered this way, as the core enters
 * none either. */
int jit_dispatch(c66x_core *c, uint32_t pc)
{
    if (c->nhooks)
        return 0;
    for (unsigned s = ((pc >> 2) * 2654435761u) & %du;; s = (s + 1) & (sizeof jit_dtab / sizeof jit_dtab[0] - 1)) {
        if (jit_dtab[s].pc == pc) {
            jit_hop_fn = jit_dtab[s].fn;
            jit_hop_entry = jit_dtab[s].entry;
            return 1;
        }
        if (jit_dtab[s].pc == 0xffffffffu)
            return 0;
    }
}'''

PRELUDE = r'''/* Generated by hw/dj/c6x/tools/dsp_jitgen.py -- do not edit. */
#include <fenv.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "c66x_core_int.h"

/* A jump from one generated function into another leaves the target here and
 * returns, for jit_run to enter; jit_hop_fn is -1 when the function is done.
 * The generated functions are far too large to call one another directly. */
extern _Thread_local int jit_hop_fn;
extern _Thread_local unsigned jit_hop_entry;
int jit_dispatch(c66x_core *c, uint32_t pc);

/* exec_insn's host_round, but lazy. A C674x firmware runs its filters in a
 * directed mode, and switching MXCSR there and back around every float op was
 * most of the time its compiled loops took. Each op now switches only when the
 * host is in another mode; the module goes back to round-to-nearest, which the
 * core assumes, before any call into the core (JIT_API) and when an entry point
 * returns. The mode last set is kept in jit_xs's last flag slot, which no hop
 * uses (they take the first 56), because reading MXCSR before every op cost as
 * much as the switches did. Entry points reset it: the core calls in nearest. */
#define JIT_RM(c) ((c)->jit_xs.f[63])

/* Set by every call into the core, cleared where a state tests it. Only a call
 * can move code_gen or raise an interrupt while a region runs (the DSP thread
 * holds the core for its whole step, and the region's own control-register
 * writes go through the core), so a state after call-free ones skips both
 * tests. Entry points set it: the first state after the root tests. */
#define JIT_CALLED(c) ((c)->jit_xs.f[62])

#ifdef JIT_NEAREST
/* Built with --nearest: the core enters the module only while every rounding
 * field of FADCR and FMCR is clear (c66x_jit_nearest), no compiled packet
 * writes either register, and the host is in round-to-nearest whenever the core
 * calls in. Each float op is then the plain host op: no mode to read or switch,
 * and nothing for a fence to keep in order. */
static inline void jit_round(c66x_core *c, unsigned rm) { (void)c; (void)rm; }
#elif defined(__SSE2__)
#include <xmmintrin.h>
/* The host's float maths is SSE, so the mode is one MXCSR field; fesetround
 * also rewrites the x87 control word. */
static inline void jit_round(c66x_core *c, unsigned rm)
{
    static const uint32_t rc[4] = { 0, 3u << 13, 2u << 13, 1u << 13 };
    if (__builtin_expect(JIT_RM(c) != rm, 0)) {
        _mm_setcsr((_mm_getcsr() & ~(3u << 13)) | rc[rm]);
        JIT_RM(c) = rm;
    }
}
#else
static const int jit_fe_mode[4] = { FE_TONEAREST, FE_TOWARDZERO, FE_UPWARD, FE_DOWNWARD };
static inline void jit_round(c66x_core *c, unsigned rm)
{
    if (JIT_RM(c) != rm) {
        fesetround(jit_fe_mode[rm]);
        JIT_RM(c) = rm;
    }
}
#endif

#define JIT_API(c) (jit_round((c), 0), JIT_CALLED(c) = 1, (c)->api)

/* A module's states keep the cycle count in a local, cyc, and write it back
 * only where the core can see it: before a call into the core and on the way
 * out. Every load and store passes it, and its packet's pc, for its slow path. */
#define JIT_CALL(c) ((c)->cycle = cyc, JIT_API(c))

/* -frounding-math does not stop gcc moving float arithmetic across a mode
 * switch: at -O2 a C674x firmware running in a directed mode got products
 * rounded in the default one. The operands' bits pass through an empty asm
 * after the op's switch and the result's bits before any later one. */
#ifdef JIT_NEAREST
#define JIT_FENCE(x) ((void)0)
#else
#define JIT_FENCE(x) __asm__ volatile("" : "+r"(x) :: "memory")
#endif

static inline unsigned jit_rmode(c66x_core *c, int unit, int side)
{
#ifdef JIT_NEAREST
    return 0;
#else
    uint32_t r = (unit >= 6) ? c->cr[CR_FMCR] : c->cr[CR_FADCR];
    return side == 2 ? (r >> 25) & 3 : (r >> 9) & 3;
#endif
}

/* fop_run's F_ADDSP/F_SUBSP/F_MPYSP */
static inline uint32_t jit_fop(c66x_core *c, int unit, int side, uint32_t a, uint32_t b, char op)
{
    jit_round(c, jit_rmode(c, unit, side)); JIT_FENCE(a); JIT_FENCE(b);
    float p, q, res;
    memcpy(&p, &a, 4);
    memcpy(&q, &b, 4);
    res = op == '+' ? p + q : op == '-' ? p - q : p * q;
    uint32_t v;
    memcpy(&v, &res, 4);
    JIT_FENCE(v);
    return v;
}

static inline float jit_u2f(uint32_t v) { float f; memcpy(&f, &v, 4); return f; }

/* exec_insn's H_DADDSP/H_DSUBSP/H_DMPYSP: the operation on each half of a pair */
static inline uint64_t jit_dsp(c66x_core *c, int unit, int side, uint64_t a, uint64_t b, char op)
{
    jit_round(c, jit_rmode(c, unit, side)); JIT_FENCE(a); JIT_FENCE(b);
    uint32_t o[2];
    for (int k = 0; k < 2; k++) {
        float p = jit_u2f((uint32_t)(a >> (32 * k))), q = jit_u2f((uint32_t)(b >> (32 * k)));
        float res = op == '+' ? p + q : op == '-' ? p - q : p * q;
        memcpy(&o[k], &res, 4);
    }
    uint64_t v = ((uint64_t)o[1] << 32) | o[0];
    JIT_FENCE(v);
    return v;
}

static inline uint32_t jit_f2u(float f) { uint32_t v; memcpy(&v, &f, 4); return v; }
static inline uint64_t jit_d2u(double d) { uint64_t v; memcpy(&v, &d, 8); return v; }
static inline double jit_u2d(uint64_t v) { double d; memcpy(&d, &v, 8); return d; }

static inline uint32_t jit_rotl(uint32_t s, uint32_t n)
{
    n &= 31;
    return n ? (s << n) | (s >> (32 - n)) : s;
}

static inline uint32_t jit_bitr(uint32_t v)
{
    v = ((v >> 1) & 0x55555555u) | ((v & 0x55555555u) << 1);
    v = ((v >> 2) & 0x33333333u) | ((v & 0x33333333u) << 2);
    v = ((v >> 4) & 0x0f0f0f0fu) | ((v & 0x0f0f0f0fu) << 4);
    return __builtin_bswap32(v);
}

/* exec_insn's H_INTSP/H_INTSPU */
static inline uint32_t jit_intsp(c66x_core *c, int unit, int side, uint32_t v, int is_signed)
{
    unsigned rm = jit_rmode(c, unit, side);
    jit_round(c, rm); JIT_FENCE(v);
    uint32_t u = jit_f2u(is_signed ? (float)(int32_t)v : (float)v);
    JIT_FENCE(u);
    return u;
}

/* exec_insn's H_DPSP */
static inline uint32_t jit_dpsp(c66x_core *c, int unit, int side, uint64_t v)
{
    unsigned rm = jit_rmode(c, unit, side);
    jit_round(c, rm); JIT_FENCE(v);
    uint32_t u = jit_f2u((float)jit_u2d(v));
    JIT_FENCE(u);
    return u;
}

/* exec_insn's H_RCPSP, H_RCPDP, H_RSQRSP, H_RSQRDP (kind 0-3), which round to nearest */
static inline uint64_t jit_recip(c66x_core *c, uint64_t v, int kind)
{
    jit_round(c, 0);
    JIT_FENCE(v);
    uint64_t r = kind == 0 ? jit_f2u(1.0f / jit_u2f((uint32_t)v))
               : kind == 1 ? jit_d2u(1.0 / jit_u2d(v))
               : kind == 2 ? jit_f2u(1.0f / sqrtf(jit_u2f((uint32_t)v)))
               : jit_d2u(1.0 / sqrt(jit_u2d(v)));
    JIT_FENCE(r);
    return r;
}

/* exec_insn's H_CMPYSP: the four products, in the order it writes them */
static inline void jit_cmpysp(c66x_core *c, int unit, int side, uint32_t a_lo, uint32_t a_hi,
                              uint32_t b_lo, uint32_t b_hi, uint32_t *o)
{
    unsigned rm = jit_rmode(c, unit, side);
    jit_round(c, rm); JIT_FENCE(a_lo); JIT_FENCE(a_hi); JIT_FENCE(b_lo); JIT_FENCE(b_hi);
    float p = jit_u2f(a_lo), q = jit_u2f(a_hi), s = jit_u2f(b_lo), t = jit_u2f(b_hi);
    uint32_t r0 = jit_f2u(p * t), r1 = jit_f2u(-(p * s)), r2 = jit_f2u(q * s), r3 = jit_f2u(q * t);
    JIT_FENCE(r0); JIT_FENCE(r1); JIT_FENCE(r2); JIT_FENCE(r3);
    o[0] = r0;
    o[1] = r1;
    o[2] = r2;
    o[3] = r3;
}

/* exec_insn's set_sat */
static inline void jit_set_sat(c66x_core *c, int unit)
{
    static const int8_t ssr_bit[8] = { 0, 1, 2, 3, -1, -1, 4, 5 };
    c->cr[CR_CSR] |= CSR_SAT;
    if (unit >= 0 && ssr_bit[unit] >= 0)
        c->cr[CR_SSR] |= 1u << ssr_bit[unit];
}

static inline int64_t jit_sat32(c66x_core *c, int unit, int64_t v)
{
    if (v > INT32_MAX) { jit_set_sat(c, unit); return INT32_MAX; }
    if (v < INT32_MIN) { jit_set_sat(c, unit); return INT32_MIN; }
    return v;
}

/* exec_insn's H_SSHL */
static inline uint32_t jit_sshl(c66x_core *c, int unit, uint32_t a, uint32_t n)
{
    return (uint32_t)jit_sat32(c, unit, (int64_t)(int32_t)a << (n & 0x1f));
}

/* exec_insn's H_DADD/H_DSUB/H_DSADD/H_DSSUB (op 0-3) */
static inline uint64_t jit_dadd(c66x_core *c, int unit, uint64_t a, uint64_t b, int op)
{
    uint32_t o[2];
    for (int k = 0; k < 2; k++) {
        int32_t p = (int32_t)(a >> (32 * k)), q = (int32_t)(b >> (32 * k));
        int64_t r = op & 1 ? (int64_t)p - q : (int64_t)p + q;
        if (op >= 2)
            r = jit_sat32(c, unit, r);
        o[k] = (uint32_t)r;
    }
    return ((uint64_t)o[1] << 32) | o[0];
}

/* exec_insn's f_sat_i32 and f_to_i32, rounding by the unit's mode */
static inline int32_t jit_sat_i32(double x)
{
    return signbit(x) ? INT32_MIN : INT32_MAX;
}

static inline int32_t jit_f_to_i32(c66x_core *c, double x, unsigned rm)
{
    if (x != x || x >= 2147483648.0 || x < -2147483648.0)
        return jit_sat_i32(x);
    double r;
    switch (rm) {
    case 1: r = trunc(x); break;
    case 2: r = ceil(x); break;
    case 3: r = floor(x); break;
    default: jit_round(c, 0); JIT_FENCE(x); r = nearbyint(x); JIT_FENCE(r); break;
    }
    if (r >= 2147483648.0 || r < -2147483648.0)
        return jit_sat_i32(x);
    return (int32_t)r;
}

/* exec_insn's H_DSPINT */
static inline uint64_t jit_dspint(c66x_core *c, int unit, int side, uint64_t v)
{
    unsigned rm = jit_rmode(c, unit, side);
    uint32_t e = (uint32_t)jit_f_to_i32(c, jit_u2f((uint32_t)v), rm);
    uint32_t o = (uint32_t)jit_f_to_i32(c, jit_u2f((uint32_t)(v >> 32)), rm);
    return ((uint64_t)o << 32) | e;
}

/* exec_insn's H_DINTSP/H_DINTSPU */
static inline uint64_t jit_dintsp(c66x_core *c, int unit, int side, uint64_t v, int is_signed)
{
    unsigned rm = jit_rmode(c, unit, side);
    uint32_t w_e = (uint32_t)v, w_o = (uint32_t)(v >> 32);
    jit_round(c, rm); JIT_FENCE(w_e); JIT_FENCE(w_o);
    float e = is_signed ? (float)(int32_t)w_e : (float)w_e;
    float o = is_signed ? (float)(int32_t)w_o : (float)w_o;
    uint64_t r = ((uint64_t)jit_f2u(o) << 32) | jit_f2u(e);
    JIT_FENCE(r);
    return r;
}

static inline int64_t jit_sext40(uint64_t v) { return (int64_t)(v << 24) >> 24; }

/* exec_insn's H_SUBC: one step of a long division, a 1 shifted in when it fits */
static inline uint32_t jit_subc(uint32_t s1, uint32_t s2)
{
    return s1 >= s2 ? ((s1 - s2) << 1) + 1 : s1 << 1;
}

/* exec_insn's H_LMBD: the leftmost bit equal to src1's bit 0 */
static inline uint32_t jit_lmbd(uint32_t bit, uint32_t s)
{
    if (!(bit & 1))
        s = ~s;
    return s ? (uint32_t)__builtin_clz(s) : 32;
}

static inline uint32_t jit_pack2(uint32_t a, uint32_t b) { return ((a & 0xffff) << 16) | (b & 0xffff); }
static inline uint32_t jit_packh2(uint32_t a, uint32_t b) { return ((a >> 16) << 16) | (b >> 16); }
static inline uint32_t jit_packhl2(uint32_t a, uint32_t b) { return ((a >> 16) << 16) | (b & 0xffff); }
static inline uint32_t jit_packlh2(uint32_t a, uint32_t b) { return ((a & 0xffff) << 16) | (b >> 16); }
static inline uint32_t jit_packh4(uint32_t a, uint32_t b)
{
    return ((a >> 24) << 24) | (((a >> 8) & 0xff) << 16) | ((b >> 24) << 8) | ((b >> 8) & 0xff);
}
static inline uint32_t jit_packl4(uint32_t a, uint32_t b)
{
    return (((a >> 16) & 0xff) << 24) | ((a & 0xff) << 16) | (((b >> 16) & 0xff) << 8) | (b & 0xff);
}

/* exec_insn's H_EXT/H_EXTU/H_SET/H_CLR (op 0-3) */
static inline uint32_t jit_field(uint32_t s, unsigned csta, unsigned cstb, int op)
{
    if (op >= 2) {
        if (cstb < csta)
            return s;
        unsigned w = cstb - csta + 1;
        uint32_t m = (w >= 32 ? 0xffffffffu : ((1u << w) - 1)) << csta;
        return op == 3 ? s & ~m : s | m;
    }
    uint32_t t = s << csta;
    return op == 0 ? (uint32_t)((int32_t)t >> cstb) : t >> cstb;
}

/* exec_insn's H_MPY32 by its sub: 0 signed, 1 unsigned, 2 signed x unsigned, 3 unsigned x signed */
static inline uint64_t jit_mpy32(uint32_t a, uint32_t b, int sub)
{
    int64_t s1 = (int32_t)a, s2 = (int32_t)b;
    uint64_t u1 = a, u2 = b;
    if (sub == 1) return u1 * u2;
    if (sub == 2) return (uint64_t)(s1 * (int64_t)u2);
    if (sub == 3) return (uint64_t)((int64_t)u1 * s2);
    return (uint64_t)(s1 * s2);
}

/* exec_insn's H_ADDDP/H_SUBDP/H_MPYDP (kind 0), H_MPYSPDP (1), H_MPYSP2DP (2) */
static inline uint64_t jit_dpop(c66x_core *c, int unit, int side, uint64_t a, uint64_t b, char op, int kind)
{
    unsigned rm = jit_rmode(c, unit, side);
    jit_round(c, rm); JIT_FENCE(a); JIT_FENCE(b);
    double p, q, res;
    if (kind == 1) { p = jit_u2f((uint32_t)a); q = jit_u2d(b); }
    else if (kind == 2) { p = jit_u2f((uint32_t)a); q = jit_u2f((uint32_t)b); }
    else { p = jit_u2d(a); q = jit_u2d(b); }
    res = op == '+' ? p + q : op == '-' ? p - q : p * q;
    uint64_t v = jit_d2u(res);
    JIT_FENCE(v);
    return v;
}

/* exec_insn's H_QMPYSP: four products, register by register */
static inline void jit_qmpysp(c66x_core *c, int unit, int side, const uint32_t *a, const uint32_t *b, uint32_t *o)
{
    unsigned rm = jit_rmode(c, unit, side);
    uint32_t x[4], y[4], r[4];
    memcpy(x, a, sizeof x);
    memcpy(y, b, sizeof y);
    jit_round(c, rm);
    for (int k = 0; k < 4; k++) { JIT_FENCE(x[k]); JIT_FENCE(y[k]); }
    for (int k = 0; k < 4; k++)
        r[k] = jit_f2u(jit_u2f(x[k]) * jit_u2f(y[k]));
    for (int k = 0; k < 4; k++) JIT_FENCE(r[k]);
    memcpy(o, r, sizeof r);
}

/* The commit of writes from before entry, which each of a region's first
 * cycles makes: a call, because inlined into every such state it was an
 * eighth of the module's code, and the module's speed follows its size. */
static __attribute__((noinline)) int jit_pre_commit(c66x_core *c)
{
    int ctrl = c66x_jit_pre_commit(c);
    JIT_CALLED(c) |= ctrl;
    return ctrl;
}

/* Whether [ea, ea + n) lies in RAM region rr; the offset is ea - rr->base. */
static inline int jit_in_ram(const ramreg *rr, uint32_t ea, unsigned n)
{
    return (uint64_t)(uint32_t)(ea - rr->base) + n <= rr->size;
}

/* The region of an access that missed the last one's: a loop that works in two
 * regions misses on every other access. An address that a synced mapping may
 * hold goes to the core as before. */
static inline ramreg *jit_other_ram(c66x_core *c, uint32_t ea, unsigned n)
{
    for (unsigned i = 0; i < c->nram && !c->sync_size; i++) {
        if (jit_in_ram(&c->ram[i], ea, n)) {
            c->last_ram = i;
            break;
        }
    }
    return &c->ram[c->last_ram];
}

/* fop_run's F_LOAD inline RAM read, which an armed idle loop (outside its
 * interrupts, until a side effect) sends through the core */
static __attribute__((noinline, cold)) uint32_t jit_load_slow(c66x_core *c, uint32_t ea, unsigned n, uint64_t cyc,
                                                             uint32_t pc)
{
    ramreg *rr = jit_other_ram(c, ea, n);
    c->cycle = cyc;
    c->exec_pc = pc;
    if ((!c->idle_armed || c->isr_depth || c->idle_fx) && jit_in_ram(rr, ea, n)) {
        const uint8_t *m = rr->host + (ea - rr->base);
        return n == 4 ? m[0] | (m[1] << 8) | (m[2] << 16) | ((uint32_t)m[3] << 24)
             : n == 2 ? (uint32_t)(m[0] | (m[1] << 8)) : m[0];
    }
    return JIT_API(c)->mem_read(c, ea, n);
}

/* The common case inline, everything else in jit_load_slow: a third of the
 * code a load compiled to was its rare paths. */
static inline uint32_t jit_load(c66x_core *c, uint32_t ea, unsigned n, uint64_t cyc, uint32_t pc)
{
    ramreg *rr = &c->ram[c->last_ram];
    if (__builtin_expect(!c->idle_armed && jit_in_ram(rr, ea, n), 1)) {
        const uint8_t *m = rr->host + (ea - rr->base);
        return n == 4 ? m[0] | (m[1] << 8) | (m[2] << 16) | ((uint32_t)m[3] << 24)
             : n == 2 ? (uint32_t)(m[0] | (m[1] << 8)) : m[0];
    }
    return jit_load_slow(c, ea, n, cyc, pc);
}

/* fop_run's F_STORE inline RAM store */
static __attribute__((noinline, cold)) void jit_store_slow(c66x_core *c, uint32_t ea, uint32_t v, unsigned n,
                                                           uint64_t cyc, uint32_t pc)
{
    ramreg *rr = jit_other_ram(c, ea, n);
    c->cycle = cyc;
    c->exec_pc = pc;
    if (c->store_now && !c->watch_fn && (!c->idle_armed || c->idle_fx) && jit_in_ram(rr, ea, n)) {
        uint8_t *m = rr->host + (ea - rr->base);
        m[0] = v;
        if (n > 1) m[1] = v >> 8;
        if (n > 2) { m[2] = v >> 16; m[3] = v >> 24; }
        /* integer bookkeeping only, so it keeps the op's rounding mode: a
         * filter storing beside its own code would otherwise switch per store */
        if (rr->codepage[(ea - rr->base) >> FP_PAGE_SHIFT]) {
            JIT_CALLED(c) = 1;
            c->api->invalidate_code(c, ea, n);
        }
        return;
    }
    JIT_API(c)->store_defer(c, ea, v, n);
}

/* As jit_load: a store to a page with no decoded code inline, the rest in
 * jit_store_slow. */
static inline void jit_store(c66x_core *c, uint32_t ea, uint32_t v, unsigned n, uint64_t cyc, uint32_t pc)
{
    ramreg *rr = &c->ram[c->last_ram];
    if (__builtin_expect(c->store_now && !c->watch_fn && !c->idle_armed && jit_in_ram(rr, ea, n)
                         && !rr->codepage[(ea - rr->base) >> FP_PAGE_SHIFT], 1)) {
        uint8_t *m = rr->host + (ea - rr->base);
        m[0] = v;
        if (n > 1) m[1] = v >> 8;
        if (n > 2) { m[2] = v >> 16; m[3] = v >> 24; }
        return;
    }
    jit_store_slow(c, ea, v, n, cyc, pc);
}

/* One store of a fill loop: first address, step per iteration, value (a
 * doubleword's high half in hi), size. */
typedef struct { uint32_t ea, step, v, hi, n; } jit_fill_st;

static inline void jit_fill_put(uint8_t *d, const jit_fill_st *s)
{
    d[0] = s->v;
    if (s->n > 1) d[1] = s->v >> 8;
    if (s->n > 2) { d[2] = s->v >> 16; d[3] = s->v >> 24; }
    if (s->n > 4) { d[4] = s->hi; d[5] = s->hi >> 8; d[6] = s->hi >> 16; d[7] = s->hi >> 24; }
}

/* n iterations of a fill loop's stores, when every one of them would take
 * the inline RAM path without touching a code page: then nothing else can
 * see them happen one by one. Returns 0, having written nothing, otherwise. */
static inline int jit_fill(c66x_core *c, uint64_t n, const jit_fill_st *s, unsigned ns)
{
    ramreg *rr = &c->ram[c->last_ram];
    if (c->npst || c->watch_fn || (c->idle_armed && !c->idle_fx))
        return 0;
    int64_t off[2];
    for (unsigned k = 0; k < ns; k++) {
        int64_t span = (int64_t)(int32_t)s[k].step * (int64_t)(n - 1);
        off[k] = (int64_t)s[k].ea - rr->base;
        int64_t lo = off[k] + (span < 0 ? span : 0), hi = off[k] + (span > 0 ? span : 0) + s[k].n;
        if (lo < 0 || hi > rr->size)
            return 0;
        for (int64_t p = lo >> FP_PAGE_SHIFT; p <= (hi - 1) >> FP_PAGE_SHIFT; p++)
            if (rr->codepage[p])
                return 0;
    }
    uint8_t *m = rr->host;
    if (ns == 2 && s[0].n == s[1].n && s[0].step == 2 * s[0].n && s[1].step == s[0].step
        && s[0].v == s[1].v && s[0].hi == s[1].hi && (off[1] == off[0] + s[0].n || off[0] == off[1] + s[0].n)) {
        /* two streams interleaved into one run of the same value */
        uint8_t *d = m + (off[0] < off[1] ? off[0] : off[1]);
        uint8_t img[8];
        unsigned same = 1;
        jit_fill_put(img, &s[0]);
        for (unsigned b = 1; b < s[0].n; b++)
            same &= img[b] == img[0];
        if (same) {
            memset(d, img[0], n * 2 * s[0].n);
            return 1;
        }
        for (uint64_t i = 0; i < 2 * n; i++)
            jit_fill_put(d + i * s[0].n, &s[0]);
        return 1;
    }
    for (uint64_t i = 0; i < n; i++)
        for (unsigned k = 0; k < ns; k++)
            jit_fill_put(m + off[k] + (int64_t)(int32_t)s[k].step * (int64_t)i, &s[k]);
    return 1;
}

/* A captured handler wrote a different shape than the generator saw: the
 * static state is wrong from here, so nothing after it can be trusted. */
static void jit_fatal(c66x_core *c, uint32_t addr, unsigned got, unsigned want)
{
    fprintf(stderr, "c66x jit: capture at 0x%08x wrote %u times, compiled for %u (cycle %llu)\n",
            addr, got, want, (unsigned long long)c->cycle);
    abort();
}
'''


CALLED = r'''
/* What a state tests after a call into the core: whether that call dropped
 * code or raised an interrupt, either of which ends the region. A call, because
 * inlined into every state it was a seventh of the module's code. */
static __attribute__((noinline, cold)) int jit_called(c66x_core *c, uint64_t gen)
{
    JIT_CALLED(c) = 0;
    if (c->code_gen != gen) {
        c->jit_exit[%d]++;
        return 1;
    }
    if (irq_possible(c) && pending_interrupt(c)) {
        c->jit_exit[%d]++;
        return 1;
    }
    return 0;
}
'''


WIDE_PRELUDE = r'''
/* Both words must hit the same cached RAM region. Keep MMIO, idle tracking,
 * deferred stores, watch callbacks and code invalidation on the word path.
 * memcpy permits unaligned host accesses without aliasing violations. */
static __attribute__((noinline)) uint64_t jit_load64_slow(c66x_core *c, uint32_t ea, uint64_t cyc, uint32_t pc)
{
    if (!c->idle_armed && !c->sync_size) {
        ramreg *rr = jit_other_ram(c, ea, 8);

        if (jit_in_ram(rr, ea, 8)) {
            uint64_t v;
            memcpy(&v, rr->host + (ea - rr->base), 8);
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
            v = __builtin_bswap64(v);
#endif
            return v;
        }
    }
    uint32_t lo = jit_load(c, ea, 4, cyc, pc);
    uint32_t hi = jit_load(c, ea + 4, 4, cyc, pc);
    return ((uint64_t)hi << 32) | lo;
}

static __attribute__((noinline)) void jit_store64_slow(c66x_core *c, uint32_t ea, uint32_t lo, uint32_t hi,
                                                      uint64_t cyc, uint32_t pc)
{
    jit_store(c, ea, lo, 4, cyc, pc);
    jit_store(c, ea + 4, hi, 4, cyc, pc);
}

static inline uint64_t jit_load64(c66x_core *c, uint32_t ea, uint64_t cyc, uint32_t pc)
{
    const ramreg *rr = &c->ram[c->last_ram];
    if (__builtin_expect(!c->idle_armed && jit_in_ram(rr, ea, 8), 1)) {
        uint64_t v;
        memcpy(&v, rr->host + (ea - rr->base), 8);
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
        v = __builtin_bswap64(v);
#endif
        return v;
    }
    return jit_load64_slow(c, ea, cyc, pc);
}

static inline void jit_store64(c66x_core *c, uint32_t ea, uint32_t lo, uint32_t hi, uint64_t cyc, uint32_t pc)
{
    ramreg *rr = &c->ram[c->last_ram];
    if (__builtin_expect(c->store_now && !c->watch_fn && !c->idle_armed && jit_in_ram(rr, ea, 8)
                         && !rr->codepage[(ea - rr->base) >> FP_PAGE_SHIFT]
                         && !rr->codepage[(ea + 7 - rr->base) >> FP_PAGE_SHIFT], 1)) {
        uint64_t v = ((uint64_t)hi << 32) | lo;
#if __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
        v = __builtin_bswap64(v);
#endif
        memcpy(rr->host + (ea - rr->base), &v, 8);
        return;
    }
    jit_store64_slow(c, ea, lo, hi, cyc, pc);
}
'''


REFRESH = r'''
/* The captured instructions' decoded forms, for this core and code generation. */
static void jit_refresh(c66x_core *c)
{
    static c66x_core *core;
    static uint64_t gen = ~0ull;
    if (core == c && gen == c->code_gen)
        return;
    for (unsigned i = 0; i < %d; i++)
        jit_ins[i] = JIT_API(c)->insn_at(c, jit_ins_addr[i]);
    core = c;
    gen = c->code_gen;
}
'''


SITES_DUMP = r'''
__attribute__((destructor)) static void jit_sites_dump(void)
{
    const char *path = getenv("C66X_JIT_SITES");
    FILE *f = path ? fopen(path, "a") : NULL;
    if (!f)
        return;
    for (unsigned i = 0; i < %d; i++)
        if (jit_site_n[i])
            fprintf(f, "0x%%08x %%llu %%s\n", jit_site_pc[i], (unsigned long long)jit_site_n[i], jit_site_why[i]);
    fclose(f);
}
'''


def main():
    global WIDE_MEM, NEAREST
    ap = argparse.ArgumentParser()
    ap.add_argument("prof")
    ap.add_argument("out")
    ap.add_argument("--roots", type=int, default=300)
    ap.add_argument("--min", type=int, default=100000, help="minimum root entries (no branch in flight)")
    ap.add_argument("--nodes", type=int, default=400, help="new states one root may add")
    ap.add_argument("--total", type=int, default=400000, help="states in the whole module")
    ap.add_argument("--lib", default=os.path.expanduser("~/build/c6x/libc66x.so"))
    ap.add_argument("--only", type=lambda s: int(s, 0), action="append", help="compile just these roots")
    ap.add_argument("--only-file", dest="only_file", action="append",
                    help="--only for every address in this file (one per line); a curated "
                         "module's roots plus a new workload's, without re-ranking either")
    ap.add_argument("--no-cc", action="store_true")
    ap.add_argument("--copy-burst", action="store_true",
                    help="fuse recognized plain-RAM copy pipelines (experimental: check with an EXACT replay; "
                         "requires --wide-mem, which every model's MODEL_DSP_GEN_ARGS passes)")
    ap.add_argument("--wide-mem", action="store_true",
                    help="combine paired RAM loads/stores (experimental; verify with an EXACT replay)")
    ap.add_argument("--nearest", action="store_true",
                    help="compile float ops for round-to-nearest only: the core enters the module only "
                         "while FADCR and FMCR select it (a firmware that never sets a directed mode)")
    # 16-17 gcc at once (~0.8 GB each) beside a running deck hung the WSL VM (c16)
    ap.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 4), help="parallel gcc processes")
    ap.add_argument("--opt", default="2", help="gcc optimisation level")
    ap.add_argument("--cflags", default="", help="extra gcc flags for the module (c16: code size under L3 contention)")
    ap.add_argument("--kernels", type=int, default=64, help="most SPLOOP kernels to compile")
    ap.add_argument("--fn-nodes", dest="fn_nodes", type=int, default=FN_NODES, help="states per generated C function")
    ap.add_argument("--clean-prof", dest="clean_prof", default=None,
                    help="profile dirs (taken with a module loaded) whose free interpreted packets become clean-only roots")
    ap.add_argument("--clean-roots", dest="clean_roots", type=int, default=0,
                    help="most clean-only roots, from --clean-prof (default: the profile)")
    # Compiled drain cycles are exact but cost more than they save: 25.9 M entries
    # for 134 M cycles (5 cycles an entry) made the replay 104.8 vs 123.7 M/s.
    ap.add_argument("--drain", dest="drain", action="store_true",
                    help="compile each kernel's drain cycles too (ABI 10; measured slower)")
    ap.add_argument("--reloads", action="store_true",
                    help="compile a nested loop's outer code and the reload of its inner loop with the kernel")
    ap.add_argument("--clean-min", dest="clean_min", type=int, default=0,
                    help="minimum free entries for a clean-only root (default: --min)")
    ap.add_argument("--dispatch-called", dest="dispatch_called", action="store_true",
                    help="a computed branch landing after a call into the core is dispatched once the core's "
                         "checks (code dropped, interrupt) pass, instead of leaving the module")
    ap.add_argument("--no-clean", dest="clean", action="store_false",
                    help="do not export clean states as entries (ABI 9 regions0 left empty)")
    ap.add_argument("--cold", type=int, default=COLD, help="profile count below which a state exits to the interpreter")
    ap.add_argument("--kmin", type=int, default=1000000, help="minimum kernel cycles")
    ap.add_argument("--rank-total", dest="rank_total", action="store_true",
                    help="rank roots by run count (with at least --free-min free entries) instead of free entries")
    ap.add_argument("--free-min", dest="free_min", type=int, default=2000,
                    help="free entries a --rank-total or --loop-heads root needs")
    ap.add_argument("--qroots", type=int, default=0,
                    help="roots entered with one branch in flight, one per branch target (c16, ABI 12)")
    ap.add_argument("--qmin", type=int, default=100000, help="minimum interpreted runs for a queued-branch root")
    ap.add_argument("--qprof", default=None, help="profile dirs whose qprof lines pick --qroots (default --clean-prof)")
    ap.add_argument("--loop-heads", dest="loop_heads", type=int, default=0,
                    help="extra roots at the heads of loops run with their back-branch in flight (qprof targets)")
    ap.add_argument("--loops", type=int, default=0,
                    help="most whole SPLOOP invocations to compile (c16, ABI 11; 0 = none)")
    ap.add_argument("--loop-ends", dest="loop_ends", action="store_true",
                    help="compile the packets that issue beside a --loops loop's last iterations, root the code after "
                         "it (the loop's results are still on their way there, which no clean state allows for), "
                         "and compile the loops that end before their kernel is reached")
    ap.add_argument("--lmin", type=int, default=100000, help="minimum profiled kernel cycles for a whole-loop compile")
    ap.add_argument("--lnodes", type=int, default=2000, help="states one loop function may have")
    ap.add_argument("--loop-only", dest="loop_only", type=lambda s: int(s, 0), action="append",
                    help="compile just these loops (SPLOOP addresses)")
    ap.add_argument("--kind-w", dest="kind_w", type=int, default=-1,
                    help="handler number of SPLOOPW (default: read from c66x_priv.h)")
    ap.add_argument("--census", type=int, default=0, help="print the top N uncompilable reasons and stop")
    ap.add_argument("--ret-predict", dest="ret_predict", type=int, default=0,
                    help="carry a constant call's return address in the state and compile the return's landing "
                         "behind a compare, for callees reached from at most N call sites (0 = off)")
    ap.add_argument("--idle-head", dest="idle_head", type=lambda x: int(x, 0), default=None,
                    help="the busy-wait head regions stop at (default: the one the profiled machine skipped)")
    a = ap.parse_args()
    if a.clean_roots and not a.clean_prof:
        a.clean_prof = a.prof
    WIDE_MEM = a.wide_mem
    NEAREST = a.nearest
    if a.copy_burst and not WIDE_MEM:
        ap.error("--copy-burst requires --wide-mem")
    prelude = (("#define JIT_NEAREST 1\n" if NEAREST else "") + PRELUDE + CALLED % (EXIT_GEN, EXIT_IRQ)
               + (WIDE_PRELUDE if WIDE_MEM else ""))
    if a.copy_burst:
        prelude += open(os.path.join(os.path.dirname(__file__), "copy_burst.h")).read()
    for path in a.only_file or []:
        a.only = (a.only or []) + [int(x, 0) for x in open(path).read().split()]
    if a.only:
        a.only = set(a.only)

    dec = Decoder(a.prof, a.lib)
    if a.idle_head is not None:
        dec.idle_head = a.idle_head
    if a.kind_w < 0:
        a.kind_w = handler_number("H_SPLOOPW")
    cand = sorted(dec.prof, key=lambda p: -p[2])
    if a.rank_total:
        # Ranking every packet by run count roots the insides of hot loops too and
        # doubles the code: 104 vs 163 M cycles/s (c16). Kept for the record.
        cand = sorted([p for p in dec.prof if p[2] >= a.free_min], key=lambda p: -p[1])
    if a.census:
        by = {}
        total = sum(p[1] for p in cand)
        for pc, n, nfree in cand:
            r = compilable(dec, dec.packet(pc)) or "compilable"
            by[r] = by.get(r, 0) + n
        for r, n in sorted(by.items(), key=lambda x: -x[1])[:a.census]:
            print("%-50s %12d %5.1f%%" % (r, n, 100.0 * n / total))
        return
    roots, why, examined = [], {}, []
    for pc, n, nfree in cand:
        if a.only and pc not in a.only:
            continue
        if not a.only and ((n if a.rank_total else nfree) < a.min or len(roots) >= a.roots):
            break
        if pc in dec.have:
            continue
        r = compilable(dec, dec.packet(pc))
        if r:
            why[r] = why.get(r, 0) + nfree
            examined.append(pc)
            continue
        roots.append(pc)
        examined.append(pc)
    print("roots %d; uncompilable root cycles by reason: %s" % (len(roots), why), file=sys.stderr)
    # C66X_JIT_AUTO offers a packet again unless it is listed here: --roots cuts the
    # candidates, and the ones past the cut must come back in a later batch.
    with open(a.out + ".tried", "w") as f:
        f.write("".join("0x%08x\n" % pc for pc in examined))

    if a.loop_heads:
        # A loop head entered free once per invocation and then run with its
        # back-branch in flight is worth its run count, not its free count: the
        # interpreter enters 0x8006CDE0 free 11 k times and runs it 6.5 M times
        # (c16). Heads are the targets of the profile's queued branches.
        heads = {}
        for (pc, rem, target), n in queued_counts(a.clean_prof or a.prof).items():
            heads[target] = heads.get(target, 0) + n
        prof_by = {pc: (n, nfree) for pc, n, nfree in dec.prof}
        extra = 0
        for pc, q in sorted(heads.items(), key=lambda x: -x[1]):
            if extra >= a.loop_heads or q < a.min:
                break
            n, nfree = prof_by.get(pc, (0, 0))
            if pc in roots or nfree < a.free_min or pc in dec.have or compilable(dec, dec.packet(pc)):
                continue
            roots.append(pc)
            extra += 1
        print("loop-head roots %d" % extra, file=sys.stderr)

    lgens = plan_loops(dec, a) if a.loops else []
    sites, table, nodes, codes, extern = [], [], 0, [], []
    mg = ModuleGen(dec, sites, a.nodes, a.total)
    mg.cold_min = a.cold
    mg.ret_cap, mg.ret_min = a.ret_predict, a.min
    mg.fn_nodes = a.fn_nodes
    mg.clean = a.clean
    mg.dispatch_called = a.dispatch_called
    if a.loop_ends:
        ends = [way.pc for lg in lgens for way in lg.ends]
        roots += [pc for pc in dict.fromkeys(ends)
                  if pc not in roots and pc not in dec.have and not compilable(dec, dec.packet(pc))]
        print("roots with the loops' ends %d" % len(roots), file=sys.stderr)
    for pc in roots:
        mg.add_root(pc)
    if a.clean and a.clean_prof and a.clean_roots:
        free = profile_counts(a.clean_prof, "prof", lambda t: int(t[1], 16), 3)
        extra = sorted(((n, pc) for pc, n in free.items()), reverse=True)
        taken = 0
        for nfree, pc in extra:
            if taken >= a.clean_roots or nfree < (a.clean_min or a.min):
                break
            if pc in roots or pc == dec.idle_head or dec.packet(pc) is None or compilable(dec, dec.packet(pc)):
                continue
            mg.add_clean_root(pc)
            taken += 1
        print("clean-only roots %d" % taken, file=sys.stderr)
    if a.qroots:
        # Packets the interpreter ran with one branch in flight, one root per
        # branch target (a loop's packets all share it), the most-run first.
        qs = sorted(((n, *at) for at, n in queued_counts(a.qprof or a.clean_prof or a.prof).items()), reverse=True)
        by_target, qtaken = {}, 0
        for cnt, pc, rem, target in qs:
            if qtaken >= a.qroots or cnt < a.qmin:
                break
            if target in by_target or pc == dec.idle_head or compilable(dec, dec.packet(pc)):
                continue
            by_target[target] = pc
            mg.add_qroot(pc, rem, target)
            qtaken += 1
        print("queued-branch roots %d" % qtaken, file=sys.stderr)
    fsrcs, nfn = mg.functions()
    nodes += len(mg.labels)
    codes += fsrcs
    extern.append("\n".join("void jit_fn%d(c66x_core *c, uint64_t end, unsigned entry, uint64_t gen);" % f
                            for f in range(nfn)))
    extern.append("static void (*const jit_fns[])(c66x_core *, uint64_t, unsigned, uint64_t) = { %s };"
                  % (", ".join("jit_fn%d" % f for f in range(nfn)) or "0"))
    extern.append(HOP_RUN)
    extern.append("\n".join("extern const uint32_t jit_da%d[]; extern const uint8_t jit_db%d[]; "
                            "extern c66x_jit_verified jit_vf%d;" % (f, f, f) for f in range(nfn)))
    extern.append("c66x_insn *jit_ins[%d];" % max(len(mg.captured), 1))
    extern.append("static const uint32_t jit_ins_addr[] = { %s };" % (", ".join(u32(x) for x in mg.captured) or "0"))
    extern.append(REFRESH % len(mg.captured))
    for pc in roots:
        if pc not in mg.entries:
            continue
        lab = mg.entries[pc]
        f = lab // mg.fn_nodes
        name = "root_%08x" % pc
        extern.append("static void %s(c66x_core *c, uint64_t end) { jit_refresh(c); jit_run(c, end, %d, %d, c->code_gen); }"
                      % (name, f, lab))
        table.append("    { %s, %s, %s, %d, jit_da%d, jit_db%d, &jit_vf%d }," % (
            u32(pc), u32(dec.idle_head), name, len(mg.fn_deps[f]), f, f, f))
    table0 = []
    for pc, lab in sorted(mg.clean_entries.items()):
        f = lab // mg.fn_nodes
        name = "clean_%08x" % pc
        extern.append("static void %s(c66x_core *c, uint64_t end) { jit_refresh(c); jit_run(c, end, %d, %d, c->code_gen); }"
                      % (name, f, lab))
        table0.append("    { %s, %s, %s, %d, jit_da%d, jit_db%d, &jit_vf%d }," % (
            u32(pc), u32(dec.idle_head), name, len(mg.fn_deps[f]), f, f, f))
    qtable = []
    for pc, (lab, rem, target) in sorted(mg.qentries.items()):
        f = lab // mg.fn_nodes
        name = "qroot_%08x" % pc
        extern.append("static void %s(c66x_core *c, uint64_t end) { jit_refresh(c); jit_run(c, end, %d, %d, c->code_gen); }"
                      % (name, f, lab))
        qtable.append("    { { %s, %s, %s, %d, jit_da%d, jit_db%d, &jit_vf%d }, %d, %s }," % (
            u32(pc), u32(dec.idle_head), name, len(mg.fn_deps[f]), f, f, f, rem, u32(target)))
    ktable, kextern = [], []
    kind_w = a.kind_w
    for uid, k in enumerate(sorted(dec.kerns, key=lambda k: -k.cycles)):
        if k.cycles < a.kmin or len(ktable) >= a.kernels:
            break
        why_k = kernel_compilable(dec, k)
        if why_k:
            print("kernel 0x%08x (%d cycles) not compiled: %s" % (k.addr, k.cycles, why_k), file=sys.stderr)
            continue
        kg = NestGen(dec, k, a.nodes, uid, sites, kind_w, handler_number("H_SPLOOP")) if a.reloads and k.creg >= 0 else None
        if kg is None or kg.why:
            if kg is not None:
                print("kernel 0x%08x: reload not compiled: %s" % (k.addr, kg.why), file=sys.stderr)
            kg = KernelGen(dec, k, a.nodes, uid, sites, kind_w)
        code, nn = kg.generate()
        nodes += nn
        codes.append(code)
        dname = "0"
        if a.drain and k.dynlen > k.ii:
            dg = KernelGen(dec, k, a.nodes, uid, sites, kind_w, drain=True)
            dcode, dnn = dg.generate()
            nodes += dnn
            codes.append(dcode)
            dname = dg.name
            kextern.append("void %s(c66x_core *c, uint64_t end);" % dname)
        deps = sorted(kg.deps)
        n = kg.name
        kextern.append("void %s(c66x_core *c, uint64_t end);" % n)
        kextern.append("static const uint32_t %s_da[] = { %s };" % (n, ", ".join(u32(d) for d in deps)))
        blob = b"".join(dec.bytes32(d) or b"\0" * 32 for d in deps)
        kextern.append("static const uint8_t %s_db[] = { %s };" % (n, ", ".join(str(x) for x in blob)))
        kextern.append("static const uint8_t %s_bn[] = { %s };" % (n, ", ".join(str(len(p)) for p in k.body)))
        kextern.append("static const uint32_t %s_ba[] = { %s };" % (n, ", ".join(u32(x) for p in k.body for x in p) or "0"))
        ktable.append("    { %s, %d, %d, %d, %d, %d, %s_bn, %s_ba, %s, %d, %s_da, %s_db, %s }," % (
            u32(k.addr), k.kind, k.ii, k.dynlen, k.creg, k.cz, n, n, n, len(deps), n, n, dname))
    extern += kextern
    ltable = []
    for lg in lgens:
        lg.sites = sites
        code, nn = lg.generate()
        nodes += nn
        if a.copy_burst:
            from copy_fusion import fuse_copy
            code, fused = fuse_copy(code)
            print("loop 0x%08x: copy burst %s" % (lg.k.addr, "recognized" if fused else "not applicable"), file=sys.stderr)
        codes.append(code)
        n = lg.name
        deps = sorted(lg.deps)
        extern.append("void %s(c66x_core *c, uint64_t end);" % n)
        extern.append("static const uint32_t %s_da[] = { %s };" % (n, ", ".join(u32(d) for d in deps)))
        blob = b"".join(dec.bytes32(d) or b"\0" * 32 for d in deps)
        extern.append("static const uint8_t %s_db[] = { %s };" % (n, ", ".join(str(x) for x in blob)))
        ltable.append("    { %s, %s, %d, %s_da, %s_db }," % (u32(lg.k.addr), n, len(deps), n, n))
        print("loop 0x%08x: %d states, %d loading/ramp cycles, drain %d" % (lg.k.addr, nn, len(lg.cycles), len(lg.drain.cycles)),
              file=sys.stderr)
    nsites = max(len(sites), 1)
    # the regions, in chunks gcc builds in parallel
    nchunks = max(1, min(a.jobs, len(codes)))
    chunks = [[] for _ in range(nchunks)]
    sizes = [0] * nchunks
    for code in sorted(codes, key=len, reverse=True):
        i = sizes.index(min(sizes))
        chunks[i].append(code)
        sizes[i] += len(code)
    srcs = []
    for i, ch in enumerate(chunks):
        path = "%s.part%d.c" % (a.out, i)
        open(path, "w").write(prelude + "\nextern uint64_t jit_site_n[%d];\nextern c66x_insn *jit_ins[];\n" % nsites
                              + extern[0] + "\n\n" + "\n\n".join(ch) + "\n")
        srcs.append(path)
    main_parts = [prelude, "uint64_t jit_site_n[%d];" % nsites] + extern
    main_parts.append("static const c66x_jit_region regions[] = {\n%s\n};" % "\n".join(table or ["    { 0 }"]))
    main_parts.append("static const c66x_jit_kernel kernels[] = {\n%s\n};" % "\n".join(ktable or ["    { 0 }"]))
    main_parts.append("static const c66x_jit_region regions0[] = {\n%s\n};" % "\n".join(table0 or ["    { 0 }"]))
    main_parts.append(dispatch_table(mg))
    main_parts.append("static const c66x_jit_loop loops[] = {\n%s\n};" % "\n".join(ltable or ["    { 0 }"]))
    main_parts.append("static const c66x_jit_qregion qregions[] = {\n%s\n};" % "\n".join(qtable or ["    { { 0 } }"]))
    # C66X_JIT_SITES=<file>: the counted exit sites, written when the module unloads
    main_parts.append("static const uint32_t jit_site_pc[] = { %s };" % ", ".join(u32(p) for p, w in sites or [(0, "")]))
    main_parts.append("static const char *const jit_site_why[] = { %s };"
                      % ", ".join('"%s"' % w for p, w in sites or [(0, "")]))
    main_parts.append(SITES_DUMP % nsites)
    if NEAREST:
        main_parts.append('__attribute__((visibility("default"))) const uint32_t c66x_jit_nearest = 1;')
    main_parts.append('__attribute__((visibility("default"))) '
                      'const c66x_jit_module c66x_jit_exports = { C66X_JIT_ABI, %d, regions, %d, kernels, %d, regions0, '
                      '%d, loops, %d, qregions };' % (len(table), len(ktable), len(table0), len(ltable), len(qtable)))
    path = a.out + ".main.c"
    open(path, "w").write("\n\n".join(main_parts) + "\n")
    srcs.append(path)
    print("%d regions, %d clean entries, %d kernels, %d states, %d MB of C in %d files" % (len(table), len(table0), len(ktable), nodes,
                                                                        sum(sizes) >> 20, len(srcs)),
          file=sys.stderr)
    if a.no_cc:
        return
    # a packaged build names its bundled compiler here, e.g. '"C:/cdj/cc/bin/gcc.exe" --sysroot=C:/cdj/cc'
    cc = shlex.split(os.environ.get("C66X_JIT_CC", "gcc"))
    flags = ["-O%s" % a.opt] + JIT_CFLAGS + ["-I", CORE_DIR] + a.cflags.split()
    procs = [subprocess.Popen(cc + flags + ["-c", src, "-o", src[:-2] + ".o"]) for src in srcs]
    if any(p.wait() for p in procs):
        sys.exit("gcc failed")
    subprocess.check_call(cc + ["-shared", "-o", a.out + ".so"] + a.cflags.split()
                          + [src[:-2] + ".o" for src in srcs])
    print("built %s.so" % a.out, file=sys.stderr)


if __name__ == "__main__":
    main()

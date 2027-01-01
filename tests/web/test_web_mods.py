# SPDX-License-Identifier: GPL-2.0-or-later
"""web/mods.js, the browser's mod patcher, run in Node: on every published mod
it must write the bytes patch_image.py writes. A synthetic image
that holds each patch's signatures runs without any firmware; the real update
runs the same comparison when it is present."""
import contextlib
import io
import json
import os
import struct
import subprocess

import pytest

from helpers import path
from webnode import NODE, needs_node

import patch_image
import sigfind
import sigpatch
from sigfind import Anchor

REAL_UPD = path("..", "fw", "unzipped", "C2KNXS2.UPD")
MODEL = "cdj2000nxs2"
TOOLS = patch_image.IMAGES


def manifest():
    """The player's entry of the exported file."""
    with open(path("web", "mods.json"), encoding="utf-8") as fh:
        return json.load(fh)["players"][MODEL]


def patch_names(row_ids=None):
    """{target: [patch names]} of the given manifest rows, all of them by default."""
    names = {"main": [], "gui": []}
    for row in manifest()["mods"]:
        if row_ids is None or row["id"] in row_ids:
            for target, found in row["patches"].items():
                names[target] += found
    return names


def python_patch(target, data, names):
    """What the desktop tool writes, with the states of the patches."""
    report = {}
    with contextlib.redirect_stdout(io.StringIO()):
        out = TOOLS[target].patch(data, names, MODEL, report)
    return out, {name: state for name, (state, _) in report.items()}


def node_patch(tmp, jobs):
    """Run [(target, image bytes, names)] through mods.js: [(bytes, states)]."""
    spec = []
    for k, (target, data, names) in enumerate(jobs):
        src, out = tmp / f"in{k}.bin", tmp / f"out{k}.bin"
        src.write_bytes(data)
        spec.append({"model": MODEL, "target": target, "input": str(src), "output": str(out), "names": names})
    (tmp / "jobs.json").write_text(json.dumps(spec))
    run = subprocess.run([NODE, path("web", "test_mods.mjs"), "patch", str(tmp / "jobs.json")],
                         capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr
    return [((tmp / f"out{k}.bin").read_bytes(), {n: state for n, (state, _) in report.items()})
            for k, report in enumerate(json.loads(run.stdout))]


def compare(tmp, target, data, groups):
    """Every group of patch names patched by both; the bytes and states agree.
    Returns how many patches the desktop tool applied."""
    got = node_patch(tmp, [(target, data, names) for names in groups])
    applied = 0
    for names, (out, states) in zip(groups, got):
        want, want_states = python_patch(target, data, names)
        assert states == want_states, names
        assert out == want, names
        applied += sum(state == "applied" for state in want_states.values())
    return applied


def test_manifest_leaves_out_held_back_and_emulator_only_mods():
    from scripts.web import export_mods
    held_back = export_mods.held_back_mods()
    ids = {row["id"] for row in manifest()["mods"]}
    assert not held_back & ids
    assert not {"high_fps", "live_clock"} & ids
    held_routines = {name for mod in held_back for name in export_mods.mod_patches(mod)}
    offered = set(manifest()["main"]["routines"]) | set(manifest()["gui"]["routines"])
    assert not held_routines & offered


# -- a synthetic image holding the signatures the patches look for -------------

BLOCK = 0x400
POOL = 0x300


class Synthetic:
    """An image of erased flash with each signature, anchor and table the
    selected patches search for written in, and the literal pools their
    pc-relative loads read. `addr` maps a file offset to the address the
    firmware sees it at."""

    def __init__(self, tool, size, code_at, addr):
        self.profile = tool.sets[MODEL].profile
        self.order = self.profile.byteorder
        self.d = bytearray(b"\xff" * size)
        self.next = code_at
        self.addr = addr
        self.placed = {}

    def put_sig(self, sig, mod=None):
        """File offset of `sig`, written once however many patches name it. A
        mod's span goes where its call fits: the call's literal needs the
        span to start on the right side of a word boundary."""
        key = tuple(sig)
        if key in self.placed:
            return self.placed[key]
        base = self.next
        if mod and not self.call_fits(mod, base):
            base += 2
        self.next += BLOCK
        pool = base + POOL
        # one value per signature, so the imports that read it are told apart
        struct.pack_into(self.order + "I", self.d, pool, 0x08001000 + 0x10 * len(self.placed))
        for i, op in enumerate(sig):
            at = base + 2 * i
            if sigfind.is_pcrel_load(op):
                pc = self.addr(at)
                op = op & 0xFF00 | (self.addr(pool) - ((pc & ~3) + 4)) // 4
            struct.pack_into(self.order + "H", self.d, at, op)
        self.placed[key] = base
        return base

    def call_fits(self, mod, base):
        site, resume = self.addr(base + 2 * mod.start), self.addr(base + 2 * mod.end)
        try:
            sigpatch.call_site(mod, site, resume, 0, self.order, jump=mod.hook)
        except sigfind.NotApplied:
            return False
        return True

    def put_anchor(self, anchor):
        if anchor.after:
            self.put_anchor(anchor.after)
        self.put_sig(anchor.sig)

    def put_mod(self, mod):
        self.put_sig(mod.sig, mod)
        for _, source in mod.imports:
            if isinstance(source, Anchor):
                self.put_anchor(source)

    def put_table(self, table):
        at = self.next
        self.next += BLOCK * 4
        lo = at - table.before
        self.d[at:at + len(table.table)] = table.table
        edits = table.edits({}) if callable(table.edits) else table.edits
        free = [(lo, at), (at + len(table.table), lo + table.reach)]
        for edit in edits:
            for _ in range(edit.count):
                for k, (start, end) in enumerate(free):
                    if end - start >= len(edit.old):
                        self.d[start:start + len(edit.old)] = edit.old
                        free[k] = (start + len(edit.old), end)
                        break


def synthetic_main():
    patches = patch_image.PATCH_SETS["main"][MODEL]
    flash_base = patches.profile.flash_base
    image = Synthetic(TOOLS["main"], 0x80000, 0x1000, lambda off: flash_base + off)
    for name, mod in sorted(patches.mods.items()):
        image.put_mod(mod)
    for table in patches.tables.values():
        image.put_table(table)
    assert image.next < 0x40000
    return bytes(image.d)


def synthetic_gui(words=()):
    """`words` stand at the end of the loaded segment, for the firmware's own
    descriptions of its memory; the zero-filled area is 0x1C010000-0x1C010400."""
    patches = patch_image.PATCH_SETS["gui"][MODEL]
    profile = patches.profile
    seg_off, seg_size, dest = 0x200, 0x10000, profile.ram_base
    image = Synthetic(TOOLS["gui"], 0x20000, seg_off, lambda off: dest + off - seg_off)
    for mod in patches.mods.values():
        image.put_mod(mod)
    for table in patches.tables.values():
        image.put_table(table)
    assert image.next < seg_off + seg_size
    # the first group of the load table: one copy, two unused, the zero-fill record
    records = [(dest, profile.flash_base + seg_off, seg_size), (0, 0, 0), (0, 0, 0), (dest + seg_size, 0x400, 0)]
    for k, record in enumerate(records):
        struct.pack_into(profile.byteorder + "III", image.d, profile.loadtab_off + 12 * k, *record)
    for k in range(4, profile.loadtab_n):
        struct.pack_into(profile.byteorder + "III", image.d, profile.loadtab_off + 12 * k, 0, 0, 0)
    image.d[seg_off + seg_size:] = b"\xff" * (len(image.d) - seg_off - seg_size)
    struct.pack_into(">%dI" % len(words), image.d, seg_off + seg_size - 4 * len(words), *words)
    return bytes(image.d)


@needs_node
@pytest.mark.parametrize("target, build", [("main", synthetic_main), ("gui", synthetic_gui)])
def test_synthetic_image_patches_like_python(tmp_path, target, build):
    data = build()
    names = patch_names()[target]
    groups = [[name] for name in names] + [names]
    applied = compare(tmp_path, target, data, groups)
    # a synthetic image that no patch fits would agree vacuously
    assert applied > len(names)


@needs_node
@pytest.mark.parametrize("room, applied", [(0x4000, True), (0x40, False)])
def test_a_segment_behind_the_ram_ones_moves_the_routines_like_python(tmp_path, room, applied):
    """Where the RAM segments' source is followed by another segment's, the
    routines go behind the last one, or nowhere when the image ends there."""
    profile = TOOLS["gui"].sets[MODEL].profile
    data = bytearray(synthetic_gui())
    src = 0x200 + 0x10000                               # right behind the RAM segment's source
    data[src:src + 0x1000] = bytes(range(1, 129)) * 32
    struct.pack_into(profile.byteorder + "III", data, profile.loadtab_off + 12 * 4,
                     0x0C000000, profile.flash_base + src, 0x1000)
    del data[src + 0x1000 + room:]
    names = [n for n in patch_names()["gui"] if n in TOOLS["gui"].sets[MODEL].mods]
    assert bool(compare(tmp_path, "gui", bytes(data), [[names[0]], names])) is applied


# The XDJ-XZ mixer's own pool for USB MIDI, 0x80 blocks of 0x20C bytes in 0x1400
# bytes of room, which wrote over a routine put right behind the zero-filled area.
POOL_PAST_THE_END = (0, 0x80, 0x20C, 0x1C010008)
THREAD = (0x1C000100, 5, 0x400, 0x1C010008)
TABLE = (0x1C010000, 0x1C010800, 0x1C010004)
ALIASES = tuple(v | 0x20000000 for v in TABLE)
OUTSIDE = (0, 0x1000, 0x10000, 0x1C010008)      # ends behind the RAM: no pool


@needs_node
@pytest.mark.parametrize("words, dest", [((), 0x1C011000), (POOL_PAST_THE_END, 0x1C021000), (THREAD, 0x1C011000),
                                         (OUTSIDE, 0x1C011000), (TABLE, None), (ALIASES, None)])
def test_routines_stay_out_of_the_memory_the_firmware_describes(tmp_path, words, dest):
    data, names, report = synthetic_gui(words), patch_names()["gui"], {}
    compare(tmp_path, "gui", data, [names])
    out = TOOLS["gui"].patch(data, names, MODEL, report)
    if dest is None:
        placed = [reason for state, reason in report.values() if "not proven free: the firmware names 0x" in reason]
        assert placed and not any("on-chip" in reason for _, reason in report.values())
    else:
        profile = TOOLS["gui"].sets[MODEL].profile
        assert struct.unpack_from(">I", out, profile.loadtab_off + 12)[0] == dest
        again = {}
        assert TOOLS["gui"].patch(out, names, MODEL, again) == out


@needs_node
def test_the_words_the_routines_share_must_be_free(tmp_path):
    """key_shift keeps its text 0x4B00 before the end of MAIN's erased range."""
    data, profile = bytearray(synthetic_main()), TOOLS["main"].sets[MODEL].profile
    run = sigfind.largest_erased_run(sigfind.Image(profile, bytes(data)))
    # a mov.l r0 that loads an address in there, and its literal
    struct.pack_into("<HHI", data, 0x800, 0xD000, 0x0009, profile.flash_base + run.end() - 0x4000)
    names, report = patch_names()["main"], {}
    compare(tmp_path, "main", bytes(data), [names])
    out = TOOLS["main"].patch(bytes(data), names, MODEL, report)
    assert any("the words the routines share" in reason for _, reason in report.values())
    assert out[run.start():run.end()] == data[run.start():run.end()]


@needs_node
def test_an_earlier_patch_in_such_a_place_is_not_added_to(tmp_path):
    names = patch_names()["gui"]
    earlier = next(name for name in names if name in TOOLS["gui"].sets[MODEL].mods
                   and TOOLS["gui"].sets[MODEL].mods[name].what == "3-band overview strip")
    data = bytearray(TOOLS["gui"].patch(synthetic_gui(), [earlier], MODEL))
    end = 0x200 + 0x10000
    struct.pack_into(">4I", data, end - 16, *POOL_PAST_THE_END)
    report = {}
    compare(tmp_path, "gui", bytes(data), [names])
    TOOLS["gui"].patch(bytes(data), names, MODEL, report)
    assert any("patch from the stock image" in reason for _, reason in report.values())


# -- the real update ----------------------------------------------------------

@pytest.fixture(scope="module")
def real_images(tmp_path_factory):
    if not NODE or not os.path.exists(REAL_UPD):
        pytest.skip("no node on PATH or fw/unzipped/C2KNXS2.UPD not present")
    if not os.path.exists(path("web", "firmware.js")):
        pytest.skip("this tree has no emulator page to unpack the update with")
    folder = tmp_path_factory.mktemp("unpacked")
    run = subprocess.run([NODE, path("web", "test_mods.mjs"), "unpack", REAL_UPD, str(folder)],
                         capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stderr
    return {"main": (folder / "main_unpacked.bin").read_bytes(), "gui": (folder / "gui_unpacked.bin").read_bytes()}


def test_real_update_patches_like_python(tmp_path, real_images, monkeypatch):
    monkeypatch.delenv("CDJ_3000X_PID", raising=False)
    rows = [row["id"] for row in manifest()["mods"]]
    for target, data in real_images.items():
        groups = [patch_names({row})[target] for row in rows if patch_names({row})[target]]
        groups.append(patch_names()[target])
        compare(tmp_path, target, data, groups)

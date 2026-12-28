# SPDX-License-Identifier: GPL-2.0-or-later
"""web/mods.js, the browser's mod patcher, run in Node: on every published mod
it must write the bytes patch_main.py and patch_gui.py write. A synthetic image
that holds each patch's signatures runs without any firmware; the real update
runs the same comparison when it is present."""
import contextlib
import io
import json
import os
import struct
import subprocess
import sys

import pytest

from helpers import path
from webnode import NODE, needs_node

for sub in ("modtools", os.path.join("scripts", "firmware"), ""):
    if path(sub) not in sys.path:
        sys.path.insert(0, path(sub))

import patch_gui  # noqa: E402
import patch_main  # noqa: E402
import sigfind  # noqa: E402
import sigpatch  # noqa: E402
from sigfind import Anchor  # noqa: E402

REAL_UPD = path("..", "fw", "unzipped", "C2KNXS2.UPD")
MODEL = "cdj2000nxs2"
TOOLS = {"main": patch_main, "gui": patch_gui}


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
    sys.path.insert(0, path("scripts", "web"))
    import export_mods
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
        self.profile = tool.PATCH_SETS[MODEL].profile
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
    patches = patch_main.PATCH_SETS[MODEL]
    flash_base = patches.profile.flash_base
    image = Synthetic(patch_main, 0x80000, 0x1000, lambda off: flash_base + off)
    for name, mod in sorted(patches.mods.items()):
        image.put_mod(mod)
    for table in patches.tables.values():
        image.put_table(table)
    assert image.next < 0x40000
    return bytes(image.d)


def synthetic_gui():
    patches = patch_gui.PATCH_SETS[MODEL]
    profile = patches.profile
    seg_off, seg_size, dest = 0x200, 0x10000, profile.ram_base
    image = Synthetic(patch_gui, 0x20000, seg_off, lambda off: dest + off - seg_off)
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

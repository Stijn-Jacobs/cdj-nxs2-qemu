# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/mod-template/, the folder a mod author copies to mods/<mod>/: nothing
loads it where it is, and copied into a mods/ tree it is a well-formed mod
(its row parses, its patch.py declares the routine its knob and files name,
and the committed .bin is the .s assembled)."""
import glob
import importlib.util
import os
import shutil
import subprocess
import sys
from collections import namedtuple

import pytest

from helpers import path

EMU = path()
if EMU not in sys.path:
    sys.path.insert(0, EMU)

import modelfw  # noqa: E402
import sigpatch  # noqa: E402
from launcher import mods  # noqa: E402
from launcher.layout import Layout  # noqa: E402

TEMPLATE = path("docs", "mod-template")
MODEL = "cdj2000nxs2"
AS = shutil.which("sh4-linux-gnu-as")


def load_patch():
    """The template's patch.py, without leaving a __pycache__ in docs/."""
    spec = importlib.util.spec_from_file_location("mod_template_patch", os.path.join(TEMPLATE, MODEL, "patch.py"))
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


def test_nothing_loads_the_template_where_it_is():
    assert "mod-template" not in {m.key for m in mods.load(Layout())}
    assert "example" not in modelfw.declared_mods("main").get(MODEL, {})
    assert not glob.glob(os.path.join(EMU, "mods", "*", MODEL, "main_example.s"))


def test_copied_into_mods_it_is_a_row_for_the_nxs2(tmp_path):
    shutil.copytree(TEMPLATE, tmp_path / "mods" / "my_mod")
    lay = namedtuple("Lay", "emu")(str(tmp_path))
    (row,) = mods.load(lay)
    assert row.key == "my_mod"
    assert mods.supports(row, MODEL)
    assert (row.on, row.off, row.default) == ("1", "0", "off")
    assert mods.env_names(row.env) == ["CDJ_MAIN_EXAMPLE"]


def test_its_routine_is_the_one_its_knob_and_files_name():
    decl = load_patch()
    assert set(decl.MODS) == {"example"}
    mod = decl.MODS["example"]
    assert isinstance(mod, sigpatch.Mod)
    assert mod.target == "main" and mod.hook and mod.fw_versions == ("1.87",)
    # boot_deck.py patches main routine <name> in while CDJ_MAIN_<NAME> is 1
    with open(os.path.join(TEMPLATE, "mod.conf"), encoding="utf-8") as f:
        assert "MOD_ENV=CDJ_MAIN_EXAMPLE\n" in f.read()
    for ext in (".s", ".bin"):
        assert os.path.isfile(os.path.join(TEMPLATE, MODEL, "main_example" + ext))


def test_its_hook_site_is_the_shared_status_send():
    from players.cdj2000nxs2.firmware import STATUS_SEND
    mod = load_patch().MODS["example"]
    assert (mod.sig, mod.start, mod.end) == (STATUS_SEND["sig"], STATUS_SEND["start"], STATUS_SEND["end"])


def test_the_committed_bin_is_rts_nop():
    with open(os.path.join(TEMPLATE, MODEL, "main_example.bin"), "rb") as f:
        assert f.read() == bytes.fromhex("0b000900")   # rts; nop, little-endian


@pytest.mark.skipif(not AS, reason="no sh4-linux-gnu-as")
def test_the_committed_bin_is_its_s_assembled(tmp_path):
    obj, out = tmp_path / "ex.o", tmp_path / "ex.bin"
    subprocess.run([AS, "--isa=sh4", "-little", "-o", str(obj),
                    os.path.join(TEMPLATE, MODEL, "main_example.s")], check=True)
    subprocess.run(["sh4-linux-gnu-objcopy", "-O", "binary", str(obj), str(out)], check=True)
    with open(os.path.join(TEMPLATE, MODEL, "main_example.bin"), "rb") as f:
        assert out.read_bytes() == f.read()

# SPDX-License-Identifier: GPL-2.0-or-later
"""The 78K0R (hw/dj/78k0r): its own C tests of the decoder, the instructions
and the KG3's peripherals, and the offline runner on the registers an FPGA
shares between chips (tests/test_window.py there)."""

import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hw", "dj", "78k0r")
CORE = ["k0r_core.c", "k0r_exec.c", "k0r_decode.c", "k0r_kx3.c", "k0r_kx3_sfr.c"]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    cc = shutil.which("gcc") or shutil.which("cc")
    if not cc:
        pytest.skip("no C compiler")
    out = tmp_path_factory.mktemp("k0r")

    def build(source):
        name = os.path.splitext(os.path.basename(source))[0]
        exe = out / (name + (".exe" if os.name == "nt" else ""))
        subprocess.run([cc, "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror", "-I.",
                        source, *CORE, "-o", str(exe)], cwd=HERE, check=True, timeout=300)
        return exe
    return build


@pytest.mark.parametrize("name", ["decode_test", "exec_test", "kx3_test"])
def test_the_cores_own_tests(built, name):
    r = subprocess.run([str(built("tests/%s.c" % name))], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_two_chips_meet_in_the_fpgas_registers(built):
    folder = os.path.dirname(built("k0rrun.c"))
    r = subprocess.run([sys.executable, os.path.join(HERE, "tests", "test_window.py"), folder],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr

# SPDX-License-Identifier: GPL-2.0-or-later
"""The fence of the tests: what it keeps them out of, and what it leaves alone."""

import os
import shutil
import subprocess
import tempfile

import pytest

import fence
from launcher import host, layout, vm

HOME = os.path.expanduser("~")
BUILD = os.path.join(fence.EMU, "build.sh")


@pytest.fixture
def refused(request):
    """What the test below was refused, which here is no failure."""
    before = len(request.config.fence.refused)
    yield request.config.fence.refused
    del request.config.fence.refused[before:]


@pytest.mark.parametrize("write", [
    lambda: open(os.path.join(HOME, "cdj-fence"), "w"),
    lambda: os.makedirs(os.path.join(HOME, "c14gen", "curated")),
    lambda: os.remove(os.path.join(HOME, "qemu-build", "qemu-system-sh4")),
    lambda: os.replace(__file__, os.path.join(HOME, "cdj-fence")),
    lambda: shutil.rmtree(os.path.join(HOME, "qemu-build-of-nobody")),
    lambda: open(os.path.join(fence.EMU, "cdj.conf"), "a"),
    lambda: open(os.path.join(fence.EMU, "logs", "xdjaz.log"), "w"),
    lambda: open(os.path.join(os.path.dirname(fence.EMU), "extract", "flash.bin"), "r+b"),
    lambda: open(os.path.join(host.rig_tmp(), "cdj-vm-xdjaz-1.pid"), "w"),
    lambda: subprocess.run(["bash", BUILD, "vm"]),
    lambda: subprocess.run(["bash", host.posix(BUILD), "vm"]),
])
def test_the_real_places_are_refused(refused, write):
    with pytest.raises(PermissionError, match="a test may not touch"):
        write()
    assert refused


@pytest.mark.skipif(not host.is_windows(), reason="Windows build trees are on the drive's root")
def test_the_windows_build_trees_are_refused(refused):
    with pytest.raises(PermissionError, match="a test may not touch"):
        open("C:/qemu-build-mingw/qemu-system-sh4.exe", "ab")


def test_what_a_test_uses_is_free(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "a.log").write_text("a")
    shutil.rmtree(tmp_path / "logs")
    with open(__file__, "rb") as f:
        assert f.read(1)


def test_a_new_folder_beside_the_run_files_is_the_tests_own():
    made = tempfile.mkdtemp(prefix="cdj-fence-", dir=host.rig_tmp())
    with open(os.path.join(made, "a"), "w") as f:
        f.write("a")
    shutil.rmtree(made)


def test_the_defaults_are_in_the_empty_home(empty_home, request):
    lay = layout.Layout()
    for path in (host.home(), lay.jit_cache):
        assert os.path.normpath(path).startswith(str(empty_home))
    # On Windows the build trees are on the drive's root, which is fenced.
    tree = vm.build_tree({})
    assert os.path.normpath(tree).startswith(str(empty_home)) or request.config.fence.real(tree)

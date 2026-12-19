# SPDX-License-Identifier: GPL-2.0-or-later
"""The home folder and the QEMU DLLs the launcher and its scripts use when
started from Git Bash instead of MSYS2's own shell: the MSYS2 home, where the
DSP modules and the build trees are, and MSYS2's mingw64/bin first on PATH."""
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import host  # noqa: E402


# --- a shell that is not MSYS2's (Git Bash) ----------------------------------

@pytest.fixture
def fake_msys2(tmp_path, monkeypatch):
    root = tmp_path / "msys64"
    (root / "home" / "dj").mkdir(parents=True)
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(host, "_msys2_root", lambda: str(root))
    monkeypatch.setattr(host, "native", lambda p: str(p).replace("\\", "/") if not str(p).startswith("/home")
                        else str(root / "home" / "dj"))
    return root


def test_home_from_git_bash_is_the_msys2_home(fake_msys2):
    env = {"HOME": "/c/Users/dj", "USERNAME": "dj"}
    assert host.home(env) == str(fake_msys2 / "home" / "dj")


def test_home_from_msys2_is_left_alone(fake_msys2):
    env = {"HOME": "/home/dj", "USERNAME": "dj"}
    assert host.home(env) == str(fake_msys2 / "home" / "dj")


def test_home_without_msys2_home_folder_is_kept(fake_msys2, tmp_path):
    env = {"HOME": "/c/Users/other", "USERNAME": "other"}
    assert host.home(env) == "/c/Users/other"


def test_child_scripts_get_the_msys2_home_from_git_bash(fake_msys2, monkeypatch):
    from launcher import chain
    env = chain.launcher_env({"HOME": "/c/Users/dj", "USERNAME": "dj"})
    assert env["HOME"] == str(fake_msys2 / "home" / "dj")
    env = chain.launcher_env({"HOME": "/home/dj", "USERNAME": "dj"})
    assert env["HOME"] == "/home/dj"


def test_home_off_windows_is_home(monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: False)
    assert host.home({"HOME": "/home/x", "USERNAME": "x"}) == "/home/x"


# --- the QEMU's DLLs ----------------------------------------------------------

def test_qemu_dlls_go_first_on_a_git_bash_path(fake_msys2):
    dlls = str(fake_msys2 / "mingw64" / "bin")
    git = "C:/Program Files/Git/mingw64/bin"
    env = host.with_qemu_dlls({"PATH": os.pathsep.join([git, dlls, "C:/Windows"])})
    assert env["PATH"].split(os.pathsep) == [dlls, git, "C:/Windows"]


def test_qemu_dlls_added_when_missing(fake_msys2):
    env = host.with_qemu_dlls({"PATH": "C:/Windows"})
    assert env["PATH"].split(os.pathsep)[0] == str(fake_msys2 / "mingw64" / "bin")


def test_a_package_keeps_its_path(fake_msys2):
    env = {"PATH": "C:/Windows"}
    assert host.with_qemu_dlls(env, packaged=True) == env


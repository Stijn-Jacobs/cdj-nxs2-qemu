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

from launcher import chain, host  # noqa: E402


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
    git = "/git/mingw64/bin"
    env = host.with_qemu_dlls({"PATH": os.pathsep.join([git, dlls, "/windows"])})
    assert env["PATH"].split(os.pathsep) == [dlls, git, "/windows"]


def test_qemu_dlls_added_when_missing(fake_msys2):
    env = host.with_qemu_dlls({"PATH": "C:/Windows"})
    assert env["PATH"].split(os.pathsep)[0] == str(fake_msys2 / "mingw64" / "bin")


def test_a_package_keeps_its_path(fake_msys2):
    env = {"PATH": "C:/Windows"}
    assert host.with_qemu_dlls(env, packaged=True) == env


def test_a_wav_the_player_left_open_gets_its_sizes(tmp_path):
    import struct
    import wave
    path = tmp_path / "run.wav"
    head = b"RIFF" + bytes(4) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16) + b"data" + bytes(4)
    path.write_bytes(head + bytes(4000) + b"\1\2")
    host.finish_wav("wav,id=a,path=%s,mixing-engine=off" % path)
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, 44100, 1000)
    done = path.read_bytes()
    host.finish_wav("wav,path=%s" % path)
    assert path.read_bytes() == done
    host.finish_wav("none")
    host.finish_wav(None)


def test_no_load_average_is_asked_for_on_windows(monkeypatch):
    """Windows has none, and a `cut` from MSYS2 or Git on the PATH took up to 33 s to say 0.00."""
    asked = []
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setattr(chain.subprocess, "run", lambda argv, **kw: asked.append(argv))
    assert chain.loadavg() == ""
    assert asked == []

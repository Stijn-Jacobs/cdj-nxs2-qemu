# SPDX-License-Identifier: GPL-2.0-or-later
"""Keeps the tests out of what the person running them has: their home folder,
the build trees and code caches (the launcher finds those by default when a
test names no other), this checkout's settings, logs and firmware images.

The home folder the tests see is an empty one, and a test that still writes to
the real places, or starts this checkout's build, fails with the path."""

import os
import re
import site
import tempfile

import pytest

from launcher import host

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILDS = ("QEMU_BUILD", "QEMU_EB_BUILD", "QEMU_VM_BUILD", "QEMU_M68K_BUILD", "LINUX_BUILD", "C66X_JIT_LIBDIR")
WRITES = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
# The argument that names what each changes, and the one that holds the folder
# a relative name is in.
CHANGES = {"os.mkdir": (0, 2), "os.remove": (0, 1), "os.rmdir": (0, 1), "os.truncate": (0, None), "os.rename": (1, 3),
           "os.link": (1, 3), "os.symlink": (1, 2), "shutil.rmtree": (0, 1)}
BUILD_SCRIPT = re.compile(r"(setup|build|scripts/build/build_\w+)\.sh$")


def _plain(path):
    return os.path.normcase(os.path.abspath(path))


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _own():
    """The folders no test writes to, whatever they are in."""
    root = os.path.dirname(EMU)
    own = [os.path.join(EMU, name) for name in ("cdj.conf", "logs", "extract", "tools")]
    own += [os.path.join(root, name) for name in ("extract", "fw")]
    own += [host.native(os.environ[name]) for name in BUILDS if os.environ.get(name)]
    return [_plain(p) for p in own]


class Fence:
    def __init__(self):
        self.own = _own()
        self.homes = {_plain(h) for h in (os.path.expanduser("~"), host.home(), host.msys2_home()) if h}
        # Both may be inside the home folder.
        self.free = [_plain(EMU), _plain(tempfile.gettempdir())]
        self.trees = _plain("C:/qemu-build") if host.is_windows() else None
        self.run_files = _plain(os.path.join(host.rig_tmp(), "cdj-"))
        # Beside a run's files: the folders the tests made there themselves.
        self.made = set()
        self.refused = []

    def real(self, path):
        path = _plain(path)
        if any(_inside(path, p) for p in self.own):
            return True
        if path.startswith(self.run_files):
            return not any(_inside(path, p) for p in self.made)
        if self.trees and path.startswith(self.trees):
            return True
        return any(_inside(path, h) for h in self.homes) and not any(_inside(path, p) for p in self.free)

    def refuse(self, what):
        self.refused.append(what)
        raise PermissionError("a test may not touch " + what)

    def watch(self, event, args):
        if event == "open":
            path, _mode, flags = args
            changed = path if isinstance(flags, int) and flags & WRITES else None
        elif event in CHANGES:
            at, folder = CHANGES[event]
            changed = args[at]
            # shutil.rmtree names what it removes relative to an open folder.
            if folder is not None and len(args) > folder and args[folder] not in (None, -1):
                return
        elif event == "subprocess.Popen":
            self.program(args[1])
            return
        else:
            return
        if isinstance(changed, (str, bytes, os.PathLike)):
            changed = os.fsdecode(changed)
            if event == "os.mkdir" and _plain(changed).startswith(self.run_files) and not os.path.lexists(changed):
                self.made.add(_plain(changed))
            # Python's own cache of a module it imports.
            if "__pycache__" not in changed and changed != os.devnull and self.real(changed):
                self.refuse(changed)

    def program(self, argv):
        words = re.findall(r'"[^"]*"|\S+', argv) if isinstance(argv, str) else [os.fsdecode(a) for a in argv]
        if os.path.splitext(os.path.basename(words[0].strip('"')))[0].lower() == "cygpath":
            return      # it only rewrites the name it is given
        for word in words:
            # A Windows path as bash has it, /c/..., is C:/... here.
            path = re.sub(r"^/(\w)/", r"\1:/", word.strip('"')) if host.is_windows() else word
            script = _plain(path)[len(_plain(EMU)) + 1:] if _inside(_plain(path), _plain(EMU)) else ""
            if BUILD_SCRIPT.fullmatch(script.replace(os.sep, "/")) and "--dry-run" not in words:
                self.refuse(path)


@pytest.fixture(scope="session")
def empty_home(tmp_path_factory):
    return tmp_path_factory.mktemp("home")


@pytest.fixture(autouse=True)
def fenced(request, monkeypatch, empty_home):
    """An empty home folder, no build tree of the user's by name, and a failure
    for what was refused, also where the program went on without it."""
    # The packages a child Python finds are the ones this one has.
    monkeypatch.setenv("PYTHONUSERBASE", site.getuserbase())
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(empty_home))
    # host.home() looks for the MSYS2 home of this user.
    monkeypatch.setenv("USERNAME", "cdj-tests")
    for name in BUILDS + ("CDJ_DATA", "CDJ_ROOT", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    fence = request.config.fence
    before = len(fence.refused)
    yield
    assert not fence.refused[before:], "touched the user's own files"

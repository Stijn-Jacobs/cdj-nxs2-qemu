# SPDX-License-Identifier: GPL-2.0-or-later
"""Which of this computer's ports are whose, for every player started on it.

A port that is free when a launcher looks is not taken until the program it is
for opens it, seconds later, and another start can choose the same one in
between. So a launcher reserves a port before it hands it out: a lock on that
port's byte of one file every start shares. The system drops the locks of a
process that ends, however it ends, so nothing is left behind to clean up.

A socket that goes by a name (a deck's monitors, its panel keys and state) has
the port its name hashes to when that is free, else the next free one. claim()
writes down which, and lookup() is how every other program finds it, as long as
the start that claimed it runs.

It needs nothing but the standard library: the launcher and the tools beside
this file import it, and it must be the same module for both of them.
"""

import os
import socket
import sys
import tempfile
import time
import urllib.parse

try:
    import msvcrt
except ImportError:
    msvcrt = None
    import fcntl

HOST = "127.0.0.1"
LOWEST, HIGHEST = 1024, 65535
# The process whose claims a program it started may use as its own.
OWNER = "CDJ_PORTS_OWNER"
# Where in the file each lock is: a byte a port, then a byte a name.
AT = {"tcp": 0, "udp": 1 << 16}
NAMES_AT, NAMES = 1 << 20, 1 << 30

_files = {}         # folder -> (descriptor or None, the bytes this process holds)


class NameTaken(Exception):
    """Another start that is still running has this name."""


class OtherDeck(ConnectionError):
    """What is on the port is not what was asked for."""


def folder():
    """The same for every start of this user, whatever its TMPDIR is."""
    if os.environ.get("CDJ_PORTS_DIR"):
        return os.environ["CDJ_PORTS_DIR"]
    if os.name == "nt" or os.environ.get("LOCALAPPDATA"):
        return os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "cdj-ports")
    return "/tmp/cdj-ports-%d" % os.getuid()


def _file():
    """One descriptor a process: closing any other on the same file would drop
    this process's locks where they are the POSIX ones."""
    where = folder()
    if where not in _files:
        try:
            os.makedirs(where, mode=0o700, exist_ok=True)
            fd = os.open(os.path.join(where, "ports.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            fd = None       # nowhere to write: only what is in use is seen then
        _files[where] = (fd, set())
    return _files[where]


def _lock(at, on=True):
    fd, held = _file()
    if fd is None:
        return True
    try:
        if msvcrt:
            os.lseek(fd, at, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK if on else msvcrt.LK_UNLCK, 1)
        else:
            # Counted from the start of the file, not from where lseek left it.
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if on else fcntl.LOCK_UN, 1, at)
    except OSError:
        return False
    return True


def _hold(at):
    held = _file()[1]
    if at in held or not _lock(at):
        return False
    held.add(at)
    return True


def _drop(at):
    held = _file()[1]
    if at in held:
        held.discard(at)
        _lock(at, False)


def _held(at):
    """Whether a process that runs, this one or another, holds the byte."""
    if at in _file()[1]:
        return True
    if not _lock(at):
        return True
    _lock(at, False)
    return False


def in_use(port, kind="tcp"):
    """Whether a program has the port open now."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM if kind == "tcp" else socket.SOCK_DGRAM)
    try:
        if kind == "tcp" and os.name != "nt":
            # Without it a connection that just ended keeps a free port from us.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST, port))
    except OSError:
        return True
    finally:
        s.close()
    return False


def reserve(port, kind="tcp", busy=in_use):
    """Keep the port for this process until it ends; False when it is another's."""
    at = AT[kind] + port
    if not _hold(at):
        return False
    if busy(port, kind):
        _drop(at)
        return False
    return True


def release(port, kind="tcp"):
    _drop(AT[kind] + port)


def reserved(port, kind="tcp"):
    """Whether a start that runs keeps this port."""
    return _held(AT[kind] + port)


def pick(wanted, kind="tcp", count=1, step=1, ranges=(), tries=2000, keep=True, busy=in_use):
    """`wanted`, or the next base by `step` where base .. base+count-1 are all
    outside the system's reserved `ranges`, not in use and no other start's;
    None when there is none. They are this process's then, unless not `keep`:
    a port that another program is to reserve for itself."""
    base = wanted
    for _ in range(tries):
        ports = range(base, base + count)
        base += step
        if ports[0] < LOWEST or ports[-1] > HIGHEST or any(lo <= p <= hi for p in ports for lo, hi in ranges):
            continue
        got = []
        for p in ports:
            if not reserve(p, kind, busy):
                break
            got.append(p)
        whole = len(got) == count
        if not whole or not keep:
            for p in got:
                release(p, kind)
        if whole:
            return ports[0]
    return None


# -- names --------------------------------------------------------------------


def stem(name):
    """What a name is known by: no folder and no ".sock", since an MSYS2 shell
    rewrites /tmp/... into a Windows path."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return base[:-5] if base.endswith(".sock") else base


def fnv(text):
    h = 2166136261
    for b in text.encode():
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def _entry(name, kind):
    return os.path.join(folder(), "%s-%s" % (kind, urllib.parse.quote(stem(name), safe="")))


def _name_at(name, kind):
    return NAMES_AT + fnv(kind + stem(name)) % NAMES


def _written(name, kind):
    """(port, owner) as the claim wrote them, or None."""
    try:
        with open(_entry(name, kind), encoding="utf-8") as f:
            port, owner = f.read().split()
        return int(port), owner
    except (OSError, ValueError):
        return None


def lookup(name, kind="tcp"):
    """The port of `name` while the start that claimed it runs, else None."""
    if not os.path.isfile(_entry(name, kind)) or not _held(_name_at(name, kind)):
        return None
    got = _written(name, kind)
    return got and got[0]


def find(name, usual, kind="tcp"):
    """Where a client looks for `name`: lookup(), or for a name nobody claimed
    its usual port. OtherDeck when a start keeps that one for something else."""
    port = lookup(name, kind)
    if port:
        return port
    if reserved(usual, kind):
        raise OtherDeck("%s is not running; its usual port, %s %d, is another player's now"
                        % (stem(name), kind.upper(), usual))
    return usual


def claim(name, wanted, kind="tcp", ranges=()):
    """The port `name` has from now on, `wanted` when that is free, for as long
    as this process runs. A name that the start this one is part of has claimed
    keeps its port; NameTaken when it is another start's."""
    at = _name_at(name, kind)
    if at in _file()[1]:
        return _written(name, kind)[0]
    if not _hold(at):
        for _ in range(20):         # its owner may be about to write it
            got = _written(name, kind)
            if got and got[1] == os.environ.get(OWNER):
                return got[0]
            time.sleep(0.05)
        raise NameTaken(stem(name))
    port = pick(wanted, kind, ranges=ranges)
    if port is None:
        _drop(at)
        raise OSError("no free %s port for %s" % (kind.upper(), stem(name)))
    path = _entry(name, kind)
    new = "%s.%d" % (path, os.getpid())
    with open(new, "w", encoding="utf-8") as f:
        f.write("%d %s\n" % (port, owner()))
    for _ in range(40):
        try:
            os.replace(new, path)
            break
        except PermissionError:     # Windows: somebody reads the old one just now
            time.sleep(0.05)
    return port


def hold_file(path):
    """Keep a file that two starts would both write for this process until it
    ends; NameTaken when another start has it."""
    at = NAMES_AT + fnv("file" + os.path.normcase(os.path.abspath(path))) % NAMES
    if at not in _file()[1] and not _hold(at):
        raise NameTaken(path)


def owner():
    """The token of the start this process belongs to, its own when it is the first."""
    return os.environ.setdefault(OWNER, str(os.getpid()))


def forget():
    """Give up all this process holds, as its end would."""
    for fd, _held_bytes in _files.values():
        if fd is not None:
            os.close(fd)
    _files.clear()


if __name__ == "__main__":
    # cdj_ports.py <name> [udp]: the port of a name that is in use now
    port = lookup(sys.argv[1], *sys.argv[2:3]) if len(sys.argv) > 1 else None
    print(port if port else "nothing that runs has that name")
    raise SystemExit(0 if port else 1)

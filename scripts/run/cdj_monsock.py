# SPDX-License-Identifier: GPL-2.0-or-later
"""The host end of the QEMU monitor, one transport on both platforms.

CPython has no AF_UNIX on Windows, so there the monitor is a TCP socket on
127.0.0.1; on Linux it stays a unix socket. QEMU needs only a different
-monitor string (see spec()), and every client connects through connect().

Callers keep naming the monitor by path ("/tmp/cdj-show1-gui-mon.sock").
port_for() hashes the path's stem, as cdj_panelsock.port_for() does, and a name
keeps that port where it is free. Two names can want the same one, above all
those whose hash falls in a block Windows reserves, and another program can
hold it: spec() then claims another, and connect() finds it by the name
(cdj_ports.py). connect() also asks a monitor who it is, and refuses the one of
another deck.
"""

import socket
import sys
import time

from scripts.run import cdj_ports
from scripts.run.cdj_panelsock import explicit_port, port_for
from scripts.run.cdj_ports import OtherDeck

HOST = "127.0.0.1"

_excluded = None


def excluded_tcp_ranges():
    """The TCP port blocks Windows has reserved for Hyper-V/WSL, as (lo, hi).

    A monitor hashed into one of these fails to bind ("Failed to bind socket:
    Input/output error"). The blocks are chosen at boot, so ask the host.
    Empty off Windows, or if netsh cannot be run.
    """
    global _excluded
    if _excluded is not None:
        return _excluded
    _excluded = []
    if not is_windows():
        return _excluded
    import subprocess

    try:
        out = subprocess.run(
            ["netsh", "int", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return _excluded
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 2 and f[0].isdigit() and f[1].isdigit():
            _excluded.append((int(f[0]), int(f[1])))
    return _excluded


def tcp_port(name):
    """The port the start that runs under this name claimed, else the one a
    start would try first: port_for(name), stepped past any reserved block."""
    return (None if explicit_port(name) else cdj_ports.lookup(name)) or first_port(name)


def first_port(name):
    p = port_for(name)
    ranges = excluded_tcp_ranges()
    for _ in range(len(ranges) + 1):
        hit = next(((lo, hi) for lo, hi in ranges if lo <= p <= hi), None)
        if hit is None:
            return p
        p = hit[1] + 1
        if p > 44999:
            p = 20000
    return p


def is_windows():
    return sys.platform.startswith(("win", "cygwin")) or sys.platform == "msys"


def use_tcp():
    """Windows has no AF_UNIX in Python; elsewhere the unix socket is fine.

    CDJ_MONSOCK_TCP=1 forces TCP on Linux too, which is how this module is
    tested on the host that does not need it.
    """
    import os

    forced = os.environ.get("CDJ_MONSOCK_TCP")
    if forced is not None:
        return forced not in ("", "0")
    return is_windows() or not hasattr(socket, "AF_UNIX")


def spec(name, keep=True):
    """The value for QEMU's -monitor argument, for this name on this host.
    The port is the name's for as long as this process runs (cdj_ports.claim),
    unless not `keep`: a shell script asks a process that ends at once.

    Shell scripts ask for this rather than building the string themselves, so
    the launcher and the Python client can never disagree about the transport.
    """
    if use_tcp():
        port = tcp_port(name) if explicit_port(name) or not keep else \
            cdj_ports.claim(name, first_port(name), ranges=excluded_tcp_ranges())
        return "tcp:%s:%d,server=on,wait=off" % (HOST, port)
    return "unix:%s,server=on,wait=off" % name


_known = set()      # (name, port) of the monitors that have said who they are


def _ask_name(port, timeout):
    """The -name of the QEMU whose monitor is on `port`, "" when it has none
    or speaks QMP, None when it did not say in time."""
    def until_prompt(s):
        out = b""
        while not out.rstrip().endswith(b"(qemu)"):
            got = s.recv(4096)
            out += got
            if not got or b'"QMP"' in out:
                break
        return out

    with socket.create_connection((HOST, port), timeout) as s:
        s.settimeout(min(timeout, 2.0))
        try:
            if b'"QMP"' in until_prompt(s):
                return ""
            s.sendall(b"info name\n")
            said = until_prompt(s).decode("utf-8", "replace")
        except OSError:
            return None
    # Between the echo of the command, which is full of terminal codes, and the prompt.
    lines = [line.strip() for line in said.replace("\r", "\n").split("\n")]
    return next((line for line in reversed(lines) if line and "(qemu)" not in line and "info name" not in line), "")


def _check(name, port, timeout):
    """Raise OtherDeck when the port is another deck's. A QEMU without a name,
    from before they had one, is taken for the one asked for."""
    if explicit_port(name) or (name, port) in _known:
        return
    said = _ask_name(port, timeout)
    if said is None:
        return
    if said.startswith("cdj-") and said != cdj_ports.stem(name):
        raise OtherDeck("127.0.0.1:%d is the monitor of %s, not of %s" % (port, said, cdj_ports.stem(name)))
    _known.add((name, port))


def connect(name, timeout=5.0):
    """A connected monitor socket, whatever the transport is here. OtherDeck,
    an OSError, when another deck's monitor is on that port."""
    if use_tcp():
        port = explicit_port(name) or cdj_ports.find(name, first_port(name))
        _check(name, port, timeout)
        s = socket.create_connection((HOST, port), timeout)
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(name)
    return s


def is_up(name):
    """Is the machine serving its monitor yet?

    Always a connect attempt, never a stat: on Windows an AF_UNIX endpoint is
    a reparse point that `test -S` does not recognise as a socket.
    """
    try:
        connect(name, timeout=0.5).close()
    except OSError:
        return False
    return True


def wait_up(name, timeout=120.0, poll=0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_up(name):
            return True
        time.sleep(poll)
    return is_up(name)


def command(name, line, settle=0.25, timeout=5.0):
    """Send one monitor command and drain the greeting. Returns what came back.

    The monitor greets on connect, so a client that writes immediately gets its
    reply interleaved with the banner.
    """
    s = connect(name, timeout)
    try:
        s.settimeout(settle)
        try:
            s.recv(65536)
        except OSError:
            pass
        if isinstance(line, str):
            line = line.encode()
        s.sendall(line.rstrip(b"\n") + b"\n")
        out = b""
        try:
            while True:
                b = s.recv(65536)
                if not b:
                    break
                out += b
        except OSError:
            pass
        return out
    finally:
        s.close()


def wait_free(name, timeout=30.0, poll=0.5):
    """Block until nothing holds this monitor's address. True if it came free.

    A leftover QEMU of the same tag still has its files open.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_up(name):
            return True
        time.sleep(poll)
    return not is_up(name)


def _main(argv):
    """A CLI so shell scripts need no inline socket code:

        python3 -m scripts.run.cdj_monsock spec <name>     # the -monitor argument
        python3 -m scripts.run.cdj_monsock port <name>
        python3 -m scripts.run.cdj_monsock ready <name>          # exit 0 if serving
        python3 -m scripts.run.cdj_monsock wait <name> [secs]
        python3 -m scripts.run.cdj_monsock free <name> [secs]   # until nobody holds it
        python3 -m scripts.run.cdj_monsock cmd <name> <command...>
    """
    if len(argv) == 2 and argv[0] == "spec":
        print(spec(argv[1], keep=False))
        return 0
    if len(argv) == 2 and argv[0] == "port":
        print(tcp_port(argv[1]) if use_tcp() else port_for(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "ready":
        return 0 if is_up(argv[1]) else 1
    if len(argv) >= 2 and argv[0] == "wait":
        t = float(argv[2]) if len(argv) > 2 else 120.0
        return 0 if wait_up(argv[1], t) else 1
    if len(argv) >= 2 and argv[0] == "free":
        t = float(argv[2]) if len(argv) > 2 else 30.0
        return 0 if wait_free(argv[1], t) else 1
    if len(argv) >= 3 and argv[0] == "cmd":
        sys.stdout.write(command(argv[1], " ".join(argv[2:])).decode(
            "utf-8", "replace"))
        return 0
    print(__doc__)
    print("usage: python3 -m scripts.run.cdj_monsock spec|port|ready <name> | wait <name> [secs]")
    print("                       | cmd <name> <command...>")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))

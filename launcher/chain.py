# SPDX-License-Identifier: GPL-2.0-or-later
"""What the scripts under scripts/run/ share now that they run in Python.

Each script there (live.sh, rig.sh, play_real_dsp.sh, instrumented_batch.sh,
boot_decks.sh, boot_deck.sh, boot_main.sh, warm_jit.sh, probe.sh) is a shim
over a module of this package with the same name, and they still start each
other through those shims: callers find and stop a run by its command line
(pgrep -f 'run/rig.sh <tag> '), so the process tree looks as it did. Without
bash (the packaged program) the modules start each other directly.
"""

import json
import os
import re
import subprocess
import sys
import time

from . import host
from .console import Console
from .layout import Layout, commands

SCRIPTS = ("live", "live_linked", "rig", "play_real_dsp", "instrumented_batch", "boot_decks",
           "boot_deck", "boot_main", "warm_jit", "dsp_build", "probe", "mod_gate", "release_check")


def nonempty(env, name, default):
    """${name:-default}"""
    v = env.get(name, "")
    return v if v != "" else default


def ifset(env, name, default):
    """${name-default}"""
    return env[name] if name in env else default


def export_default(env, name, default):
    env[name] = nonempty(env, name, default)


def append_mpoke(env, spec):
    env["CDJ_MPOKE"] = env["CDJ_MPOKE"] + "," + spec if env.get("CDJ_MPOKE") else spec


def hold_wire_mac(env, own_mac):
    """Holds the player's own MAC (the six bytes at own_mac) to CDJ_ETHER_MAC,
    so the address in its Pro DJ Link packets is the one on the wire. Only
    non-zero bytes and byte 5 are held: CDJ_MPOKE has 8 slots."""
    for i, b in enumerate(env["CDJ_ETHER_MAC"].split(":")):
        if i == 5 or int(b, 16) != 0:
            append_mpoke(env, "0x%08X:0x%s:1" % (own_mac + i, b))


def unset(env, *names):
    for n in names:
        env.pop(n, None)


def say(*a):
    print(*(commands(str(s)) for s in a), flush=True)


def warn_banner(*lines):
    """A warning the user must not miss in the start-up output: set apart by
    blank lines and in the console's warning colour."""
    con = Console(False, False)
    say()
    for line in lines:
        say("  %s%s %s%s" % (con.B + con.Y, con.WARN, line, con.N))
    say()


def warn_box(title, *lines):
    """A warning larger than the text around it: the title in spaced capitals
    and the lines between two bars, for what changes how the player works."""
    con = Console(False, False)
    bar = "  %s%s%s" % (con.B + con.Y, "=" * 76, con.N)
    say()
    say(bar)
    say()
    say("     %s%s%s" % (con.B + con.Y, "   ".join(" ".join(word) for word in title.upper().split()), con.N))
    say()
    for line in lines:
        say("     %s%s%s" % (con.B, line, con.N) if line else "")
    say()
    say(bar)
    say()


def err(*a):
    print(*(commands(str(s)) for s in a), file=sys.stderr, flush=True)


def script_argv(name, args):
    """How one script starts another: `bash scripts/run/<name>.sh args` in a
    checkout, else this launcher's `run <name> args`."""
    lay = Layout()
    bash = None if lay.packaged else host.find_bash()
    if bash:
        return [bash, host.posix(os.path.join(lay.run, name + ".sh"))] + [str(a) for a in args]
    return launcher_argv() + ["run", name] + [str(a) for a in args]


def launcher_argv():
    return [sys.executable, "-m", "launcher"]


def launcher_env(env):
    """`env` with this package importable, for a child run through launcher_argv()."""
    env = dict(env)
    emu = Layout().emu
    env["PYTHONPATH"] = emu + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    # A script started from a shell that is not MSYS2's (Git Bash) must see
    # the home the tools were built in, as the launcher itself does.
    h = host.msys2_home(env) if host.is_windows() else None
    if h and env.get("HOME") and not host.in_msys2(host.native(env["HOME"])):
        env["HOME"] = h
    return env


def start_script(name, args, env=None, stdout=None):
    env = launcher_env(os.environ if env is None else env)
    return subprocess.Popen(script_argv(name, args), env=env, stdout=stdout,
                            stderr=subprocess.STDOUT if stdout else None)


def run_script(name, args, env=None, stdout=None):
    return start_script(name, args, env, stdout).wait()


def run_main(name, args):
    """Run one script's module. Ctrl-C and TERM become a stop request, which
    every process of the run polls for, so each deck is shut down in order and
    nothing dies halfway through a teardown."""
    import importlib
    import signal

    lay = Layout()
    if lay.packaged:
        for k, v in lay.runtime_env().items():
            os.environ.setdefault(k, v)
    own = not stop_file()
    if own:
        os.environ["LAUNCHER_STOP_FILE"] = "%s/cdj-stop-%d" % (host.rig_tmp(), os.getpid())
        remove(stop_file())
    running = RunFile("%s/cdj-run-%d" % (host.rig_tmp(), os.getpid()), stop_file())
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: request_stop())
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: hangup(request_stop))
    try:
        if name in ("live", "live_linked"):
            from . import live
            rc = live.main(args, linked=name == "live_linked")
        else:
            rc = importlib.import_module("launcher." + name).main(args)
        if own and stop_reason():
            err(stop_reason())
        return rc or int(bool(stop_reason()))
    finally:
        running.close()
        if own:
            remove(stop_file())


class SharedWindow:
    """What a machine has in the place of its app window when it is one of a
    booth's: the file CDJ_APP_ATTACH names, with the app's arguments for this
    machine (its ports, picked by now), for the one window that draws them all
    (app/virtual_deck.py, --booth). It is there for as long as the machine runs."""

    def __init__(self, path, argv):
        self.path = path
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(argv, f)
        os.replace(path + ".new", path)

    def poll(self):
        return None

    def terminate(self):
        remove(self.path)


def open_app(cmd, env):
    """The virtual deck app's window for a machine, or its place in the booth's."""
    if not env.get("CDJ_APP_ATTACH"):
        return subprocess.Popen(cmd, env=env)
    own = next(i for i, a in enumerate(cmd) if a.endswith("virtual_deck.py")) + 1
    logs = ["--gui-logs", env["CDJ_APP_GUI_LOGS"]] if env.get("CDJ_APP_GUI_LOGS") else []
    return SharedWindow(env["CDJ_APP_ATTACH"], cmd[own:] + logs)


class RunFile:
    """What `start.sh stop` finds a running process by: a file with `text`,
    locked for as long as the process lives. The system drops the lock of one
    that was killed, so what that left behind is not taken for a running one."""

    # Beyond the text, which Windows would not let others read under the lock.
    LOCK_AT = 1 << 20

    def __init__(self, path, text):
        self.path = path
        self.file = open(path, "wb")
        self.file.write(text.encode())
        self.file.flush()
        self._lock(self.file)

    def close(self):
        self.file.close()
        remove(self.path)

    @classmethod
    def _lock(cls, f):
        try:
            if host.is_windows():
                import msvcrt
                f.seek(cls.LOCK_AT)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    @classmethod
    def read(cls, path):
        """The text of a running process's file; None, and the file removed,
        when nothing holds it any more."""
        try:
            with open(path, "rb+") as f:
                if not cls._lock(f):
                    f.seek(0)
                    return f.read().decode()
        except OSError:
            return None
        remove(path)
        return None


def stop_file():
    return os.environ.get("LAUNCHER_STOP_FILE", "")


def hangup(stop):
    """The terminal closed (SIGHUP). Left to its default, it kills this process
    while the boards, in their own sessions, run on as orphans holding the app's
    files open (on macOS that makes the next launch of the app fail with -47).
    Stop in order instead, with output to the gone terminal thrown away: a
    write there fails and would end the teardown halfway."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    stop()


def request_stop(why=""):
    """Ask every process of the run to stop; `why`, for a start that failed,
    is what stop_reason() gives whoever started it to say."""
    f = stop_file()
    if f:
        with open(f, "a", encoding="utf-8") as out:
            out.write(why + "\n" if why else "")


def stop_reason(path=None):
    """Why the run stopped by itself, or ""."""
    path = path or stop_file()
    return host.read_text(path).strip() if path and os.path.exists(path) else ""


def stop_requested(parent=None):
    """A stop was asked for (the shim that started this was sent INT or TERM,
    or `start.sh stop` ran), or the process that started this is gone."""
    f = stop_file()
    if f and os.path.exists(f):
        return True
    return parent is not None and not host.is_windows() and os.getppid() != parent


def sleep(seconds, until=None):
    """time.sleep that ends early on a stop request or when until() is true."""
    parent = None if host.is_windows() else os.getppid()
    end = time.time() + seconds
    while time.time() < end and not stop_requested(parent) and not (until and until()):
        time.sleep(min(0.5, max(0.0, end - time.time())))


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def running_qemus():
    """The QEMUs that run on this computer, {process id: name}. Linux gives the
    first 15 characters of a name, macOS the whole path."""
    cmd, line = ["ps", "-ww", "-eo", "pid=,comm="], r"^ *(?P<pid>\d+) +(?:.*/)?(?P<name>qemu-system[^/\s]*)$"
    if host.is_windows():
        cmd, line = ["tasklist", "/FO", "CSV", "/NH"], r'^"(?P<name>qemu-system[^"]*)","(?P<pid>\d+)"'
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return {}
    return {int(m["pid"]): m["name"] for m in re.finditer(line, out, re.M)}


def loadavg():
    """The 1/5/15-minute load averages, as the scripts print them. Windows has
    none, and with MSYS2's or Git's tools on the PATH asking for it took up
    to 33 s of every start and printed 0.00."""
    if host.is_windows():
        return ""
    try:
        with open("/proc/loadavg") as f:
            return " ".join(f.read().split()[:3])
    except OSError:
        pass
    for argv in (["sysctl", "-n", "vm.loadavg"], ["cut", "-d ", "-f1-3", "/proc/loadavg"]):
        try:
            out = subprocess.run(argv, capture_output=True, text=True).stdout
        except OSError:
            continue
        if out.strip():
            return " ".join(out.replace("{", "").replace("}", "").split())
    return ""

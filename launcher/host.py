# SPDX-License-Identifier: GPL-2.0-or-later
"""The questions the shell scripts answered with `uname -s`, `cygpath` and
$HOME. A native Windows Python sees the machine differently (backslashes,
USERPROFILE instead of the MSYS2 home, no /tmp), so it asks them here and gets
the scripts' answers."""

import functools
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile

from scripts.run import cdj_ports

WINDOWS, MACOS, LINUX, UNKNOWN = "windows", "macos", "linux", "unknown"


def kind():
    p = sys.platform
    if p.startswith(("win", "cygwin", "msys")):
        return WINDOWS
    if p == "darwin":
        return MACOS
    if p.startswith("linux"):
        return LINUX
    return UNKNOWN


def is_windows():
    return kind() == WINDOWS


def exe_suffix():
    return ".exe" if is_windows() else ""


@functools.lru_cache(maxsize=None)
def _msys2_root():
    """The MSYS2 this project's QEMUs are built under (C:\\msys64), if it is
    actually there. Not whatever cygpath a shell happens to have on PATH:
    Git for Windows ships its own, and answers for a tree with none of the
    project's mingw64 runtime in it."""
    root = r"C:\msys64"
    return root if os.path.isfile(os.path.join(root, "usr", "bin", "cygpath.exe")) else None


@functools.lru_cache(maxsize=None)
def cygpath_tool():
    """MSYS2's cygpath: there, as in the scripts, paths for a native program
    are converted with it."""
    if not is_windows():
        return None
    root = _msys2_root()
    return os.path.join(root, "usr", "bin", "cygpath.exe") if root else shutil.which("cygpath")


@functools.lru_cache(maxsize=None)
def _cygpath(flag, path):
    try:
        out = subprocess.run([cygpath_tool(), flag, path], capture_output=True, encoding="utf-8", check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.strip() or None


def free_memory_mb():
    """The memory a new process can still take, in MB; None when the system
    does not say."""
    try:
        if is_windows():
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                    (name, ctypes.c_uint64) for name in ("total", "free", "commit", "commit_free",
                                                         "virtual", "virtual_free", "extended")]

            status = Status()
            status.length = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            # The commit limit can run out before the physical memory does.
            return min(status.free, status.commit_free) >> 20
        if kind() == MACOS:
            # macOS keeps most of its memory in caches it gives back, so its
            # count of free pages says little: half of what it has.
            r = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True)
            return int(r.stdout) >> 21
        with open("/proc/meminfo") as f:
            return int(re.search(r"^MemAvailable:\s*(\d+)", f.read(), re.MULTILINE).group(1)) >> 10
    except (OSError, ValueError, AttributeError):
        return None


def read_text(path):
    """What a text file holds, "" when it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def native(path):
    """A path QEMU or a Windows Python can open: `cygpath -m` as the scripts
    did, forward slashes on plain Windows, unchanged elsewhere."""
    path = os.fspath(path)
    if not is_windows() or "://" in path:       # an address QEMU opens, real_stick.py
        return path
    if cygpath_tool():
        return _cygpath("-m", path) or path
    return path.replace("\\", "/")


def posix(path):
    """The MSYS2 spelling (/c/...) of a Windows path, for bash and for show."""
    path = os.fspath(path)
    if cygpath_tool():
        return _cygpath("-u", path) or path
    return path


def is_file(path):
    # A Microsoft Store app alias (the Store's python.exe) cannot be stat'ed.
    return os.path.isfile(path) or (os.path.lexists(path) and not os.path.isdir(path))


def local_appdata():
    """%LOCALAPPDATA% from Windows itself (CSIDL 28, as `cygpath -F 28`): an
    MSYS2 login shell does not pass the variable on."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 28, None, 0, buf) == 0:
        return buf.value
    return os.environ.get("LOCALAPPDATA", "")


def msys2_home(env=None):
    """MSYS2's own home folder for this user (C:\\msys64\\home\\<user>), where
    ~/c14gen, the DSP modules and the build trees are, or None when there is
    no MSYS2 or no such folder. A shell that is not MSYS2's (Git Bash) has a
    $HOME in the Windows profile, which has none of them."""
    root = _msys2_root()
    env = os.environ if env is None else env
    user = env.get("USERNAME") or env.get("USER")
    if not (is_windows() and root and user):
        return None
    path = os.path.join(root, "home", user)
    return path if os.path.isdir(path) else None


def in_msys2(path):
    root = _msys2_root()
    return bool(root) and os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(root) + os.sep)


def home(env=None):
    """The scripts' $HOME. Under MSYS2 that is C:\\msys64\\home\\<user>, where
    ~/c14gen and the build trees are, while Python's expanduser() on Windows
    reads USERPROFILE. From another shell on a machine that has MSYS2 it is
    still the MSYS2 home, as the checkout's tools were built there."""
    env = os.environ if env is None else env
    h = env.get("HOME")
    if h:
        h = native(h)
        if is_windows() and not in_msys2(h):
            return msys2_home(env) or h
        return h
    return msys2_home(env) or os.path.expanduser("~")


def rig_tmp():
    """Where the rig's sockets, logs and throwaway images go: the scripts'
    literal /tmp (macOS's $TMPDIR is a per-user folder), MSYS2's own /tmp, or
    on Windows without MSYS2 (the packaged program) the OS temp directory."""
    if not is_windows():
        return "/tmp"
    if cygpath_tool():
        return native("/tmp")
    return tempfile.gettempdir().replace("\\", "/")


def qemu_dll_dir():
    """Where MAIN and GUI's runtime DLLs (SDL2, glib, ...) live: MSYS2's
    mingw64/bin. The build trees under QEMU_BUILD do not carry copies of
    them, so a shell whose PATH never had this directory on it (any shell
    other than MSYS2's own) starts a QEMU that dies before it opens its log."""
    root = _msys2_root()
    return os.path.join(root, "mingw64", "bin") if root else None


def with_qemu_dlls(env, packaged=False):
    """`env` with qemu_dll_dir() first on PATH, for a QEMU from a checkout's
    build tree. Git Bash has a mingw64/bin of its own on PATH, without SDL2
    and with other builds of the libraries both share, so being on PATH is
    not enough: MSYS2's has to come first. A package's QEMU carries its DLLs."""
    d = qemu_dll_dir()
    if packaged or not d:
        return env
    rest = [p for p in env.get("PATH", "").split(os.pathsep) if p and os.path.normcase(p) != os.path.normcase(d)]
    return dict(env, PATH=os.pathsep.join([d] + rest))


def windows_reserved_ranges(proto):
    """The (start, end) port blocks Windows keeps for Hyper-V and WSL, chosen
    at boot. A bind inside one fails, for QEMU with only "Unknown error"."""
    if not is_windows():
        return []
    try:
        out = subprocess.run(["netsh", "int", "ipv4", "show", "excludedportrange", "protocol=" + proto],
                             capture_output=True, text=True).stdout
    except OSError:
        return []
    return [(int(f[0]), int(f[1])) for f in (line.split() for line in out.splitlines())
            if len(f) >= 2 and f[0].isdigit() and f[1].isdigit()]


def adapter_has_address(ifname, ip):
    """Whether the Windows adapter `ifname` carries `ip`; None when there is no
    such adapter. A TAP adapter reads as disconnected until QEMU opens it, and
    netsh then lists none of its addresses; Get-NetIPAddress still does."""
    script = ("$a = Get-NetIPAddress -InterfaceAlias '%s' -AddressFamily IPv4 -ErrorAction Stop; "
              "$a.IPAddress" % ifname.replace("'", "''"))
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, text=True)
    except OSError:
        return None
    if out.returncode:
        return None
    return ip in out.stdout.split()


def in_ranges(port, ranges):
    return any(lo <= port <= hi for lo, hi in ranges)


def _unreserved(port, step, ranges):
    for _ in range(2000):
        if not in_ranges(port, ranges):
            return port
        port += step
    return -1


# The first TCP port of a player's links; CDJ_MCU_PORT moves all of them
# together, so players started side by side do not pick the same ones. Each
# group of ports sits at a fixed distance from it: the panel, QMP and a mod's
# own just below, the MCU links at it, the mixer DSP chain's 20 above and the deck
# MCUs' controls 40 above.
MCU_PORT = 40150
PANEL_OFFSET, QMP_OFFSET, CHAIN_OFFSET, DECK_OFFSET = -10, -9, 20, 40


def port_base(env):
    """The first TCP port of the player's links: CDJ_MCU_PORT, or MCU_PORT."""
    return int(env.get("CDJ_MCU_PORT") or MCU_PORT)


def finish_wav(audiodev):
    """Gives the WAVE file an AUDIODEV of the form wav,path=<file> wrote its
    sizes. QEMU's wav backend puts them in the header only when its voice
    closes, which a player stopped with SIGTERM does not reach, so the file is
    all samples under a header that says it holds none and no reader opens it."""
    match = re.match(r"wav\b.*?,path=([^,]+)", audiodev or "")
    if not match or not os.path.isfile(match.group(1)):
        return
    with open(match.group(1), "r+b") as f:
        head = f.read(44)
        size = f.seek(0, 2) - 44
        if len(head) == 44 and head[:4] == b"RIFF" and head[36:40] == b"data" and size > 0 and head[40:44] == bytes(4):
            size -= size % int.from_bytes(head[32:34], "little")
            f.seek(4)
            f.write((size + 36).to_bytes(4, "little"))
            f.seek(40)
            f.write(size.to_bytes(4, "little"))


def _picked(port, wanted, kind):
    if port is None:
        raise SystemExit("this computer has no free %s port from %d on: the player cannot start" % (kind, wanted))
    return port


def pick_tcp_port(wanted, keep=True):
    """`wanted`, or the next port that is neither reserved nor in use, nor
    picked by any start that still runs, whose programs may not have opened it
    yet (cdj_ports.py). It is this process's until it ends; not `keep`: only
    where a program that picks for itself is to begin."""
    return _picked(cdj_ports.pick(wanted, ranges=windows_reserved_ranges("tcp"), keep=keep), wanted, "TCP")


def lan_address():
    """This PC's address on its LAN, the one its default route leaves from
    (connecting a UDP socket sends nothing), or None without a network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def pick_udp_port(wanted):
    """`wanted`, or the next one BELOW it: Windows reserves the high ranges.
    For a port that several programs share (Pro DJ Link's multicast group)."""
    p = _unreserved(wanted, -1, windows_reserved_ranges("udp"))
    return wanted if p == -1 else p


def pick_udp_block(wanted, count):
    """`wanted`, or the next base below it where wanted .. wanted+count-1 are
    all unreserved: one panel key port per deck."""
    ranges = windows_reserved_ranges("udp")
    for base in range(wanted, wanted - 2000, -1):
        if not any(in_ranges(base + i, ranges) for i in range(count)):
            return base
    return wanted


def pick_port_block(base, count):
    """`base`, or the next one where base .. base+count-1 are all as
    pick_tcp_port's: the app's one VNC port per deck."""
    return _picked(cdj_ports.pick(base, count=count, ranges=windows_reserved_ranges("tcp")), base, "TCP")


@functools.lru_cache(maxsize=None)
def find_bash():
    """A bash 4 or newer, for the shell scripts that remain (build.sh, the run
    reports). macOS's /bin/bash is 3.2, so Homebrew's is looked for first, as
    scripts/cdj_bash.sh does; Windows' System32 bash.exe is WSL's, another
    machine. None when there is none."""
    cands = ["/opt/homebrew/bin/bash", "/usr/local/bin/bash"] if kind() == MACOS else []
    b = shutil.which("bash")
    if b and not (is_windows() and os.path.normcase(b).startswith(
            os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")))):
        cands.append(b)
    for c in cands:
        if os.path.exists(c) and subprocess.run([c, "-c", '[ "${BASH_VERSINFO[0]}" -ge 4 ]'],
                                                capture_output=True).returncode == 0:
            return c
    return None


def python_argv():
    """How the project's scripts are run: on this interpreter, which in the
    packaged program is the bundled one."""
    return [sys.executable]


def module(name):
    """What a Python is given to run the module `name` (scripts.run.midi_relay)
    as a program, whatever its working folder and environment: see __main__.py."""
    return [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), name]


def sha256_file(path):
    """The hex SHA-256 of the file at `path`."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_sparse(path, size):
    """A file of `size` zero bytes that takes no disk space until written.
    NTFS has to be asked for a sparse file first. Its length is set by
    writing the last byte: a truncate on Windows writes every zero."""
    with open(path, "wb") as f:
        if is_windows():
            import ctypes
            import msvcrt
            from ctypes import wintypes

            fsctl_set_sparse = 0x900C4
            done = wintypes.DWORD()
            ctypes.windll.kernel32.DeviceIoControl(wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno())),
                                                   fsctl_set_sparse, None, 0, None, 0, ctypes.byref(done), None)
        f.seek(size - 1)
        f.write(bytes(1))


def keeps_sparse(folder):
    """Whether the disk `folder` is on stores only what is written of a file.
    exFAT and FAT32, which most USB drives have, store every zero."""
    probe = os.path.join(folder, "sparse-%d.tmp" % os.getpid())
    try:
        create_sparse(probe, 4 << 20)
        return disk_use(probe) < 1 << 20
    finally:
        if os.path.exists(probe):
            os.unlink(probe)


def _mounted_as(folder, mounts):
    """The file system of `folder` in what `mount` prints: "X on /mnt type
    vfat (rw)" on Linux, "X on /Volumes/A B (msdos, local)" on macOS."""
    found = ("", "")
    for line in mounts.splitlines():
        at = re.match(r".*? on (/.*?)(?: type (\S+))? \((\w+)", line)
        if at and (folder + "/").startswith(at[1].rstrip("/") + "/"):
            found = max(found, (at[1], at[2] or at[3]), key=lambda f: len(f[0]))
    return found[1]


def is_fat(folder):
    """Whether `folder` is on a FAT32 disk, which holds no file of 4 GB."""
    if not is_windows():
        done = subprocess.run(["mount"], capture_output=True, text=True, errors="replace")
        return _mounted_as(os.path.realpath(folder), done.stdout) in ("vfat", "msdos")
    import ctypes

    volume, name = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(64)
    kernel32 = ctypes.windll.kernel32
    return bool(kernel32.GetVolumePathNameW(os.path.abspath(folder), volume, 1024)
                and kernel32.GetVolumeInformationW(volume, None, 0, None, None, None, name, 64)
                and name.value.startswith("FAT"))


FAT_LARGEST = (4 << 30) - (1 << 20)     # in whole megabytes, below the limit


def room_for_blank(folder, size):
    """The bytes a new file of `size` zeros takes in `folder`."""
    return 0 if keeps_sparse(folder) else size


def create_blank(path, size, what, say):
    """A file of `size` zero bytes, sparse where the disk can, whole or not at
    all. `what` names it in the sentence that says why it cannot be made."""
    folder = os.path.dirname(os.path.abspath(path))
    if size > FAT_LARGEST and is_fat(folder):
        raise SystemExit("%s is a file of %d GB, and %s is on a FAT32 disk, which holds no file of 4 GB: use a disk "
                         "with another file system" % (what, size >> 30, native(folder)))
    need, free = room_for_blank(folder, size), shutil.disk_usage(folder).free
    if need > free:
        raise SystemExit("%s takes %d MB on this kind of disk, and %s has %d MB free"
                         % (what, need >> 20, native(folder), free >> 20))
    if need:
        say("%s takes %d MB on this kind of disk; writing it can take minutes: %s" % (what, need >> 20, native(path)))
    part = path + ".part"
    try:
        create_sparse(part, size)
        os.replace(part, path)
    except OSError as e:
        raise SystemExit("%s of %d MB could not be made in %s: %s" % (what, size >> 20, native(folder), e.strerror))
    finally:
        if os.path.exists(part):
            os.unlink(part)


def disk_use(path):
    """The bytes a file takes on the disk, which is less than its size when it is sparse."""
    if not is_windows():
        return os.stat(path).st_blocks * 512
    import ctypes
    from ctypes import wintypes

    size = ctypes.windll.kernel32.GetCompressedFileSizeW
    size.restype, high = wintypes.DWORD, wintypes.DWORD()
    low = size(wintypes.LPCWSTR(os.path.abspath(path)), ctypes.byref(high))
    return high.value << 32 | low

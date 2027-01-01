# SPDX-License-Identifier: GPL-2.0-or-later
"""A USB stick that is in this computer, for a player to read.

The operating systems let a user read a stick's partition but, on Windows, not
the disk it is on, and QEMU wants a disk. So this serves one over NBD on the
loopback address: a partition table of our own and the stick's partition behind
it, read as the player asks for it. Nothing is copied and nothing is written: the
server has no command that writes, and QEMU keeps what the player writes in an
overlay of its own.
"""
import os
import plistlib
import re
import socket
import struct
import subprocess
import sys
import threading

SECTOR = 512
START = 2048            # the partition's first sector when the stick's own is no use
ALIGN = 4096            # a raw volume is read in whole blocks
LONGEST = 32 << 20      # of one request, as the protocol advises
EXPORT = "stick"

MAGIC, OPTION, REPLY = b"NBDMAGIC", b"IHAVEOPT", 0x3E889045565A9
SIMPLE, REQUEST = 0x67446698, 0x25609513
FIXED, NO_ZEROES = 1, 2
HAS_FLAGS, READ_ONLY, MANY = 1, 2, 256          # MANY: every connection sees the same disk
OPT_EXPORT_NAME, OPT_ABORT, OPT_LIST, OPT_INFO, OPT_GO = 1, 2, 3, 6, 7
REP_ACK, REP_SERVER, REP_INFO, REP_UNSUPPORTED = 1, 2, 3, 0x80000001
CMD_READ, CMD_DISC, CMD_FLUSH = 0, 2, 3
EPERM, EIO, EINVAL = 1, 5, 22


def served(image):
    """True for a stick one of these servers shows, which is no file to copy or measure."""
    return image.startswith("nbd://")


class NoStick(ValueError):
    """Why a drive cannot be a player's stick."""


def volume(name):
    """The path that reads the partition of `name`: a drive letter on Windows, the stick's place in /Volumes on
    macOS, else the partition's device or an image of it."""
    letter = re.match(r"([A-Za-z]):[\\/]?$", name)
    if os.name == "nt" and letter:
        return "\\\\.\\%s:" % letter.group(1).upper()
    if sys.platform == "darwin" and os.path.isdir(name):
        said = subprocess.run(["diskutil", "info", "-plist", name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        about = plistlib.loads(said.stdout) if said.returncode == 0 else {}
        if os.path.realpath(name) != os.path.realpath(about.get("MountPoint") or os.devnull):
            raise NoStick("it is a folder, not a stick")
        if about.get("FilesystemType") in ("hfs", "apfs"):      # said before a password is asked
            raise NoStick("it is formatted for a Mac, which the players do not read: format it as FAT32")
        name = about["DeviceNode"]
    # The block device of a mounted stick is busy on macOS; its raw one is not.
    return re.sub(r"^/dev/disk", "/dev/rdisk", name) if sys.platform == "darwin" else name


def open_volume(path):
    """The partition, open for reading. Where macOS lets only an administrator read it, its own authopen asks for the
    password and hands over the open file, so that nothing else runs with more rights."""
    try:
        return open(path, "rb", buffering=0)
    except PermissionError:
        if sys.platform != "darwin":
            raise
    ours, theirs = socket.socketpair()
    with ours:
        with theirs:
            asked = subprocess.Popen(["/usr/libexec/authopen", "-stdoutpipe", path], stdout=theirs, stderr=subprocess.DEVNULL)
        fds = socket.recv_fds(ours, 1024, 1)[1]
        asked.wait()
    if not fds:
        raise NoStick("macOS did not give leave to read it")
    return os.fdopen(fds[0], "rb", buffering=0)


def layout(boot):
    """(file system, its sectors, the sector its disk has it at) by a partition's boot sector."""
    if len(boot) < SECTOR or boot[510:512] != b"\x55\xaa":
        raise NoStick("it has no file system a player knows")
    if boot[3:11] == b"EXFAT   ":
        start, sectors = struct.unpack_from("<QQ", boot, 0x40)
        return "exfat", sectors << max(boot[0x6C] - 9, 0), start << max(boot[0x6C] - 9, 0)
    if boot[3:11] == b"NTFS    ":
        raise NoStick("it is formatted NTFS, which the players do not read: format it as FAT32")
    size = struct.unpack_from("<H", boot, 0x0B)[0]
    if size not in (512, 1024, 2048, 4096) or not boot[0x0D] or boot[0x10] not in (1, 2):
        raise NoStick("it has no file system a player knows")
    sectors = struct.unpack_from("<H", boot, 0x13)[0] or struct.unpack_from("<I", boot, 0x20)[0]
    fat32 = not struct.unpack_from("<H", boot, 0x16)[0]
    return "fat32" if fat32 else "fat16", sectors * (size // SECTOR), struct.unpack_from("<I", boot, 0x1C)[0]


class Disk:
    """What the player sees: a partition table, then the partition at the sector its own boot sector names."""

    def __init__(self, name):
        try:
            self.file = open_volume(volume(name))
        except OSError as e:
            raise NoStick("it cannot be read (%s)" % (e.strerror or e))
        self.lock = threading.Lock()
        try:
            self.system, self.sectors, at = layout(self._read(0, SECTOR))
        except OSError as e:
            self.close()
            raise NoStick("it cannot be read (%s)" % (e.strerror or e))
        except NoStick:
            self.close()
            raise
        self.start = at if 1 <= at <= 0xFFFFFFFF - self.sectors else START
        self.size = (self.start + self.sectors) * SECTOR
        kind = {"exfat": 0x07, "fat32": 0x0C, "fat16": 0x0E}[self.system]
        self.table = bytearray(SECTOR)
        struct.pack_into("<B3sB3sII", self.table, 0x1BE, 0, b"\xfe\xff\xff", kind, b"\xfe\xff\xff", self.start,
                         min(self.sectors, 0xFFFFFFFF))
        self.table[510:512] = b"\x55\xaa"

    def _read(self, at, count):
        """`count` bytes of the partition; zeros behind its end."""
        first = at - at % ALIGN
        want = -(-(at + count - first) // ALIGN) * ALIGN
        out = b""
        with self.lock:
            self.file.seek(first)
            while len(out) < want:
                part = self.file.read(want - len(out))
                if not part:
                    break
                out += part
        return out[at - first:][:count].ljust(count, b"\0")

    def read(self, at, count):
        out = bytearray(count)
        for base, size, source in ((0, SECTOR, lambda a, n: self.table[a:a + n]),
                                   (self.start * SECTOR, self.sectors * SECTOR, self._read)):
            a, b = max(at, base), min(at + count, base + size)
            if a < b:
                out[a - at:b - at] = source(a - base, b - a)
        return bytes(out)

    def close(self):
        self.file.close()


class Server:
    """Serves one Disk on a port of its own until close()."""

    def __init__(self, disk):
        self.disk = disk
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self):
        return "nbd://127.0.0.1:%d/%s" % (self.port, EXPORT)

    def close(self):
        self.listener.close()
        self.disk.close()

    def _accept(self):
        while True:
            try:
                peer = self.listener.accept()[0]
            except OSError:
                return
            threading.Thread(target=self._serve, args=(peer,), daemon=True).start()

    def _serve(self, peer):
        with peer, peer.makefile("rb") as f:
            try:
                peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if self._greet(peer, f):
                    while self._answer(peer, f):
                        pass
            except (OSError, struct.error, ValueError):
                pass                    # the player went away

    def _greet(self, peer, f):
        """True when the client has chosen the disk."""
        about = struct.pack(">QH", self.disk.size, HAS_FLAGS | READ_ONLY | MANY)
        peer.sendall(MAGIC + OPTION + struct.pack(">H", FIXED | NO_ZEROES))
        bare = struct.unpack(">I", f.read(4))[0] & NO_ZEROES
        while True:
            magic, option, length = struct.unpack(">8sII", f.read(16))
            if magic != OPTION or length > 65536:
                return False
            f.read(length)
            if option == OPT_EXPORT_NAME:
                peer.sendall(about + (b"" if bare else bytes(124)))
                return True

            def reply(kind, data=b""):
                peer.sendall(struct.pack(">QIII", REPLY, option, kind, len(data)) + data)

            if option in (OPT_GO, OPT_INFO):
                reply(REP_INFO, struct.pack(">H", 0) + about)
                reply(REP_ACK)
                if option == OPT_GO:
                    return True
            elif option == OPT_LIST:
                reply(REP_SERVER, struct.pack(">I", len(EXPORT)) + EXPORT.encode())
                reply(REP_ACK)
            elif option == OPT_ABORT:
                reply(REP_ACK)
                return False
            else:
                reply(REP_UNSUPPORTED)

    def _answer(self, peer, f):
        head = f.read(28)
        if len(head) < 28:
            return False
        magic, _, command, handle, at, length = struct.unpack(">IHHQQI", head)
        if magic != REQUEST or command == CMD_DISC:
            return False
        error, data = 0, b""
        if command == CMD_READ:
            if length > LONGEST or at + length > self.disk.size:
                error = EINVAL
            else:
                try:
                    data = self.disk.read(at, length)
                except (OSError, ValueError):
                    error = EIO         # pulled out
        elif command != CMD_FLUSH:
            return self._refuse(peer, f, command, handle, length)
        peer.sendall(struct.pack(">IIQ", SIMPLE, error, handle) + data)
        return True

    @staticmethod
    def _refuse(peer, f, command, handle, length):
        """A write, which QEMU does not send to a disk that says it is read only."""
        if command == 1:
            while length > 0:
                part = f.read(min(length, 1 << 16))
                if not part:
                    return False
                length -= len(part)
        peer.sendall(struct.pack(">IIQ", SIMPLE, EPERM, handle))
        return True

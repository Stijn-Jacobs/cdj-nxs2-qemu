# SPDX-License-Identifier: GPL-2.0-or-later
"""The tracks of the USB stick a player runs with, for the set log: a track's
title and artist, its beat grid and its audio file.

The stick is the image the player was started with, only read.
"""

import os
import shutil
import struct
import warnings

from . import partial_stick

DATABASE = "/PIONEER/rekordbox/export.pdb"
SECTOR = 512


def beat_grid(dat):
    """[(beat 1-4, milliseconds)] of an ANLZ .DAT, [] when it has no grid."""
    try:
        at = struct.unpack_from(">I", dat, 4)[0]
        while at < len(dat):
            length = struct.unpack_from(">I", dat, at + 8)[0]
            if dat[at:at + 4] == b"PQTZ":
                count = struct.unpack_from(">I", dat, at + 20)[0]
                rows = (struct.unpack_from(">HHI", dat, at + 24 + 8 * i) for i in range(count))
                return [(beat, ms) for beat, _tempo, ms in rows]
            if not length:
                break
            at += length
    except struct.error:
        pass
    return []


def tempo(grid):
    """The BPM of a beat grid, None without one."""
    return 60000 * (len(grid) - 1) / (grid[-1][1] - grid[0][1]) if len(grid) > 8 and grid[-1][1] > grid[0][1] else None


class Files:
    """The files of a stick, a folder or an image. ValueError when the image cannot be read."""

    def __init__(self, source):
        self.path = source
        self.fs = None if os.path.isdir(source) else self._open(source)

    @staticmethod
    def _open(source):
        try:
            from pyfatfs.PyFatFS import PyFatBytesIOFS
        except ImportError:
            raise ValueError("reading the stick needs pyfatfs: python -m pip install -r requirements.txt") from None
        raw = open(source, "rb")
        try:
            boot = raw.read(SECTOR)
            first = struct.unpack_from("<I", boot, 446 + 8)[0]
            # A stick without a partition table starts with its boot sector's jump.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")     # a stick in use counts as not unmounted
                return PyFatBytesIOFS(raw, offset=0 if boot[:1] in (b"\xeb", b"\xe9") else first * SECTOR)
        except Exception as e:      # pyfatfs raises its own kinds for what it does not know
            raise ValueError("the stick image %s cannot be read: %s" % (source, e)) from None

    def read(self, name):
        """The bytes of a file on the stick. OSError when it is not there."""
        if self.fs is None:
            path = partial_stick.find(self.path, name)
            if path is None:
                raise FileNotFoundError(name)
            with open(path, "rb") as f:
                return f.read()
        try:
            return self.fs.readbytes(name)
        except Exception as e:
            raise OSError("%s: %s" % (name, e)) from None

    def copy(self, name, to):
        """Writes a file of the stick to the file `to`, however large it is."""
        try:
            if self.fs is None:
                shutil.copyfile(partial_stick.find(self.path, name) or os.path.join(self.path, name.strip("/")), to)
                return
            with self.fs.openbin(name) as f, open(to, "wb") as out:
                shutil.copyfileobj(f, out, 1 << 20)
        except Exception as e:
            raise OSError("%s: %s" % (name, e)) from None

    def names(self, folder):
        """The names in a folder of the stick, none when it is not there."""
        if self.fs is None:
            path = os.path.join(self.path, folder.strip("/"))
            return sorted(os.listdir(path)) if os.path.isdir(path) else []
        try:
            return sorted(self.fs.listdir(folder)) if self.fs.exists(folder) else []
        except Exception as e:
            raise OSError("%s: %s" % (folder, e)) from None


class Stick(Files):
    """A stick with a rekordbox database. ValueError without one."""

    def __init__(self, path):
        super().__init__(path)
        try:
            data = self.read(DATABASE)
        except OSError:
            raise ValueError("the stick has no rekordbox database (%s)" % DATABASE) from None
        self.tracks = [t for t in partial_stick.read_tracks(data) if t["audio"]]

    def track(self, name):
        """The database's row of the audio file `name`, or None."""
        return next((t for t in self.tracks if t["audio"].lower() == name.lower()), None)

    def grid(self, track):
        try:
            return beat_grid(self.read(track["analysis"])) if track["analysis"] else []
        except OSError:
            return []

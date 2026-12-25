#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which files did the player read from its stick? Names them from a
CDJ_USB_TRACE log, which holds the blocks the player asked for:

    CDJ_USB_TRACE=usb.log ./start.sh
    python3 scripts/dev/debug/usb_trace.py usb.log extract/usbmedia3.img

  usage: usb_trace.py <log> <stick.img> [--lines]
    --lines   every transfer in order too, with the file it falls in

The files come in the order the player first read them, with the bytes read
(more than the file is long when it was read again). The image has to be the
one the player ran on, a FAT16 or FAT32 stick; what the player wrote went to a
throwaway copy, so a file made during the run is not named. The players with
an SH processor write the log; the Linux ones do not.
"""
import argparse
import mmap
import struct
import sys

SECTOR = 512
ENTRY = 32
LONG_NAME, FOLDER, LABEL = 0x0F, 0x10, 0x08


def parse_trace(path):
    """[("read" or "write", first block, bytes)] of a log."""
    events = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) != 4 or parts[0] != "cdj-usb" or parts[1] not in ("read", "write"):
                continue
            events.append((parts[1], int(parts[2].partition("=")[2]), int(parts[3].partition("=")[2])))
    return [e for e in events if e[2]]


class Fat:
    """The parts of a FAT16 or FAT32 stick this needs: which file each
    cluster belongs to."""

    def __init__(self, data):
        self.data = data
        start = self._partition() * SECTOR
        boot = data[start:start + SECTOR]
        self.cluster_size = boot[13] * SECTOR
        reserved, fats, self.root_entries = struct.unpack_from("<HBH", boot, 14)
        if struct.unpack_from("<H", boot, 11)[0] != SECTOR or not self.cluster_size or not fats:
            raise ValueError("not a FAT16 or FAT32 stick with %d-byte sectors" % SECTOR)
        fat_sectors = struct.unpack_from("<H", boot, 22)[0]
        self.fat32 = not fat_sectors
        if self.fat32:
            fat_sectors = struct.unpack_from("<I", boot, 36)[0]
            self.root_cluster = struct.unpack_from("<I", boot, 44)[0]
        self.fat = start + reserved * SECTOR
        self.root = self.fat + fats * fat_sectors * SECTOR
        self.first = self.root + self.root_entries * ENTRY

    def _partition(self):
        """The first FAT partition's start; 0 on a stick without a partition table."""
        for at in range(446, 510, 16):
            if self.data[at + 4] in (0x04, 0x06, 0x0B, 0x0C, 0x0E) and self.data[at] in (0x00, 0x80):
                return struct.unpack_from("<I", self.data, at + 8)[0]
        return 0

    def chain(self, cluster):
        seen = set()
        while 2 <= cluster < (0x0FFFFFF8 if self.fat32 else 0xFFF8) and cluster not in seen:
            seen.add(cluster)
            yield cluster
            if self.fat32:
                cluster = struct.unpack_from("<I", self.data, self.fat + cluster * 4)[0] & 0x0FFFFFFF
            else:
                cluster = struct.unpack_from("<H", self.data, self.fat + cluster * 2)[0]

    def _content(self, cluster):
        at = [self.first + (c - 2) * self.cluster_size for c in self.chain(cluster)]
        return b"".join(self.data[a:a + self.cluster_size] for a in at)

    def owners(self):
        """{cluster: path} of every file and folder."""
        out = {}
        if self.fat32:
            self._folder(self._content(self.root_cluster), "", out)
        else:
            self._folder(self.data[self.root:self.first], "", out)
        return out

    def _folder(self, entries, prefix, out):
        long_name = {}
        for at in range(0, len(entries) - ENTRY + 1, ENTRY):
            e = entries[at:at + ENTRY]
            if e[0] == 0:
                return
            if e[0] == 0xE5:
                long_name = {}
                continue
            if e[11] == LONG_NAME:
                long_name[e[0] & 0x1F] = e[1:11] + e[14:26] + e[28:32]
                continue
            name = b"".join(long_name[k] for k in sorted(long_name)).decode("utf-16-le", "replace").partition("\0")[0]
            long_name = {}
            if e[11] & LABEL or e[:1] == b".":
                continue
            if not name:
                name = (e[:8].decode("latin-1").rstrip() + "." + e[8:11].decode("latin-1").rstrip()).rstrip(".")
            cluster = struct.unpack_from("<H", e, 26)[0]
            if self.fat32:
                cluster |= struct.unpack_from("<H", e, 20)[0] << 16
            path = prefix + name + ("/" if e[11] & FOLDER else "")
            for c in self.chain(cluster):
                out[c] = path
            if e[11] & FOLDER:
                self._folder(self._content(cluster), path, out)

    def cluster_at(self, offset):
        """The cluster a byte of the stick is in; None before the first one."""
        return (offset - self.first) // self.cluster_size + 2 if offset >= self.first else None


def files_read(fat, events):
    """({path: bytes read} in the order first read, [(event, its first file)]).
    What belongs to no file (the FAT, the root folder) is under ""."""
    owners, read, lines = fat.owners(), {}, []
    for event in events:
        kind, lba, size = event
        at, end, first = lba * SECTOR, lba * SECTOR + size, None
        while at < end:
            cluster = fat.cluster_at(at)
            until = fat.first if cluster is None else fat.first + (cluster - 1) * fat.cluster_size
            piece = min(until, end) - at
            path = owners.get(cluster, "")
            first = path if first is None else first
            if kind == "read":
                read[path] = read.get(path, 0) + piece
            at += piece
        lines.append((event, first))
    return read, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("image")
    ap.add_argument("--lines", action="store_true")
    args = ap.parse_args(argv)
    events = parse_trace(args.log)
    if not events:
        print("%s holds no transfers: was CDJ_USB_TRACE set when the player started?" % args.log, file=sys.stderr)
        return 1
    with open(args.image, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        try:
            read, lines = files_read(Fat(data), events)
        except ValueError as e:
            print("%s: %s" % (args.image, e), file=sys.stderr)
            return 2
    if args.lines:
        for (kind, lba, size), path in lines:
            print("%-5s %10d %8d  %s" % (kind, lba, size, path or "-"))
    for path, size in read.items():
        print("%12d  %s" % (size, path or "(the stick's own tables)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH players' .UPD container: a plaintext manifest of CRLF-separated
decimal section lengths, then the sections concatenated in order. The
manifest ends where the lengths stop parsing. Each section starts with a
32-byte label, "CDJ-2000NXS2MAINVer1.87        0"."""

import re
import struct

LABEL_SIZE = 32


def manifest(data):
    """(section sizes, header length) of an update file."""
    sizes, pos = [], 0
    while True:
        m = re.match(rb"(\d+)\r\n", data[pos:pos + 32])
        if not m:
            break
        sizes.append(int(m.group(1)))
        pos += m.end()
    return sizes, pos


class Upd:
    """An update file taken apart. `bare` is a file that is one section with no
    manifest in front of it (the CDJ-2000 and CDJ-900 ship one file each)."""

    def __init__(self, data, bare=False):
        self.data, self.bare = data, bare
        self.sizes, self.header = ([len(data)], 0) if bare else manifest(data)
        self.sections, pos = [], self.header
        for size in self.sizes:
            self.sections.append(data[pos:pos + size])
            pos += size
        self.trailer = data[pos:]
        self.complete = pos <= len(data)

    def build(self):
        """The file with its sections as they are now."""
        lengths = b"" if self.bare else b"".join(b"%d\r\n" % len(s) for s in self.sections)
        return lengths + b"".join(self.sections) + self.trailer


def label(section):
    return section[:LABEL_SIZE].decode("latin1").rstrip("\0 ")


def version(label):
    """The version a section label names, or None."""
    found = re.search(r"Ver(\d+\.\d+)", label)
    return found.group(1) if found else None


def kind(section):
    """'srec' (S-records with a CRC-16 trailer, see srec.py), 'blob' (big-endian
    length, LZSS stream, CRC-16) or 'opaque'."""
    body = section[LABEL_SIZE:]
    if body[:1] == b"S" and body[1:2].isdigit():
        return "srec"
    if len(body) >= 6 and struct.unpack_from(">I", body)[0] + 6 == len(body):
        return "blob"
    return "opaque"


def sections(data):
    """[(offset, bytes)] of every section, in manifest order."""
    sizes, off = manifest(data)
    out = []
    for size in sizes:
        out.append((off, data[off:off + size]))
        off += size
    return out


def section(data, n):
    """Section `n` (1-based), or None when the manifest has fewer."""
    found = sections(data)
    return found[n - 1][1] if len(found) >= n else None

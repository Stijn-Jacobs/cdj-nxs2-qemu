# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH players' .UPD container: a plaintext manifest of CRLF-separated
decimal section lengths, then the sections concatenated in order. The
manifest ends where the lengths stop parsing. Each section starts with a
32-byte label, "CDJ-2000NXS2MAINVer1.87        0"."""

import re
import struct

from .crc import crc16_xmodem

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


# A raised label. Byte 23 is the place of a fourth digit after "Ver1.87": a
# player whose updater writes only a newer version takes "Ver1.871", and goes
# on showing the version its program names. A rule is (offset, mark), from the
# player's profile.
NO_MARK = b" \x000"    # what the maker's labels hold there


def foreign_mark(section, rule):
    """Whether the label holds a fourth digit that neither the maker nor a
    raise by this rule puts there: another tool changed the update."""
    at, mark = rule
    return section[at:at + 1] not in NO_MARK + mark


def raise_label(section, rule):
    """The section with its label raised and its CRC-16 trailer, which covers
    the label, written anew. A raised section comes back as it is."""
    at, mark = rule
    if section[at:at + 1] == mark:
        return section
    if section[at] not in NO_MARK:
        raise ValueError("the label '%s' already carries a fourth digit of its own" % label(section))
    named = section[:at] + mark + section[at + 1:-2]
    order = ">H" if kind(section) == "blob" else "<H"
    return named + struct.pack(order, crc16_xmodem(named))


def section_version(section, rule=None):
    """The version of a section: what its label names, without the raise."""
    if rule and section[rule[0]:rule[0] + 1] == rule[1]:
        section = section[:rule[0]] + b" " + section[rule[0] + 1:]
    return version(label(section))


def kind(section):
    """'srec' (S-records with a CRC-16 trailer, see srec.py), 'blob' (big-endian
    length, LZSS stream, CRC-16) or 'opaque'."""
    body = section[LABEL_SIZE:]
    if body[:1] == b"S" and body[1:2].isdigit():
        return "srec"
    if len(body) >= 6 and struct.unpack_from(">I", body)[0] + 6 == len(body):
        return "blob"
    return "opaque"


def section(data, n):
    """Section `n` (1-based), or None when the manifest has fewer."""
    found = Upd(data).sections
    return found[n - 1] if len(found) >= n else None

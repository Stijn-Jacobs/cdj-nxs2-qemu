# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH players' .UPD container: a plaintext manifest of CRLF-separated
decimal section lengths, then the sections concatenated in order. The
manifest ends where the lengths stop parsing."""

import re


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

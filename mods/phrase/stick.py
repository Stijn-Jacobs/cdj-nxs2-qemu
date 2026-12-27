# SPDX-License-Identifier: GPL-2.0-or-later
"""Give the tracks of an export (the test stick's "device" folder) the phrase
analysis baken does not write, for this mod's check: a PSSI tag in each .EXT,
eight-bar phrases of the high mood (intro, up, down, chorus, outro in turn),
and the beat grid of the .DAT in the .EXT's PQT2, which the mod reads.

  usage: python mods/phrase/stick.py <export folder>
"""

import glob
import os
import struct
import sys

KINDS = (1, 2, 3, 5, 6)     # intro, up, down, chorus, outro
BEATS = 32                  # a phrase


def tags(data):
    """[(name, bytes)] of an ANLZ file's sections."""
    out, at = [], struct.unpack_from(">I", data, 4)[0]
    while at < len(data):
        length = struct.unpack_from(">I", data, at + 8)[0]
        out.append((data[at:at + 4], data[at:at + length]))
        at += length
    return out


def grid(dat):
    """(beat, tempo x100, ms) of each beat of a .DAT's PQTZ."""
    pqtz = dict(tags(dat))[b"PQTZ"]
    count = struct.unpack_from(">I", pqtz, 20)[0]
    return [struct.unpack_from(">HHI", pqtz, 24 + 8 * i) for i in range(count)]


def pqt2(old, beats):
    head = bytearray(old[:56])
    head[24:32] = struct.pack(">HHI", *beats[0])
    head[32:40] = struct.pack(">HHI", *beats[-1])
    head[40:44] = struct.pack(">I", len(beats))
    head[8:12] = struct.pack(">I", 56 + 2 * len(beats))
    return bytes(head) + bytes(2 * len(beats))


def pssi(count):
    """The tag over `count` beats, unmasked (a mood under 20 reads as such)."""
    starts = range(1, count + 1, BEATS)
    body = struct.pack(">H6xH4x", 1, count + 1)
    for n, beat in enumerate(starts):
        body += struct.pack(">HHH18x", n + 1, beat, KINDS[n % len(KINDS)])
    return b"PSSI" + struct.pack(">IIIH", 32, 18 + len(body), 24, len(starts)) + body


def with_phrases(ext, beats):
    sections = [pqt2(t, beats) if name == b"PQT2" else t for name, t in tags(ext) if name != b"PSSI"]
    out = ext[:struct.unpack_from(">I", ext, 4)[0]] + b"".join(sections) + pssi(len(beats))
    return out[:8] + struct.pack(">I", len(out)) + out[12:]


def main(argv):
    exts = glob.glob(os.path.join(argv[1], "PIONEER", "USBANLZ", "*", "*", "*.EXT"))
    for path in exts:
        with open(path[:-3] + "DAT", "rb") as f:
            beats = grid(f.read())
        with open(path, "rb") as f:
            data = f.read()
        with open(path, "wb") as f:
            f.write(with_phrases(data, beats))
    print("phrase analysis added to %d tracks" % len(exts))
    return 0 if exts else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

# SPDX-License-Identifier: GPL-2.0-or-later
"""The packed MAIN image, as the boot loaders of the SH players read it: the
length of the stream (4 bytes), the LZSS stream, and the 16-bit sum of every
byte from the length on (2 bytes), which is what the loader checks before it
unpacks and runs the image. Length and sum are in the MAIN CPU's byte order,
given here as struct writes it: '<' for the SH-4s, '>' for an SH-2A."""
import struct

from . import crc, lzss


def fields(flat, off=0, order="<"):
    """(stream length, stored sum, computed sum) of the image packed at `off`
    of a flat buffer, or None when it runs off the end."""
    if off + 4 > len(flat):
        return None
    length, = struct.unpack_from(order + "I", flat, off)
    end = off + 4 + length
    if end + 2 > len(flat):
        return None
    return length, struct.unpack_from(order + "H", flat, end)[0], crc.sum16(flat[off:end])


def unpack(flat, off=0, order="<"):
    """(stream length, image) of the image packed at `off` of a flat buffer."""
    length, = struct.unpack_from(order + "I", flat, off)
    return length, lzss.unpack(bytes(flat[:off + 4 + length]), off + 4)


def pack(image, order="<", encoder=lzss.pack):
    stream = encoder(image)
    out = struct.pack(order + "I", len(stream)) + stream
    return out + struct.pack(order + "H", crc.sum16(out))

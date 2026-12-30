# SPDX-License-Identifier: GPL-2.0-or-later
"""The two sections of an SH player's update that hold a program, unpacked to
the image a mod patches and packed again.

The MAIN section is Motorola S-records, each record's address a NOR flash
offset: Pioneer's bootloader at 0, an emergency-boot updater image at 0x10000,
then the packed MAIN application (packed.py) at 0x50000 on the CDJ-2000NXS2
and at 0x40000 on the other SH7724 players.

    [32-byte ASCII label]   "CDJ-2000NXS2MAINVer1.87        0"
    [S-record text]         S1/S2/S3 lines, CRLF-terminated
    [S7 record]             execution start address
    [2-byte trailer]        CRC-16/XMODEM (crc.py), little-endian

The GUI section is one blob with the same LZSS stream, its length big-endian
because the display's SH7269 is:

    [32-byte ASCII label]   "CDJ-2000NXS2GUI Ver1.81        0"
    [BE32 stream length]
    [LZSS stream]
    [2-byte trailer]        CRC-16/XMODEM over everything before it, big-endian

A re-encoded stream is not the shipped one, byte for byte, but unpacks to the
same image.
"""

import struct

from . import crc, lzss, packed, srec, upd
from .upd import LABEL_SIZE

MAIN_IMG_OFF = 0x50000
RECORD_LEN = 32          # data bytes per emitted S-record line


def srecords(body, verify=True):
    """(address, data, raw line) for every S1/S2/S3 line in the section's
    body (the part after its 32-byte label). A line that is not hex raises.
    With verify off, a record whose checksum is wrong is still yielded: the
    update was edited by someone who did not fix it, and the re-encode writes
    right ones."""
    return srec.records(body.split(b'\r\n'), verify=verify, strict=True, with_line=True)


def decode_main(section, off=MAIN_IMG_OFF, verify=True):
    """(label, declared length, available bytes, image) of a MAIN section whose
    packed application starts at `off`."""
    recs = [(addr, data) for addr, data, _ in srecords(section[LABEL_SIZE:], verify) if addr >= off]
    if not any(addr == off for addr, _ in recs):
        raise SystemExit('the MAIN section has no S-record at 0x%x (the image length field)' % off)
    _, flat = srec.flat(recs, base=off)
    declared, image = packed.unpack(flat)
    return upd.label(section), declared, len(flat) - 4, image


def encode_main(section, image, off=MAIN_IMG_OFF):
    """The MAIN section with `image` packed in place of its application at
    `off`. The label, the S0 header, every record below `off` (bootloader and
    emergency updater) and the S7 terminator are the ones it had. The window the
    updater erases is far larger than either image, so the packed length may
    differ from the shipped one."""
    body = section[LABEL_SIZE:]
    prefix = [line for addr, _, line in srecords(body) if addr < off]
    term = next((line for line in body.split(b'\r\n') if line[:2] == b'S7'), None)
    if term is None:
        raise SystemExit('the MAIN section has no S7 termination record')

    header = [line for line in body.split(b'\r\n') if line[:2] == b'S0']

    data = packed.pack(image)
    lines = header + prefix
    for pos in range(0, len(data), RECORD_LEN):
        lines.append(srec.line(off + pos, data[pos:pos + RECORD_LEN].ljust(RECORD_LEN, b'\xff')))
    lines.append(term)
    return crc.seal(section[:LABEL_SIZE] + b'\r\n'.join(lines) + b'\r\n', '<')


def decode_gui(section):
    """(label, declared length, available bytes, image) of a GUI section. The
    stream ends at its declared length: the trailer after it is a checksum."""
    declared, image = packed.unpack(section, LABEL_SIZE, '>')
    return upd.label(section), declared, len(section) - LABEL_SIZE - 4, image


def encode_gui(label, image):
    """A GUI section holding `image`, under the 32 bytes of `label`."""
    stream = lzss.pack(image)
    return crc.seal(label + struct.pack('>I', len(stream)) + stream, '>')

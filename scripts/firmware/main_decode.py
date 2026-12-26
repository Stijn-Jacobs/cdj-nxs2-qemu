#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unpack the MAIN section (section 3) of a Pioneer .UPD.

Unlike the GUI section, this one is Motorola S-records, not a raw binary
blob: Pioneer's own bootloader at NOR offset 0, an emergency-boot updater
image at 0x10000, then the packed MAIN application at 0x50000, each record's
address a NOR flash offset.

    [32-byte ASCII label]   "CDJ-2000NXS2MAINVer1.87        0"
    [S-record text]         S1/S2/S3 lines, CRLF-terminated
    [S7 record]             execution start address
    [2-byte trailer]        CRC-16/XMODEM (firmware/formats/crc.py),
                            little-endian -- MAIN is a little-endian SH7724,
                            where the GUI section's own trailer (a big-endian
                            SH7269) is stored big-endian

At NOR offset MAIN_IMG_OFF the reconstructed flat bytes hold the packed image
(firmware/formats/packed.py: length, LZSS stream, checksum), little-endian.

    usage: main_decode.py <section3.bin|*.UPD> [outfile]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from firmware.formats import packed, srec, upd
from firmware.formats.upd import LABEL_SIZE

MAIN_IMG_OFF = 0x50000


def srecords(body, verify=True):
    """(address, data, raw line) for every S1/S2/S3 line in the section's
    body (the part after its 32-byte label). A line that is not hex raises.
    With verify off, a record whose checksum is wrong is still yielded: the
    update was edited by someone who did not fix it, and the re-encode writes
    right ones."""
    return srec.records(body.split(b'\r\n'), verify=verify, strict=True, with_line=True)


def main_section_from_upd(data):
    """Carve the MAIN section out of a .UPD (manifest of CRLF decimal
    lengths); section 3 of the CDJ-2000NXS2's container."""
    return upd.section(data, 3)


def decode(section, off=MAIN_IMG_OFF, verify=True):
    """(label, declared length, available bytes, image) -- the image is the
    same flat, 0x08000000-based bytes patch_main.py works on. `off` is where
    the model's packed application starts (0x40000 on the SH7724 players
    other than the NXS2)."""
    chunks = list(srecords(section[LABEL_SIZE:], verify))
    if not any(addr == off for addr, _, _ in chunks):
        raise SystemExit('main_decode: no S-record at 0x%x (the image length field)' % off)
    hi = max(addr + len(data) for addr, data, _ in chunks if addr >= off)
    flat = bytearray([0xFF]) * (hi - off)
    for addr, data, _ in chunks:
        if addr >= off:
            flat[addr - off:addr - off + len(data)] = data
    declared, image = packed.unpack(flat)
    return upd.label(section), declared, len(flat) - 4, image


def main():
    path = sys.argv[1]
    data = open(path, 'rb').read()
    section = main_section_from_upd(data) if data[:1].isdigit() else data
    if section is None:
        sys.exit('not a .UPD and not a section blob')

    label, declared, avail, image = decode(section)
    print('label        : %s' % label)
    print('LE32 length  : %d  (payload available %d)' % (declared, avail))
    print('decoded      : %d bytes (0x%x)' % (len(image), len(image)))

    outfile = sys.argv[2] if len(sys.argv) > 2 else 'extract/main_unpacked.bin'
    open(outfile, 'wb').write(image)
    print('wrote %s' % outfile)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a full NOR flash image: the MAIN section and the settings sector.

make_settings.py produces only the 8 KB parameter sector. QEMU's pflash wants a
backing file the size of the whole device, so the sector has to be placed at its
real offset inside an otherwise-erased image.

Why this matters: with a completely erased device the firmware's settings scan
finds no valid record in any sector and walks straight off the end of the flash
-- observable as a linear sweep of 16-bit reads starting at the first address
past the device. Provisioning one record gives the scan something to stop on.

Geometry is the firmware's own, from its sector tables (0x080B0978 addresses,
0x080B0B94 sizes): 127 x 64 KB + 8 x 8 KB = 8 MB, top-boot. The settings sector
is the 8 KB one at 0x7F6000.

The MAIN section of the official update (a 32-byte label, then S-records) is
laid in the way the firmware's own updater does it: every record at its
address, which is a flash offset, in an image that is 0xFF elsewhere. That puts
Pioneer's bootloader at 0, an emergency updater image at 0x10000 and the MAIN
image at 0x50000, and the board then boots through the bootloader. Without the
section the image holds settings only and the board needs -kernel.

A player whose update is a flat flash image instead (the CDJ-850 and CDJ-350)
takes --flat <end>: the first <end> bytes of the section are laid at flash 0,
which is all its updater programs, and the rest of the image stays erased.
--size gives that player's flash size, --no-settings leaves the parameter
sector out.

usage:  make_flash.py [--size <bytes>] [--flat <end>] <out.bin> [settings.bin] [main-section.bin]
        make_flash.py [--size <bytes>] [--flat <end>] --no-settings <out.bin> [main-section.bin]
"""
import sys, os

FLASH_SIZE = 0x800000        # 8 MB, per the firmware's geometry tables
SETTINGS_OFF = 0x7F6000      # 8 KB parameter sector
SETTINGS_SIZE = 0x2000
MAIN_END = 0x7E0000          # the updater never programs the section past this
LABEL_SIZE = 32
ERASED = 0xFF


def srecords(section):
    """(address, data) of every S1/S2/S3 record, checksums verified."""
    for line in section[LABEL_SIZE:].split(b'\r\n'):
        if line[:1] != b'S' or line[1:2] not in (b'1', b'2', b'3'):
            continue
        rec = bytes.fromhex(line[2:].decode('ascii'))
        if sum(rec) & 0xFF != 0xFF:
            raise ValueError(f"bad S-record checksum: {line[:24]!r}")
        abytes = int(line[1:2]) + 1
        yield int.from_bytes(rec[1:1 + abytes], 'big'), rec[1 + abytes:-1]


def main():
    args = sys.argv[1:]
    size = FLASH_SIZE
    flat_end = None
    with_settings = True
    while args and args[0].startswith('--'):
        opt = args.pop(0)
        if opt == '--size' and args:
            size = int(args.pop(0), 0)
        elif opt == '--flat' and args:
            flat_end = int(args.pop(0), 0)
        elif opt == '--no-settings':
            with_settings = False
        else:
            print(__doc__)
            return 1
    if not args:
        print(__doc__)
        return 1
    out = args.pop(0)
    src = args.pop(0) if with_settings and args else 'extract/settings.bin'
    main_sec = args[0] if args else None

    if with_settings:
        if not os.path.exists(src):
            print(f"no settings sector at {src} -- run make_settings.py first",
                  file=sys.stderr)
            return 1
        sector = open(src, 'rb').read()
        if len(sector) != SETTINGS_SIZE:
            print(f"{src}: expected {SETTINGS_SIZE} bytes, got {len(sector)}",
                  file=sys.stderr)
            return 1

    img = bytearray([ERASED]) * size
    if main_sec and flat_end:
        section = open(main_sec, 'rb').read()
        if len(section) < flat_end or flat_end > size:
            print(f"{main_sec}: {len(section)} bytes, cannot fill 0x{flat_end:X} "
                  f"of a 0x{size:X}-byte flash", file=sys.stderr)
            return 1
        img[:flat_end] = section[:flat_end]
        top = flat_end
    elif main_sec:
        section = open(main_sec, 'rb').read()
        if b'MAIN' not in section[:LABEL_SIZE]:
            print(f"{main_sec}: not a MAIN section ({section[:LABEL_SIZE]!r})",
                  file=sys.stderr)
            return 1
        top = 0
        try:
            for addr, data in srecords(section):
                if addr + len(data) > MAIN_END:
                    print(f"{main_sec}: record at 0x{addr:06X} runs past 0x{MAIN_END:06X}",
                          file=sys.stderr)
                    return 1
                img[addr:addr + len(data)] = data
                top = max(top, addr + len(data))
        except ValueError as e:
            print(f"{main_sec}: {e}", file=sys.stderr)
            return 1
    if with_settings:
        img[SETTINGS_OFF:SETTINGS_OFF + SETTINGS_SIZE] = sector

    with open(out, 'wb') as f:
        f.write(img)

    print(f"wrote {out}: {size:,} bytes "
          f"({size // 0x100000} MB), erased 0xFF")
    if main_sec:
        print(f"  MAIN section from {main_sec} at 0x000000-0x{top - 1:06X}")
    if with_settings:
        print(f"  settings sector from {src} at 0x{SETTINGS_OFF:06X}"
              f"-0x{SETTINGS_OFF + SETTINGS_SIZE - 1:06X}")
    return 0


if __name__ == '__main__':
    sys.exit(main())

# SPDX-License-Identifier: GPL-2.0-or-later
"""Decode the Intel HEX firmware of a ColdFire MCF5249 deck (the CDJ-400's
CDJ400.HEX, the CDJ-800MK2's 800MK2.HEX) into flash and RAM images.

CDJ400.HEX carries a 2-line ASCII header followed by Intel HEX records
covering 0x000000..0x17FFFF (1.5 MB) of the 2 MB S29AL016D NOR flash (IC101);
800MK2.HEX has no header and covers 0x000000..0x0AFFFF of a 1 MB flash.
Uncompressed boot code at 0x00001C copies the regions the COPY_INFORMATION
table (the last copy of its tag in the flash, at 0x17FFC4 and 0x0AFFC4)
names into SDRAM and on-chip SRAM (0x10000000) and jumps to the entry: on the
CDJ-400 SDRAM starts at 0x31000000 and the entry is 0x31000DB8.

Outputs, written to <extract-dir> (default extract/cdj400 in the repository):
  --flash  the flat big-endian NOR flash, 0xFF-padded, --size bytes
           (default 0x200000; prepare_firmware passes MODEL_FLASH_SIZE and
           the image's name, MODEL_MAIN_FLASH)
  --main   SDRAM image carved per COPY_INFORMATION (default main_unpacked.bin)
  --sram   on-chip SRAM image carved per COPY_INFORMATION, base 0x10000000
           (default sram_unpacked.bin)

usage: python3 -m scripts.firmware.c400_decode <update.HEX> [extract-dir] [--size N] [--id TEXT]
                      [--flash F] [--main F] [--sram F]
"""
import argparse
import os
import struct
import sys

FLASH_SIZE = 0x200000        # 2 MB: S29AL016D70TFI010
ERASED = 0xFF
COPY_INFO_MAGIC = b"COPY_INFORMATION"
ID_OFF = 0x08                # the deck's name: "PioneerCDJ400   "


def decode_hex(hex_path, flash_size=FLASH_SIZE, deck_id="Pioneer"):
    """Parse an update into a flash bytearray of flash_size and return (flash,
    header, offset of its COPY_INFORMATION table). The ID in the flash must
    start with deck_id."""
    flash = bytearray([ERASED]) * flash_size
    lin_base = 0
    seg_base = 0
    saw_eof = False
    header = []

    with open(hex_path, "r", encoding="ascii", errors="strict") as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.strip()
            if not line:
                continue
            if not line.startswith(":"):
                if lineno <= 2:
                    header.append(line)
                    continue
                raise ValueError(f"{hex_path}:{lineno}: unexpected non-HEX line: {line!r}")

            payload = bytes.fromhex(line[1:])
            if len(payload) < 5:
                raise ValueError(f"{hex_path}:{lineno}: record too short")
            if sum(payload) & 0xFF != 0:
                raise ValueError(f"{hex_path}:{lineno}: Intel HEX checksum mismatch")

            cnt = payload[0]
            addr = (payload[1] << 8) | payload[2]
            rtype = payload[3]
            data = payload[4:-1]
            if len(data) != cnt:
                raise ValueError(f"{hex_path}:{lineno}: byte count mismatch")

            if rtype == 0x00:
                dst = lin_base + seg_base + addr
                if dst + cnt > flash_size:
                    raise ValueError(f"{hex_path}:{lineno}: address 0x{dst:X} exceeds the 0x{flash_size:X} byte flash")
                flash[dst:dst + cnt] = data
            elif rtype == 0x01:
                saw_eof = True
                break
            elif rtype == 0x02:
                if cnt != 2:
                    raise ValueError(f"{hex_path}:{lineno}: bad type 02 length {cnt}")
                seg_base = ((data[0] << 8) | data[1]) << 4
            elif rtype == 0x04:
                if cnt != 2:
                    raise ValueError(f"{hex_path}:{lineno}: bad type 04 length {cnt}")
                lin_base = ((data[0] << 8) | data[1]) << 16
                seg_base = 0
            else:
                raise ValueError(f"{hex_path}:{lineno}: unsupported record type 0x{rtype:02X}")

    if not saw_eof:
        raise ValueError(f"{hex_path}: missing Intel HEX EOF record")

    want = deck_id.encode("ascii")
    if flash[ID_OFF:ID_OFF + len(want)] != want:
        raise ValueError(f"{hex_path}: unexpected ID {bytes(flash[ID_OFF:ID_OFF + 16])!r}")
    # The boot code also holds the tag as a string, so the table is the last one.
    copy_info = flash.rfind(COPY_INFO_MAGIC)
    if copy_info < 0:
        raise ValueError(f"{hex_path}: missing COPY_INFORMATION")

    return flash, header, copy_info


def carve_regions(flash, copy_info):
    """Carve SDRAM and SRAM images from flash using COPY_INFORMATION."""
    (sdram_src, sdram_start, sdram_end,
     sram_src, sram_start, sram_end,
     bss_start, bss_end, main_entry) = struct.unpack_from(
        ">9I", flash, copy_info + len(COPY_INFO_MAGIC)
    )
    sdram_len = sdram_end - sdram_start
    sram_len = sram_end - sram_start
    if sdram_len <= 0 or sdram_src + sdram_len > len(flash):
        raise ValueError(f"bad SDRAM COPY_INFORMATION range 0x{sdram_src:X}+0x{sdram_len:X}")
    if sram_len <= 0 or sram_src + sram_len > len(flash):
        raise ValueError(f"bad SRAM COPY_INFORMATION range 0x{sram_src:X}+0x{sram_len:X}")

    return {
        "flash": bytes(flash),
        "main_unpacked": bytes(flash[sdram_src:sdram_src + sdram_len]),
        "sram_unpacked": bytes(flash[sram_src:sram_src + sram_len]),
        "meta": {
            "sdram_src": sdram_src,
            "sdram_start": sdram_start,
            "sdram_end": sdram_end,
            "sram_src": sram_src,
            "sram_start": sram_start,
            "sram_end": sram_end,
            "bss_start": bss_start,
            "bss_end": bss_end,
            "main_entry": main_entry,
        },
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Decode CDJ400.HEX into flash and RAM images.")
    ap.add_argument("hex")
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--size", type=lambda v: int(v, 0), default=FLASH_SIZE, help="flash size in bytes")
    ap.add_argument("--id", default="PioneerCDJ400", help="what the flash's ID at 0x08 starts with")
    ap.add_argument("--flash", default="flash_cdj400.bin")
    ap.add_argument("--main", default="main_unpacked.bin")
    ap.add_argument("--sram", default="sram_unpacked.bin")
    args = ap.parse_args(argv)
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    outdir = args.outdir or os.path.join(here, "extract", "cdj400")
    os.makedirs(outdir, exist_ok=True)

    flash, header, copy_info = decode_hex(args.hex, args.size, args.id)
    regions = carve_regions(flash, copy_info)

    for fname, key in (
        (args.flash, "flash"),
        (args.main, "main_unpacked"),
        (args.sram, "sram_unpacked"),
    ):
        p = os.path.join(outdir, fname)
        with open(p, "wb") as f:
            f.write(regions[key])
        print(f"wrote {p} ({len(regions[key])} bytes)")

    meta = regions["meta"]
    print(
        f"header={header[0] if header else '?'} "
        f"sdram=0x{meta['sdram_start']:08X}..0x{meta['sdram_end']:08X} "
        f"sram=0x{meta['sram_start']:08X}..0x{meta['sram_end']:08X} "
        f"entry=0x{meta['main_entry']:08X}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decode Pioneer CDJ-400 Intel HEX firmware (CDJ400.HEX) into flash and RAM images.

CDJ400.HEX carries a 2-line ASCII header followed by Intel HEX records
covering 0x000000..0x17FFFF (1.5 MB) of the 2 MB S29AL016D NOR flash (IC101).
Uncompressed boot code at 0x00001C copies two regions described by the
COPY_INFORMATION table at 0x17FFC4 into SDRAM (0x31000000) and on-chip SRAM
(0x10000000) before jumping to 0x31000DB8.

Outputs, written to <extract-dir> (default extract/cdj400 in the repository):
  --flash  2 MB (0x200000) flat big-endian NOR flash, 0xFF-padded
           (default flash_cdj400.bin; prepare_firmware passes MODEL_MAIN_FLASH)
  --main   SDRAM image carved per COPY_INFORMATION, base 0x31000000
           (default main_unpacked.bin)
  --sram   on-chip SRAM image carved per COPY_INFORMATION, base 0x10000000
           (default sram_unpacked.bin)

usage: c400_decode.py <CDJ400.HEX> [extract-dir] [--flash F] [--main F] [--sram F]
"""
import argparse
import os
import struct
import sys

FLASH_SIZE = 0x200000        # 2 MB: S29AL016D70TFI010
ERASED = 0xFF
COPY_INFO_OFF = 0x17FFC4
COPY_INFO_MAGIC = b"COPY_INFORMATION"
EXPECTED_ID = b"PioneerCDJ400   "


def decode_hex(hex_path):
    """Parse CDJ400.HEX into a 2 MB flash bytearray and return (flash, header)."""
    flash = bytearray([ERASED]) * FLASH_SIZE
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
                if dst + cnt > FLASH_SIZE:
                    raise ValueError(f"{hex_path}:{lineno}: address 0x{dst:X} exceeds 2 MB flash")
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

    if flash[0x08:0x18] != EXPECTED_ID:
        raise ValueError(f"{hex_path}: unexpected ID {bytes(flash[0x08:0x18])!r}")
    if flash[COPY_INFO_OFF:COPY_INFO_OFF + len(COPY_INFO_MAGIC)] != COPY_INFO_MAGIC:
        raise ValueError(f"{hex_path}: missing COPY_INFORMATION at 0x{COPY_INFO_OFF:X}")

    return flash, header


def carve_regions(flash):
    """Carve SDRAM and SRAM images from flash using COPY_INFORMATION."""
    (sdram_src, sdram_start, sdram_end,
     sram_src, sram_start, sram_end,
     bss_start, bss_end, main_entry) = struct.unpack_from(
        ">9I", flash, COPY_INFO_OFF + len(COPY_INFO_MAGIC)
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
    ap.add_argument("--flash", default="flash_cdj400.bin")
    ap.add_argument("--main", default="main_unpacked.bin")
    ap.add_argument("--sram", default="sram_unpacked.bin")
    args = ap.parse_args(argv)
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    outdir = args.outdir or os.path.join(here, "extract", "cdj400")
    os.makedirs(outdir, exist_ok=True)

    flash, header = decode_hex(args.hex)
    regions = carve_regions(flash)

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

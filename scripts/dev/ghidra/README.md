# CDJ Ghidra annotations

The bundles record the hand-authored function names, labels, and listing
comments from the analysis projects. The SHA-256 hashes identify the local
inputs. The bundles contain annotation metadata only.

| Bundle | Player and update | Programs |
| --- | --- | --- |
| `cdj850-annotations.json` | CDJ-850 v1.13 (`C850MAIN.UPD`) | boot loader, MAIN, all four DSP stages |
| `cdj350-annotations.json` | CDJ-350 v1.14 (`C350MAIN.UPD`) | MAIN |
| `cdj400-annotations.json` | CDJ-400 v1.33 (`CDJ400.HEX`) | flash and MAIN (see [the CDJ-400 notes](../../../hw/dj/boards/cdj400/README.md)) |

1. Prepare your own firmware extracts. See the
   [firmware layout](../../../hw/dj/boards/cdj850/board.c) and
   [DSP bootstrap](../../../hw/dj/boards/cdj850/xc/dsp_shi.c) notes in the board
   source; the CDJ-350 update has the same layout. The CDJ-400's are in
   `extract/cdj400/` once setup has prepared its firmware
   ([CDJ-400 notes](../../../hw/dj/boards/cdj400/README.md#2-build-and-run)).
2. Import the files you want to annotate into a local Ghidra project as raw
   binaries. Use the default compiler spec and set **Base Address** in the
   import options.

   | File | Language | Base address |
   | --- | --- | --- |
   | `boot.bin` | `SuperH:BE:32:SH-2A` | `00000000` |
   | `main_unpacked.bin` | `SuperH:BE:32:SH-2A` | `0c000000` |
   | `dsp_seg*.bin` | `DSP56300:LE:24:default` | `P:000000` |
   | CDJ-350 `main_unpacked.bin` (from `extract/cdj350/`) | `SuperH:BE:32:SH-2A` | `0c000000` |
   | CDJ-400 `flash_cdj400.bin` | `68000:BE:32:Coldfire` | `00000000` |
   | CDJ-400 `main_unpacked.bin` (from `extract/cdj400/`) | `68000:BE:32:Coldfire` | `31000000` |

   `boot.bin` is the first 0x40000 bytes of the prepared flash image:
   `head -c 262144 extract/cdj850/flash_cdj850.bin > boot.bin`.
   DSP imports require the DSP56300 processor extension. Use the payload of
   each SHI stage, omitting the six-byte stage header and storing each
   24-bit word least-significant byte first.
3. Close the project in Ghidra. Use a Python environment with PyGhidra
   installed and point `GHIDRA_INSTALL_DIR` to your Ghidra installation.
   The commands below were tested with Ghidra 12.2.

   ```sh
   export GHIDRA_INSTALL_DIR=path/to/ghidra
   dist="$GHIDRA_INSTALL_DIR/Ghidra/Features/PyGhidra/pypkg/dist"
   python -m pip install --find-links "$dist" "$dist"/pyghidra-*.whl
   python scripts/dev/ghidra/apply_annotations.py path/to/cdj850.gpr /main_unpacked.bin
   ```

Run the script once for each program you want to annotate. The second argument
is the program's path inside the Ghidra project. The script searches every
`*-annotations.json` here for the program whose SHA-256, language, compiler
spec and load address match the import, and changes nothing if none does.
It creates missing functions where needed and applies the bundled names,
labels, and comments. Labels can name documented RAM addresses in a raw import
even if it has no corresponding RAM block. Reruns apply the same annotations.
Existing function names and comments at the bundled entries can be overwritten.

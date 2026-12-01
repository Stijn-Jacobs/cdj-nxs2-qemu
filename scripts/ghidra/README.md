# CDJ Ghidra annotations

The bundles record the hand-authored function names, labels, and listing
comments from the analysis projects. The SHA-256 hashes identify the local
inputs. The bundles contain annotation metadata only.

| Bundle | Player and update | Programs |
| --- | --- | --- |
| `cdj850-annotations.json` | CDJ-850 v1.13 (`C850MAIN.UPD`) | boot loader, MAIN, all four DSP stages |
| `cdj400-annotations.json` | CDJ-400 v1.33 (`CDJ400.HEX`) | flash and MAIN (see [the CDJ-400 notes](../../docs/cdj400.md)) |

1. Prepare your own firmware extracts. See the
   [firmware layout and DSP bootstrap notes](../../docs/cdj850-modding.md).
   For CDJ-400, see the firmware
   preparation command in the [CDJ-400 notes](../../docs/cdj400.md#4-build--run-phase-1-bring-up).
2. Import the files you want to annotate into a local Ghidra project as raw
   binaries. Use the default compiler spec and set **Base Address** in the
   import options.

   | File | Language | Base address |
   | --- | --- | --- |
   | `boot.bin` | `SuperH:BE:32:SH-2A` | `00000000` |
   | CDJ-850 `main_unpacked.bin` | `SuperH:BE:32:SH-2A` | `0c000000` |
   | `dsp_seg*.bin` | `DSP56300:LE:24:default` | `P:000000` |
   | CDJ-400 `flash_cdj400.bin` | `68000:BE:32:Coldfire` | `00000000` |
   | CDJ-400 `main_unpacked.bin` | `68000:BE:32:Coldfire` | `31000000` |

   DSP imports require the DSP56300 processor extension. Use the payload of
   each SHI stage, omitting the six-byte stage header and storing each
   24-bit word least-significant byte first. Stage 4 has no hand-authored
   entries in this snapshot.
3. Close the project in Ghidra or stop its PyGhidra MCP service before applying
   annotations. Use a Python environment with PyGhidra
   installed and point `GHIDRA_INSTALL_DIR` to your Ghidra installation.
   The commands below were tested with Ghidra 12.2.

   ```sh
   export GHIDRA_INSTALL_DIR=path/to/ghidra
   dist="$GHIDRA_INSTALL_DIR/Ghidra/Features/PyGhidra/pypkg/dist"
   python -m pip install --find-links "$dist" "$dist"/pyghidra-*.whl
   python scripts/ghidra/apply_cdj850_annotations.py path/to/cdj850.gpr /main_unpacked.bin
   ```

   For CDJ-400, use the same script with `cdj400.gpr` and the program path
   `/flash_cdj400.bin` or `/main_unpacked.bin`.

Run the script once for each program you want to annotate. The second argument
is the program's path inside the Ghidra project. The script searches every
`*-annotations.json` here for the program whose SHA-256, language, compiler
spec and load address match the import, and changes nothing if none does.
It creates missing functions where needed and applies the bundled names,
labels, and comments. Labels can name documented RAM addresses in a raw import
even if it has no corresponding RAM block. Reruns apply the same annotations.
Existing function names and comments at the bundled entries can be overwritten.

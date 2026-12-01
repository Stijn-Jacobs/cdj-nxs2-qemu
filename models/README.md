# Model profiles

One file per supported player. The firmware and launch scripts read the
profile named by `CDJ_MODEL` (or `--model`), so they carry no model specifics
of their own. The default is `cdj2000nxs2`.

| profile | player | update | state |
|---|---|---|---|
| `cdj2000nxs2.conf` | CDJ-2000NXS2 | v1.87, `C2KNXS2.UPD` | plays |
| `xdj1000mk2.conf` | XDJ-1000MK2 | v1.45, `XDJ1KMK2.UPD` | supported |
| `xdj700.conf` | XDJ-700 | v1.15, `XDJ700.UPD` | supported |
| `xdj1000.conf` | XDJ-1000 | v1.13, `XDJ1000.UPD` | supported |
| `cdj900nxs.conf` | CDJ-900NXS | v1.31, `C900NXS.UPD` | supported |
| `cdj2000nxs.conf` | CDJ-2000NXS | v1.44, `C2KNXS.UPD` | supported |
| `cdj850.conf` | CDJ-850 | v1.13, `C850MAIN.UPD` | experimental |
| `cdj350.conf` | CDJ-350 | v1.14, `C350MAIN.UPD` | experimental |
| `cdj900.conf` | CDJ-900 | v4.32, four `C900*.UPD` files | experimental |
| `cdj2000.conf` | CDJ-2000 | v4.33, four `C2K*.UPD` files | supported |

The table lists the default first, then the others newest first by `MODEL_RELEASED`.

The CDJ-2000 and the CDJ-2000NXS are one platform (an older SH-4A MAIN with
its peripherals at `0xFFxxxxxx`, a C672x-class DSP), so both boot the
`cdj2000nxs` machine. The NXS2 is a different platform (SH7724 MAIN, C6655
DSP, SH7269 GUI processor). The CDJ-850 is a third platform (SH7263 SH-2A
MAIN, DSP56371 audio DSP, text VFDs driven by the panel CPU instead of a GUI
processor), booting the `cdj850` machine; it is earlier bring-up than the
rest (see the status table in `README.md`). The CDJ-900 is the CDJ-2000's MAIN
board with an M16C display micro in place of the Blackfin (the `cdj900`
machine); its C6727 runs the CDJ-2000's DSP program byte for byte, so its
profile carries that player's `MODEL_DSP_*` values. The CDJ-350 has the CDJ-850's
MAIN board and update container with a panel CPU of its own, and boots the
`cdj350` machine, the same board with the CDJ-350's panel peer.

## Variables

| variable | meaning |
|---|---|
| `MODEL_TITLE` | the player's name, for messages |
| `MODEL_RELEASED` | `<year>.<n>`: the release year and, where two players share it, the order within it (CDJ-900 after the CDJ-2000). Setup and the launcher list the default player first, then the rest by this, newest first |
| `MODEL_MAIN_MACHINE` | QEMU machine for the MAIN board (`-M`) |
| `MODEL_GUI_MACHINE` | QEMU machine for the GUI board; empty while the model boots MAIN alone |
| `MODEL_EXTRACT` | where the images are installed, relative to the repository |
| `MODEL_FW_VERSION` | the one update version every firmware address is for |
| `MODEL_UPD` | the update file names; several names mean one file per section, in section order |
| `MODEL_UPD_SHA256` | their SHA-256s, in the same order |
| `MODEL_MAIN_SECTION`, `MODEL_GUI_SECTION` | which section holds MAIN and the GUI image |
| `MODEL_MAIN_LZSS` | offset of MAIN's LZSS stream in the S-record image (after its 4-byte length) |
| `MODEL_MAIN_PACKED` | the image in `extract/` the `lzss_decode` step decodes, the offset of the stream in it and, optionally, the offset where decoding stops, where that is not the MAIN section's S-record image at `MODEL_MAIN_LZSS` |
| `MODEL_MAIN_BASE` | where the unpacked MAIN image starts in the main CPU's address space: 0x04000000 on the SH7763 players, which unpack it to DRAM; 0x08000000 on the SH7724 players, which run it in place |
| `MODEL_RAM_SNAPSHOT` | the MAIN RAM region (address:length) `scripts/run/instrumented_batch.sh` snapshots unless SNAP names one; absent = no snapshot |
| `MODEL_UPDATE_WINDOW_END` | where the player's updater stops erasing and programming the MAIN region of a public update (see `mods/modelfw.py`); absent while the updater has not been read |
| `MODEL_FW_STEPS` | the `prepare_firmware.sh` steps to run, in order. A step named `<player>/<tool>` runs that player's own `scripts/firmware/<player>/<tool>.py` on the extract folder |
| `MODEL_EXPECTED` | each output image and its SHA-256 |
| `MODEL_LAUNCH` | `rig` (default): the NXS2's two-board real-DSP rig, started by `rig.py`. `deck`: one MAIN emulator that draws the screen itself or runs its display board inside it, started by `deck.py`; the DSP warm-up and the MIDI controller relay are skipped for it |
| `MODEL_MAIN_ARCH` | `sh4` (default): MAIN runs on `qemu-system-sh4`. `sh4eb`: a big-endian SH-2A MAIN, on the display board's `qemu-system-sh4eb` |
| `MODEL_MAIN_BOOT`, `MODEL_MAIN_FLASH` | `kernel` (default): the deck loads `main_unpacked.bin` with `-kernel`. `flash`: MAIN boots through the bootloader in the flash image `MODEL_MAIN_FLASH` names, attached as `-drive if=pflash`. The `make_flash` step writes the image under that name (default `flash.bin`) |
| `MODEL_FLASH_SIZE` | the size of the flash image `make_flash` writes (default 0x800000) |
| `MODEL_FLASH_FLAT_END` | the update is a flat flash image rather than S-records: `make_flash` lays its first bytes up to this offset at flash 0, where the player's updater stops programming. The profile's steps leave out `make_settings` for a player with no settings sector in the image |
| `MODEL_CONTAINER` | the module of `scripts/firmware/` that reads and writes an update that is not S-record sections (see `container()` in `mods/modelfw.py`); the update file is then its one section. `flat_update`: the update is the flash image itself (CDJ-850, CDJ-350) |
| `MODEL_BOOT_SHA256` | with `MODEL_CONTAINER=flat_update`: the SHA-256 of the stock bootloader (flash 0x0-0x40000), which the mod tools refuse to change |
| `MODEL_BUILD` | the `build.sh` emulator phases setup builds for the player: `main display dsp` for a `rig` model, `main` for a `deck` model when absent |
| `MODEL_DISPLAY_UPD` | the update file the display board loads (a `deck` model only); the install keeps a copy as `display.upd` beside the main images |
| `MODEL_DISPLAY_FLASH` | the flash image of a display processor that runs inside the MAIN emulator, named in `MODEL_EXPECTED` and cut from the GUI section by the `srec_flat` step; the deck passes it as `CDJ_M16C_GUI` |
| `MODEL_DSP_IDLE` | a `deck` model with a generated DSP module: the C6747's busy-wait loop as `<head>:<stack_lo>:<stack_hi>`. The machine skips it (`CDJ_C6747_IDLE`; the C6727 decks, the CDJ-2000 and the CDJ-900, name theirs with `MODEL_DSP_IDLE_KNOB=CDJ_C6727_IDLE`), and `build_dsp_module.sh` generates and replays the module against the same head. A `rig` model whose C6655 program is not the NXS2's names its main loop the same way with `MODEL_DSP_IDLE_KNOB=CDJ_C6X_IDLE`; the rig then skips that loop and loads `curated-<id>` instead of the NXS2's modules |
| `MODEL_DSP_MHZ` | the C6747 clock in MHz (`CDJ_C6747_MHZ`, default 300). The XDJ decks decode ~6 s of MP3 in one burst every 5.94 s; the core runs that code at about 0.45x of the steady code on this host, so at 300 MHz it falls 0.4-0.7 s behind and the sound underruns. Below ~163 MHz the burst keeps up |
| `MODEL_DSP_ISR_FAST` | `1` keeps the DSP's interrupt handlers on the core's fast store paths while the skip is armed (`C66X_IDLE_ISR_FAST`) |
| `MODEL_DSP_GEN_ARGS` | generator options that model's DSP program needs, added to the common set in `build_dsp_module.sh` |
| `MODEL_RIG_ENV` | a `rig` model: `NAME=value` words the rig exports unless the caller already set them (the knobs whose NXS2 addresses do not hold in that model's MAIN) |
| `MODEL_APP_FACE` | a `deck` model the virtual deck app can draw: the face file in `app/faces/` (`<name>.json`). Without it `./start.sh --app` falls back to the plain window |
| `MODEL_TABLET_PEER` | `1`: the rig also starts `scripts/net/tablet_peer.py` on the Pro DJ Link segment (a player that forwards its browse keys to a tablet until one tells it not to) |
| `MODEL_IDLE_S`, `MODEL_LOAD_STEPS` | how a `deck` model reaches its snapshot points (`SNAPSHOT=idle\|loaded`): seconds from power-on to the settled screen, then the `;`-separated steps that load a track (`sendkey <key> <ms>`, `key <panel payload>`, `wait <s>`; see `scripts/run/snapshot_deck.py`). The plays `build_dsp_module.sh` profiles load their track with the same steps |
| `MODEL_SNAPSHOT` | `no` when a saved point of this player would be incomplete; `SNAPSHOT=` is then refused |

## Adding a model

1. Write `models/<id>.conf`. Pin `MODEL_EXPECTED` from a first run of
   `scripts/firmware/prepare_firmware.sh --model <id> <update> <outdir>`.
2. Add its MAIN machine under `hw/cdj/boards/<board>/`, describing the board
   with a `CdjBoardDesc` (`hw/cdj/common/cdj_common.h`), and give it a
   Kconfig entry that selects `CDJ_COMMON`.
3. Boot it with `CDJ_MODEL=<id> scripts/run/boot_main.sh <tag>`; its log lists
   every region the firmware touches that the board does not model yet.

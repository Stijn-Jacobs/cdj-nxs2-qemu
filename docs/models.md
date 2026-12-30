# Model profiles

[Front page](../README.md) › [Documentation](README.md) › Model profiles

One file per player, sampler or mixer: `model.conf` in the unit's own folder,
`players/<id>/` or, for a mixer, `mixers/<id>/`. The firmware and launch scripts read the
profile named by `CDJ_MODEL` (or `--model`), so they carry no model specifics
of their own. The default is `cdj2000nxs2`.

<!-- profiles:start -->
### Players

| unit | name | chip family | update | state |
|---|---|---|---|---|
| [`cdj2000nxs2`](../players/cdj2000nxs2/model.conf) | CDJ-2000NXS2 | SH7724 | v1.87, `C2KNXS2.UPD` | supported |
| [`rmxignite`](../players/rmxignite/model.conf) | RMX-IGNITE | 66AK2G | v1.04, `RMX-IGNITE_104.upd` | first starts |
| [`cdj1500x`](../players/cdj1500x/model.conf) | CDJ-1500X | RK3566 | v1.10, `CDJ1500Xv110.UPD` (your own key) | experimental |
| [`cdj3000x`](../players/cdj3000x/model.conf) | CDJ-3000X | RK3399 | v1.83, `CDJ3000Xv183.UPD` (your own key) | experimental |
| [`cdj3000`](../players/cdj3000/model.conf) | CDJ-3000 | RK3399 | v3.64, `CDJ3Kv364.UPD` (your own key) | experimental |
| [`xdj1000mk2`](../players/xdj1000mk2/model.conf) | XDJ-1000MK2 | SH7724 | v1.45, `XDJ1KMK2.UPD` | supported |
| [`xdj700`](../players/xdj700/model.conf) | XDJ-700 | SH7724 | v1.15, `XDJ700.UPD` | supported |
| [`xdj1000`](../players/xdj1000/model.conf) | XDJ-1000 | SH7724 | v1.13, `XDJ1000.UPD` | supported |
| [`cdj900nxs`](../players/cdj900nxs/model.conf) | CDJ-900NXS | SH7724 | v1.31, `C900NXS.UPD` | supported |
| [`cdj2000nxs`](../players/cdj2000nxs/model.conf) | CDJ-2000NXS | SH7763 | v1.44, `C2KNXS.UPD` | supported |
| [`cdj850`](../players/cdj850/model.conf) | CDJ-850 | SH7263 | v1.13, `C850MAIN.UPD` | supported |
| [`cdj350`](../players/cdj350/model.conf) | CDJ-350 | SH7263 | v1.14, `C350MAIN.UPD` | supported |
| [`cdj900`](../players/cdj900/model.conf) | CDJ-900 | SH7763 | v4.32, 4 files `C900*.UPD` | supported |
| [`cdj2000`](../players/cdj2000/model.conf) | CDJ-2000 | SH7763 | v4.33, 4 files `C2K*.UPD` | supported |
| [`cdj400`](../players/cdj400/model.conf) | CDJ-400 | MCF5249 | v1.33, `CDJ400.HEX` | supported |
| [`cdj800mk2`](../players/cdj800mk2/model.conf) | CDJ-800MK2 | MCF5249 | v2.10, `800MK2.HEX` | first starts |

### All-in-ones

| unit | name | chip family | update | state |
|---|---|---|---|---|
| [`omnisduo`](../players/omnisduo/model.conf) | OMNIS-DUO | RK3566 | v2.00, `OMNISDUOv200.UPD` (your own key) | experimental |
| [`xdjaz`](../players/xdjaz/model.conf) | XDJ-AZ | RK3399 | v2.00, `XDJAZv200.UPD` (your own key) | experimental |
| [`opusquad`](../players/opusquad/model.conf) | OPUS-QUAD | RK3399 | v1.32, `OPUSQUADv132.UPD` (your own key) | experimental |
| [`xdjrx3`](../players/xdjrx3/model.conf) | XDJ-RX3 | i.MX6 | v1.20, `XDJRX3.UPD` (your own key) | experimental |
| [`xdjxz`](../players/xdjxz/model.conf) | XDJ-XZ | i.MX6 | v1.26, `XDJXZ.UPD` (your own key) | experimental |
| [`xdjrr`](../players/xdjrr/model.conf) | XDJ-RR | i.MX6 | v1.08, `XDJRR.UPD` (your own key) | experimental |
| [`xdjrx2`](../players/xdjrx2/model.conf) | XDJ-RX2 | i.MX6 | v1.43, `XDJRX2.UPD` (your own key) | experimental |
| [`xdjrx`](../players/xdjrx/model.conf) | XDJ-RX | i.MX6 | v2.21, `XDJRX.UPD` (your own key) | experimental |

### Samplers

| unit | name | chip family | update | state |
|---|---|---|---|---|
| [`tsp16`](../players/tsp16/model.conf) | TORAIZ SP-16 | i.MX6 | v1.60, `TORAIZSP16.UPD` (your own key) | experimental |
| [`djs1000`](../players/djs1000/model.conf) | DJS-1000 | i.MX6 | v1.22, `DJS1000.UPD` (your own key) | experimental |

### Mixers

| unit | name | chip family | update | state |
|---|---|---|---|---|
| [`djmv5`](../mixers/djmv5/model.conf) | DJM-V5 | 66AK2G | v1.13, `DJMV5_1130.upd` | first starts, no sound |
| [`djma9`](../mixers/djma9/model.conf) | DJM-A9 |  | v1.25, `DJM-A9_125.upd` | drawn only |
| [`djms5`](../mixers/djms5/model.conf) | DJM-S5 |  | v1.03, `DJM-S5_UsbDdjUpdaterApp_v1.03.jar` | drawn only |
| [`djms7`](../mixers/djms7/model.conf) | DJM-S7 |  | v1.10, `DJM-S7_UsbDdjUpdaterApp_v1.10.jar` | drawn only |
| [`djms11`](../mixers/djms11/model.conf) | DJM-S11 |  | v1.05, `DJM-S11_UP.upd` | drawn only |
| [`djmv10lf`](../mixers/djmv10lf/model.conf) | DJM-V10-LF |  |  | drawn only |
| [`djmv10`](../mixers/djmv10/model.conf) | DJM-V10 |  | v1.34, `DJM-V10_134.upd` | drawn only |
| [`djms3`](../mixers/djms3/model.conf) | DJM-S3 |  | v1.01, `DJM-S3_v101.exe` | drawn only |
| [`djm250mk2`](../mixers/djm250mk2/model.conf) | DJM-250MK2 |  | v1.08, `DJM-250MK2_Ver108.exe` | drawn only |
| [`djm750mk2`](../mixers/djm750mk2/model.conf) | DJM-750MK2 | SH7269 | v1.07, `DJM-750MK2_v107.upd` | first starts |
| [`djm450`](../mixers/djm450/model.conf) | DJM-450 | SH7269 | v1.08, `DJM-450_v108.upd` | first starts |
| [`djm900nxs2`](../mixers/djm900nxs2/model.conf) | DJM-900NXS2 | AM335x | v2.08, `DJM-900NXS2_208.upd` | experimental |
| [`djms9`](../mixers/djms9/model.conf) | DJM-S9 |  | v1.09, `2CH_MIXER_UP.upd` | drawn only |
| [`djm2000nxs`](../mixers/djm2000nxs/model.conf) | DJM-2000NXS |  |  | drawn only |
| [`djm850`](../mixers/djm850/model.conf) | DJM-850 |  |  | drawn only |
| [`djm900nxs`](../mixers/djm900nxs/model.conf) | DJM-900NXS |  |  | drawn only |
<!-- profiles:end -->

What the states mean:

- **supported**, **experimental**: setup offers it, and the main README lists it.
- **first starts**: its firmware starts here, but you cannot play it yet.
- **no sound**: no music goes in and none comes out.
- **drawn only**: `./start.sh --model <id> --app` shows the unit, and nothing behind it runs.

Each group lists the default first, then the others newest first by `MODEL_RELEASED`.
`scripts/dev/model_table.py` writes these tables from the profiles; run it after a change to one.

Players that share a main board form a family and boot machines from the same
board code; [Platforms](platforms.md) describes each family's hardware
and how the emulator runs it.

## Variables

| variable | meaning |
|---|---|
| `MODEL_TITLE` | the player's name, for messages |
| `MODEL_FAMILY` | the [platform family](platforms.md) the player belongs to: `SH7724`, `SH7763`, `SH7263`, `MCF5249`, `RK3399`, `RK3566` or `i.MX6`, named after the main CPU the family is built on |
| `MODEL_KIND` | `player` (default), `all-in-one` (a player with a mixer of its own) or `sampler`: the group setup and the tables above list it in. A mixer is a unit whose folder is in `mixers/` (`launcher/units.py`), and sets no `MODEL_KIND`. An all-in-one or a mixer does not go on a mixer's channel; a mixer's setup leaves out the USB stick and the mods and ends with the booth |
| `MODEL_CHANNELS` | how many channels a mixer has, 1 to 4 |
| `MODEL_HOST_THREADS` | the host CPU threads the machine keeps busy while it plays, measured; the booth's setup adds these up. Absent = not measured, and setup says so |
| `MODEL_PLATFORM` | `sh` (default): the player's firmware runs on an emulated SH board. `linux`: a Linux player, run as a virtual machine (`MODEL_LAUNCH=vm`); the `MODEL_MAIN_*` fields do not apply to it, the Linux fields below do |
| `MODEL_RELEASED` | `<year>.<n>`: the release year and, where two players share it, the order within it (CDJ-900 after the CDJ-2000). Setup and the launcher list the default player first, then the rest by this, newest first |
| `MODEL_MAIN_MACHINE` | QEMU machine for the MAIN board (`-M`); `none` for a player of which only the face is drawn (its update file, checksum and recipe may be left out) |
| `MODEL_GUI_MACHINE` | QEMU machine for the GUI board; empty while the model boots MAIN alone |
| `MODEL_EXTRACT` | where the images are installed, relative to the repository |
| `MODEL_FW_VERSION` | the one update version every firmware address is for. On a Linux player it is the tested version, not the only one: any official firmware the user brings is installed |
| `MODEL_UPD` | the update file names; several names mean one file per section, in section order |
| `MODEL_UPD_SHA256` | their SHA-256s, in the same order. On an SH player a non-matching update is refused (unless `--any-firmware`); on a Linux player it is a tested reference, so a non-matching but unpackable update installs with a warning |
| `MODEL_UPD_URL` | where the vendor publishes the update, as a zip holding the file(s) of `MODEL_UPD`; only for the players whose update is not behind a key. The release check downloads it to check the update against `MODEL_UPD_SHA256` |
| `MODEL_FW_PAGE` | the maker's support page of the player, which lists its update; the patch page links it |
| `MODEL_MAIN_SECTION`, `MODEL_GUI_SECTION` | which section holds MAIN and the GUI image |
| `MODEL_MAIN_LZSS` | offset of MAIN's LZSS stream in the S-record image (after its 4-byte length) |
| `MODEL_MAIN_PACKED` | the image in `extract/` the `lzss_decode` step decodes, the offset of the stream in it and, optionally, the offset where decoding stops, where that is not the MAIN section's S-record image at `MODEL_MAIN_LZSS` |
| `MODEL_MAIN_BASE` | where the unpacked MAIN image starts in the main CPU's address space: 0x04000000 on the SH7763 players, which unpack it to DRAM; 0x08000000 on the SH7724 players, which run it in place |
| `MODEL_RAM_SNAPSHOT` | the MAIN RAM region (address:length) `scripts/run/instrumented_batch.sh` snapshots unless SNAP names one; absent = no snapshot |
| `MODEL_UPDATE_WINDOW_END` | where the player's updater stops erasing and programming the MAIN region of a public update (see `modtools/modelfw.py`); absent while the updater has not been read |
| `MODEL_FW_RECIPE` | the recipe of `firmware/recipes.tbl` the install runs: `srec_upd` (S-record sections in a .UPD), `flat_update` (the update is the flash image), `intel_hex` (the ColdFire players: `c400_decode` reads the Intel HEX update itself and writes the flash image `MODEL_MAIN_FLASH` names and the SDRAM and SRAM images its bootloader copies), `linux_kernel` or `linux_rootfs` (from the Linux family.conf) |
| `MODEL_MAIN_BOOT` (`images`) | the machine is given its images as properties instead of `-kernel` or flash: `MODEL_MAIN_IMAGES` lists them as `name=<file in the extract folder>`, put in `-M` before `MODEL_MAIN_MACHINE_OPTS`. A profile that boots this way needs no `MODEL_MAIN_SECTION`, `MODEL_MAIN_LZSS` or `MODEL_MAIN_BASE` |
| `MODEL_WINDOW`, `MODEL_AUDIO`, `MODEL_SERIALS` | `no` for a board with no screen (it starts with `-display none -monitor none`, and `./start.sh` opens the drawn window) or no sound output (a mixer then takes no players); the number of serial ports the board has (the first is logged, the others are left unconnected) |
| `MODEL_DSPS` | the DSPs the player's own board boots, one `<name> <image> c6747 ais=<chardev id> [hpi=<chardev id>] [hpiid=<value>] [spiwords=<n>] [osc=<Hz>] [fs=<Hz>] [inwire=left] [pcmin=<lanes> pcmout=<lanes> [headphones=<lanes>]]` row each: the launcher starts a c6747run (`CDJ_MIXER_DSP_RUNNER`) per row and gives the board a socket on its boot wire and its host port, on the ports after the player's link base (`CDJ_MCU_PORT`). A DSP the board boots over the host port alone has `hpi=` and no `ais=`, and `-` for its image; `hpiid=` is what that port's REVID register reads, for a board that checks it. `pcmin=` and `pcmout=` mark the DSP that mixes: left and right of each channel, and of the master, as `mcasp.serializer.slot`; `headphones=` are the two of its headphones, played on a device of their own when the booth has one; `inwire=left` says that the converters in front of `pcmin=` send left-justified words and not I2S. Only a booth's start (`CDJ_BOOTH_DSP`, the port of its sound link) uses them, with each DSP's compiled module from `<jit cache>/curated-<id>-<row name>/` when its stamp fits. A board with a `players/<id>/mixer_panel.json` gets its panel from `launcher/mixer_panel.py` as well, on the chardev ids the layout's `pins` name |
| `MODEL_FW_RECIPE` `xor_upd` | an update scrambled with a repeating XOR (the DJ mixers): `xor_sections` unscrambles it and writes each section as `sec<N>_<name>.bin` |
| `MODEL_FW_RECIPE` `nor_sections`, `MODEL_FLASH_MAP` | an update of labelled sections (scrambled as `xor_upd`'s or not) for a board that boots from serial flash: `place_sections` puts them in `MODEL_MAIN_FLASH`, `MODEL_FLASH_SIZE` bytes, as `MODEL_FLASH_MAP` lists them, one `<offset>:<file>[:<offset of its length word>]` each, or `<offset>:=<hex>` for bytes the factory writes and no update brings |
| `MODEL_FW_PARTS` | the optional steps of the recipe this player has: `gui` (decode the display section), `display_flash`, `gui_assets`, `settings` (a settings sector and a whole flash image), `mcu` (the sub-MCUs' firmware) |
| `MODEL_EXPECTED` | each output image and its SHA-256 |
| `MODEL_SECTIONS` | how the `sections` step makes `extract/section<N>.bin`: `manifest` (default for a one-file update) splits the update at its manifest of section lengths; `files` (default for several files) takes each `MODEL_UPD` file as one section; `whole`: the one update file is the one section (a flat flash image, or a Linux player's encrypted container). The mod tools read MAIN from such an update as it is |
| `MODEL_FW_PIN` | `exact` (default): only the update with `MODEL_UPD_SHA256` is installed, unless `--any-firmware`. `reference`: any official update that unpacks is installed, with a warning when it is not the pinned one (the Linux players, from their family.conf) |
| `MODEL_FLASH_ID` | what the ColdFire players' flash ID at 0x08 starts with, which `c400_decode` checks (`PioneerCDJ400`) |
| `MODEL_LAUNCH` | `rig` (default): the NXS2's two-board real-DSP rig, started by `rig.py`. `deck`: one MAIN emulator that draws the screen itself or runs its display board inside it, started by `deck.py`; the DSP warm-up is skipped for it, and its panel has a relay only when a MIDI controller plays it. `vm`: a Linux player's virtual machine, started by `vm.py` |
| `MODEL_MAIN_ARCH` | `sh4` (default): MAIN runs on `qemu-system-sh4`. `sh4eb`: a big-endian SH-2A MAIN, on the display board's `qemu-system-sh4eb`. `m68k`: a ColdFire MAIN (the CDJ-400), on `qemu-system-m68k` from `./build.sh m68k` |
| `MODEL_MAIN_BOOT`, `MODEL_MAIN_FLASH` | `kernel` (default): the deck loads `main_unpacked.bin` with `-kernel`. `flash`: MAIN boots through the bootloader in the flash image `MODEL_MAIN_FLASH` names, attached as `-drive if=pflash`. The `make_flash` step writes the image under that name (default `flash.bin`) |
| `MODEL_FLASH_SIZE` | the size of the flash image `make_flash` writes (default 0x800000). On a ColdFire player it is also the size of the flash the machine maps, and `c400_decode` cuts its image to it (default 0x200000) |
| `MODEL_MAIN_MACHINE_OPTS` | properties of the MAIN machine, appended to `-M` (`k=v,k=v`). The ColdFire board takes `sdram-base`, `fpga-base`, `rx-words` and `tx-words` (the panel link's packet sizes in 16-bit words), `gpio-high` and `carriage-*` (position sensors the board holds or moves), `usb-chip=off` and `dsp-chip=off`, where a deck differs from the CDJ-400 |
| `MODEL_MAIN_RAM` | MAIN's SDRAM size, as `-m` writes it (`8M`); absent = the machine's default |
| `MODEL_MAIN_ICOUNT` | `-icount` options for MAIN (`shift=2,sleep=off`): MAIN's clock is then the instructions it has run, so a host that falls behind slows the whole board alike instead of letting its timers outrun its CPU; the board paces that clock to the host's. Absent = the host clock. `MAIN_ARGS` can still override it |
| `MODEL_MAIN_PACE` | with `sleep=off` in `MODEL_MAIN_ICOUNT`: MAIN is kept level with real time in steps of that many µs, and catches up on a late one without losing a tick |
| `MODEL_MAIN_IDLE` | `<pc>:<first instruction>` of MAIN's idle loop, run as a halt, for a player whose image has no `main_idle` anchor in its `firmware.py` |
| `MODEL_MAIN_CACHE` | the file in `scripts/cache/` (without `.ini`) that describes the caches of its MAIN CPU, for the cache check (`release_check --cache`); absent = the player has no such check |
| `MODEL_STICK` | `no` for a deck with no USB port: the launcher attaches no stick and does not ask for a USB image |
| `MODEL_FLASH_FLAT_END` | the update is a flat flash image rather than S-records: `make_flash` lays its first bytes up to this offset at flash 0, where the player's updater stops programming. The profile's steps leave out `make_settings` for a player with no settings sector in the image |
| `MODEL_CONTAINER` | the module that reads (and for the mod tools writes) an update that is not S-record sections, one of those `firmware/containers.py` lists; the update file is then its one section (`MODEL_SECTIONS=whole`). `flat_update`: the update is the flash image itself (CDJ-850, CDJ-350). For a Linux player, the module of `linux/unpack/` that decrypts the update: `luks1_iso` (the RK3399 players), `aescbc_sector_iso` (the i.MX6 players) |
| `MODEL_BOOT_SHA256` | with `MODEL_CONTAINER=flat_update`: the SHA-256 of the stock bootloader (flash 0x0-0x40000), which the mod tools refuse to change |
| `MODEL_BUILD` | the `build.sh` emulator phases setup builds for the player: `main display dsp` for a `rig` model, `main` for a `deck` model when absent; `display` for an SH-2A MAIN, `m68k` for a ColdFire one |
| `MODEL_DISPLAY_UPD` | the update file the display board loads (a `deck` model only); the install keeps a copy as `display.upd` beside the main images |
| `MODEL_DISPLAY_FLASH` | the flash image of a display processor that runs inside the MAIN emulator, named in `MODEL_EXPECTED` and cut from the GUI section by the `srec_flat` step; the deck passes it as `CDJ_M16C_GUI` |
| `MODEL_DSP_IDLE_KNOB` | the knob that arms the machine's skip of the DSP's busy-wait loop: `CDJ_C6747_IDLE` (the CDJ-2000NXS, CDJ-900NXS and the XDJs), `CDJ_C6727_IDLE` (the CDJ-2000 and CDJ-900) or `CDJ_C6X_IDLE` (the rig's C6655). The launcher finds the loop by its code in the DSP program the installed MAIN carries (`DSP_IDLE` in `players/<model>/firmware.py`) and leaves the skip off when it is not found; `build_dsp_module.sh` generates the module against the head the profile run recorded. On a `deck` model it also marks a player with a generated DSP module |
| `MODEL_DSP_MODULE` | `yes`: the DSP of a `deck` model runs through a compiled module though there is no knob to arm, because its board finds the idle loop by itself (the 66AK2G ones). Setup builds the module as for the other players, from a play of `MODEL_LOAD_STEPS` and `MODEL_PROFILE_STEPS`; the play counts as good when sound came out of the serializer the machine's `speakers` names |
| `MODEL_DSP_MHZ` | the C6747 clock in MHz (`CDJ_C6747_MHZ`, default 300). The XDJ decks decode ~6 s of MP3 in one burst every 5.94 s; the core runs that code at about 0.45x of the steady code on this host, so at 300 MHz it falls 0.4-0.7 s behind and the sound underruns. Below ~163 MHz the burst keeps up |
| `MODEL_DSP_ISR_FAST` | `1` keeps the DSP's interrupt handlers on the core's fast store paths while the skip is armed (`C66X_IDLE_ISR_FAST`) |
| `MODEL_DSP_GEN_ARGS` | generator options that model's DSP program needs, added to the common set in `build_dsp_module.sh` |
| `MODEL_DSP_SUPPLEMENT_ARGS` | generator options for the optional second module, `m.extra.so`, that `build_dsp_module.sh` installs beside `m.so` when run with `DSP_SUPPLEMENT=1` (`scripts/build/build_dsp_supplement.sh`) |
| `MODEL_DSP_LEFTOVER_ARGS` | generator options for an `m.extra.so` that `build_dsp_module.sh` always builds for this model, from the code the training play still interpreted with `m.so` loaded |
| `MODEL_MIXER_DSP_HORIZON` | `-horizon` of the mixer DSP runner (c6747run): `off` (the runner's default), `shadow` or `on`; `CDJ_MIXER_DSP_HORIZON` overrides it |
| `MODEL_MIXER_DSP_POLL_SIGS` | the idle loops of the mixer DSP's program, space separated, each a `-pollsig` of the mixer DSP runner (c6747run): `<loop length>:<offset>=<word>,...`, the words the loop's code has at those byte offsets from its head. The runner skips the clock to the next McASP slot while the core sits in the loop with no interrupt pending |
| `MODEL_MIXER_DSP_GEN_ARGS` | the generator's complete option list for the module of an all-in-one player's mixer DSP (the `MODEL_MCU` row with a `dsp=` mark) or of a mixer (its `MODEL_DSPS` row with `pcmin=`, installed as `curated-<model>-<row name>`), which setup (`scripts/build/build_mixer_dsp_module.sh` by itself) builds from a profile of the mixer chain and installs as `curated-<model>-mixer`; a start loads it and runs the mixer's own program, and without it the stand-in mixes |
| `MODEL_MIXER_DSP_RECIPE` | the number of those options, 0 when absent: raise it when a change to them, or to the DSP core for this mixer, makes the module faster. A module of a lower number still loads; a start says so and setup builds it again |
| `MODEL_MIXER_READY` | steps put in front of `MODEL_LOAD_STEPS` with `CDJ_MIXER_DSP=1`: the wait for the screen that shows the mixer MCU has started, for a player whose keys go through it |
| `MODEL_MIXER_PLAY_STEPS` | (for a mixer with `MODEL_DSPS` the lines are the ones `launcher/mixer_play.py` describes) the play `scripts/build/build_mixer_dsp_module.sh` runs to record the mixer DSP's profile and its training counts (`launcher/mixer_play.py`): steps as `MODEL_LOAD_STEPS`, from power-on through the load to every BEAT FX type and SOUND COLOR FX on the playing deck, the latter with COLOR centred, left and right, since the module holds only code the play ran; a `runs` step after each deck's start fails the play when that deck's clock stands still |
| `MODEL_RIG_ENV` | a `rig` model: `NAME=value` words the rig exports unless the caller already set them (the knobs whose NXS2 addresses do not hold in that model's MAIN) |
| `MODEL_APP_FACE` | a model the virtual deck app can draw: the face file `players/<name>/face.json`. A model other than a `rig` one supports `app` only with a face |
| `MODEL_SUPPORTS`, `MODEL_UNSUPPORTED` | what `./start.sh` may be asked for on this player, one word each from `FEATURES` in `launcher/model.py`: `two_decks` (`CDJ_DECKS=2`), `djlink` (`CDJ_DJLINK=1`), `app` (`--app`), `web` (`--web`), `service` (`--service`), `net` (`--net`), `midi` (`CDJ_CONTROLLER`), `snapshot` (`SNAPSHOT`), `stick_image` (`MEDIA_IMG_SRC`), `stick_folder` (`MEDIA_MODE`), `prio` (`PRIO`), `headphones` (`--headphones`). Every feature is in exactly one of the two; asked for an unsupported one, start says "<feature> is not supported on the <player>" and starts without it. A Linux family's `family.conf` decides them for the family, and a profile's own lines override it feature by feature |
| `MODEL_TABLET_PEER` | `1`: the rig also starts a stand-in tablet (`scripts.net.tablet_peer`) on the Pro DJ Link segment (a player that forwards its browse keys to a tablet until one tells it not to) |
| `MODEL_IDLE_S`, `MODEL_LOAD_STEPS` | how a `deck` model reaches its snapshot points (`SNAPSHOT=idle\|loaded`): seconds from power-on to the settled screen, then the `;`-separated steps that load a track (`sendkey <key> <ms>`, `key <panel payload>`, `wait <s>`; see `scripts/run/snapshot_deck.py`). The plays `build_dsp_module.sh` profiles load their track with the same steps. A Linux player's steps are `wait <s>`, `lit <x> <y> <timeout s>` (until that pixel is bright), `colour <x> <y> <rrggbb> <timeout s>` (until it has that colour, for a screen with a light background), `drawn <x0> <y0> <x1> <y1> <timeout s>` (until a waveform fills that box, whatever its shape and colours), `text <x0> <y0> <x1> <y1> <timeout s>` (until something is written in white in that box), `click <x> <y>` (a tap on the touch screen), `ctl <line>` (a line on the panel port: `<unit> <byte> <bit> <0\|1>` or the bridge's `<tag> <field>:<val>:<op>`) and `key <qcode>` (`launcher/vm_snapshot.py`). A `lit` or `colour` pixel has to be the player's own, not the artwork, title or waveform of one track: users load theirs with these steps |
| `MODEL_IDLE_LIT` | a Linux player only: `<x> <y>` of a pixel that only the settled screen lights, for a player whose loading screen stays unchanged long enough to pass for it |
| `MODEL_PROFILE_STEPS` | steps of the same kind that a one-window player's profiling play runs as it starts playing (`scripts/run/play_deck.py`), so the DSP module also learns the code that path runs, such as MASTER TEMPO |
| `MODEL_STATE` | `experimental` (default) or `supported`: the state the README's tables give the player |
| `MODEL_LISTED` | `no` keeps a unit out of the main README and, if it is a mixer, out of setup's menu, while it is not ready for use; `hidden` keeps it out of the tables above too |
| `MODEL_SNAPSHOT_DEFAULT` | `no` when a start only uses a saved start if `SNAPSHOT=` asks for it |
| `MODEL_SNAPSHOT` | `no` when a saved point of this player would be incomplete; `SNAPSHOT=` is then refused |

A Linux player (`MODEL_PLATFORM=linux`) also reads its family's
`linux/families/<family>/family.conf`, whose `MODEL_*` fields its own profile
overrides.

| variable | meaning |
|---|---|
| `MODEL_LINUX_FAMILY` | its folder in `linux/families/`: the family's settings, stand-in table, idle frames and overlay |
| `MODEL_KEY` | `none` (default) or `byok`: the update is encrypted, and setup asks for the key file from the user's own player (`--key`). The key is read while the update is unpacked and is not copied or stored |
| `MODEL_LINUX_KERNEL` | where the vendor kernel is in the decrypted update, `<file in the image>:<file in that tar.gz>`, or `<image in the image>:<file in it>:<file in that tar.gz>` for an update that carries the player's image inside its own (the CDJ-3000), or just `<file in the image>` for a FIT image holding the kernel and its initramfs (the CDJ-1500X); the `decrypt` step takes it out and `kernel_payload` takes its initramfs and configuration from it. For the `bootlogo` step, a uImage: `<file in the image>`, whose boot logo becomes `extract/bootlogo.ppm`, shown on the screen while the guest boots |
| `MODEL_LINUX_ROOTFS` | for a player whose update holds its root file system instead of a kernel: the `rootfs` step's parts, each `<file in the image>:<directory>`, a cramfs image (`.cramfs`), a squashfs image (`.sfs`) or a tar.gz, unpacked in order into `extract/initramfs.cpio` |
| `MODEL_MODELINE` | the panel's X mode line after its name: `<dot clock MHz> <horizontal: active, sync start, sync end, total> <vertical: the same> <sync polarities>`; default the 1280x800 CVT line the RK3399 family's players share |
| `MODEL_GUEST_ARCH` | `arm64` or `arm` (32-bit, soft-float userland): the QEMU, machine, guest kernel and stand-in build the player runs on |
| `MODEL_GUEST_MEM`, `MODEL_GUEST_SMP` | the virtual machine's memory (`-m`) and CPUs (`-smp`) |
| `MODEL_PLAYER`, `MODEL_PLAYER_UNIT` | the player program in the root file system, with its arguments, and for a systemd player the unit that starts it; the overlay replaces that unit's start command |
| `MODEL_STANDINS` | the rows of the family's `standins.tbl` the stand-in serves for this player: its devices, its audio and its code patches |
| `MODEL_SCREEN` | the screen, `<width>x<height>` |
| `MODEL_BOARD_REVISION` | the `Revision` the player reads from `/proc/cpuinfo`, in which it finds its board revision |
| `MODEL_USB` | for each USB port, in the order the unit numbers them: its `/proc/udev_<name>` mailbox name and where the player expects the stick mounted. The stick image is in the first, `MEDIA_IMG_SRC2` in the second |
| `MODEL_RECORDS_TO` | the port of `MODEL_USB` whose stick the player records to. A start that keeps the sticks (`MEDIA_COPY=keep`) puts an empty one there when none is named; left out for a player that does not record |
| `MODEL_STORAGE` | the unit's own storage on the guest's first disk, `<file system> <mount point>`, kept between runs and formatted at the first boot; `ext2 /root/settings` (the settings partition) when unset, `vfat /mnt/emmc` for the DJS-1000's eMMC |
| `MODEL_DIRS` | folders the family's start script makes before the player starts, the ones the unit's own start scripts would make |
| `MODEL_FILES` | files the unit carries from the factory, each `<file in the family's overlay/>:<path>`, added to the overlay at that path |
| `MODEL_MCU` | sub-MCUs that run their own firmware, one per line: `<virtio-serial port> <file in the decrypted image> <chip> <the MCU's SPI> [marks]`. `<chip>` is a name in `launcher/mcu_chips.py` (`imxrt1050`, `imxrt1060`, which run in the player's QEMU; `sh7269` is the XDJ-XZ's mixer, a machine of the big-endian SH QEMU (`QEMU_EB_BUILD`)): it says which QEMU machine runs the image and how its pins are written, so a deck whose MCUs use a listed chip needs only these lines, and another chip is one entry there. The `mcu` step copies the files out of the update; the launcher runs each with that SPI on the port, which the stand-in row's `mcu=` opens in the guest. `CDJ_MCU=0` leaves them to the stand-in. Marks: `deck=<n>` the MCU belongs to deck n; `screen` its LCD shows on VNC in the virtual deck app (needs `deck=`); `display` it only draws its deck's jog display and gets no controls; `high=<pin>` a pin the board ties high (`gpio<bank>.<bit>`); `icount=<shift>` its time passes by the instructions it runs; `pace=<us>` (with `icount=`) it is kept level with real time in steps of that length, so the host wakes once a step instead of for each of the MCU's timer interrupts, all of which it still takes; a mixer MCU with a DSP chain (runs only with `CDJ_MIXER_DSP=1`) names its wiring with `dsp=<link kind>:<pin>` (`spi`: the DSP is an SPI slave the MCU serves and `ready=` is its ready line; `ais`: the MCU boots the DSP over SPI from the AIS in its own image; `hpi`: the DSP's host port; join kinds with `+`, as `dsp=ais:aisboot+hpi:hpi`), `ready=`, `panel=`, `request=`, `push=`, `matrix=`, `faders=serial<n>`, `panelm=<port>` (a panel controller's serial link, where the chip names its ports), `pcmin=`/`pcmout=` (the DSP's audio lanes, `mcasp.serializer.slot` comma separated) and `headphones=`/`booth=` (the lane pair of each other output, asked for only when it has a sound device; the player's `alsa` stand-in row then says `headphones=dsp`), as `launcher/mixer_dsp.py` explains. `dsprom=<spi pin>` has the machine answer on that SPI as the DSP's boot ROM, for firmware that stops without it: such an MCU also runs without `CDJ_MIXER_DSP=1`, like the deck MCUs, for the lamps it lights itself. `opt=<name>=<value>` is an option of the chip's machine. On an SH player with `MODEL_LAUNCH=deck` a row is a further microcontroller of the board, run beside it by the same QEMU program: the first column is then the board's chardev id for the link, and `wire=<the board's id>:<pin>` adds a line between the two |
| `MODEL_DECK_PANEL` | where the deck MCUs' controls frame carries each control, one line each, for the jog wheel, touch and keys the virtual deck app moves (`launcher/deck_panel.py`): `frame <size>`, `wheel <position> <period> <ns per period unit> <counts per position>`, `electrode <byte> <mask> <ADC input>`, `slider <offset> <ADC input>`, `key <byte> <mask> <GPIO pin>`; a player without it has no deck controls |
| `MODEL_EMMC_SIZE` | the unit's eMMC, `16G`: the size of the sparse image the guest formats at its first boot |

## Adding a model

An SH player:

1. Write `players/<id>/model.conf` (`mixers/<id>/` for a mixer). Pin `MODEL_EXPECTED` from a first run of
   `scripts/firmware/prepare_firmware.sh --model <id> <update> <outdir>`.
2. Add its MAIN machine under `hw/dj/boards/<board>/`, describing the board
   with a `CdjBoardDesc` (`hw/dj/common/cdj_common.h`), and give it an
   entry in `hw/dj/Kconfig` that selects `CDJ_COMMON` and the board's chips.
3. Boot it with `CDJ_MODEL=<id> scripts/run/boot_main.sh <tag>`; its log lists
   every region the firmware touches that the board does not model yet.

A Linux player on a family that already runs here needs no board code:

1. Write `players/<id>/model.conf` with `MODEL_PLATFORM=linux`, `MODEL_LAUNCH=vm`
   and its `MODEL_LINUX_FAMILY`; the family's `family.conf` supplies the guest
   settings. Pin `MODEL_EXPECTED` from a first install.
2. Pick the rows of the family's `standins.tbl` it needs (`MODEL_STANDINS`),
   adding rows, idle frames (`frames/`) or overlay files where its devices
   differ.
3. A new guest arch also needs its kernel configuration in `linux/kernel/`.

Either way, decide every feature in `MODEL_SUPPORTS` / `MODEL_UNSUPPORTED`
(the tests refuse a profile that leaves one out, and check that a supported
`app` has a face and a supported `midi` a mapping), and name the player in the
README's status table and in [Platforms](platforms.md).

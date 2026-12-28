# The Linux players

The players that run Linux boot as a QEMU `virt` machine: a kernel.org kernel
built here, the player's own root file system from its update, and a small
overlay. Their profile sets `MODEL_PLATFORM=linux` and
`MODEL_LAUNCH=vm` (see [models/README.md](../models/README.md)).

| path | what it is |
|---|---|
| `unpack/` | one module per update container (`MODEL_CONTAINER`): checks the user's key and decrypts sectors as they are read; `iso9660.py` reads the image, `kernel_payload.py` takes the initramfs and config out of the vendor kernel |
| `prepare.py` | the firmware steps `decrypt` and `kernel_payload`, as `launcher/firmware.py` runs them |
| `cpio.py`, `image.py` | the overlay, written as a newc archive from the family's `overlay.list`, and the guest initrd: the firmware's initramfs byte for byte, then the overlay |
| `kernel/` | the pinned kernel (`VERSION`), its config over defconfig (`arm64.config`) and `build_kernel.sh` |
| `standin/` | the `LD_PRELOAD` stand-in for the board devices, run in the guest: `core.c` reads `/etc/cdj-standin.tbl` and routes each call to its kind in `kinds/`. `build.sh` also builds the mods' own libraries, `mods/<mod>/<player>/preload.c`, which go in front of it while the mod is on |
| `families/<family>/` | per board: `family.conf`, the stand-in table `standins.tbl`, the sub-MCU idle frames, and the overlay |

On the user's machine, setup step 3 needs the update and the key and installs
`initramfs.cpio` and `kernel.config` into the model's extract folder. Step 2
(`./build.sh linux`, Linux hosts) builds the guest kernel and the stand-in
into `extract/linux/<arch>/`. `./start.sh` then rebuilds the overlay when the
family, the profile or the stand-in changed (no key needed) and starts QEMU.

## Adding a player

A player on a known board is a profile: its player program and unit, its
screen, its USB mailbox and the `standins.tbl` rows it uses, plus rows of its
own where its devices, audio or code patches differ. A first boot logs every
device the stand-in serves on the console (`logs/<model>.log`); a device the
player opens that has no row shows up there as an error of the player's own.
A new board is a new family folder, and a new container format one more
module in `unpack/`.

For a MIDI controller to play it, the player needs a panel row whose args
name its frame fields (the XDJ-AZ's `panel_xdjaz`), its fields as the frame
actions of `midi/cdj_actions.py` in `players/<model>/actions.py` (`ACTIONS`, and
`LAMPS` for the lamps its framelink row's `lamps=` sends back), and a mapping,
`midi/mappings/<controller>-<model>.json`, or its name in the `"models"` of one
made for several players (`<controller>-allinone.json`).

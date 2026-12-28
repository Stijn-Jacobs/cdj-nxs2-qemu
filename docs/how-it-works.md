# How it works

[Front page](../README.md) › [Documentation](README.md) › How it works

This page is about every player. Its second half takes the CDJ-2000NXS2 apart
as the worked example, and says so where it starts.

Every player here runs Pioneer's own firmware, unchanged. Nothing is patched
to make it start, and nothing from Pioneer is in this repository: setup unpacks
the update you bring. What the emulator supplies is the hardware around the
firmware, and it supplies it in three ways, depending on what a chip does.

| the chip | how it is handled | examples |
|---|---|---|
| runs firmware that computes | **emulated**: the chip's instruction set and peripherals run its own firmware | the main CPU, the DSP, a display processor, the microcontrollers that draw a jog wheel's display |
| only reports or drives the front panel | a **stand-in** that speaks the chip's wire frame: the firmware gets the frames the chip would send, and what it sends back (lamps, display text) is read from the frame | the panel microcontrollers: keys, jog, faders, touch, LEDs |
| a standard part | the matching virtual device | the USB stick, the screen and the sound of a Linux player |

The stand-in is the choice that keeps this tractable: the panel chip's own
firmware does nothing the main firmware can see except fill in a frame, so the
frame is what is modelled. The keyboard, the [virtual deck app](using-the-deck.md#virtual-deck)
and MIDI controllers all work by writing into those frames, which is why one
control path serves every player.

[Platforms](platforms.md) lists the chips of every family and the file that
models each; this page is about how the pieces fit together.

## Two ways a player runs

**SH, ColdFire and the older players** are modelled chip by chip, because
their firmware drives the hardware directly: interrupt controllers, DMA,
I²C, the USB host controller, the Ethernet MAC, the link to the display
processor, the DSP's boot path. The board models live under `hw/dj/`, shared
code in `hw/dj/common/`, and a player is a QEMU machine for its main CPU
(and, where the display or DSP is a separate chip, more cores in the same
process or a second one). Where QEMU had no core for a chip, this project
carries one: the C66x DSP (`hw/dj/c6x/`), the Blackfin BF531 (`hw/dj/bfin/`),
the M16C (`hw/dj/m16c/`) and the DSP56300 family (`hw/dj/dsp56300/`).

**Linux players** are a different shape. The player is an ordinary program on
a Linux system, so it runs in a full-system virtual machine (`launcher/vm.py`,
the guest in `linux/`): a stock kernel, the player's own root file system from
its update, virtio devices for screen, sound and USB stick, and a small
`LD_PRELOAD` stand-in (`linux/standin/`) that answers for the board devices
the program opens: panel microcontrollers, GPIO lines, the USB mount notice.
The stand-ins are rows in a table per board family
(`linux/families/<family>/standins.tbl`), so a new player on a known board
needs rows, not code. Where a sub-microcontroller does compute, such as the
jog-wheel displays of the XDJ-AZ, its own firmware runs in its own QEMU
machine and the stand-in forwards the frames to it. The
[Linux players](platforms.md#linux-players) section has the details.

## A player is data

The code is shared; a player is the files that say how to build and run it.

| file | what it holds |
|---|---|
| `models/<id>.conf` | the player's profile: its family, update file names and checksums, launch kind (`rig`, `deck` or `vm`), which features it supports, and for a Linux player its family folder, stand-in rows and sub-MCUs. The launcher and the firmware scripts read it, so they carry nothing specific to a player. Every variable is in `models/README.md`. |
| `players/<id>/screen.json` | what the player's screen looks like to the checks: its size, where the waveform, the time readout and the title, key and BPM are, and the box that shows it is ready |
| `players/<id>/media.json` | what the maker says the player reads: exFAT, which rekordbox library, and per audio format the highest sampling rate. `scripts/run/stick_check.py` names the sources |
| `players/<id>/face.json` | the drawing of the player for the virtual deck app; the CDJ-2000NXS2's is its `layout.py` and `art.py` |
| `players/<id>/effects.json` | the effects of a player with a mixer of its own, by the names on its panel, and the kind of each |
| `players/<id>/actions.py` | for a player whose panel frame is not the CDJ report: its fields as the actions MIDI controllers and the app send (`ACTIONS`). For a CDJ that reports some keys elsewhere than the NXS2: those keys (`MOVED`) |
| `players/<id>/firmware.py` | the firmware addresses and image shapes that its mods and the launcher share |
| `players/<id>/check.json` | what the [release check](#checking-every-player) does to this player |
| `mixers/<id>/` | the same files for a DJ mixer (`MODEL_KIND=mixer` in its profile): `face.json`, `actions.py`, and `mixer_panel.json`, how its panel's frames carry the controls and lamps. An all-in-one is a player |

A new player on a family that already runs is a profile and these files; only
a new board needs board code. `models/README.md` has the steps for both.

## Starting from a saved deck

Booting a deck takes minutes on the older players and longer on the NXS2; a
test or a change to the firmware's later stages should not pay that every
time. So a player starts from its saved ready screen by default:

```sh
./start.sh --model xdj1000                      # the ready screen, saved on the first start
SNAPSHOT=loaded ./start.sh --model xdj1000      # the first track loaded and playing
CDJ_COLD=1 ./start.sh --model xdj1000           # boot cold, save nothing, restore nothing
```

The first start boots as usual and saves the machine once the player's screen
shows it ready (the "ready" box of its `screen.json`; `MODEL_IDLE_S` where it
has none, with `MODEL_LOAD_STEPS` for the loaded point); every later start
restores it at once. Saves live in a `cdj-snap` folder of the temp directory,
one subfolder per combination of QEMU build, firmware, USB image, `MAIN_ARGS`
and the `CDJ_*` and `C66X_*` settings that shape the guest (sockets, ports,
logs and windows do not), so a rebuild, a new stick or a changed setting
starts a fresh save by itself, and a player's saves beyond the newest three
are removed. A start that taps or pokes the boot (`CDJ_FWTRACE`, `CDJ_MWATCH`,
`CDJ_PPOKE`, `CDJ_MPOKE`, `CDJ_PCALL`, `CDJ_PCALL2`, `CDJ_FWDUMP`) boots cold,
as it is after what the boot does.

Not every player restores by default. Two linked decks boot plain, since each
holds its own identity. The CDJ-2000NXS2 rig boots about as fast cold as it
restores, so it does not use them, the CDJ-2000's profile opts out
(`MODEL_SNAPSHOT_DEFAULT=no`), and a Linux player takes a save only when
`SNAPSHOT=idle` or `SNAPSHOT=loaded` asks for it (it needs the VM QEMU build).

A save only comes back into the machine that wrote it, so a device that gains
state needs that state in its `VMStateDescription` before saves of it restore
correctly. The USB image is not part of a save: the stick is attached as a
read-only-in-practice snapshot and comes back as the original file.

A Linux player's save holds its disks as well: the run that saves moves the
eMMC and the stick onto overlays in the save's folder before the player boots,
so a restore sees exactly the disks the state was saved with. A start without
`SNAPSHOT` that wrote to the eMMC makes the saves over it stale.

## Checking every player

`scripts/dev/test/release_check.sh` starts each listed player the way a user
does, one after the other, and writes `result.json` and a short `result.txt`
(commit, player, one cell per check, host load, fault) to a folder. It exits
nonzero when a check failed.

| check | what has to be true |
|---|---|
| start | the player's screen came up |
| load | a track was loaded and the player view is up, and the firmware logged no error for it |
| playhead | the minimap playhead moved (`scripts/run/score_playhead.py`, not the clock digits) |
| sound | the WAV the player wrote has sound; its level (RMS) and its speed, the share of the time after the first sound that carries sound, are over the player's limits |
| functions | in the same boot, the player's own controls, pressed in the order its `check.json` lists them (pause, cue, tempo slider, jog, loops, ...), each judged on the screen |
| app | in the same boot, the virtual deck app opens its window (SDL's dummy video driver) beside the deck, its face worked by the clicks, drags and keys of the player's `check.json`, each judged on the deck's screen and on what the app draws; a player with no such list gets one more start that must show every screen of the player, and the window is still up some seconds later |

```sh
bash scripts/dev/test/release_check.sh                      # every listed player set up here
bash scripts/dev/test/release_check.sh --only xdj700,cdj3000x --checks start,load,playhead,sound
bash scripts/dev/test/release_check.sh --watch origin       # check whenever a new v* tag appears
```

Each player's own firmware (and, for a Linux player, its key) must be set up
on the machine, so it runs there: a player that is not set up is skipped
(`--strict` fails it instead), and it refuses to start beside other running
QEMUs (`--allow-others`). The stick is the one setup made, or `--stick`;
the samplers (DJS-1000, TORAIZ SP-16) always get a stick the check makes, with
one tone on it. Where
a player has a saved start, the first run boots, loads a track and saves the
point, and the app start restores it. `--watch REMOTE` only polls the remote's
tags with `git ls-remote` and checks the checkout when one appears: check out
the tag first. `--jobs N` runs N players side by side, and `--mod NAME` checks
a player with that [mod](mods.md) switched on. `--cache` runs MAIN under a
[model of its caches](mods.md#caches).

`players/<id>/check.json` is what applies to one player, any of:

```json
{"checks": ["start", "load", "playhead", "sound", "functions", "app"], "track": 1, "frames": 12,
 "min_rms": 300, "min_speed": 0.6, "app_within_s": 900, "app_alive_s": 30}
```

`checks` names the checks that apply, `track` the row of the title-sorted
track list to load, `frames` how many film frames follow the load, `min_rms`
and `min_speed` the sound's limits, and `app_within_s` and `app_alive_s` how
long the app's screens may take and how long its window has to stay up. The
functions come from a `steps` list, the app's from an `app` list, `regions`
and `marker` say where on the screen they look, `counter` the region of the
readout that runs while the player plays (for a sampler, which has no
playhead, and for the CDJ-400, whose 32 playing-address bars move once in
several seconds), and `"ci": false` leaves the player out of the hosted check.
The CDJ-400 has no framebuffer: the check draws its display from the panel
frames, as the app does (`"panel"` in its `screen.json`). `launcher/release_check.py` documents every
key. A player without the file takes the defaults; a player the probe cannot
drive yet shows `n/a` for what it cannot check.

`.github/workflows/release-check.yml` runs the same check on GitHub for the
players whose update is not encrypted (the profile has a `MODEL_UPD_URL` and no
key, and the probe can drive it): each job downloads the vendor's update,
checks it against `MODEL_UPD_SHA256`, sets the player up on the commit's Linux
package from `release.yml` and a stick of synthetic tracks
(`scripts/media/make_test_stick.py`), and keeps only `result.json` and
`result.txt`. It runs on a push to `main`, when `release.yml` has attached the
packages to a release, and by hand, and has no `pull_request` trigger. The Linux players, whose updates need your own key,
are only checked locally.

## The CDJ-2000NXS2 as the worked example

A CDJ-2000NXS2 is three computers in one box, and all three run here:

- **MAIN**, a Renesas SH7724 (SH-4A): transport, file system, rekordbox
  database, Pro DJ Link, the front panel. QEMU's SH-4 with a board model
  written for this project.
- the **display processor**, a Renesas SH7269 (SH-2A): draws the 7-inch screen
  from what MAIN sends it. A second, big-endian QEMU with its own board model
  and a window on your desktop.
- the **DSP**, a TI TMS320C6655 (C66x): decodes the track, time-stretches it,
  produces the audio. A C66x core written for this project, running the
  program MAIN uploads to it at boot.

The panel microcontroller is the stand-in of the three-way split above: the
board answers MAIN with the frames the panel would send, and keys, jog, pots
and touch are written into them. The [NXS2 section of Platforms](platforms.md#sh7724-family)
names the file for each part.

```mermaid
flowchart LR
    subgraph deck1["Deck 1"]
        direction LR
        MAIN1["MAIN<br/>SH7724 (SH-4A)"] <-- "SPI link" --> GUI1["Display<br/>SH7269 (SH-2A)"]
        MAIN1 <-- "host port / McBSP" --> DSP1["DSP<br/>C66x"]
        DSP1 --> AUDIO1(["🔊 audio"])
        GUI1 --> WIN1(["🖥️ window"])
    end
    subgraph deck2["Deck 2"]
        direction LR
        MAIN2["MAIN<br/>SH7724 (SH-4A)"] <-- "SPI link" --> GUI2["Display<br/>SH7269 (SH-2A)"]
        MAIN2 <-- "host port / McBSP" --> DSP2["DSP<br/>C66x"]
    end
    MAIN1 <-- "Pro DJ Link (emulated Ethernet)" --> MAIN2
    CTRL(["🎛️ MIDI controller"]) --> BRIDGE["midi/bridge.py"] -- TCP --> RELAY["midi_relay.py"] -- "panel report" --> MAIN1
    RELAY -- "panel report" --> MAIN2
```

None of the three knows it is emulated. MAIN talks to the display processor
over the same SPI link, to the DSP over the same host port and McBSP audio bus,
and reads its front panel through the same report from the panel
microcontroller as on the real board. The models were written device by
device, from what the firmware actually touches.

**How it was done.** By reverse engineering, under QEMU, one blocked boot at a
time. The firmware update was unpacked (its container, the LZSS packing of the
MAIN and display images, the resource archives), and the boards were modelled
wherever the firmware stopped: interrupt controllers, DMA, I²C, the USB host
controller, the Ethernet MAC, the SPI link between the two processors, the
DSP's boot path and command protocol. The firmware turned out to be its own
best documentation: it logs to an internal ring, it names its tasks, its keys
and its errors, and a trace hook at any firmware address plus a memory watch
said the rest.

**The NXS2's DSP** needed the most work. There is no usable C66x emulator, so this
project has its own: a VLIW core that issues up to eight instructions a cycle,
with the SoC peripherals the program uses. Interpreted, it is far too slow for
real-time audio, so a **JIT** compiles the hot parts of the DSP program to
native code (`hw/dj/c6x/tools/`); the [DSP module](dsp-module.md) is that
code, built ahead of time. The instruction decode tables come from GNU binutils.
The same core runs the older players' C6727 and C6747 DSPs.

## A platform for modding the firmware

Running the firmware is the first step; changing what a player does is the
next, and this is built for it. The emulator makes the whole machine
observable and every part of it adjustable, without touching a real deck. The
first three rows are knobs of the SH-4 QEMU, which runs the NXS2 and the other
SH players:

| | |
|---|---|
| 🔍 **Watch it think** | `CDJ_FWLOG` prints the firmware's own internal log; `CDJ_FWTRACE=<address>,...` prints the registers each time execution passes an address; `CDJ_MWATCH=<address>` reports which instruction changed a memory word; QEMU's monitor dumps memory and the screen while it runs. |
| ✏️ **Change it while it runs** | `CDJ_MPOKE` holds memory at a value, `CDJ_PPOKE` writes one when a chosen instruction executes, and `CDJ_PCALL2` calls any firmware function from inside a running task. |
| 🕹️ **Drive it from outside** | Every front-panel key, the jog, the pots and the touch screen are one datagram away (`scripts/run/panel_key.py`, `midi/bridge.py`), so input can be scripted, remapped or generated. |
| 🔁 **Replay the DSP** | The DSP core can record its execution and replay it deterministically, so a change to the audio path can be tested against a recording. |
| 🧪 **Break the DSP** | `CDJ_C6747_STALL_MS=<n>` (`CDJ_C6727_STALL_MS` on the CDJ-2000 and CDJ-900) freezes the DSP core, its DMA and its timers once the virtual clock passes n ms, as a crashed DSP program, to see what the player's watchdog does; it is off unless set. `CDJ_C6747_SDRAM_MIB=32` or `64` sets the C6747's SDRAM size in place of the player's (the XDJ-700 has 32 MiB, the other C6747 players 64 MiB; a 32 MiB part shows twice in the DSP's address window). |

From here, new behaviour is a question of finding the right code and writing
the right change: remapping controls, adding features to the deck, studying the
Pro DJ Link protocol from a player that speaks it natively, or experimenting
with the audio chain. Keep what you derive from the firmware on your own
machine: the update file, and anything built from it, is Pioneer's. The
[mods](mods.md) are changes of this kind, patched into the display and MAIN
firmware.

### Booting from the flash

```sh
MAIN_BOOT=flash ./start.sh
```

By default MAIN starts with its firmware already unpacked into memory
(`extract/main_unpacked.bin`), past the point where the player's own
bootloader hands over. With `MAIN_BOOT=flash` it starts the way the real unit
does: from the reset vector, in Pioneer's bootloader. The firmware update's
MAIN section carries that bootloader, an emergency updater and the packed MAIN
image, at the flash addresses the player's own updater writes them to, and
`./setup.sh --firmware` lays them into `extract/flash.bin` the same way. The
bootloader sets up the clocks and memory, checks the image's checksum, unpacks
it and starts it; a damaged image starts the emergency updater instead, as on
the real player. It adds about two seconds to MAIN's start.

A `flash.bin` made by an older setup holds no bootloader; MAIN then refuses to
start and says so. Run `./setup.sh --firmware <C2KNXS2.UPD>` again to rebuild it.

## Repository layout

| path | what it is |
|---|---|
| `setup.sh`, `start.sh` | the guided setup and the everyday start |
| `launcher/` | what `setup.sh`, `start.sh` and the scripts in `scripts/run/` do (`python -m launcher`), and what the portable program runs: `rig.py`, `deck.py` and `vm.py` start the three launch kinds, `snapshot.py` and `vm_snapshot.py` keep the saved starts, `release_check.py` the check |
| `packaging/` | the portable program: `package.py` builds it for this OS, `release.sh` builds everything and then packages; a GitHub release runs that for Windows, macOS and Linux |
| `build.sh` | the build step underneath setup (`./build.sh main`, `display`, …) |
| `models/` | one profile per player and mixer, read by the firmware and launch scripts (see `models/README.md`) |
| `players/` | a folder per player with what is that player's own (see [A player is data](#a-player-is-data)) |
| `mixers/` | the same for the DJ mixers; `launcher/units.py` says which folder a unit's files are in |
| `hw/dj/` | the board sources, one folder per family under `boards/` ([Platforms](platforms.md) says which); `common/` is what every board shares, `c6x/` the C66x DSP core, its SoC peripherals and the JIT generator (`tools/`), `c67x/` the older players' C6747 and C6727 around that core, `dsp56300/` the DSP56371 of the CDJ-850, CDJ-350 and CDJ-400. `bfin/` (Blackfin), `m16c/`, `sh7269/` and `imxrt/` (i.MX RT) are the display and jog processors; `am335x/`, `k2g/` (66AK2G) and `78k0r/` are chips of DJ mixers |
| `linux/` | the Linux players: the guest kernel build, the unpackers for the updates, the `LD_PRELOAD` stand-in and one folder per board family ([overview](../linux/README.md)) |
| `mods/` | the [mods](mods.md), one folder each |
| `modtools/` | the tools that patch them into the display, MAIN and DSP firmware ([which does what](mods.md#the-tools)) |
| `patches/` | the changes to QEMU 11.1.2 itself |
| `scripts/build/` | the QEMU builds (Linux, macOS and MSYS2), the board installer and the DSP module build |
| `scripts/firmware/` | unpacking and verifying the update file |
| `scripts/media/` | the USB stick image builder; `collection_xml.py` and `bpm_estimate.py` turn a plain folder of music into the XML [baken](https://github.com/M-Igashi/baken) reads for the other USB step; `make_test_stick.py` builds a stick of synthetic test tracks whose grid, key and cues are known exactly |
| `scripts/run/` | the run chain behind the launchers, the panel and monitor sockets, the controller relay and the run reports |
| `scripts/net/` | the Pro DJ Link segment: DHCP server, capture, capture scorer, `tempo_master.py` (a tempo master player the decks can sync to), `on_air_mixer.py` (a mixer that tells the decks which channels are on air), and `tap_setup.ps1` for the [TAP adapter](pro-dj-link.md#rekordbox-ableton) |
| `scripts/dev/ghidra/` | Ghidra annotations of the CDJ-850, CDJ-350 and CDJ-400 firmware and the script that applies them to your own imports ([guide](../scripts/dev/ghidra/README.md)) |
| `scripts/dev/debug/` | the display processor's debugging aids: `bfin_trace.py` reads `CDJ_BF531_TRACE` tracepoint files, `gui_dump.py` dumps a GUI runtime's state over the `CDJ_BF531_GDB` debugger. `usb_trace.py` names the files a player read from its stick, from a `CDJ_USB_TRACE` log (the SH players); `usbip_fakehost.py` plays the USB/IP host against `usbip_server.py` |
| `midi/` | the MIDI controller bridge, controller profiles, mappings and the learn tool |
| `app/` | the [virtual deck app](using-the-deck.md#virtual-deck): the drawn player around the emulated screen |
| `tests/` | the offline unit tests (`python -m pytest tests -n auto`, no firmware needed) |
| `scripts/dev/test/` | the checks that need a set-up player; `release_check.sh` checks every player (see [Checking every player](#checking-every-player)) |
| `docs/` | these pages; `docs/img/` holds their screenshots and the README's |

The board sources are copied into the QEMU tree on every build; edit them here,
never in `qemu-src/`.

# Platforms

[Front page](../README.md) › [Documentation](README.md) › Platforms

Pioneer built its players in families: one main board, reused across several
players with a different panel, screen or DSP around it. The emulator follows
the same lines. A family shares a board model under `hw/dj/boards/`, and a
player inside it is mostly a [model profile](../models/README.md) with its own
firmware numbers.

| family | main CPU | players | launch |
|---|---|---|---|
| [SH7724](#sh7724-family) | Renesas SH7724 (SH-4A) | CDJ-2000NXS2; XDJ-1000MK2, XDJ-700, XDJ-1000, CDJ-900NXS | `rig` (NXS2), `deck` |
| [SH7763](#sh7763-family) | Renesas SH7763 / SH7764 (SH-4A) | CDJ-2000NXS, CDJ-2000, CDJ-900 | `deck` |
| [SH7263](#sh7263-family) | Renesas SH7263 (SH-2A) | CDJ-850, CDJ-350 | `deck` |
| [MCF5249](#mcf5249-family) | Freescale ColdFire MCF5249 (m68k) | CDJ-400 | `deck` |
| [RK3399](#rk3399-family) | Rockchip RK3399 (arm64), Linux 4.4 | XDJ-AZ, CDJ-3000X, CDJ-3000, OPUS-QUAD; CDJ-1500X, OMNIS-DUO, both on an RK3566 | `vm` |
| [AM335x](#am335x-family) | TI AM335x (Cortex-A8) | DJM-900NXS2  | `deck` |
| [SH7269](#sh7269-family) | Renesas SH7269 (SH-2A), two of them | DJM-750MK2, DJM-450 (mixers; not listed yet) | `deck` |
| [i.MX6](#imx6-family) | NXP i.MX6 (32-bit ARM), Linux 3.0.35 | XDJ-RX, XDJ-RX2, XDJ-RR, XDJ-RX3, XDJ-XZ, DJS-1000, TORAIZ SP-16 | `vm` |

How far each player runs is in the [status table](../README.md#supported-players).

## What every SH player shares

All the SH players run Pioneer's firmware on the NORTi real-time OS (an ITRON
kernel), and MAIN does the same job on each: transport, file system, the
rekordbox database, Pro DJ Link and the front panel. What the emulator shares
between them:

| path | what it is |
|---|---|
| `hw/dj/common/` | the boot (DRAM, NOR flash, image, reset vector), the SH-4 interrupt controller, timers and DMAC, the board descriptor every machine fills in (`cdj_common.h`), the front-panel link and touch, the ATA and USB controllers (R8A66597 host and function), the Ethernet MAC behind Pro DJ Link, the authentication chip, host audio |
| `hw/dj/c6x/` | the C66x DSP core and its JIT. It runs the NXS2's C6655 and, since their instruction sets are subsets of the C66x's, the C6727 and C6747 of the older players |
| `hw/dj/c67x/` | the C6747 and C6727 around that core, as the older decks' MAIN starts them: host port, EDMA3 or dMAX, sound out |
| `hw/dj/dsp56300/` | the DSP56300 core with its x86_64 JIT, the DSP56371 of the CDJ-850, CDJ-350 and CDJ-400 |
| `hw/dj/bfin/` | the Blackfin BF531 core, the display processor of the CDJ-2000 and CDJ-2000NXS |
| `hw/dj/m16c/` | the M16C/63 core, the display micro of the CDJ-900 |
| `patches/` | the changes to QEMU itself, among them an SH-2A CPU for the big-endian build |

Two QEMU binaries come out of one build: `qemu-system-sh4` for the
little-endian SH-4A boards and `qemu-system-sh4eb` for the big-endian SH-2A
ones (the NXS2's display processor, and MAIN on the CDJ-850 and CDJ-350).

The front-panel microcontrollers are modelled by their link, not by running
their firmware: the board answers MAIN with the frames the panel would send,
and the keyboard, the virtual deck app and MIDI controllers write into those
frames.

A profile's `MODEL_LAUNCH` says how a player starts:

- **`rig`**: the CDJ-2000NXS2's two emulators, MAIN with its DSP in one QEMU and
  the display board in a second, started by `rig.py`.
- **`deck`**: one QEMU for the whole player, started by `deck.py`. MAIN draws its
  own screen, runs its display processor inside the same process, or (on the
  CDJ-850 and CDJ-350) sends the panel the text the board then draws.
- **`vm`**: a Linux player as a full-system virtual machine, started by
  `vm.py`; see [Linux players](#linux-players).

<a id="sh7724-family"></a>

## SH7724 family

The newest SH platform, and the most complete one. Two boards share the SoC:
the CDJ-2000NXS2's, which hands drawing to a separate display processor, and
the XDJ board, where MAIN draws the screen itself.

**CDJ-2000NXS2**

| part | job | here |
|---|---|---|
| Renesas SH7724 (SH-4A) | MAIN | machine `cdj2000nxs2`, `hw/dj/boards/nxs2/` |
| Renesas SH7269 (SH-2A) | display processor: draws the 7-inch screen from what MAIN sends it over an SPI link | machine `sh7269gui` in a second, big-endian QEMU, `hw/dj/boards/nxs2/sh7269gui.c` |
| TI TMS320C6655 (C66x) | DSP: decodes the track, time-stretches it, produces the audio | `hw/dj/c6x/`, wired to MAIN by `boards/nxs2/dsp_c6x.c`, running the program MAIN uploads at boot |
| panel microcontroller | keys, jog, touch, LEDs, on SCIF2 | `boards/nxs2/panel.c` over `common/cdj_pnl_link.c` |

**XDJ-1000MK2, XDJ-700, XDJ-1000, CDJ-900NXS**

| part | job | here |
|---|---|---|
| Renesas SH7724 (SH-4A) | MAIN, and the screen: it draws into the SoC's LCD controller | machines `xdj1000mk2`, `xdj700`, `xdj1000`, `cdj900nxs`, `hw/dj/boards/xdj1000/`, which reuses the NXS2 board's SoC models |
| C674x-class DSP (C6747; a D810K013 part on the XDJ-1000MK2) | the audio, booted and fed by MAIN through its host port | `c67x/dsp_c6747.c` on the C66x core |
| panel microcontroller | keys, jog and the resistive touch screen on the XDJs | `boards/xdj1000/board.c` over `common/cdj_pnl_link.c` |

The update is one file of S-record sections. MAIN runs in place from flash at
0x08000000; on the NXS2 the update also carries the display processor's image
and its resource and artwork archives. The NXS2 is the one `rig` player and the
only SH player with MIDI controllers, [HID mode](hid-mode.md) and most of the
[mods](mods.md); the four XDJ-board players run as `deck` with a
[DSP module](dsp-module.md) generated for their own DSP program.

<a id="sh7763-family"></a>

## SH7763 family

The 2009-2012 platform: an SH-4A MAIN with its peripherals at `0xFFxxxxxx`
rather than the SH7724's layout. The bootloader unpacks MAIN into DRAM at
0x04000000. The CDJ-2000NXS is the CDJ-2000 with twice the DRAM, so one board
file serves both, and the CDJ-900 is the CDJ-2000's MAIN board with a smaller
display micro. Its service manual names its CPU an SH7764 (R5S77641), a sister
part of the SH7763; its firmware uses the CDJ-2000's memory map and peripheral
addresses unchanged.

| part | job | here |
|---|---|---|
| Renesas SH7763 (CDJ-2000, CDJ-2000NXS) or SH7764 (CDJ-900), SH-4A | MAIN | machines `cdj2000`, `cdj2000nxs` in `hw/dj/boards/cdj2000/`; `cdj900` in `hw/dj/boards/cdj900/` on the same board code |
| Analog Devices Blackfin BF531 (CDJ-2000, CDJ-2000NXS) | display processor, running its own program (ThreadX) from the update's GUI section | `hw/dj/bfin/` core, `boards/cdj2000/display_bf531.c`, inside the MAIN process |
| Renesas M16C/63 (CDJ-900) | display micro, sharing MAIN's panel serial link | `hw/dj/m16c/` core, `boards/cdj900/display_m16c.c`, inside the MAIN process |
| TI C6727 (CDJ-2000, CDJ-900) or C6747 (CDJ-2000NXS) | DSP, booted by MAIN through its host port | `c67x/dsp_c6727.c`, `dsp_c6747.c` on the C66x core |
| panel microcontroller (an M16C) | keys, jog, LEDs | `boards/cdj2000/panel.c` over `common/cdj_pnl_link.c` |

The CDJ-2000 and CDJ-900 updates come as four files, one per section (GUI,
DRIV, MAIN, PANL); the CDJ-2000NXS's is one file with the same sections. The
CDJ-900's C6727 runs the CDJ-2000's DSP program byte for byte, so the two share
their DSP settings. Each player runs as `deck`, with a generated
[DSP module](dsp-module.md).

<a id="sh7263-family"></a>

## SH7263 family

A simpler, older design: a big-endian SH-2A MAIN with no display processor at
all. The panel CPU drives the fluorescent text displays, so the screen is
whatever MAIN tells the panel to show.

| part | job | here |
|---|---|---|
| Renesas SH7263 (SH-2A, big-endian) | MAIN, booting through Pioneer's own bootloader in the NOR flash | machines `cdj850`, `cdj350` on `qemu-system-sh4eb`; `hw/dj/boards/cdj850/`, its device models in `xc/` |
| Freescale DSP56371 | audio DSP, fed PCM over SSI | the core in `hw/dj/dsp56300/dsp56300*.c` (shared with the CDJ-400; an x86_64 JIT in `dsp56300_jit_x64.h`), `boards/cdj850/dsp56371.c` |
| panel CPU (IC1007 on the CDJ-850, IC501 on the CDJ-350) | keys, jog, faders, the DATA and JOG fluorescent displays | `boards/cdj850/xc/panel_peer.c`; the CDJ-350's own in `hw/dj/boards/cdj350/panel.c` |

The update is the flash image itself, not S-record sections: setup lays it
into a 4 MB flash image and the machine boots from the reset vector, as the
real unit does. The CDJ-350 is the CDJ-850's MAIN board with its own panel CPU,
so its machine is the same board with the CDJ-350's panel. Neither player has
Pro DJ Link. Setup builds only the big-endian emulator for them; the DSP56371
runs inside the machine and needs no DSP module.

<a id="mcf5249-family"></a>

## MCF5249 family

The CDJ-400 is not an SH player. Its MAIN is a Freescale ColdFire MCF5249
running Express Logic's ThreadX, with the CDJ-850's DSP56371 beside it and a
Spartan-3 FPGA between MAIN, the panel and the DSP's audio input. Like the
SH7263 players it has no display processor: the panel CPU drives the
fluorescent display from the 114-byte frame MAIN sends it.

| part | job | here |
|---|---|---|
| Freescale MCF5249 (ColdFire V2) | MAIN, booting from its 2 MB NOR flash | machine `cdj400` on `qemu-system-m68k` (`./build.sh m68k`), the `m5249` CPU in `patches/`; `hw/dj/boards/cdj400/mcf5249.c` |
| Freescale DSP56371 | audio DSP, booted and commanded over SHI from MAIN's QSPI | the shared core in `hw/dj/dsp56300/dsp56300*.c`, with an x86_64 JIT (`dsp56300_jit_x64.h`); the CDJ-400's wiring in `boards/cdj400/dsp_shi.c` |
| Xilinx XC3S50 FPGA | the panel link and the 44.1 kHz audio FIFO into the DSP | `boards/cdj400/fpga.c` |
| TransDimension TD242LP | USB OTG: the USB-A stick (host) and the rear USB-B port (device) | `boards/cdj400/td242lp.c`, the device side through `hw/dj/common/usbf_host.c` |
| panel CPU (IC1100) | keys, jog, tempo slider, the VFD and the lamps | the FPGA's panel link; the app draws the VFD from the frame (`players/cdj400/vfd.py`) |

The update (`CDJ400.HEX`) is Intel HEX for the flash. Setup turns it into the
flash image, and the machine boots from the flash's reset vector, as the real
unit does. The board is built into its own `qemu-system-m68k` tree, beside the
SH emulators' (`QEMU_M68K_BUILD`, by default `<QEMU_BUILD>-m68k`). The player
has no Pro DJ Link and no disc drive here: it plays from the USB stick. More
detail is in the [board's own notes](../hw/dj/boards/cdj400/README.md).

<a id="am335x-family"></a>

## AM335x family

The DJM-900NXS2 is a mixer. Its main CPU is a TI AM335x (Cortex-A8) running a
bare-metal NORTi application from an 8 MB NOR flash, and it boots two TI
C674x DSPs from the update over SPI with the AIS loader.

| part | job | here |
|---|---|---|
| TI AM335x | main CPU | machine `cdj-djm900nxs2` on `qemu-system-aarch64` (`./build.sh vm`), `hw/dj/boards/djm900nxs2/`, the chip in `hw/dj/am335x/` |
| two TI C674x DSPs | the mixing and the second (sub) DSP | one `c6747run` each, started from the profile's `MODEL_DSPS` rows |
| panel MCU and fader board | knobs, keys, faders and lamps | `launcher/mixer_panel.py`, from `players/djm900nxs2/mixer_panel.json`; with `--app` the drawn mixer moves them, through `launcher/mixer_relay.py` |

The update is scrambled with a repeating XOR; setup unscrambles it and carves
its sections. The main starts the first DSP over SPI and then trades a
block with it over its host port each millisecond: the controls one way, the
levels the other.

It is experimental. `./start.sh --model djm900nxs2` opens the drawn mixer: its
controls go to the firmware, and its lamps, level meters and BEAT FX display
show what the firmware sends. It makes no sound: no music can go in and none comes
out. On [Pro DJ Link](pro-dj-link.md) it tells the players which channels are
on air.

<a id="sh7269-family"></a>

## SH7269 family

The DJM-750MK2 and DJM-450 are mixers with two SH7269s, big-endian SH-2A, each
running a NORTi program from one 2 MB serial flash. The chip and its machine
are the XDJ-XZ mixer's.

| part | does | here |
|---|---|---|
| SH7269 "SH0" | panel, screen, effects; boots the DSP | machine `sh7269mixer` on `qemu-system-sh4eb` (`./build.sh display`), `hw/dj/boards/xdjxz/mixer.c` |
| SH7269 "SH1" | the USB sound device | the same machine in a second QEMU, a row of `MODEL_MCU` |
| TI C6747 type | the mix | `c6747run`, loaded by SH0 over its host port |
| M16C | the panel | `launcher/mixer_panel.py`, from `players/<id>/mixer_panel.json`: its frames, the controls not mapped yet |

Both chips run the flash's loader; pin PG0 tells it which program to take. The
wires between the two QEMUs are sockets: SCIF7 to SCIF7, and PJ27 of each to
PC5 (IRQ0) of the other. SH0 finishes its start only with all three others
running: the DSP's word, a panel frame and SH1's answer. `models/djm750mk2.conf` lays out the flash.

<a id="66ak2g-family"></a>

## 66AK2G family

The DJM-V5 is a mixer around one chip, a TI 66AK2G: a Cortex-A15 that runs a
bare-metal NORTi application and a C66x DSP beside it. It starts from an 8 MB
serial flash: the boot ROM loads a loader, which sets up the clocks and the
DDR, unpacks the application and starts it.

| part | job | here |
|---|---|---|
| Cortex-A15 | main CPU | machine `cdj-k2g` on `qemu-system-aarch64` (`./build.sh vm`), `hw/dj/k2g/` |
| C66x | the mixing | not started yet |
| panel MCU | knobs, keys, faders and lamps | not there; the application goes on without it after half a minute |

The machine is the chip; what belongs to a board (where the update lies in
the flash, which inputs are high) comes from the profile. This is a bring-up:
the player is not listed, and setup does not open its update yet.

<a id="linux-players"></a>

## Linux players

Pioneer's newer players run Linux on ARM. They set up and start like the SH
players ([Setup](setup.md#linux-players)); this section says how they run.

The SH players need a model of every chip, because their firmware drives the
hardware directly. A Linux player is different: its player is an ordinary
program on a Linux system, so most of the board can be replaced with standard
virtual hardware:

- **Full-system virtual machine.** A stock QEMU `virt` machine
  (`qemu-system-aarch64` for arm64 players, `qemu-system-arm` for 32-bit ARM),
  built from the same QEMU source as the SH emulators, on Windows, macOS and
  Linux alike. An arm64 player runs on the host CPU where the host is arm64
  (HVF on Apple silicon, KVM on arm64 Linux); the CPU is emulated everywhere
  else, and always for the 32-bit i.MX6 players, macOS on Apple silicon
  included.
  With an emulated CPU the OMNIS-DUO, TORAIZ SP-16, XDJ-RR, XDJ-RX2 and
  XDJ-RX fall behind when the computer is busy with other work.
- **A stock kernel.** A pinned kernel.org LTS kernel, built by setup from a
  config kept in this repository, in place of Pioneer's (the packaged program
  brings it prebuilt, with its configuration and the address of its source).
- **The player's own root file system, unchanged**, unpacked by setup from your
  update file, plus a small overlay written by setup: the screen and audio
  configuration, and a stand-in for the board devices the player opens (the
  panel microcontrollers, GPIO lines, the USB mount notice). The stand-ins are
  a table per family, so a new player on a known board is one more profile.
- **Virtual hardware** for the rest: virtio for the screen, sound and the USB
  stick image. With `--net` the player also gets virtio-net behind QEMU's NAT, for its online features;
  with Pro DJ Link (`CDJ_DJLINK=1`), virtio-net on the [link's segment](pro-dj-link.md) instead.
- **Bring your own key.** These updates are encrypted. `--key` takes your own
  key file; setup uses it only while unpacking, and never stores or copies it.
  As with the SH players, nothing from Pioneer is in this repository.

A Linux profile sets `MODEL_LAUNCH=vm`, and `start.sh`, `setup.sh` and the
USB stick builder stay the same.

<a id="rk3399-family"></a>

### RK3399 family

| part | job |
|---|---|
| Rockchip RK3399 (arm64), Linux 4.4 | everything: the player is one program that draws the screen with X11 and decodes audio in software, with no separate DSP |
| NXP i.MX RT (Cortex-M7) microcontrollers on SPI | on the XDJ-AZ, four of them, for the deck and mixer sections; the player exchanges fixed-size frames with each |

The XDJ-AZ's two deck microcontrollers run their own firmware, which setup
takes from the same update. They read the jog wheel and the tempo slider and
draw the display in the jog wheel. Each needs about one processor core of your
computer; on a slow one, `CDJ_MCU=0 ./start.sh --model xdjaz` starts without
them, and the emulator then answers in their place. With four processor threads
or fewer the player takes about twice as long to start with them. The
OPUS-QUAD's two deck sections run the same microcontroller with its own
firmware, the left one for decks 1 and 3, the right one for decks 2 and 4. Each
also draws the small display above its jog wheel; with `CDJ_MCU=0` these stay
dark.

The mixer of the XDJ-AZ, the XDJ-XZ and the OPUS-QUAD runs too: its own
microcontroller and the program of its sound processor, from the same update,
mix the decks as on the unit. Setup builds a module for that program from your
firmware, as it does for the [decks' DSPs](dsp-module.md), and a start uses it
once it is there. Without it the player starts all the same, with a simple mix
the emulator makes, and says so; `CDJ_MIXER_DSP=0` asks for that mix.

The XDJ-AZ is the first Linux player. Its whole system, root file system
included, is an initramfs inside the kernel image of the update. The CDJ-3000X
and the OPUS-QUAD are built the same way.

The CDJ-3000's update carries two systems, one for its first boards (Renesas
R-Car M3-W) and one for the later ones (RK3399); the emulator runs the second.
The CDJ-1500X has a Rockchip RK3566 and Linux 4.19, but the same root file
system and devices as the CDJ-3000X, so it runs in this family.

The OMNIS-DUO is a two-deck all-in-one on the same RK3566 system. One
sub-microcontroller reports both decks, the mixer and the battery, and the
player mixes in software.

<a id="imx6-family"></a>

### i.MX6 family

| part | job |
|---|---|
| NXP i.MX6 (32-bit ARM, soft-float userland), Linux 3.0.35 | the player: one program that draws the screen with DirectFB on the framebuffer and plays audio through ALSA |
| further chips per player | the XDJ-XZ, for example, also has three SH7269 processors and a D810K013 DSP behind serial links; the player exchanges fixed-size frames with each |

Unlike the RK3399 players, the root file system is not inside the kernel
image: setup unpacks it from the update's cramfs image and tarballs
(`MODEL_LINUX_ROOTFS`). The firmware's own busybox init starts the player. The
player chooses its sound card and controls by the board revision in
`/proc/cpuinfo`, which each profile sets (`MODEL_BOARD_REVISION`). DirectFB
draws in 16-bit colour, which the virtual screen cannot show, so a stand-in
gives the player a framebuffer of its own and copies it to the screen.

The XDJ-XZ mixes on its DSP; the XDJ-RX3, XDJ-RX2, XDJ-RR and XDJ-RX mix in
software from the faders and knobs their panel processors report, so their
stand-in panel frames hold the channel faders and master up and the knobs at
their centres (`linux/families/imx6-pdj/frames/`).

The DJS-1000 and the TORAIZ SP-16 are samplers on the same family. The SP-16
draws through X instead of DirectFB. Its LOW PASS CUTOFF and RESONANCE knobs do
nothing here: on the unit they work on an analogue circuit after the player's
own sound.

The XDJ-RX3's and XDJ-XZ's jog displays have a microcontroller each (an i.MX
RT1050), and these run their own firmware, from the same update, to draw the
ring, the playhead and the track's artwork. On the XDJ-XZ they also read the
jog wheel, its touch, CUE and PLAY/PAUSE. Each takes up to one processor core;
`CDJ_MCU=0` starts without them, and the emulator draws the displays in their
place.

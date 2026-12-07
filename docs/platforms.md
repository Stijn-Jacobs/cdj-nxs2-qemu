# Platforms

Pioneer built its players in families: one main board, reused across several
players with a different panel, screen or DSP around it. The emulator follows
the same lines. A family shares a board model under `hw/cdj/boards/`, and a
player inside it is mostly a [model profile](../models/README.md) with its own
firmware numbers.

| family | main CPU | players | launch | state |
|---|---|---|---|---|
| [SH7724](#sh7724-family) | Renesas SH7724 (SH-4A) | CDJ-2000NXS2; XDJ-1000MK2, XDJ-700, XDJ-1000, CDJ-900NXS | `rig` (NXS2), `deck` | fully supported (NXS2), supported |
| [SH7763](#sh7763-family) | Renesas SH7763 / SH7764 (SH-4A) | CDJ-2000NXS, CDJ-2000, CDJ-900 | `deck` | supported, CDJ-900 experimental |
| [SH7263](#sh7263-family) | Renesas SH7263 (SH-2A) | CDJ-850, CDJ-350 | `deck` | experimental |
| [RK3399](#rk3399-family) | Rockchip RK3399 (arm64), Linux 4.4 | XDJ-AZ, CDJ-3000X, probably OPUS-QUAD | `vm` | experimental |
| [i.MX6](#imx6-family) | NXP i.MX6 (32-bit ARM), Linux 3.0.35 | XDJ-RX, XDJ-RX2, XDJ-RR, XDJ-RX3, XDJ-XZ, DJS-1000 | `vm` | experimental |

"Fully supported", "supported" and "experimental" mean what they mean in the
[status table](../README.md#supported-players): a supported player plays in real
time with sound and its transport, tempo and jog work; an experimental one plays
but has gaps.

## What every SH player shares

All the SH players run Pioneer's firmware on the NORTi real-time OS (an ITRON
kernel), and MAIN does the same job on each: transport, file system, the
rekordbox database, Pro DJ Link and the front panel. What the emulator shares
between them:

| path | what it is |
|---|---|
| `hw/cdj/common/` | the boot (DRAM, NOR flash, image, reset vector), the SH-4 interrupt controller, timers and DMAC, the board descriptor every machine fills in (`cdj_common.h`), the front-panel link and touch, the ATA and USB controllers (R8A66597 host and function), the Ethernet MAC behind Pro DJ Link, the authentication chip, host audio |
| `hw/cdj/c6x/` | the C66x DSP core and its JIT. It runs the NXS2's C6655 and, since their instruction sets are subsets of the C66x's, the C6727 and C6747 of the older players |
| `hw/cdj/bfin/` | the Blackfin BF531 core, the display processor of the CDJ-2000 and CDJ-2000NXS |
| `hw/cdj/m16c/` | the M16C/63 core, the display micro of the CDJ-900 |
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
| Renesas SH7724 (SH-4A) | MAIN | machine `cdj2000nxs2`, `hw/cdj/boards/nxs2/` |
| Renesas SH7269 (SH-2A) | display processor: draws the 7-inch screen from what MAIN sends it over an SPI link | machine `sh7269gui` in a second, big-endian QEMU, `hw/cdj/boards/nxs2/sh7269gui.c` |
| TI TMS320C6655 (C66x) | DSP: decodes the track, time-stretches it, produces the audio | `hw/cdj/c6x/`, wired to MAIN by `boards/nxs2/dsp_c6x.c`, running the program MAIN uploads at boot |
| panel microcontroller | keys, jog, touch, LEDs, on SCIF2 | `boards/nxs2/panel.c` over `common/cdj_pnl_link.c` |

**XDJ-1000MK2, XDJ-700, XDJ-1000, CDJ-900NXS**

| part | job | here |
|---|---|---|
| Renesas SH7724 (SH-4A) | MAIN, and the screen: it draws into the SoC's LCD controller | machines `xdj1000mk2`, `xdj700`, `xdj1000`, `cdj900nxs`, `hw/cdj/boards/xdj1000/`, which reuses the NXS2 board's SoC models |
| C674x-class DSP (C6747; a D810K013 part on the XDJ-1000MK2) | the audio, booted and fed by MAIN through its host port | `boards/cdj2000/dsp_c6747.c` on the C66x core |
| panel microcontroller | keys, jog and the resistive touch screen on the XDJs | `boards/xdj1000/board.c` over `common/cdj_pnl_link.c` |

| player | profile | firmware | state |
|---|---|---|---|
| CDJ-2000NXS2 | `cdj2000nxs2` | 1.87 | fully supported, the default |
| XDJ-1000MK2 | `xdj1000mk2` | 1.45 | supported |
| XDJ-700 | `xdj700` | 1.15 | supported |
| XDJ-1000 | `xdj1000` | 1.13 | supported |
| CDJ-900NXS | `cdj900nxs` | 1.31 | supported |

The update is one file of S-record sections. MAIN runs in place from flash at
0x08000000; on the NXS2 the update also carries the display processor's image
and its resource and artwork archives. The NXS2 is the one `rig` player and the
only one with MIDI controllers, [HID mode](hid-mode.md) and most of the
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
| Renesas SH7763 (CDJ-2000, CDJ-2000NXS) or SH7764 (CDJ-900), SH-4A | MAIN | machines `cdj2000`, `cdj2000nxs` in `hw/cdj/boards/cdj2000/`; `cdj900` in `hw/cdj/boards/cdj900/` on the same board code |
| Analog Devices Blackfin BF531 (CDJ-2000, CDJ-2000NXS) | display processor, running its own program (ThreadX) from the update's GUI section | `hw/cdj/bfin/` core, `boards/cdj2000/display_bf531.c`, inside the MAIN process |
| Renesas M16C/63 (CDJ-900) | display micro, sharing MAIN's panel serial link | `hw/cdj/m16c/` core, `boards/cdj900/display_m16c.c`, inside the MAIN process |
| TI C6727 (CDJ-2000, CDJ-900) or C6747 (CDJ-2000NXS) | DSP, booted by MAIN through its host port | `boards/cdj2000/dsp_c6727.c`, `dsp_c6747.c` on the C66x core |
| panel microcontroller (an M16C) | keys, jog, LEDs | `boards/cdj2000/panel.c` over `common/cdj_pnl_link.c` |

| player | profile | firmware | state |
|---|---|---|---|
| CDJ-2000NXS | `cdj2000nxs` | 1.44 | supported |
| CDJ-900 | `cdj900` | 4.32 | experimental |
| CDJ-2000 | `cdj2000` | 4.33 | supported |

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
| Renesas SH7263 (SH-2A, big-endian) | MAIN, booting through Pioneer's own bootloader in the NOR flash | machines `cdj850`, `cdj350` on `qemu-system-sh4eb`; `hw/cdj/boards/cdj850/`, its device models in `xc/` |
| Freescale DSP56371 | audio DSP, fed PCM over SSI | `boards/cdj850/dsp56300.c`, `dsp56371.c` |
| panel CPU (IC1007 on the CDJ-850, IC501 on the CDJ-350) | keys, jog, faders, the DATA and JOG fluorescent displays | `boards/cdj850/xc/panel_peer.c`; the CDJ-350's own in `hw/cdj/boards/cdj350/panel.c` |

| player | profile | firmware | state |
|---|---|---|---|
| CDJ-350 | `cdj350` | 1.14 | experimental |
| CDJ-850 | `cdj850` | 1.13 | experimental |

The update is the flash image itself, not S-record sections: setup lays it
into a 4 MB flash image and the machine boots from the reset vector, as the
real unit does. The CDJ-350 is the CDJ-850's MAIN board with its own panel CPU,
so its machine is the same board with the CDJ-350's panel. Neither player has
Pro DJ Link. Setup builds only the big-endian emulator for them; the DSP56371
runs inside the machine and needs no DSP module.

<a id="linux-players"></a>

## Linux players

Pioneer's newer players run Linux on ARM. Six of them run here, all
experimental: they set up and start like the SH players
([Setup](setup.md#linux-players)), and each plays a track from the USB stick
in real time with sound. What they do not do yet: Pro DJ Link (the virtual
machine's only network card is `--net`'s NAT to the internet, on the RK3399
players), two players at once, the web deck, SERVICE MODE, a saved start, and
touch on the i.MX6 players. `./start.sh` says so when it is asked for one of
these and starts without it. This section says how they
run and where each one stands; it is not a schedule.

The SH players need a model of every chip, because their firmware drives the
hardware directly. A Linux player is different: its player is an ordinary
program on a Linux system, so most of the board can be replaced with standard
virtual hardware. The plan:

- **Full-system virtual machine.** A stock QEMU `virt` machine
  (`qemu-system-aarch64` for arm64 players, `qemu-system-arm` for 32-bit ARM),
  built from the same QEMU source as the SH emulators, on Windows, macOS and
  Linux alike. An arm64 player runs on the host CPU where the host is arm64
  (HVF on Apple silicon, KVM on arm64 Linux); the CPU is emulated everywhere
  else, and always for the 32-bit i.MX6 players, macOS on Apple silicon
  included.
- **A stock kernel.** A pinned kernel.org LTS kernel, built by setup from a
  config kept in this repository, in place of Pioneer's (the packaged program
  brings it prebuilt, with its configuration and the address of its source).
- **The player's own root file system, unchanged**, unpacked by setup from your
  update file, plus a small overlay written by setup: the screen and audio
  configuration, and a stand-in for the board devices the player opens (the
  panel microcontrollers, GPIO lines, the USB mount notice). The stand-ins are
  a table per family, so a new player on a known board is one more profile.
- **Virtual hardware** for the rest: virtio for the screen, sound, the USB
  stick image and, on the RK3399 players, touch (the window's mouse). The stick
  is attached for the whole run as a snapshot, so the player's writes to it are
  thrown away and it cannot be swapped while the player runs. With `--net`
  an RK3399 player also gets virtio-net behind QEMU's NAT, for its online
  features; it is not a LAN, so no Pro DJ Link, yet.
- **Bring your own key.** These updates are encrypted. `--key` takes your own
  key file; setup uses it only while unpacking, and never stores or copies it.
  As with the SH players, nothing from Pioneer is in this repository.
- **Any official firmware.** Firmware version matters less here than on the SH
  players, whose addresses are pinned to one build, so setup takes any official
  update you bring, not only the version in the table. The named version is the
  one we test; a different one is unpacked and run with a warning that
  version-specific code (audio block size, panel frames, boot patches) may not
  fully work on it. A file that will not unpack still fails.

A Linux profile sets `MODEL_LAUNCH=vm`, and `start.sh`, `setup.sh` and the
USB stick builder stay the same.

<a id="rk3399-family"></a>

### RK3399 family

| part | job |
|---|---|
| Rockchip RK3399 (arm64), Linux 4.4 | everything: the player is one program that draws the screen with X11 and decodes audio in software, with no separate DSP |
| NXP i.MX RT (Cortex-M7) microcontrollers on SPI | on the XDJ-AZ, four of them, for the deck and mixer sections; the player exchanges fixed-size frames with each |

| player | firmware | state |
|---|---|---|
| XDJ-AZ | 2.00 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on Linux and Windows hosts; macOS untested) |
| CDJ-3000X | 1.70 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on a Linux host; Windows and macOS untested) |
| OPUS-QUAD | | planned; very likely this family, not yet confirmed |

The XDJ-AZ is the first Linux player. Its whole system, root file system
included, is an initramfs inside the kernel image of the update.

<a id="imx6-family"></a>

### i.MX6 family

| part | job |
|---|---|
| NXP i.MX6 (32-bit ARM, soft-float userland), Linux 3.0.35 | the player: one program that draws the screen with DirectFB on the framebuffer and plays audio through ALSA |
| further chips per player | the XDJ-XZ, for example, also has three SH7269 processors and a D810K013 DSP behind serial links; the player exchanges fixed-size frames with each |

| player | firmware | state |
|---|---|---|
| XDJ-XZ | 1.26 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on a Linux host; Windows and macOS untested) |
| XDJ-RX3 | 1.20 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on a Linux host; Windows and macOS untested) |
| XDJ-RX2 | 1.43 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on a Linux host; Windows and macOS untested); a track starts playing as it loads |
| XDJ-RR | 1.08 | experimental: boots to the player screen, loads a track from the USB stick and plays it in real time with sound (measured on a Linux host; Windows and macOS untested); a track starts playing as it loads |
| XDJ-RX | 2.21 | experimental: boots to the player screen, loads a track from the USB stick on either deck and plays it with sound, in real time while the host keeps up (measured on a busy Linux host only); a track starts playing as it loads |
| DJS-1000 | | planned |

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

<a id="linux-mods"></a>

### Mods

The XDJ-AZ has one [mod](mods.md), `high_fps`; the other Linux players have
none yet. Setup names the mods a player is not offered, and start leaves off
one switched on for another player and says so. A mod reaches a Linux player
as rows of its stand-in table, applied to the player's program in the virtual
machine while the mod's knob is on, each one checked against the code it
replaces first ([A Linux player](mods.md#linux-player)).

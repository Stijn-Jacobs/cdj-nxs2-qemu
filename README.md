<div align="center">

# Pioneer CDJ & XDJ Emulator

**Original firmware. Emulated hardware.**

Pioneer DJ players on your computer, from the CDJ-2000 to the NXS2 and XDJ family.

[![License: GPL-2.0-or-later](https://img.shields.io/badge/license-GPL--2.0--or--later-blue.svg)](LICENSE)
[![Platform: Windows | Linux | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#quick-start)
[![QEMU 11.1](https://img.shields.io/badge/QEMU-11.1-orange.svg)](https://www.qemu.org/)
[![Firmware not included](https://img.shields.io/badge/firmware-not%20included-red.svg)](#not-included)

[Supported players](#supported-players) · [Quick start](#quick-start) · [Documentation](#documentation) · [Mods](docs/mods.md) · [How it works](docs/how-it-works.md)

<table>
  <tr>
    <td align="center"><a href="docs/img/decks/cdj2000nxs2.png"><img src="docs/img/decks/cdj2000nxs2.png" alt="CDJ-2000NXS2 screen playing a track" height="180"></a><br><sub>CDJ-2000NXS2</sub></td>
    <td align="center"><a href="docs/img/decks/xdj1000.png"><img src="docs/img/decks/xdj1000.png" alt="XDJ-1000 screen playing a track" height="180"></a><br><sub>XDJ-1000</sub></td>
    <td align="center"><a href="docs/img/decks/xdj700.png"><img src="docs/img/decks/xdj700.png" alt="XDJ-700 screen playing a track" height="180"></a><br><sub>XDJ-700</sub></td>
  </tr>
  <tr>
    <td align="center"><a href="docs/img/decks/cdj900nxs.png"><img src="docs/img/decks/cdj900nxs.png" alt="CDJ-900NXS screen playing a track" height="180"></a><br><sub>CDJ-900NXS</sub></td>
    <td align="center"><a href="docs/img/decks/cdj2000nxs.png"><img src="docs/img/decks/cdj2000nxs.png" alt="CDJ-2000NXS screen playing a track" height="180"></a><br><sub>CDJ-2000NXS</sub></td>
    <td align="center"><a href="docs/img/decks/cdj2000.png"><img src="docs/img/decks/cdj2000.png" alt="CDJ-2000 screen playing a track" height="180"></a><br><sub>CDJ-2000</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><a href="docs/img/decks/cdj850.png"><img src="docs/img/decks/cdj850.png" alt="CDJ-850 screen playing a track, with time, BPM and a track overview" height="180"></a><br><sub>CDJ-850</sub></td>
    <td align="center"><a href="docs/img/decks/cdj350.png"><img src="docs/img/decks/cdj350.png" alt="CDJ-350 display playing a track, with REMAIN time and the playing-address bar" height="180"></a><br><sub>CDJ-350</sub></td>
  </tr>
</table>

<sub>Screens captured from the emulator. Select one for full size.</sub>

</div>

Ten Pioneer players boot here from their own firmware, from the 2009 CDJ-2000
to the CDJ-2000NXS2 and the XDJ-1000MK2. Each one mounts a virtual USB stick
and loads and plays tracks from it: the time counts down, the waveform scrolls
on the players that have one, and the sound you hear is computed by the player's own DSP program on an
emulated DSP. Start two and they find each other on an emulated Pro DJ Link
network, where MASTER and SYNC work between them. Use the keyboard, the
[virtual deck](docs/using-the-deck.md#virtual-deck) or, on the CDJ-2000NXS2, a
MIDI controller.

The **CDJ-2000NXS2** is the default and the most complete player. Six more are
supported and three are experimental; the [status table](#supported-players)
says which, and [Platforms](docs/platforms.md) how each family of players is
built and emulated. Linux players, starting with the XDJ-AZ, are in progress
and not published yet.

## Features

| | |
|---|---|
| 🎛️ **The real firmware** | Every processor that runs Pioneer's code runs it here: MAIN, the display processor where the player has one, and the audio DSP. |
| 🔊 **The DSP's own sound** | A C66x emulator with a JIT runs the DSP program MAIN uploads at boot (a C6655 on the NXS2, a C6727 or C6747 on most older players; the CDJ-850 and CDJ-350 have a DSP56371 core of their own). The audio you hear is its output. |
| 📈 **Load and play** | A track from the stick loads and plays; the waveform and playhead move, the time counts down. |
| 🔗 **Pro DJ Link** | Two decks take their own addresses from a small DHCP server, announce themselves, and MASTER and SYNC work between them. |
| 🎚️ **Any MIDI controller** | On the CDJ-2000NXS2: a profile of what the controller sends plus a mapping to CDJ keys. A Roland DJ-202 mapping is included, with its LEDs mirroring the player's lamps. |
| 🌀 **Jog and touch** | The jog bends the DSP's playback speed through the firmware's own jog engine; on the players with a touch screen, a click in the window is a touch. |
| 🧪 **Built for modding** | Trace any firmware address, watch memory, change it while it runs, call firmware functions, script every input. [Mods](docs/mods.md) exist for the CDJ-2000NXS2, the XDJ-700 and the CDJ-850. |

<a id="screenshots"></a>

## Screenshots

<p align="center">
<img src="docs/img/app-screen.gif" alt="The CDJ-2000NXS2's own screen, emulated: the colour waveform scrolling and the time counting down while a track plays" width="720">
</p>

<p align="center">
<a href="docs/img/hero.png"><img src="docs/img/hero.png" alt="Two emulated CDJ-2000NXS2s: deck 1 in SYNC follows master deck 2 to 193.7 BPM" width="900"></a>
</p>

<p align="center"><sub>Two CDJ-2000NXS2s on one Pro DJ Link network. The other players' screens are at the top of this page.</sub></p>

<details>
<summary><b>More Pro DJ Link screens (CDJ-2000NXS2)</b></summary>

<table>
  <tr>
    <td align="center"><img src="docs/img/two-decks.png" alt="Deck 2 showing player 1's beat" width="400"><br><sub>Deck 2 tracks the master's beat over Pro DJ Link</sub></td>
    <td align="center"><img src="docs/img/waveform.png" alt="MASTER TEMPO and SYNC on" width="400"><br><sub>MASTER TEMPO and SYNC, colour waveform</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/img/browse.png" alt="Browsing player 1's USB from deck 2" width="400"><br><sub>Browsing the other player's USB over the link</sub></td>
    <td align="center"><img src="docs/img/link-load.png" alt="A track loaded from player 1" width="400"><br><sub>...and playing a track loaded from it</sub></td>
  </tr>
</table>

</details>

<a id="supported-players"></a>

## Supported players

| player | family | firmware | state |
|---|---|---|---|
| **CDJ-2000NXS2** | [SH7724](docs/platforms.md#sh7724-family) | 1.87 | ✅ Fully supported, the default |
| **XDJ-1000MK2** | SH7724 | 1.45 | ✅ Supported |
| **XDJ-700** | SH7724 | 1.15 | ✅ Supported |
| **XDJ-1000** | SH7724 | 1.13 | ✅ Supported |
| **CDJ-900NXS** | SH7724 | 1.31 | ✅ Supported |
| **CDJ-2000NXS** | [SH7763](docs/platforms.md#sh7763-family) | 1.44 | ✅ Supported |
| **CDJ-2000** | SH7763 | 4.33 | ✅ Supported |
| **CDJ-900** | SH7763 | 4.32 | 🧪 Experimental |
| **CDJ-850** | [SH7263](docs/platforms.md#sh7263-family) | 1.13 | 🧪 Experimental |
| **CDJ-350** | SH7263 | 1.14 | 🧪 Experimental |
| XDJ-AZ, CDJ-3000X, XDJ-XZ | [Linux](docs/platforms.md#linux-players) | | in progress, not published |

A supported player plays from USB in real time with sound, and its transport,
tempo and jog work; two of them link. Where they differ:

- Only the CDJ-2000NXS2 takes MIDI controllers, [HID mode](docs/hid-mode.md)
  and most of the [mods](docs/mods.md).
- The CDJ-900 still has short gaps in its sound.
- The CDJ-850 and CDJ-350 show their fluorescent displays (the CDJ-350 a
  playing-address bar, not a waveform) and have no Pro DJ Link.

Sound is on by default (`NOSOUND=1` turns it off). Screenshots show the
firmware interface, not a claim of feature parity.

<!-- feature-matrix:start -->
<details>
<summary>Feature matrix per player</summary>

✅ works, measured &nbsp; ⚠️ partly, see the note &nbsp; ❌ does not work &nbsp; ➖ the player does not have it &nbsp; · not tested yet

| | CDJ-2000NXS2 | XDJ-1000MK2 | XDJ-700 | XDJ-1000 | CDJ-900NXS | CDJ-2000NXS | CDJ-900 | CDJ-2000 | CDJ-850 | CDJ-350 |
|---|---|---|---|---|---|---|---|---|---|---|
| **Media** | | | | | | | | | | |
| USB | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Playback** | | | | | | | | | | |
| Sound | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️<sup>1</sup> | ✅ | ✅ | ✅ |
| Real time with the setup DSP module | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ |
| **Display** | | | | | | | | | | |
| Waveform / overview | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ➖<sup>2</sup> |
| Tempo and BPM readout | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ |
| **Transport** | | | | | | | | | | |
| PLAY / pause | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| CUE | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ |
| **Tempo** | | | | | | | | | | |
| Tempo fader | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ |
| MASTER TEMPO | ✅ | ✅ | ✅ | ✅ | ✅ | · | · | · | ✅ | ✅ |
| **Jog** | | | | | | | | | | |
| Pitch bend | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ |
| Vinyl / scratch | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ |
| Needle search | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ | · | ➖ | ➖ |
| **Performance** | | | | | | | | | | |
| Hot cues | ✅ | ✅ | ✅ | ✅ | ➖ | · | ➖ | · | ➖ | ➖ |
| Loops | ✅ | ✅ | ✅ | ✅ | ✅ | · | · | · | ✅ | ✅ |
| Beat jump | ✅ | · | ➖ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ |
| Slip | ✅ | ✅ | ✅ | ✅ | · | ✅ | · | ➖ | ➖ | ➖ |
| **Interface** | | | | | | | | | | |
| Touch screen | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ |
| **Pro DJ Link** | | | | | | | | | | |
| Link with other players | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ |

Firmware: CDJ-2000NXS2 1.87, XDJ-1000MK2 1.45, XDJ-700 1.15, XDJ-1000 1.13, CDJ-900NXS 1.31, CDJ-2000NXS 1.44, CDJ-900 4.32, CDJ-2000 4.33, CDJ-850 1.13, CDJ-350 1.14.

1. Plays in real time with a few short gaps left.
2. Shows a playing-address bar, not a waveform.

</details>
<!-- feature-matrix:end -->

<a id="not-included"></a>

## Nothing from Pioneer DJ is included

> **This repository distributes no firmware, no ROM or flash images, no fonts,
> no artwork files and no manuals or schematics.** Everything here was written
> for this project. To run it you supply your own copy of the public
> firmware update file for the player, which the setup unpacks on your machine, into a folder
> that is never committed.
>
> The screenshots in this README and in `docs/` show the emulated firmware's own interface, running in
> this emulator, for illustration.
>
> This project is not affiliated with, endorsed by or supported by Pioneer DJ or
> AlphaTheta. Pioneer DJ, CDJ, rekordbox and PRO DJ LINK are trademarks of their
> respective owners.

<a id="quick-start"></a>

## Quick start

**You will need** a recent multi-core CPU (see [Limits](#limits)), about 3 GB of
disk for the build trees and the DSP module, Python 3.11 or newer, the update
file for your player, and your own music. Setup checks for one firmware
version per player: for the CDJ-2000NXS2, the default, that is `C2KNXS2.UPD`
**version 1.87**; [Other players](docs/setup.md#other-players) lists the files
and versions of the rest (another version is
[unsupported](docs/setup.md#another-firmware-version-or-a-modded-update)).

**1. Get a shell for your system** (only your own line applies):

| system | what to do first |
|---|---|
| **Windows** | Install [MSYS2](https://www.msys2.org) and open the **MSYS2 MINGW64** shell. `setup.sh` tells you which packages to add. |
| **Linux** (native or WSL) | Nothing. Any shell will do; `setup.sh` prints the `apt` command for anything missing. |
| **macOS** (Apple silicon or Intel) | Install the Xcode Command Line Tools and [Homebrew](https://brew.sh), then the build tools and a newer bash (macOS's own is 3.2; the scripts find Homebrew's by themselves): `xcode-select --install` then `brew install bash ninja meson pkgconf glib pixman python` |

**2. Clone and run setup** (the same on every system):

```sh
git clone https://github.com/Stijn-Jacobs/cdj-nxs2-qemu.git cdj-nxs2
cd cdj-nxs2
./setup.sh
```

`setup.sh` walks you through seven steps: prerequisites, the build (10–40
minutes), your update file, the USB stick (a rekordbox export or a plain folder
of music), the [DSP module](docs/dsp-module.md), your setup and the
[mods](docs/mods.md). Every one is safe to re-run and is skipped when it is
already done. Plain `./setup.sh` asks which player you want (Enter keeps the
CDJ-2000NXS2); `./setup.sh --model <id> --firmware <update file>` names it up
front. [Setup in detail](docs/setup.md) has each step, every option and the
notes for macOS.

**3. Play:**

```sh
./start.sh          # Ctrl-C stops everything
```

The deck window opens and the player boots to its screen. On the CDJ-2000NXS2,
click the window, press `U` for the USB stick, `↓` to a track, `Enter` to load
it and `Space` to play, and click the screen to touch it. The older players
have fewer keys so far; [Keyboard](docs/using-the-deck.md#keyboard) lists each
one's. Setup remembers the player, so `./start.sh` alone starts it from then on.

**Updating:** `git pull`, then `./start.sh` as usual. The emulator is compiled,
so when a pull changed its code `start.sh` notices and offers to rebuild
(`./build.sh main display` does the same by hand). A pull that changed the DSP
module's generator also needs the module built again (see [DSP module](docs/dsp-module.md)).

<a id="limits"></a>

## Limits

- **Speed depends on your CPU.** One deck runs in real time on a fast desktop.
  Two decks need roughly twice that, and on a busy or modest machine they fall
  behind real time (the audio then has gaps).
- **MASTER TEMPO is heavy.** It makes the DSP program do far more work per
  sample, and it is currently the most demanding thing you can ask of the
  emulator.
- **The older players do less than the NXS2.** Not every key is mapped on
  them yet, MIDI controllers and HID mode are the NXS2's alone, and the
  experimental players have the gaps the [status table](#supported-players)
  and its feature matrix list.
- **No Linux players yet.** The XDJ-AZ and the other Linux players are in
  progress and not in this release; [Platforms](docs/platforms.md#linux-players)
  says how they will run.

## Documentation

The pages describe the CDJ-2000NXS2 unless they say otherwise.

- [Setup in detail](docs/setup.md): every setup step and option, macOS, the
  older players, another firmware version or a modded update
- [Using the deck](docs/using-the-deck.md): the keyboard, the virtual deck app
  and its web page, service mode
- [MIDI controllers](midi/README.md): using a controller, learning a new one,
  the DJ-202 mapping and its LEDs, the deck's own USB-MIDI port
- [Pro DJ Link](docs/pro-dj-link.md): two decks, and rekordbox and Ableton Live
  on this PC
- [Mods](docs/mods.md): what each one does, patching and checking a real
  firmware update, adding a mod
- [HID mode](docs/hid-mode.md): the deck as a HID controller over its USB-B port
- [The DSP module](docs/dsp-module.md): the native module setup builds, and
  when it needs building again
- [Platforms](docs/platforms.md): the families of players, their hardware,
  how the emulator runs each, and the Linux players in progress
- [How it works](docs/how-it-works.md): the three processors, a platform for
  modding the firmware, booting from the flash, starting from a saved deck,
  the repository layout
- [Model profiles](models/README.md): one file per player, and adding one

## Licence

This project's own files are licensed under the **GNU General Public License,
version 2 or (at your option) any later version** (`GPL-2.0-or-later`); the
full text is in [`LICENSE`](LICENSE), and each file carries an
`SPDX-License-Identifier` line.

<details>
<summary><b>Third-party files and binaries</b></summary>

- The C66x instruction decode tables in `hw/cdj/c6x/binutils/` are copied from
  GNU binutils and licensed **GPL-3.0-or-later**. They are compiled into the
  MAIN emulator, so a binary built from this tree is distributed under
  GPL-3.0-or-later terms.
- `hw/cdj/boards/nxs2/standin/minimp3.h` is minimp3, released into the public domain (CC0).

QEMU itself is GPL-2.0-or-later overall, with a few GPL-2.0-only files; if you
distribute a binary, check how those parts combine with GPL-3.0. This note
describes the files' licences; it is not legal advice.

</details>

## Credits

[QEMU](https://www.qemu.org/), which this machine plugs into; GNU binutils, for
the TI C6x opcode tables; [minimp3](https://github.com/lieff/minimp3);
[baken](https://github.com/M-Igashi/baken) (MIT), which writes the USB export
for the folder-of-music setup step.

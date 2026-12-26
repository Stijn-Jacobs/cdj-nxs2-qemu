<div align="center">

<a href="docs/img/hero-lineup.png"><img src="docs/img/hero-animated.webp" alt="CDJ &amp; XDJ Emulator. Original firmware. Emulated hardware. A CDJ-2000NXS2 and a CDJ-3000X play on one Pro DJ Link network, waveforms scrolling and time counting down, above every player the emulator runs, grouped by platform and marked supported or experimental" width="100%"></a>

[![License: GPL-2.0-or-later](https://img.shields.io/badge/license-GPL--2.0--or--later-blue.svg)](LICENSE)
[![Platform: Windows | Linux | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#quick-start)
[![QEMU 11.1](https://img.shields.io/badge/QEMU-11.1-orange.svg)](https://www.qemu.org/)
[![Firmware not included](https://img.shields.io/badge/firmware-not%20included-red.svg)](#not-included)

[Supported players](#supported-players) · [Quick start](#quick-start) · [Documentation](#documentation) · [Mods](docs/mods.md) · [How it works](docs/how-it-works.md)

</div>

This emulator runs the DJ players of Pioneer DJ, now AlphaTheta, from their
own, unmodified firmware. It does not imitate a player: it emulates the chips inside
one, the main CPU, the DSP and the display and panel processors, and lets the
firmware run on them, whether that is an SH-based CDJ from 2009 or a Linux
all-in-one of today. The aim is every player the company has built.

A player boots, mounts a virtual USB stick and loads and plays tracks from it
as the real unit does: the time counts down, the waveform scrolls and the sound
comes from the player's own program. Players find each other on an emulated Pro
DJ Link network, where MASTER and SYNC work between them. Play it with the
keyboard, the [virtual deck](docs/using-the-deck.md#virtual-deck) or a MIDI
controller.

How far each player runs is in the [status table](#supported-players), and
[Platforms](docs/platforms.md) explains how each family of players is built and
emulated. The CDJ-2000NXS2 is the default.

## Features

| | |
|---|---|
| 🎛️ **The real firmware** | Every processor that runs Pioneer's code runs it here: MAIN, the display processor where the player has one, and the audio DSP. |
| 🔊 **The DSP's own sound** | A C66x emulator with a JIT runs the DSP program MAIN uploads at boot (a C6655 on the NXS2, a C6727 or C6747 on most older players; the CDJ-850, CDJ-350 and CDJ-400 have a DSP56371 core of their own). The audio you hear is its output. |
| 📈 **Load and play** | A track from the stick loads and plays; the waveform and playhead move, the time counts down. |
| 🔗 **Pro DJ Link** | Two decks take their own addresses from a small DHCP server, announce themselves, and MASTER and SYNC work between them. |
| 🎚️ **Any MIDI controller** | A profile of what the controller sends plus a mapping to the player's controls. The Roland DJ-202 is included, with its LEDs mirroring the player's lamps, and the DDJ-FLX4 and DDJ-400, which were not tried on the units yet. |
| 🌀 **Jog and touch** | The jog bends the DSP's playback speed through the firmware's own jog engine; on the players with a touch screen, a click in the window is a touch. |
| 🧪 **Built for modding** | Trace any firmware address, watch memory, change it while it runs, call firmware functions, script every input. [Mods](docs/mods.md) exist for the CDJ-2000NXS2, the CDJ-2000NXS, the XDJ-700, the CDJ-850 and some of the Linux players. |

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

| CDJ players | family | firmware | state |
|---|---|---|---|
| **CDJ-1500X** | [RK3566](docs/platforms.md#rk3399-family) | 1.10 | 🧪 Experimental |
| **CDJ-3000X** | [RK3399](docs/platforms.md#rk3399-family) | 1.83 | 🧪 Experimental |
| **CDJ-3000** | [RK3399](docs/platforms.md#rk3399-family) | 3.64 | 🧪 Experimental |
| **CDJ-2000NXS2** | [SH7724](docs/platforms.md#sh7724-family) | 1.87 | ✅ Supported, the default |
| **CDJ-900NXS** | [SH7724](docs/platforms.md#sh7724-family) | 1.31 | ✅ Supported |
| **CDJ-2000NXS** | [SH7763](docs/platforms.md#sh7763-family) | 1.44 | ✅ Supported |
| **CDJ-850** | [SH7263](docs/platforms.md#sh7263-family) | 1.13 | ✅ Supported |
| **CDJ-350** | [SH7263](docs/platforms.md#sh7263-family) | 1.14 | ✅ Supported |
| **CDJ-400** | [MCF5249](docs/platforms.md#mcf5249-family) | 1.33 | ✅ Supported |
| **CDJ-900** | [SH7763](docs/platforms.md#sh7763-family) | 4.32 | ✅ Supported |
| **CDJ-2000** | [SH7763](docs/platforms.md#sh7763-family) | 4.33 | ✅ Supported |

| XDJ players (decks, no mixer) | family | firmware | state |
|---|---|---|---|
| **XDJ-1000MK2** | [SH7724](docs/platforms.md#sh7724-family) | 1.45 | ✅ Supported |
| **XDJ-700** | [SH7724](docs/platforms.md#sh7724-family) | 1.15 | ✅ Supported |
| **XDJ-1000** | [SH7724](docs/platforms.md#sh7724-family) | 1.13 | ✅ Supported |

| All-in-one systems | family | firmware | state |
|---|---|---|---|
| **OMNIS-DUO** | [RK3566](docs/platforms.md#rk3399-family) | 2.00 | 🧪 Experimental |
| **XDJ-AZ** | [RK3399](docs/platforms.md#rk3399-family) | 2.00 | 🧪 Experimental |
| **OPUS-QUAD** | [RK3399](docs/platforms.md#rk3399-family) | 1.32 | 🧪 Experimental |
| **XDJ-RX3** | [i.MX6](docs/platforms.md#imx6-family) | 1.20 | 🧪 Experimental |
| **XDJ-XZ** | [i.MX6](docs/platforms.md#imx6-family) | 1.26 | 🧪 Experimental |
| **XDJ-RR** | [i.MX6](docs/platforms.md#imx6-family) | 1.08 | 🧪 Experimental |
| **XDJ-RX2** | [i.MX6](docs/platforms.md#imx6-family) | 1.43 | 🧪 Experimental |
| **XDJ-RX** | [i.MX6](docs/platforms.md#imx6-family) | 2.21 | 🧪 Experimental |
| **DJS-1000** | [i.MX6](docs/platforms.md#imx6-family) | 1.22 | 🧪 Experimental |
| **TORAIZ SP-16** | [i.MX6](docs/platforms.md#imx6-family) | 1.60 | 🧪 Experimental |

What works on each player is in the feature matrix below.

<!-- feature-matrix:start -->
<details>
<summary>Feature matrix per player</summary>

✅ works, measured &nbsp; ⚠️ partly, see the note &nbsp; ❌ does not work &nbsp; ➖ the player does not have it &nbsp; · not tested yet

| | CDJ-1500X | CDJ-3000X | CDJ-3000 | CDJ-2000NXS2 | CDJ-900NXS | CDJ-2000NXS | CDJ-850 | CDJ-350 | CDJ-900 | CDJ-2000 | CDJ-400 | XDJ-1000MK2 | XDJ-700 | XDJ-1000 | OMNIS-DUO | XDJ-AZ | OPUS-QUAD | XDJ-RX3 | XDJ-XZ | TORAIZ SP-16 | DJS-1000 | XDJ-RR | XDJ-RX2 | XDJ-RX |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Media** | | | | | | | | | | | | | | | | | | | | | | | | |
| USB | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Playback** | | | | | | | | | | | | | | | | | | | | | | | | |
| Sound | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️<sup>1</sup> | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Real time | · | ✅ | · | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️<sup>2</sup> | ✅ | · | ✅ | ✅ | ⚠️<sup>2</sup> | · | ⚠️<sup>2</sup> | ⚠️<sup>2</sup> | ⚠️<sup>2</sup> |
| **Display** | | | | | | | | | | | | | | | | | | | | | | | | |
| Waveform / overview | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ✅ | ➖ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | · | ✅ | ✅ | ✅ |
| Tempo and BPM readout | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | · | ✅ | ✅ | ✅ | ✅ |
| **Transport** | | | | | | | | | | | | | | | | | | | | | | | | |
| PLAY / pause | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| CUE | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| **Tempo** | | | | | | | | | | | | | | | | | | | | | | | | |
| Tempo fader | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | · | ✅ | ✅ | ✅ | ✅ |
| MASTER TEMPO | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | · | · | ✅ | ✅ | ✅ |
| **Jog** | | | | | | | | | | | | | | | | | | | | | | | | |
| Pitch bend | · | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ❌<sup>3</sup> | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Vinyl / scratch | · | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Needle search | ❌<sup>4</sup> | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ |
| On-jog display | · | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ✅ | ➖ | ✅ | ➖ | ✅ | · | ✅ | · | ⚠️<sup>5</sup> | ✅ | ➖ | ➖ | ➖ | ✅ | ✅ |
| **Performance** | | | | | | | | | | | | | | | | | | | | | | | | |
| Hot cues | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Loops | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Beat jump | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ➖ |
| Slip | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| **Interface** | | | | | | | | | | | | | | | | | | | | | | | | |
| Touch screen | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ |
| **Pro DJ Link** | | | | | | | | | | | | | | | | | | | | | | | | |
| Link with other players | · | ✅ | · | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ⚠️<sup>6</sup> | · | ➖ | ⚠️<sup>7</sup> | · | · | ➖ | ➖ | ➖ |

1. BEAT FX does not run in real time yet.
2. Falls behind when the computer is busy.
3. Turning the jog while playing does not bend the speed.
4. A touch on the overview is drawn but does not move the paused deck.
5. Drawn by the app, not by the player itself.
6. Joins the network but shares no tracks yet.
7. Shares its USB; playing from another player's is not confirmed.

</details>
<!-- feature-matrix:end -->

<a id="not-included"></a>

## Nothing from Pioneer DJ is included

> **This repository distributes no firmware, no ROM or flash images, no fonts or
> artwork files of theirs and no manuals or schematics.** What was not written for
> this project is free software, named under [Licence](#licence). To run it you supply your own copy of the public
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

**You will need** a recent multi-core CPU (see [Limits](#limits)), the update
file for your player, and your own music. Setup checks for one firmware
version per player: for the CDJ-2000NXS2, the default, that is `C2KNXS2.UPD`
**version 1.87**; [Other players](docs/setup.md#other-players) lists the files
and versions of the rest (another version is
[unsupported](docs/setup.md#another-firmware-version-or-a-modded-update)).
The [Linux players](docs/setup.md#linux-players) also need a
[key file](docs/firmware-keys.md) from your own player.

There are two ways to get the emulator: [download the program](#download), or
[build it from source](#from-source).

<a id="download"></a>

### Download the program

The [releases page](https://github.com/Stijn-Jacobs/cdj-nxs2-qemu/releases) has it
ready-made. Nothing has to be built or installed to play:

| system | file | open it |
|---|---|---|
| **macOS 15** (Sequoia) or newer | `CDJ-Emulator-macos-aarch64.tar.gz` for Apple silicon, `CDJ-Emulator-macos-x86_64.tar.gz` for Intel | open `CDJ-Emulator.app`; the first time, [allow it](#macos-download) |
| **Windows** | `CDJ-Emulator-windows-x86_64.zip` | unpack all of it, then open `CDJ-Emulator` |
| **Linux** (x86-64) | `CDJ-Emulator-linux-x86_64.tar.gz` | unpack it and run `./CDJ-Emulator` in a terminal |

The first time it asks which player you want, for its update file and for your
music, and offers to build the [DSP module](docs/dsp-module.md), which the
CDJ and XDJ decks need for sound without gaps. That takes 15 to 40 minutes or
more and 2 GB of disk. Windows has everything for it; on macOS install Apple's command line tools first
(`xcode-select --install`), on Linux `gcc` (`build-essential` on Debian and
Ubuntu). After that, opening the program starts the player.

To choose another player or other options, use the program in a terminal: `setup`
and `start` take the same options as `./setup.sh` and `./start.sh`.

```sh
/Applications/CDJ-Emulator.app/Contents/MacOS/CDJ-Emulator setup --model xdj1000    # macOS
.\CDJ-Emulator setup --model xdj1000                                                # Windows
./CDJ-Emulator setup --model xdj1000                                                # Linux
```

`start --app` opens a player in the [virtual deck](docs/using-the-deck.md#virtual-deck);
the CDJ-2000NXS2 does that by itself.
[Setup in detail](docs/setup.md#with-the-downloaded-program) says where the program
keeps its files and how to update it.

<a id="macos-download"></a>

**The first time on macOS.** The program is not signed with an Apple developer ID,
so macOS refuses to open it. To allow it:

1. Open `CDJ-Emulator.app` once and close the warning.
2. Go to **System Settings > Privacy & Security**, scroll down to **Security** and
   click **Open Anyway**. macOS asks for your password. The button is there for
   about an hour after step 1
   ([Apple's page](https://support.apple.com/guide/mac-help/mh40616/mac)).

Do this only for a copy from the releases page above. The program opens a Terminal
window, where setup asks its questions. It keeps your settings, firmware and USB
image in `~/Library/Application Support/CDJ-Emulator` when it is in the Applications
folder or cannot write beside itself, and otherwise in a `data` folder beside it.

<a id="from-source"></a>

### Build it from source

This needs about 3 GB of disk for the build and the DSP module (a Linux player
some 3.5 GB more) and Python 3.11 or newer.

**1. Get a shell for your system** (only your own line applies):

| system | what to do first |
|---|---|
| **Windows** | Install [MSYS2](https://www.msys2.org) and open the **MSYS2 MINGW64** shell. `setup.sh` tells you which packages to add. |
| **Linux** (native or WSL) | Nothing. Any shell will do; `setup.sh` prints the `apt` command for anything missing. |
| **macOS** (Apple silicon or Intel) | Install the Xcode Command Line Tools and [Homebrew](https://brew.sh), then the build tools and a newer bash (macOS's own is 3.2; the scripts find Homebrew's by themselves): `xcode-select --install` then `brew install bash ninja meson pkgconf glib pixman libslirp python`. The Linux players also need `brew install llvm lld make` |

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
it and `Space` to play, and click the screen to touch it. The all-in-ones and the
samplers have keys of their own, see [Keyboard](docs/using-the-deck.md#keyboard). Setup remembers the player, so `./start.sh` alone starts it from then on.

**Updating:** `git pull`, then `./start.sh` as usual. The emulator is compiled,
so when a pull changed its code `start.sh` notices and rebuilds it
(`./build.sh main display` does the same by hand for the CDJ-2000NXS2). A pull that changed the DSP
module's generator also needs the module built again (see [DSP module](docs/dsp-module.md)).

<a id="limits"></a>

## Limits

- **Speed depends on your CPU.** One deck runs in real time on a fast desktop.
  Two decks need roughly twice that, and on a busy or modest machine they fall
  behind real time (the audio then has gaps).
- **MASTER TEMPO is heavy.** It makes the DSP program do far more work per
  sample, and it is currently the most demanding thing you can ask of the
  emulator.

## Documentation

The pages describe the CDJ-2000NXS2 unless they say otherwise.

- [Setup in detail](docs/setup.md): every setup step and option, macOS, the
  other players, another firmware version or a modded update
- [Using the deck](docs/using-the-deck.md): the keyboard, the virtual deck app
  and its web page, practising a mix, headphones, service mode
- [MIDI controllers](midi/README.md): using a controller, learning a new one,
  the DDJ-FLX4 and DDJ-400, the DJ-202 mapping and its LEDs, [the DJ-202 on the
  all-in-one players](midi/dj-202.md), the deck's own USB-MIDI port
- [Pro DJ Link](docs/pro-dj-link.md): two decks, rekordbox and Ableton Live
  on this PC, and a Mac on a real network
- [Club check](docs/club-check.md): will your USB stick load and play on the club's players, and a
  quick look at the stick that needs no firmware
- [Mods](docs/mods.md): what each one does, patching and checking a real
  firmware update, adding a mod
- [HID mode](docs/hid-mode.md): the deck as a HID controller over its USB-B port
- [The DSP module](docs/dsp-module.md): the native module setup builds, and
  when it needs building again
- [Platforms](docs/platforms.md): the families of players, their hardware,
  how the emulator runs each, and the Linux players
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

- The C66x instruction decode tables in `hw/dj/c6x/binutils/` are copied from
  GNU binutils and licensed **GPL-3.0-or-later**. They are compiled into the
  MAIN emulator, so a binary built from this tree is distributed under
  GPL-3.0-or-later terms.
- `hw/dj/boards/nxs2/standin/minimp3.h` is minimp3, released into the public domain (CC0).
- `app/fonts/` holds TeX Gyre Heros, under the [GUST Font License](app/fonts/GUST-FONT-LICENSE.txt).
- The numbers in `midi/controllers/pioneer-ddj-*.json`, and the SHIFT and deck 3/4 numbers in
  `roland-dj-202.json`, are from [Mixxx](https://mixxx.org)'s mappings, **GPL-2.0-or-later**: the DDJ-400's by
  Warker, nschloe, dj3730, jusko and tiesjan, the DDJ-FLX4's by Robert904, and the DJ-505's.

QEMU itself is GPL-2.0-or-later overall, with a few GPL-2.0-only files; if you
distribute a binary, check how those parts combine with GPL-3.0. This note
describes the files' licences; it is not legal advice.

</details>

## Credits

[QEMU](https://www.qemu.org/), which this machine plugs into; GNU binutils, for
the TI C6x opcode tables; [minimp3](https://github.com/lieff/minimp3);
[baken](https://github.com/M-Igashi/baken) (MIT), which writes the USB export
for the folder-of-music setup step; [Mixxx](https://mixxx.org), whose mappings the
DDJ-FLX4, DDJ-400 and part of the DJ-202 layouts are made from.

Taken over from their own copies of this project: work by
[UsefulJeroen](https://github.com/UsefulJeroen), [AsmGecko](https://github.com/AsmGecko),
[geepot](https://github.com/geepot), [Radexito](https://github.com/Radexito),
[Matthew Salcido](https://github.com/salcido) and
[mortalinstrument](https://github.com/mortalinstrument).

## Repository layout

| folder | what is in it |
|---|---|
| `launcher/` | what `setup.sh` and `start.sh` run: setup, the player profiles' reader, starting the decks, the app and the bridge |
| `models/` | one profile per player (`<model>.conf`): its board, its firmware and what it supports ([guide](models/README.md)) |
| `players/` | each player's own files, a folder per player: its face in the virtual deck app (`face.json`), its keys and lamps for the keyboard, the app and MIDI (`actions.py`), and the firmware addresses its mods share (`firmware.py`) |
| `hw/dj/` | the emulated boards and the cores they add to QEMU: SH MAIN boards, Blackfin and M16C display processors, the C66x DSP |
| `patches/` | the changes to QEMU 11.1.2 itself |
| `linux/` | the Linux players: unpacking their update, the guest kernel and the stand-ins for their hardware |
| `app/` | the [virtual deck app](docs/using-the-deck.md#virtual-deck) |
| `midi/` | the [MIDI controller](midi/README.md) bridge, controller profiles and mappings, and the learn tool |
| `mods/` | the [mods](docs/mods.md), a folder each |
| `modtools/` | the tools that patch the mods into the firmware, check a patched update and put a mod on a player |
| `scripts/` | the tools behind the launchers: `build/`, `firmware/`, `media/` (USB sticks), `run/`, `net/` (Pro DJ Link); `dev/` holds the developers' debugging, test and Ghidra tools |
| `packaging/` | the portable program and the release build |
| `tests/` | the offline unit tests, a folder per part of the tree (`python -m pytest tests -n auto`) |
| `docs/` | the documentation pages and their images |

[How it works](docs/how-it-works.md#repository-layout) describes each folder in more detail.

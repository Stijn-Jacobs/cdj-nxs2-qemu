# Setup in detail

[Front page](../README.md) › [Documentation](README.md) › Setup in detail

The [quick start](../README.md#quick-start) covers the common path. This page has
every step of `./setup.sh`, its options, what differs per player and other
firmware versions. Setup is the same two commands for every supported player;
where a step or an option is the CDJ-2000NXS2's alone, it says so.

## With the downloaded program

These pages write the commands as you type them in the source version. The
[downloaded program](../README.md#download) has the same steps and options under
its own name, in a terminal in its folder:

| in these pages | macOS | Windows | Linux |
|---|---|---|---|
| `./setup.sh` | `<app>/Contents/MacOS/CDJ-Emulator setup` | `.\CDJ-Emulator setup` | `./CDJ-Emulator setup` |
| `./start.sh` | `<app>/Contents/MacOS/CDJ-Emulator start` | `.\CDJ-Emulator start` | `./CDJ-Emulator start` |

`<app>` is where the app is, `/Applications/CDJ-Emulator.app` for example. The
program without a command starts your player, or sets it up first. The CDJ-2000NXS2
opens in the virtual deck; for another player use `start --app`, or put `CDJ_APP=1`
in `cdj.conf`.

It needs no build, so step 2 below is done already. What it makes for you is in one
data folder: your settings (`cdj.conf`), the firmware, the USB image, the DSP
modules and the logs. That is `data` beside the program, or, on macOS with the app
in the Applications folder and on every system when the program cannot write beside
itself, `CDJ-Emulator` in `~/Library/Application Support` (macOS), `%LOCALAPPDATA%`
(Windows) or `~/.local/share` (Linux). `CDJ_DATA` names another folder. To update,
replace the program and keep that folder.

The program can run from a USB drive. On exFAT and FAT32, which most USB drives
have, the empty stick that some starts make takes its full size from the start:
8 GB, or just under 4 GB on FAT32. You are told how much room it takes before it
is made. What a Linux player keeps in its own memory takes only the room it needs,
on every drive. On Linux, use an exFAT drive and not FAT32: Linux desktops let no
program start from a FAT32 drive ("Permission denied").

What is built or run with `bash`, `python3` or `build.sh` in these pages is for the
source version.

<a id="macos-first-time"></a>

**The first time on macOS.** The program is not signed with an Apple developer ID,
so macOS refuses to open it. To allow it:

1. Open `CDJ-Emulator.app` once and close the warning.
2. Go to **System Settings > Privacy & Security**, scroll down to **Security** and
   click **Open Anyway**. macOS asks for your password. The button is there for
   about an hour after step 1
   ([Apple's page](https://support.apple.com/guide/mac-help/mh40616/mac)).

Do this only for a copy from the
[releases page](https://github.com/Stijn-Jacobs/cdj-nxs2-qemu/releases). The program
opens a Terminal window, where setup asks its questions.

<a id="building-from-source"></a>

## Building from source

The build and the DSP module take about 3 GB of disk, a Linux player some 3.5 GB
more, and setup needs Python 3.11 or newer. Get a shell for your system first:

| system | what to do first |
|---|---|
| **Windows** | Install [MSYS2](https://www.msys2.org) and open the **MSYS2 MINGW64** shell. `setup.sh` tells you which packages to add. |
| **Linux** (native or WSL) | Nothing. Any shell will do; `setup.sh` prints the `apt` command for anything missing. |
| **macOS** (Apple silicon or Intel) | Install the Xcode Command Line Tools and [Homebrew](https://brew.sh), then the build tools and a newer bash (macOS's own is 3.2; the scripts find Homebrew's by themselves): `xcode-select --install` then `brew install bash ninja meson pkgconf glib pixman libslirp python`. The Linux players also need `brew install llvm lld make` |

Then clone the repository and run `./setup.sh` in it, as in the
[quick start](../README.md#from-source). It asks which player you want (Enter keeps
the CDJ-2000NXS2); `./setup.sh --model <id> --firmware <update file>` names it up
front. Setup remembers the player, so `./start.sh` alone starts it from then on.

**Updating:** `git pull`, then `./start.sh` as usual. The emulator is compiled, so
when a pull changed its code `start.sh` notices and rebuilds it (`./build.sh main
display` does the same by hand for the CDJ-2000NXS2). A pull that changed the DSP
module's generator also needs the module built again (see [DSP module](dsp-module.md)).

## The setup steps

`setup.sh` walks you through seven steps. Every one is safe to re-run and is
skipped when it is already done:

1. **Prerequisites**: checks compilers, libraries and Python packages, and
   prints the exact command (`pacman`, `apt`, `brew`) for whatever is missing. On
   Windows most of it comes through `scripts/build/msys2_packages.sh`, as MSYS2 is
   dropping its MINGW64 packages from `pacman`'s lists.
2. **Build**: fetches QEMU 11.1.2, applies this project's patches and builds
   what your player needs, with a progress line per phase and full logs in
   `logs/` (10–40 minutes). For the CDJ-2000NXS2 that is the MAIN emulator
   (`qemu-system-sh4`), the display-board emulator (`qemu-system-sh4eb`) and
   the DSP core library; for the other SH7724 and SH7763 players the MAIN
   emulator alone; for the CDJ-850 and CDJ-350 only the big-endian emulator
   their SH-2A MAIN runs on (see [Platforms](platforms.md)); for the CDJ-400
   the ColdFire emulator (`qemu-system-m68k`); for a
   [Linux player](#linux-players) QEMU for its virtual machine, the guest
   kernel and the stand-in for its devices.
3. **Firmware**: asks for your player's update file (`C2KNXS2.UPD` for the
   CDJ-2000NXS2; [Other players](#other-players) lists the rest) and turns it
   into the images the emulator boots, checking each against a known SHA-256.
   A Linux player's update is encrypted and is unpacked with the key file
   from your own player (`--key`); see [Bringing your player's key](firmware-keys.md).
4. **USB stick**: either a folder of your own music exported by rekordbox
   (the folder that holds `PIONEER/`), or a plain folder of music files
   (MP3, FLAC, AAC/M4A, WAV, AIFF, ALAC), which
   [baken](https://github.com/M-Igashi/baken) analyses instead, so no
   rekordbox is needed. A track's beat grid has the tempo of its BPM tag, or
   the measured one where the tag is that rounded (128 for 127.98), and starts
   on the first beat setup finds; from 0:00 when it finds no steady beat at
   the tag's tempo. Without a tag, setup measures the tempo over the whole track (the first 20 minutes
   of a longer one) and lays a grid of one steady tempo. When the tempo
   changes or drifts, setup says so, and that grid fits part of the track at
   most; it can say so of a steady track too. The measured tempo can be a few
   tenths of a BPM off. Half or double speed, and which beat starts the bar, can come out
   wrong. MP3, FLAC, WAV and AIFF need
   nothing extra for that, AAC/M4A and ALAC need `ffmpeg` on Windows and
   Linux (macOS decodes them itself). A track that ends up with no grid still
   loads, and setup says why. Either way, a disk image is built from the result.
   What a player writes to it is gone when it stops. `MEDIA_IMG_SRC` names
   another image, and `MEDIA_IMG_SRC2` a second stick for the Linux players
   with two USB ports.
   To play from a USB stick that is in this computer, without copying it, give
   its drive: `./start.sh --stick E:` on Windows, `./start.sh --stick /Volumes/NAME`
   on macOS, which may ask for your password to read it, `./start.sh --stick /dev/sdb1`
   (its partition) on Linux. The stick is only read, whatever the player does
   with it. On Linux your user has to be allowed to read the partition.
   `MEDIA_COPY=keep` keeps it: the player gets a copy of each stick, in the
   folder `sticks` beside `cdj.conf`, and `start.sh` says at the end where it is. That takes
   the size of the stick for every start the player wrote in, until you delete
   the file, and such a start always boots cold. On the XDJ-RX3 and XDJ-XZ, which
   record to USB 2, an empty stick is there when you name none.
5. **DSP module**: builds the [DSP module](dsp-module.md), which the deck
   needs to keep up with real time, and the XDJ-XZ, XDJ-AZ and OPUS-QUAD to
   mix on their own mixer's program. Setup says about how long that takes on
   your PC (15 to 40 minutes or more, about 2 GB of free disk while it runs)
   and asks, with yes as the default; a setup that cannot ask builds it. The
   player starts without it too; stop the build with Ctrl-C and the next
   setup goes on where it was. The DJM-900NXS2 gets a module for its own DSP.
   `--skip-dsp`, `CDJ_BUILD_DSP=0` or answering no leaves it for later, and
   running setup again builds it. A PC that cannot build it is told why, and
   setup goes on. The CDJ-850, CDJ-350 and CDJ-400 skip this step: their
   DSP56371 runs inside the machine. So do the other Linux players, whose sound
   comes from the player's own Linux.
6. **Your setup**: on the CDJ-2000NXS2, one deck or two, Pro DJ Link, sound, a
   MIDI controller; on a Linux player, [Pro DJ Link](pro-dj-link.md) where it has
   it, sound, a second sound device for the
   [headphones](using-the-deck.md#headphones) where the player has them, and a
   MIDI controller where one is mapped for it; on [the other players](#other-players), a MIDI
   controller. Saved to `cdj.conf`.
7. **Mods**: small on/off tweaks to how the deck behaves. Take the defaults in
   one answer or choose each (see [Mods](mods.md)); saved alongside your setup.
   A player with no mods yet skips this step.

A mixer has no stick and no mods: its setup ends with
[the booth](using-the-deck.md#a-booth-in-one-window) instead.

## On macOS

- The deck window is QEMU's native **Cocoa** window and the sound goes to the
  default output through **Core Audio**; neither needs anything from
  Homebrew. The window is always Cocoa; `AUDIODEV=...` chooses another output.
- **Pro DJ Link** runs over multicast on your network interface. The first
  time, macOS may ask whether your terminal may find devices on the local
  network: allow it, or two decks will not see each other.
- The DSP module compiles with Apple's clang (`gcc` on macOS is clang), and
  its profile-guided build uses clang's own with Xcode's `llvm-profdata`.
- Python packages go into `.venv/` in this folder, since Homebrew's Python
  refuses `pip install` outside a virtual environment; setup offers the exact
  command. QEMU's configure needs `distlib`, which current `pip` no longer
  carries, so the build makes itself a small venv with it in the build tree.
- Over `ssh`, with no desktop session, the decks run without a window.

## Setup and start options

```text
./setup.sh --dry-run            show every step and command, change nothing
./setup.sh --reconfigure        ask the "your setup" and "mods" questions again
./setup.sh --yes                never ask; take the defaults and the options below
./setup.sh --skip-build         leave the build out (a build tree you made yourself)
./setup.sh --rebuild            build even when the emulators are already built
./setup.sh --skip-dsp           leave the DSP module out (./start.sh says how to build it later)
  --model <id>                  the player (see Other players); asked when not given
  --firmware <file>             your update file for that player (re-installs the images)
  --key <file>                  with --firmware, for an encrypted update: the key file
                                from your own player
  --music <folder>              the rekordbox USB export to image
  --tracks <folder>             a plain folder of music to image instead, analysed by baken
  --any-firmware                with --firmware: take another version or a modded file
                                (unsupported, see the end of this page)
  --decks 1|2   --name <deck name>   --relay-port <port>
                                the "your setup" answers of the CDJ-2000NXS2
  --djlink on|off               Pro DJ Link, on the CDJ-2000NXS2, DJM-900NXS2 and Linux players
                                that have it
  --audio on|off   --controller none|<profile>|learn
                                sound and a MIDI controller (learn: CDJ-2000NXS2)
  --headphones off|<device>     the player's headphones output on a second sound device
                                (see Headphones in using-the-deck.md)
  --build-dir <dir>             where the QEMU build trees go
./setup.sh --booth              only the booth: players on a mixer that is set up
  --booth-mixer <id>            its mixer, when more than one is set up
  --ch1 <id>|none               the player on that channel; also --ch2, --ch3, --ch4
  --master default|<device>     the booth's master output, by the sound device's name;
                                --headphones and --controller are the mixer's there

./start.sh                      start what cdj.conf describes
./start.sh --model <id>         start that player
./start.sh --headphones <device>|off   the headphones' sound device, for this start
./start.sh --app | --no-app     the virtual deck app, or the plain window
./start.sh --booth [--no-app]   the booth: one window, or with --no-app one for each machine
./start.sh --web [lan]          the deck in a web page as well, this PC or the LAN (CDJ-2000NXS2)
./start.sh --service | --no-service   boot into SERVICE MODE or not (CDJ-2000NXS2)
./start.sh --net                a network card to the internet (CDJ-3000X, CDJ-3000, CDJ-1500X,
                                XDJ-AZ, OPUS-QUAD, OMNIS-DUO; not on Windows)
./start.sh stop                 stop the running decks from another shell
./start.sh --dry-run            show what would be started
./build.sh [source|patches|main|display|dsp|vm|linux|m68k|runner]   one build phase at a time
```

## Other players

Besides the [Linux players](#linux-players) below, every player is an
SH player, from one of the three SH families in [Platforms](platforms.md), or
the ColdFire CDJ-400. The XDJ-1000MK2, XDJ-700, XDJ-1000, CDJ-900NXS,
CDJ-2000NXS, CDJ-900, CDJ-2000, CDJ-850, CDJ-350 and CDJ-400 start from the
same two commands with `--model`; plain
`./setup.sh` also asks which player you want (Enter keeps the CDJ-2000NXS2).
Pass the update file as `--firmware`:

| `--model` | update file | firmware |
|---|---|---|
| `xdj1000mk2` | `XDJ1KMK2.UPD` | 1.45 |
| `xdj700` | `XDJ700.UPD` | 1.15 |
| `xdj1000` | `XDJ1000.UPD` | 1.13 |
| `cdj900nxs` | `C900NXS.UPD` | 1.31 |
| `cdj2000nxs` | `C2KNXS.UPD` | 1.44 |
| `cdj900` | `C900GUI.UPD`, `C900DRIV.UPD`, `C900MAIN.UPD`, `C900PANL.UPD` | 4.32 |
| `cdj2000` | `C2KGUI.UPD`, `C2KDRIV.UPD`, `C2KMAIN.UPD`, `C2KPANL.UPD` | 4.33 |
| `cdj850` | `C850MAIN.UPD` | 1.13 |
| `cdj350` | `C350MAIN.UPD` | 1.14 |
| `cdj400` | `CDJ400.HEX` | 1.33 |

```sh
./setup.sh --model cdj2000 --firmware path/to/C2KGUI.UPD   # the other three files beside it
./start.sh --model cdj2000
```

Setup stores the player in `cdj.conf`, so `./start.sh` alone starts it from
then on. Each of these players runs as one emulator (the `deck` launch in
[Platforms](platforms.md)) and gets the build, firmware, USB and mods steps,
then opens one window with your stick. Setup asks only for a MIDI controller,
but `CDJ_DECKS=2` and `CDJ_DJLINK=1` in `cdj.conf` start two of them on one Pro
DJ Link network (not on the CDJ-850, CDJ-350 or CDJ-400, which have no Pro DJ
Link), and
`./start.sh --app` draws a single one in the virtual deck app. The web page and SERVICE MODE are not made for these players and
are skipped. The SH7724 and SH7763 players also get the DSP module step; the
CDJ-850 and CDJ-350 run their DSP56371 inside the machine and build only the
big-endian emulator their SH-2A MAIN runs on; the CDJ-400 does the same on the
ColdFire emulator. The CDJ-400 has no screen of its own to show: the app draws
its fluorescent display from the frame MAIN sends the panel. Which players exist is whatever
has a profile, `players/<id>/model.conf`.

### The DJM-900NXS2

The one mixer setup lists, experimental. It has sound in a booth, where it mixes
what the players play (`./setup.sh --booth`, see
[A booth in one window](using-the-deck.md#a-booth-in-one-window)); on its own only
its panel works.

```sh
./setup.sh --model djm900nxs2 --firmware path/to/DJM-900NXS2_208.upd     # firmware 2.08
./start.sh --model djm900nxs2
```

<a id="linux-players"></a>

### Linux players

A Linux player (see [Platforms](platforms.md#linux-players)) sets up with the
same two commands, the XDJ-AZ for example:

```sh
./setup.sh --model xdjaz --firmware path/to/XDJAZv200.UPD --key path/to/your.key
./start.sh --model xdjaz
```

Their updates are encrypted: `--key` takes
[the key file from your own player](firmware-keys.md).

| player | `--model` | update file | firmware |
|---|---|---|---|
| CDJ-1500X | `cdj1500x` | `CDJ1500Xv110.UPD` | 1.10 |
| CDJ-3000X | `cdj3000x` | `CDJ3000Xv183.UPD` | 1.83 |
| CDJ-3000 | `cdj3000` | `CDJ3Kv364.UPD` | 3.64 |
| OMNIS-DUO | `omnisduo` | `OMNISDUOv200.UPD` | 2.00 |
| XDJ-AZ | `xdjaz` | `XDJAZv200.UPD` | 2.00 |
| OPUS-QUAD | `opusquad` | `OPUSQUADv132.UPD` | 1.32 |
| XDJ-RX3 | `xdjrx3` | `XDJRX3.UPD` | 1.20 |
| XDJ-XZ | `xdjxz` | `XDJXZ.UPD` | 1.26 |
| XDJ-RR | `xdjrr` | `XDJRR.UPD` | 1.08 |
| XDJ-RX2 | `xdjrx2` | `XDJRX2.UPD` | 1.43 |
| XDJ-RX | `xdjrx` | `XDJRX.UPD` | 2.21 |
| DJS-1000 | `djs1000` | `DJS1000.UPD` | 1.22 |
| TORAIZ SP-16 | `tsp16` | `TORAIZSP16.UPD` | 1.60 |

`./start.sh --net` gives the player a network card behind QEMU's NAT, so it
reaches the internet for its online features: the CDJ-3000X, CDJ-3000,
CDJ-1500X, XDJ-AZ, OPUS-QUAD and OMNIS-DUO. It does not work on Windows yet.

Step 2 builds three things instead of the SH emulators: the virtual machine's
QEMU (`qemu-system-aarch64`, or `qemu-system-arm` for the i.MX6 players) from
the same QEMU source, the guest kernel (kernel.org's Linux 6.12, with
the configuration in `linux/kernel/`), and the stand-in for the player's
devices (`linux/standin/`, with zig). The packaged program brings all three
prebuilt. On first start the player gets a 16 GB eMMC image in its firmware
folder, which takes only the disk space the player writes to it, on a USB
drive too.

| host | the virtual machine | the kernel and stand-in build needs |
|---|---|---|
| Windows | emulated CPU (TCG); GTK window; sound through SDL (WASAPI) | in MSYS2: `pacman -S --needed clang lld llvm gcc bc`. The kernel source has names that differ only in case, so it is built in a case-sensitive folder on NTFS, which setup makes |
| macOS, Apple silicon | the host CPU (HVF) for the arm64 players, the emulated CPU (TCG) for the 32-bit i.MX6 ones; Cocoa window; Core Audio | `brew install llvm lld make`. The kernel is built on a case-sensitive disk image in the build folder |
| macOS, Intel | emulated CPU (TCG); otherwise as above | as above |
| Linux, arm64 | the host CPU (KVM, when you may open `/dev/kvm`) for the arm64 players, TCG for the i.MX6 ones | `gcc-aarch64-linux-gnu flex bison bc`; for an i.MX6 player (32-bit arm, `MODEL_GUEST_ARCH=arm`) `gcc-arm-linux-gnueabihf` in place of the first |
| Linux, x86-64 | emulated CPU (TCG); GTK window; PulseAudio or PipeWire | as above |

On Windows and macOS clang builds both guest arches. `setup.sh` checks these
in step 1 and prints the command for what is missing. It also fetches zig
from ziglang.org into `tools/zig/` when there is no zig on PATH. The kernel's
build folder is `~/linux-build`, or `linux-build` in the folder `--build-dir`
names (`LINUX_BUILD` sets it outright); it takes about 3.5 GB, and setup
checks that its disk has room for it before the build starts. After a pull
that changed `linux/`, `./setup.sh` and `./start.sh` rebuild what changed: the
stand-in takes seconds, and the kernel is rebuilt only when its version or
configuration moved.

Unlike the USB stick, the eMMC image keeps what the player writes there, its
track caches among it, from one run to the next.

To take a Linux player off again, delete what setup and start made for it:
its firmware folder (`extract/<id>/`, or `firmware/<id>/` in the downloaded
program's data folder, with the unpacked root file system, the
`guest-initrd.cpio` start rebuilds each time and the eMMC image, up to 16 GB
once the player has filled it), the guest kernel and stand-in in
`extract/linux/<arch>/` once no player of that arch is left, and the kernel's
build folder (`~/linux-build`, about 3.5 GB, which the guest kernel does not
need once it is built).

## Another firmware version, or a modded update

A Linux player takes any official firmware you bring: the version in
[its table](#linux-players) is the one we test, and a different one is unpacked and run with a warning.

An SH player is pinned: setup refuses an update file that is not the supported
version (1.87 for the CDJ-2000NXS2, the table above for the others). To try
another version, or an update that was already modded, add `--any-firmware`
(it also forces another version onto an SH player):

```sh
./setup.sh --firmware path/to/C2KNXS2.UPD --any-firmware
```

This is **unsupported**: setup unpacks the file anyway (a file it cannot unpack
still fails) and prints which image differed; `./start.sh` sees the same from
the installed images, says so and lists what it left out. Whether the player boots depends on
how far the firmware moved from the supported one: on the CDJ-2000NXS2, 1.85
loads a track, while 1.83 boots to the player screen but did not load one.

What the emulator pokes into the firmware is looked up in the installed MAIN
image by the instructions around each place, not by address, so it follows the
firmware when it moves: the load poke, the Pro DJ Link start call, the
firmware's own MAC, the colour capability byte, the deck-ready word that the
auto-load waits for, and the place the RTOS keeps its status register (seeded
at power-on). The mods find their sites the same way. A site that is not found
exactly once is not guessed: the poke that needs it is left out and the list at
start names it.

Some things have no way to be looked up and are switched off for any other
firmware, and the start-up list says so: the log and trace taps and the play-key
holds of the test rig, the native `memcmp`/`strlen`/`memcpy` speed-ups (the
machine runs the firmware's own code, which is slower). The DSP module of the
CDJ-2000NXS2 is built from the installed firmware itself, so it follows; the
other players' modules are built for the supported firmware only.

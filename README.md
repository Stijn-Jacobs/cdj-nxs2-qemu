<h1 align="center">BoothEmu</h1>

<p align="center"><sub>previously cdj-nxs2-qemu</sub></p>

<p align="center">
<b>Run the real firmware of Pioneer DJ and AlphaTheta players on your computer.</b><br>
Load your own tracks and play them on a CDJ, an XDJ or an all-in-one.
</p>

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/img/hero-dark.webp">
<img src="docs/img/hero-light.webp" alt="A CDJ-2000NXS2 and a CDJ-3000X seen from above, side by side, PLAY and CUE lit. Their screens play: the waveforms scroll, the time counts down, and the CDJ-3000X is the master player, with the track's artwork on its jog display" width="880">
</picture>
</p>

<p align="center"><sub>A CDJ-2000NXS2 and a CDJ-3000X playing on one Pro DJ Link network</sub></p>

<p align="center">
<a href="#quick-start"><b>Get started</b></a> ·
<a href="#supported-players">Supported players</a> ·
<a href="#features">What it does</a> ·
<a href="docs/mods.md">Mods</a> ·
<a href="https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/">Patch page</a> ·
<a href="#documentation">Documentation</a> ·
<a href="https://ko-fi.com/stijn28165">Support the project</a>
</p>

<p align="center"><sub>Windows, macOS and Linux · free software, GPL-2.0-or-later · <a href="#not-included">firmware not included</a></sub></p>

The emulator stands in for the hardware inside a player, so the firmware from
the maker's own update file runs on your computer unchanged. It reads your USB
stick, loads a track, draws the waveform, counts the time down and plays the
sound. The screens above are drawn by that firmware. CDJ and XDJ players,
all-in-one systems and samplers run this way, from the CDJ-400 of 2007 to the
CDJ-3000X and CDJ-1500X of 2025.

## The virtual deck

`--app` opens a player as a drawing of the whole unit, as in the picture at
the top, with its live screen in place. The keys, jog wheel, faders and pads
work with the mouse and the keyboard. The lamps show what the firmware sends
them.
[The virtual deck](docs/using-the-deck.md#virtual-deck) has the details.

<a id="supported-players"></a>

## Supported players

<p align="center">
<picture>
<source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/img/players-narrow-dark.webp">
<source media="(max-width: 600px)" srcset="docs/img/players-narrow-light.webp">
<source media="(prefers-color-scheme: dark)" srcset="docs/img/players-dark.webp">
<img src="docs/img/players-light.webp" alt="The 25 units that setup lists, by group and state. CDJ players: supported: CDJ-2000NXS2, CDJ-900NXS, CDJ-2000NXS, CDJ-850, CDJ-350, CDJ-900, CDJ-2000, CDJ-400; experimental: CDJ-3000X (key file), CDJ-3000 (key file), CDJ-1500X (key file). XDJ players: supported: XDJ-1000MK2, XDJ-700, XDJ-1000. All-in-one systems: experimental: XDJ-AZ (key file), OPUS-QUAD (key file), OMNIS-DUO (key file), XDJ-RX3 (key file), XDJ-XZ (key file), XDJ-RR (key file), XDJ-RX2 (key file), XDJ-RX (key file). Samplers: experimental: TORAIZ SP-16 (key file), DJS-1000 (key file). Mixers: experimental: DJM-900NXS2." width="880">
</picture>
</p>

<p align="center"><sub>Every unit that setup lists is named. Eight of them are drawn.</sub></p>

**Supported** players have been worked through feature by feature; the feature
matrix below says what works on each. **Experimental** players load and play
tracks, but more of them is unfinished or untried. A player with a key in the
picture also needs a [key file](docs/firmware-keys.md) from your own unit.

<details>
<summary>Firmware versions and key files</summary>

| player | state | firmware | key file |
|---|---|---|---|
| **CDJ players** | | | |
| CDJ-2000NXS2 (the default) | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.87 |  |
| CDJ-900NXS | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.31 |  |
| CDJ-2000NXS | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.44 |  |
| CDJ-850 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.13 |  |
| CDJ-350 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.14 |  |
| CDJ-900 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 4.32 |  |
| CDJ-2000 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 4.33 |  |
| CDJ-400 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.33 |  |
| CDJ-1500X | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.10 | needed |
| CDJ-3000X | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.83 | needed |
| CDJ-3000 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 3.64 | needed |
| **XDJ players** | | | |
| XDJ-1000MK2 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.45 |  |
| XDJ-700 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.15 |  |
| XDJ-1000 | <img src="docs/img/mark-supported.svg" width="12" height="12" alt=""> Supported | 1.13 |  |
| **All-in-one systems** | | | |
| OMNIS-DUO | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 2.00 | needed |
| XDJ-AZ | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 2.00 | needed |
| OPUS-QUAD | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.32 | needed |
| XDJ-RX3 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.20 | needed |
| XDJ-XZ | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.26 | needed |
| XDJ-RR | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.08 | needed |
| XDJ-RX2 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.43 | needed |
| XDJ-RX | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 2.21 | needed |
| **Samplers** | | | |
| TORAIZ SP-16 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.60 | needed |
| DJS-1000 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 1.22 | needed |
| **Mixers** | | | |
| DJM-900NXS2 | <img src="docs/img/mark-experimental.svg" width="12" height="12" alt=""> Experimental | 2.08 | |

The DJM-900NXS2 mixes the players of [a booth](docs/using-the-deck.md#a-booth-in-one-window); on its own it has
nothing to play. The other DJM mixers are drawings or first starts:
[what each one does](docs/models.md#mixers).

The CDJ-800MK2 has a profile but is not in the list: its firmware starts and stops at NO DISC,
because its CD drive is not emulated. Pioneer DJ offers no download of its update.

</details>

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
| Pitch bend | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Vinyl / scratch | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Needle search | ❌<sup>3</sup> | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ |
| On-jog display | · | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ✅ | ➖ | ✅ | ➖ | ✅ | · | ✅ | · | ⚠️<sup>4</sup> | ✅ | ➖ | ➖ | ➖ | ✅ | ✅ |
| **Performance** | | | | | | | | | | | | | | | | | | | | | | | | |
| Hot cues | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Loops | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| Beat jump | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ➖ |
| Slip | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ | · | ✅ | · | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ✅ |
| **Interface** | | | | | | | | | | | | | | | | | | | | | | | | |
| Touch screen | ✅ | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ➖ | ✅ | ➖ |
| **Pro DJ Link** | | | | | | | | | | | | | | | | | | | | | | | | |
| Link with other players | · | ✅ | · | ✅ | ✅ | ✅ | ➖ | ➖ | ✅ | ✅ | ➖ | ✅ | ✅ | ✅ | · | ⚠️<sup>5</sup> | · | ➖ | ⚠️<sup>6</sup> | · | · | ➖ | ➖ | ➖ |

1. BEAT FX does not run in real time yet.
2. Falls behind when the computer is busy.
3. A touch on the overview is drawn but does not move the paused deck.
4. Drawn by the app, not by the player itself.
5. Joins the network but shares no tracks yet.
6. Shares its USB; playing from another player's is not confirmed.

</details>
<!-- feature-matrix:end -->

<a id="quick-start"></a>

## Get started

You need your own music, the firmware update file for your player and a recent
multi-core CPU.

<a id="download"></a>

**1. Download the program** from the
[releases page](https://github.com/Stijn-Jacobs/cdj-nxs2-qemu/releases).
The download is called CDJ-Emulator.

- **Windows:** `CDJ-Emulator-windows-x86_64.zip`. Unpack all of it, then open
  `CDJ-Emulator`.
- **macOS 15 or newer:** `CDJ-Emulator-macos-aarch64.tar.gz` for Apple silicon,
  `CDJ-Emulator-macos-x86_64.tar.gz` for Intel. Open `CDJ-Emulator.app`; the
  first time, [allow it](#macos-download).
- **Linux (x86-64):** `CDJ-Emulator-linux-x86_64.tar.gz`. Unpack it and run
  `./CDJ-Emulator` in a terminal.

**2. Answer its questions.** The first time, it asks which player you want, for
that player's update file and for a folder of music or a USB stick. The
CDJ-2000NXS2 is the default; its file is `C2KNXS2.UPD`, version 1.87, and
[Setup](docs/setup.md#other-players) names the file for every other player. It
then offers to build the [DSP module](docs/dsp-module.md), which most CDJ and
XDJ decks need for sound without gaps. That takes 15 to 40 minutes or more,
once per player.

**3. Play.** On the CDJ-2000NXS2, click the window, press `U` for the USB
stick, `↓` to a track, `Enter` to load it and `Space` to play. Click the screen
to touch it. [Using the deck](docs/using-the-deck.md#keyboard) has the keys of
every player.

<a id="macos-download"></a>

> **On macOS** the program is not signed with an Apple developer ID, so macOS
> refuses it at first. Open it once, close the warning, then click **Open
> Anyway** under **System Settings > Privacy & Security**
> ([step by step](docs/setup.md#macos-first-time)). Do this only for a copy
> from the releases page above.

The CDJ-3000, CDJ-3000X and CDJ-1500X, the all-in-ones and the samplers run
Linux inside, and their update files are encrypted: they also need a
[key file](docs/firmware-keys.md) from your own player.

For another player, type `CDJ-Emulator setup --model xdj1000` in a terminal, and
`CDJ-Emulator start --app` to open it in the
[virtual deck](docs/using-the-deck.md#virtual-deck).
[Setup in detail](docs/setup.md#with-the-downloaded-program) has the exact
command per system, where the program keeps its files and how to update it.

<a id="from-source"></a>

### Or build it from source

With Python 3.11 or newer and about 3 GB of disk (some 3.5 GB more for a Linux
player). On Windows work in the [MSYS2](https://www.msys2.org) MINGW64 shell, on
macOS install the Homebrew packages first
([per system](docs/setup.md#building-from-source)).

```sh
git clone https://github.com/Stijn-Jacobs/cdj-nxs2-qemu.git cdj-nxs2
cd cdj-nxs2
./setup.sh          # asks for the player, its update file and your music, and builds
./start.sh          # starts the player; Ctrl-C stops everything
```

<a id="features"></a>

## What it does

<a id="screenshots"></a>

### Playback

The sound comes from the player's own audio program. Tempo, MASTER TEMPO,
loops, hot cues, slip and the jog wheel work as on the unit; the
[feature matrix](#supported-players) says what works on which player. Setup
takes the folder you exported from rekordbox, or a plain folder of music files,
which it analyses itself.

### Pro DJ Link

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/img/pair-link-dark.webp">
<img src="docs/img/pair-link-light.webp" alt="Two screens of deck 2 of two linked CDJ-2000NXS2s: on the left it browses the artists on the USB stick in deck 1, on the right it plays a track loaded from that stick" width="880">
</picture>
</p>

<p align="center"><sub>Deck 2 browses the stick in deck 1, and plays a track from it</sub></p>

Two decks find each other on an emulated network. MASTER and SYNC work between
them, and one browses the other's stick and plays from it. On Windows a
CDJ-2000NXS2 can also link to rekordbox on the same PC and, with the
`ableton_link` mod, to Ableton Live.
[Pro DJ Link](docs/pro-dj-link.md) has the screens and which players link.

### A booth

`./setup.sh --booth` puts players on the channels of an emulated DJM-900NXS2,
and `./start.sh --booth` starts them together in one window. The mixer's master
is what you hear. It is experimental and needs a very fast computer:
[A booth in one window](docs/using-the-deck.md#a-booth-in-one-window) says how
far it is.

### Mods

[Mods](docs/mods.md) are small patches to the firmware itself. Two display fixes
are on from the start; the rest are off until you choose them in setup.

<!-- One mod with its picture, another one with a release that brings something new. -->
#### Highlighted mod: your set as a project in your DAW

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/img/mods/set_recorder-dark.webp">
<img src="docs/img/mods/set_recorder-light.webp" alt="An XDJ-RX3 above the set played on it, opened in FL Studio: the tracks of both decks as clips, their faders and low EQ as lanes, and the recording at the bottom" width="880">
</picture>
</p>

<p align="center"><sub>A set played on the XDJ-RX3, opened in FL Studio</sub></p>

The [`set_recorder`](mods/set_recorder/README.md) mod lets an XDJ-RX3 or a
CDJ-2000NXS2 record what you do to its USB stick. A program on your computer makes
an FL Studio project of it: each track on the time line, with its tempo, and on the
XDJ-RX3 the faders, EQ and effects. One more command writes it for Ableton Live, or as a
DAWproject for other DAWs.
[Recording a set](docs/using-the-deck.md#recording-a-set) has the steps.

#### More mods

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/img/pair-three-band-dark.webp">
<img src="docs/img/pair-three-band-light.webp" alt="The same track on a CDJ-2000NXS2, twice: the stock colour waveform on the left, the three-band waveform of the mod on the right, in blue, amber and white" width="880">
</picture>
</p>

<p align="center"><sub>The CDJ-2000NXS2's waveform, stock and with the <code>three_band</code> mod</sub></p>

- **Display:** three-band waveforms and phrase colours in the style of the
  CDJ-3000, a mark every 32 beats, BPM with two decimals.
- **Playing:** key shift, gate cue, smart cue and long beat jumps on the
  CDJ-2000NXS2, and beat jump on the CDJ-2000NXS, which has none of its own.
- **Sync:** Ableton Link, MIDI clock over USB, OSC and TCNet, so
  Live, a drum machine or a lighting desk follows the deck.

Most of them also [go into a real firmware update](docs/mods.md#patching-a-real-firmware-update)
for a player you own, with a check of the result before you flash it. The BPM
with two decimals and the two display fixes are for the emulated player only.
The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/)
does it in your browser: pick the player and its official update, switch on
mods, and download the patched file. Your file stays on your computer. No
patched update has been tried on a real player yet, so try a mod in the
emulator before you flash it.

### MIDI controllers

A MIDI controller plays the CDJs, the XDJs and the all-in-ones: the decks with
their jog wheels, loops and pads, and on an all-in-one its mixer too. The
Roland DJ-202 is included and its lights follow the player's lamps. Layouts for the DDJ-FLX4 and
DDJ-400 are there too, not tried on the units yet, and
[another controller can be learned](midi/README.md). One controller can also
[play a whole booth](midi/README.md#a-whole-booth-on-one-controller).

### Club check

```
$ python3 scripts/run/stick_check.py /e/ 900nxs nxs2 3000x
Stick: E:/, 412 tracks, 9 playlists

CDJ-900NXS: a problem
    FAIL   2 tracks: FLAC, which this player does not play
```

The quick check reads only the stick and needs no firmware. The full
[club check](docs/club-check.md) starts the players a club has, loads and plays
a track from your stick on each, and tells you per player what happened. Both
are run from the source version.

<a id="documentation"></a>

## Documentation

**Using it**

- [Setup](docs/setup.md): every step and option, and the update file of each player.
- [Using the deck](docs/using-the-deck.md): the keys, the virtual deck and its [web page](docs/using-the-deck.md#virtual-deck), [a booth in one window](docs/using-the-deck.md#a-booth-in-one-window), headphones, [recording a set](docs/using-the-deck.md#recording-a-set), [service mode](docs/using-the-deck.md#service-mode).
- [MIDI controllers](midi/README.md): mapping a controller, and the [DJ-202 on the all-in-ones](midi/dj-202.md).
- [Pro DJ Link](docs/pro-dj-link.md): which players link, rekordbox and Ableton Live.
- [Club check](docs/club-check.md): a USB stick tried on the players a club has.
- [Mods](docs/mods.md): what each mod does, and patching a real firmware update.
- [Patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/): puts mods into your own player's official update, in the browser.

**Players**

- [Bringing your player's key](docs/firmware-keys.md): the key file the Linux players need.
- [The DSP module](docs/dsp-module.md): what setup builds for sound without gaps.
- [HID mode](docs/hid-mode.md): the CDJ-2000NXS2 as a HID controller.

**Inside**

- [How it works](docs/how-it-works.md): how a player's hardware is emulated.
- [Platforms](docs/platforms.md): the families of players and their chips.

**Contributing**

- <a id="repository-layout"></a>[Repository layout](docs/how-it-works.md#repository-layout): the folders and what is in each.
- [Model profiles](docs/models.md): one file per player, and adding a player.
- [Adding a mod](docs/mods.md#adding-a-mod): the files a mod is made of.

The [documentation index](docs/README.md) lists every page.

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

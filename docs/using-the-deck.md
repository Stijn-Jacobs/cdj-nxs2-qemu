# Using the deck

[Front page](../README.md) › [Documentation](README.md) › Using the deck

How to play a running deck: the keyboard, the virtual deck app, a booth, the
headphones and SERVICE MODE. It covers every supported player. The CDJ-2000NXS2 has the most keys and
the full app; where another player differs, the section says so.

## Keyboard

No controller needed: click a deck's window and play it from the keyboard.
Each window drives its own deck. On a player with a touch screen the mouse is
the touch screen.

A one-deck player (a CDJ or an XDJ with one deck) takes this table:

| key | does | key | does |
|---|---|---|---|
| `Space` | PLAY/PAUSE | `C` | CUE (held, as on the deck) |
| `↑` / `↓` | turn the browse knob | `PgUp` / `PgDn` | ten rows at a time |
| `Enter` / `→` | push the knob: open a folder, load a track | `Esc` / `←` / `Backspace` | BACK |
| `,` / `.` | TRACK previous / next | `[` / `]` | SEARCH back / forward (held) |
| `-` / `=` | nudge slower / faster while held (`Shift` for more) | `Q` / `W` / `E` | LOOP IN / OUT / RELOOP |
| `B` | BROWSE | `M` | MENU (UTILITY) |
| `U` / `L` / `R` / `D` | USB / LINK / REKORDBOX / DISC source | `T` / `I` | TAG LIST / INFO |
| `S` | SYNC | `A` | MASTER |
| `K` | MASTER TEMPO | `P` | TEMPO RANGE |
| `V` | SLIP | `Z` | REVERSE |
| `J` | JOG MODE | | |

The samplers have a shorter table. On the DJS-1000 and the TORAIZ SP-16 `Space` is
PLAY, `↑` / `↓` turn the rotary selector and `Enter` pushes it. The DJS-1000 adds
`P` PROJECT, `L` LIVE SAMPLING, `F` PERFORMANCE FX and `R` TEMPO RANGE; the SP-16
has `PgUp` / `PgDn` and `Esc` as above. Their pads are clicked on the face in the
[virtual deck app](#virtual-deck).

### Two-deck players

An all-in-one has two decks in one window, so one `Space` cannot say which
deck to play: each side's deck has a hand of its own, and both can be played
at once.

| left deck | right deck | does |
|---|---|---|
| `X` | `.` | PLAY/PAUSE |
| `Z` | `,` | CUE (held) |
| `C` | `/` | SYNC |
| `V` | `M` | MASTER |
| `R` | `P` | SLIP |
| `A` / `S` | `K` / `L` | nudge slower / faster while held (`Shift` for more) |
| `D` / `F` | `H` / `J` | TRACK previous / next |
| `Q` / `W` / `E` | `U` / `I` / `O` | LOOP IN / OUT / RELOOP |
| `T` / `G` | `Y` / `N` | its channel fader up / down a tenth (held: all the way) |

| key | does |
|---|---|
| `↑` / `↓`, `PgUp` / `PgDn` | turn the browse knob, one or ten rows |
| `Enter` / `→` | push the knob |
| `Esc` / `←` / `Backspace` | BACK |
| `B` | BROWSE |
| `0` | SOURCE (the XDJ-RX3 browses nothing until it has picked the stick there) |
| `1`-`4` | LOAD to deck 1-4 |
| `F1` / `F3` | the left side plays deck 1 / deck 3 (four-deck players) |
| `F2` / `F4` | the right side plays deck 2 / deck 4 |
| `5` / `6` / `7` | crossfader left / centre / right |
| `Tab` | TIME MODE; held for a second, AUTO CUE on / off (the XDJ-RR and XDJ-RX2 leave the factory with it off, so a loaded track plays at once until it is turned on) |

A key works when its control is on the player; the others do nothing.

The keyboard is not the only way in. The tempo fader, the jog and the other
controls a player's keyboard map lacks are on its face in the
[virtual deck app](#virtual-deck), and the feature matrix in the
[README](../README.md#supported-players) says which of them work on each
player.

<a id="virtual-deck"></a>

## The virtual deck app

<p align="center">
<img src="img/app-deck.png" alt="The virtual deck app: a drawn NXS2-style player, a track loaded and playing, PLAY and CUE lit, a loop active" height="480">
</p>

A full player drawn around the emulated screen instead of a bare window:
source and browse keys, the rotary selector, hot cue pads, the loop section,
CUE and PLAY, a jog with its centre display, the tempo fader. Everything on
it is drawn by the app itself; no photo, logo or artwork of the real unit is
used.

```sh
./start.sh --app          # or CDJ_APP=1 in cdj.conf; --no-app for the plain window
```

With two decks both stand side by side in one window. Closing the window, or
Ctrl-C, stops the decks.

Every supported player has a face of its own in the app. On the players other
than the CDJ-2000NXS2 the app draws one deck (with two in `cdj.conf` they start
as two plain windows), its screen comes from the player's one emulator, and the
drawn controls go to the same panel port as the keyboard. The knobs that set
how fast the platter stops and starts (TOUCH/BRAKE, RELEASE/START, VINYL SPEED
ADJUST) turn with a drag up or down or the wheel. A two-deck player is drawn whole: both decks, the mixer between them and the screen; its faders and knobs
follow a drag or the wheel. On every player `F3`, or a
right-click on the screen, opens the screen in a window of its own (on a
four-deck player `Ctrl`+`F3`, `Cmd` on a Mac). The rest of this section,
and the web page, are the CDJ-2000NXS2's.

`./start.sh --web` serves the same face as a web page with the screen live in
it: open the address it prints (`http://127.0.0.1:7210/`, deck 2 at
`/?deck=2`). The keys, the rotary selector, a tap on the screen and the
keyboard work as in the app, and the lamps light. On the CDJ-2000NXS2's page the
jog wheel, the tempo fader and the vinyl speed knobs work too. The page has no sound. `--web lan` serves it on this PC's LAN address for a
tablet or a phone, with a key made at each start in the printed address;
without that key the page refuses. `--app --web` gives both.

<details>
<summary><b>Mouse and keyboard</b></summary>

| you do | the deck gets |
|---|---|
| click a key | the key, held for as long as the mouse button is |
| click REV on the DIRECTION lever | reverse, until it is clicked again; SLIP REV lasts as long as the click |
| drag the jog round | the platter turning: the rim bends the track, the top plate is touch-sensitive |
| mouse wheel over the jog | a nudge |
| wheel over (or drag) the rotary selector, click its centre | turn, push |
| drag the tempo fader | the tempo slider |
| click the screen | a touch |
| type | the [keyboard](#keyboard) map, to the deck under the mouse |
| `F2` | the screen beside the face at full size, on/off |
| `F3`, or right-click the screen | the screen in a window of its own (resizable, `F11` full screen, a click is a touch where the real screen feels one). On a four-deck player `F3` picks deck 3: use `Ctrl`+`F3` there (`Cmd` on a Mac) |

After a needle search in pause the CDJ-2000 ignores PLAY until it has found the
place, and does not remember the press: press PLAY again. The firmware does this
itself. How long it takes hangs on the DSP: without its module the emulated DSP
runs far below real time, and the search takes a good deal longer.

</details>

<details>
<summary><b>Lamps</b></summary>

The lamps are the deck's own: they light, dim, blink and change colour as MAIN's
panel-lamp frame says, and the jog's centre display
shows what MAIN sends it in the same frame: the pointer at the playing
position, the cue mark, VINYL, jog touch and the audio memory status. Keys whose report bit is decoded from
the firmware but not yet tried on a running deck carry a small amber ring;
the XDJ-1000's DIRECTION REV and JOG ADJUST (a mechanical setting on every
player) are drawn but do nothing.
Hovering a control says which is which in the status line.

</details>

<details>
<summary><b>A bigger screen</b></summary>

The NXS2's 7-inch screen is a small part of a tall deck, so a face that fits
a monitor shows it at about half size. `F3` opens a deck's screen in a
window of its own at any size (`F11` there for full screen); `F2` docks it
beside the face at its own 800 x 480 instead. The default is the decks
alone (`--screen face|dock|window|auto`, or `CDJ_APP_SCREEN`).

</details>

<details>
<summary><b>Stuck on "Waiting for the screen"</b></summary>

The screen comes from each deck's display board, a QEMU of its own. After
45 seconds without it the status strip says why, and the terminal prints the
end of that board's log (`bridge-gui-show1.log` in `/tmp`, or the system's
temp folder on Windows). `logs/app.log` (`logs/<id>-app.log` for another
player than the CDJ-2000NXS2) records every attempt the app made to reach each screen. Those two files are what to send with a bug report.
The emulator itself prints little; `CDJ_REPORT=1` brings back its exit reports
for diagnostics.

</details>

<details>
<summary><b>How it is built</b></summary>

Pillow draws the face and pygame-ce (SDL) puts it on screen; both are in
`requirements.txt`, which `./setup.sh` installs into `.venv/`. The window is
laid out in points and drawn in the display's own pixels, so on a Retina Mac
or a scaled Windows display the face is drawn at 2x (or whatever the
display's density is) rather than stretched. The face is drawn once per
window size with anti-aliasing and every lamp is a small pre-drawn image, so
a lamp or the jog costs almost nothing per frame and the time goes to the
screen: about 4 ms for an 800 x 480 frame at 2x on an Apple-silicon Mac, with
the window shown at the display's refresh rate (120 Hz there). The app talks
to the deck three ways:

- **the screen** comes from a frame file the display board writes whenever
  its picture changes (`CDJ_GUI_FRAME_FILE`, checked up to 120 times a
  second), so every frame the firmware draws is shown: with the
  `high_fps` mod about 70 a second while zoomed in on a playing track.
  QEMU's VNC server, the portable alternative, stops at 33 updates a second
  and is kept only as the fallback for an older build;
- **the touch screen and the keyboard** go over that VNC server (loopback
  only, one port per deck from 5921, or the next free one: the launcher
  tells the app which), straight into the display board's own
  touch and key handlers, exactly as with the plain window;
- **the drawn controls and the lamps** go through the controller relay, the
  same path and the same key table (`midi/cdj_actions.py`) as a MIDI
  controller, which can stay connected alongside.

</details>

### The mixer of the XDJ-XZ, XDJ-AZ and OPUS-QUAD

These three mix on their own mixer's program once setup has built its
[module](dsp-module.md): EQ, faders, SOUND COLOR FX and BEAT FX are then the
unit's own. Without the module they start with a simple mix; the start says why and, in a
terminal, offers to build the module there (no unless you answer y; answer never and it
is not asked again for that player). On
the OPUS-QUAD the mixer's knobs and faders do nothing in that simple mix. The
unit's own mixer needs a fast computer: if the sound stutters,
`CDJ_MIXER_DSP=0 ./start.sh` starts with the simple mix. The OPUS-QUAD's sound
can stutter with its own mixer on, most of all while you use the controls.

The level meters and the lamps of the mixer's keys are the ones that program
lights. On the XDJ-XZ and XDJ-AZ the X-PAD works with the mouse: press and slide
to play the chosen BEAT FX, let go to end it. On the XDJ-AZ the simple mix moves
the meters of channels 1 and 2 and the master too.

## A booth in one window

A mixer and the players on its channels, each an emulator of its own, in one
window at one scale. The mixer's master is what you hear.

<img src="img/booth.webp" alt="The booth in one window: two drawn CDJ-2000NXS2 with a test track playing on each, and a DJM-900NXS2 between them" width="800">

**What it takes**

- **A mixer:** the DJM-900NXS2, the only one that setup lists
  ([setup](setup.md#the-djm-900nxs2), experimental).
- **A player on at least one channel:** a CDJ or XDJ that needs no key file,
  already set up. The CDJ-3000, CDJ-3000X, CDJ-1500X, the all-in-ones and the
  samplers cannot go on a channel yet. Only the CDJ-2000NXS2 has been tried. A
  player that can run as two decks can be on two channels.
- **A very fast computer.** On the PC it was tried on (a Ryzen 7 5800X), a booth
  with two CDJ-2000NXS2 just ran in real time without effects. With effects on it ran
  at about 80 percent, so the sound stutters. After REVERB it stays slow until you
  use another effect. A whole booth has not been measured on a Mac. The mixing has been checked with
  test tones and in recordings of two players, not yet by ear. On Windows and Linux, on a PC with
  8 cores or more, the booth keeps one processor core for the mixer's sound
  processor; `CDJ_DSP_CORE=off` leaves the cores to the system.

Set up the players first, then the mixer; its setup ends by asking for the
booth. `./setup.sh --booth` asks again later: which player goes on which
channel, the devices for MASTER and HEADPHONES, and a MIDI controller
([options](setup.md#setup-and-start-options)). Then:

```sh
./start.sh --booth        # --no-app: a window for each machine
```

The players are numbered by their channel. Players with Pro DJ Link browse one
USB stick over the link; any other gets a copy of the stick of its own.

The window opens at once and the machines join it as they start. Closing this
window, or Ctrl-C, stops all of them.

The **?** at the bottom right, or `F1`, shows all the keys on one page.

| you do | what happens |
|---|---|
| point at a deck | it gets the blue edge, and your [keys](#keyboard) |
| `Ctrl`+`1`, `2`, `3` ..., or a click on its name in the bar at the bottom | that deck large; once more to go back |
| `Ctrl`+`0` | the same for the mixer |
| `Ctrl`+`B` | all of them again |
| click a deck that is shown as only its screen | it changes places with the deck used longest ago |
| `Ctrl`+`O`, or the small button beside its name | a window of its own for that deck or the mixer; the same again, or closing it, puts it back |

On a Mac it is `Cmd` instead of `Ctrl`.

With three or four players there is often no room to draw them all large enough: the
mixer and the two decks in use then stay, and the others show their screens.

**A second monitor** is not needed, and nothing opens there by itself. To use one,
give a deck a window of its own and drag it there; `F3` does the same for only a
deck's screen. Next time these windows open where you left them, or over
the booth's window when that monitor is not there any more.

The bar at the bottom says how each machine does. *Behind real time* beside the mixer
means that this PC is too slow for the booth: all of it, screens and music, then
runs at the speed given. Down to 96% the music is only a little slower and lower;
below that it also has short gaps.

**Mods** work in a booth as on a deck alone, and all players get the same ones: those
you said yes to in `./setup.sh`, or for one start the ones you name in front of it.
A player that a mod is not made for starts without it. The setting of a mod is the first name after `MOD_ENV=` in its `mod.conf`:

```sh
CDJ_GUI_WAVE3=1 ./start.sh --booth     # three_band
```

One MIDI controller can play the whole booth: see
[A whole booth on one controller](../midi/README.md#a-whole-booth-on-one-controller).

## Headphones

On the XDJ-RX3, XDJ-RX2, XDJ-RX, XDJ-RR, XDJ-XZ, XDJ-AZ, OPUS-QUAD, OMNIS-DUO and
DJS-1000 you can hear what you cue on a second sound device, such as a headset or a
DJ controller's headphones, while the master stays on your speakers. The player's
own CUE buttons and its HEADPHONES MIX and LEVEL knobs work as on the unit.

It has not been tried on the XDJ-RX2, XDJ-RX, XDJ-RR, OMNIS-DUO and DJS-1000.

It is off until you choose a device: connect it, run `./setup.sh --reconfigure`
and pick it from the list. Setup then asks where the master plays; Enter keeps
the default device. A controller with one 4-channel sound card is listed on
Windows and macOS as `<device> [3-4]`: headphones on its outputs 3-4, master on
1-2 unless you choose another device for it.
`./start.sh --headphones "<device>"` (or `off`) changes it for one start.

- To hear the master in the headphones, turn MIX to MASTER. If the player has a
  MASTER CUE button, switch that on too. The OPUS-QUAD has none: with MIX in the
  middle, where it starts, you hear the master as well as the cue. Turn it to CUE
  to hear only the cue.
- A device that is not connected is left out, and the master plays on without it.
- On the XDJ-XZ, XDJ-AZ and OPUS-QUAD the headphones come from the mixer's own
  program. While a start uses the simple mix, because setup has not built
  [its module](dsp-module.md), they are silent.
- A Bluetooth headset is too late to beatmatch on.

## Recording a set

The XDJ-RX3, the XDJ-XZ and the CDJ-2000NXS2 can record a set as you play it, with
everything the decks did and on the XDJ-RX3 and XDJ-XZ the mixer too, so that the mix can be
rebuilt from its tracks in a DAW. The player writes the recording to its stick, and
`recset.py` on your computer makes the project of it.

1. Switch the `set_recorder` mod on: say yes to it in `./setup.sh`, or start with
   `CDJ_SET_RECORDER=1 ./start.sh`.
2. Record. On the XDJ-RX3 and XDJ-XZ press MASTER REC to start and to stop. On the
   CDJ-2000NXS2 hold TAG LIST and INFO together for a second.
3. Close the player. The start says where the stick with the recording is.
4. `python mods/set_recorder/recset.py <that stick> my-set`

[The mod's page](../mods/set_recorder/README.md) has the steps for each player, two
decks, and what to do when something goes wrong. Sets you recorded with an
earlier version stay usable.

### What you get

The set folder holds:

- `master.wav` (XDJ-RX3 and XDJ-XZ): the WAV the player recorded.
- `set.jsonl`: one line for each change, with its time in the recording: the
  tracks loaded, where each deck is in its track, jumps, loops, tempo, key lock,
  trims, EQs, faders, the crossfader and the effects. Hot cues you play and
  TRACK MARKs are markers in the project. Gains are as heard, not
  as knob positions.
- `tracks/`: copies of the tracks you loaded, off the stick.
- `deck1-1.wav` and so on (XDJ-RX3): the decks as you heard them while an effect
  worked on them, about 21 MB for each minute of that. The project plays these in the
  place of the tracks there; `recset.py --effects none` leaves them out of it, and `--effects daw`
  makes those that the DAW has itself with its own plugins.
- `<folder name>.flp`: the set as an FL Studio project, written with
  the set: each track on its own playlist track, in one tempo, with loops
  and jumps as cuts, the mixer controls you moved as automation, and the recording
  itself, muted, on `RECORDING`: solo it, or everything is heard twice.
  Open it in FL Studio 2024 (the trial cannot reopen a project it saved). [What it holds and what it
  leaves out](../mods/set_recorder/README.md).

For another DAW, write a Live Set (Ableton Live 11 and later) or a DAWproject from the
same folder. Live 12 opens the first; the second has not been opened in a DAW yet:

```sh
python mods/set_recorder/daw/set2als.py <the set folder>
python mods/set_recorder/daw/set2dawproject.py <the set folder>
```

If the project cannot be written, the set is kept and `recset.py` prints
the command that writes it again.

The samplers, the microphone and AUX are heard in `master.wav` only. A minute of it
takes about 10 MB.

## Service mode

```sh
./start.sh --service      # or CDJ_SERVICE=1 in cdj.conf; --no-service overrides it
```

SERVICE MODE is the CDJ-2000NXS2's only so far; the other players start
normally and ignore the flag.

This is the service manual's own diagnostic screen: on real hardware you get
it by holding **TEMPO RANGE** and **MEMORY** while powering the unit on, until
the Pioneer logo clears, and this flag does exactly that at boot. The screen
lists BUTTON, JOG, ENCODER, NEEDLE, SLIDER VOLUME, JOG TOUCH VOLUME and JOG
RELEASE VOLUME; press or move a control and its own row lights up, so it is a
live test of every input rather than the player screen.

Both keys release once the logo clears, so nothing stays held down and the
rest of the deck is otherwise normal.

By default every run boots from a shared, throwaway flash image, so nothing you
change in SERVICE MODE (or anywhere else) survives past Ctrl-C. With
`PERSIST=1` a deck keeps its own flash image between runs
(`extract/flash-<tag>.bin`), the same as a real unit's memory: a setting
changed in SERVICE MODE on a persistent deck stays changed.

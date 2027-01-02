# Mods

[Front page](../README.md) › [Documentation](README.md) › Mods

Optional changes to the firmware, each with a folder of its own under `mods/`
(see [adding a mod](#adding-a-mod)). Two small display fixes are on by default;
the mods below are off until you switch them on. Setup and start offer a player
only the mods made for it, and name in one line the ones that are not: a mod
switched on for another player (in `cdj.conf` or the environment) is left off.

**For your own player:** the [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts mods
into its official update, in the browser. The commands that do it, and the ones for
a mod of your own, are in [`modtools/`](#the-tools).

**CDJ-2000NXS2**

| mod | what it does |
|---|---|
| [`high_fps`](../mods/high_fps/README.md) | Draws the zoomed waveform about twice as often (on by default). |
| [`live_clock`](../mods/live_clock/README.md) | Repaints the clock on every frame instead of about three times a second (on by default). |
| [`three_band`](../mods/three_band/README.md) | Three-band waveforms (low blue, mid amber, high white), CDJ-3000 style, from the track's own 3-band data. |
| [`phrase`](../mods/phrase/README.md) | A coloured phrase band under the overview, CDJ-3000 style, from the track's phrase analysis. |
| [`phrase_grid`](../mods/phrase_grid/README.md) | A mark every 32 beats of the beat grid, on the zoomed waveform and under the overview, also for tracks without phrase analysis. |
| [`bpm_decimals`](../mods/bpm_decimals/README.md) | The BPM with two decimals (126.05 where the player shows 126.1), up to 199.99 BPM. |
| [`osc`](../mods/osc/README.md) | Beats, state and transport events as OSC messages, for lighting desks and scripts. |
| [`usb_midi`](../mods/usb_midi/README.md) | MIDI clock and Start/Stop over the rear USB-B port, so a DAW or drum machine follows the deck. |
| [`ableton_link`](../mods/ableton_link/README.md) | Joins Ableton Link, so Live or any Link app follows the deck's tempo and beat. |
| [`tcnet`](../mods/tcnet/README.md) | A TCNet Master node, so ShowKontrol, Resolume and other TCNet receivers follow the deck. |
| [`gate_cue`](../mods/gate_cue/README.md) | Gate Cue, CDJ-3000 style: from pause, a hot cue pad plays only while held and letting go returns to the cue. |
| [`smart_cue`](../mods/smart_cue/README.md) | Smart Cue, CDJ-3000X style: a hot cue that is called or set also becomes the cue point, so CUE returns to it. |
| [`beat_jump_long`](../mods/beat_jump_long/README.md) | Long beat jumps, CDJ-3000 style: the 2 and 4 beat jump keys jump 32 and 64 beats. Where the player cannot jump that far, they jump 2 and 4 beats as always: on a track without a beat grid, below 80 BPM, near the start or end of a track, or when too little of it is loaded; 64 beats forward seldom work for that reason ([more](../mods/beat_jump_long/README.md)). |
| [`key_shift`](../mods/key_shift/README.md) | Key shift, CDJ-3000 style: hold MASTER TEMPO and press pad A or B to move the key a semitone down or up, pad C to reset, while the tempo stays put. |
| [`serato`](../mods/serato/README.md) | Serato DJ Pro sees the deck as a CDJ-3000X and shows its browse list, detail waveform, beat boxes and key on it. |

**XDJ-RX3 and CDJ-2000NXS2**

| mod | what it does |
|---|---|
| [`set_recorder`](../mods/set_recorder/README.md) | Records the set you play as a project for a DAW, started and stopped with MASTER REC (XDJ-RX3 and XDJ-XZ) or TAG LIST and INFO held for a second (CDJ-2000NXS2). Used on emulated players only. |

**XDJ-XZ**

| mod | what it does |
|---|---|
| [`mixer_knobs`](../mods/mixer_knobs/README.md) | The mixer's knobs and faders for `set_recorder`. An option of the recorder, on with it. Not yet proven in a real player's own updater, so no update with it is offered. |

**CDJ-2000NXS2**

| mod | what it does |
|---|---|
| [`set_recorder_screen`](../mods/set_recorder_screen/README.md) | Not finished. Shows on the deck's own screen what `set_recorder` is doing: recording and for how long, which players are recorded exactly or roughly, and when it stopped by itself. Works only together with `set_recorder`. |

**CDJ-2000NXS**

| mod | what it does |
|---|---|
| [`beat_jump`](../mods/beat_jump/README.md) | Beat jump on the player that never had it: hold QUANTIZE and press CUE/LOOP CALL, SEARCH, TRACK SEARCH or LOOP IN/OUT to jump 4, 8, 16 or 32 beats back or forward, on the beat and without a gap. |

**XDJ-700**

| mod | what it does |
|---|---|
| [`track_filter`](../mods/track_filter/README.md) | A long press of INFO in the track list shows only tracks within 6 % of the loaded deck's BPM. |
| [`key_shift`](../mods/key_shift/README.md) | Key shift, CDJ-3000 style: hold MASTER TEMPO and touch pad A or B on the PERFORM screen to move the key a semitone down or up, pad C to reset. |

**CDJ-850**

| mod | what it does |
|---|---|
| [`tempo_wide`](../mods/tempo_wide/README.md) | WIDE tempo on USB: TEMPO cycles ±6 % → ±10 % → ±16 % → WIDE (±100 %) → ±6 %, and enables overflow-safe WIDE pitch scaling on USB. |
| [`dsp_probe`](../mods/dsp_probe/README.md) | DSP56371 segment probe: routes a main-loop NOP slot in the audio DSP program through an unused vector subroutine (`P:$0080`). |

**XDJ-AZ, CDJ-1500X, OPUS-QUAD, CDJ-3000X**

| mod | what it does |
|---|---|
| [`high_fps`](../mods/high_fps/README.md) | Lets the player repaint up to about 60 times a second: on every refresh of its panel instead of every second one, on the CDJ-3000X every 16 ms instead of 21 (on by default). |

**Every other player** has no mod yet. The firmware patches above are code written for one player's
firmware and verified against it; another player needs
its own. A mod runs only on the players its `mod.conf` lists in `MOD_MODELS`, or with `MOD_DATA` those it has a
folder with that file for.

Each mod has a page of its own: its knobs and what it patches. `osc` needs a relay on the emulator
(`python3 scripts/net/osc_relay.py`, see its page); `ableton_link` is reached
through [a TAP adapter](pro-dj-link.md#rekordbox-ableton).

<a id="the-tools"></a>

**The tools** are in `modtools/`, apart from the mods, which are all that is in
`mods/`. Earlier releases had these commands as `mods/<name>.py`.

| command | what it does |
|---|---|
| `modtools/patch_update.py` | writes mods into a real firmware update ([below](#patching-a-real-firmware-update)) |
| `modtools/validate.py` | checks a patched update before you flash it |
| `modtools/install_mod.py` | puts a mod on a player, in its memory or as an update |
| `modtools/patch_image.py` | patches an unpacked MAIN or display image, as the launcher does at start; the mods you name say which. `patch_main.py` and `patch_gui.py` are the same for one of the two |
| `modtools/assemble.py` | assembles a mod's routines ([adding a mod](#adding-a-mod)) |

<a id="usb-midi-host"></a>

**Testing `usb_midi` against the host.** The rear USB-B port is relayed by the
machine's built-in host: start the deck with `CDJ_USBF_HOST=27020` (deck 1;
deck 2 uses 27021) together with `CDJ_MAIN_USBMIDI=1`, for example
`CDJ_USBF_HOST=27020 CDJ_MAIN_USBMIDI=1 bash scripts/run/rig.sh show`.
`python3 scripts/net/usb_midi_port.py --count` then prints the messages per
second by status byte, and `--monitor` one line per message. To have Windows'
own MIDI stack read the clock instead, put
`python3 scripts/net/usbip_server.py` in front of the same port and run
`usbip.exe attach -r 127.0.0.1 -b 1-1` ([usbip-win2](https://github.com/vadimgrn/usbip-win2));
the deck shows up as a "CDJ-2000NXS2" device with a MIDI port that any MIDI
monitor can open. Attach after the deck has booted, and check `usbip port`
first so the deck is not attached twice. The bridge keeps at most 256 unread
packets per endpoint, so a monitor that reads slower than the clock loses
messages. The relay is covered in [HID mode](hid-mode.md).

`./setup.sh` shows the defaults (step 7) and either takes them or asks about
each one, and saves your answers to `cdj.conf`; `./setup.sh --reconfigure`
asks again. You can also edit `cdj.conf` directly,
or override any of them for one run with the environment, e.g.
`CDJ_GUI_FRAME_MS=0 ./start.sh` (a caller's own environment always wins over
`cdj.conf`).

[SERVICE MODE](using-the-deck.md#service-mode) is a separate boot option, not a mod: it changes
what the deck boots into, not how it behaves once it is up.

## Two ways to put a mod on a real player

Both ways are also on the [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/),
with nothing to install: it reads your update file in the browser and sends it
nowhere. Its memory way needs Chrome or Edge on a computer. The commands below
do the same from a terminal.

`modtools/install_mod.py` puts a mod on a player and lets you pick how:

| | what it does | how to undo it |
|---|---|---|
| **memory** | writes the mod into the running player over a USB cable | switch the player off |
| **update** | writes the mod into a firmware update (`.UPD`) that you flash | flash the official update, [with its version raised where the player asks for a newer one](#what-the-players-updater-does-with-the-file) |

Memory is the default for a mod that can go in that way; nothing is flashed,
so try a mod like this first. You do it again after every power-on. Update is
for a mod you want to keep, and the only way for most mods today:

| CDJ-2000NXS2 mod | memory | why not |
|---|---|---|
| `beat_jump_long`, `gate_cue`, `smart_cue` | yes | |
| `osc`, `ableton_link`, `tcnet`, `usb_midi` | not yet | all in MAIN, but not checked for going in while the player runs |
| `three_band`, `phrase`, `phrase_grid`, `bpm_decimals`, `serato` | no | they also change the display board, which the USB port does not reach |
| `key_shift` | no | it changes the audio DSP's program, which is loaded once at start-up |

On the XDJ-700 neither mod can go in this way: `track_filter` hooks code that
runs once at start-up, and `key_shift` is in the DSP program. The CDJ-850 and
CDJ-350 have no command that writes memory. The other SH-4 players have the
same USB commands as the CDJ-2000NXS2. Of those only the CDJ-2000NXS has a mod,
and `beat_jump` changes its DSP program too, so it goes in by update only.

**THE MEMORY WAY HAS NOT BEEN TRIED ON A REAL PLAYER BY THIS PROJECT**, only
on the emulated one, over its USB port. If you have a CDJ-2000NXS2 on firmware
1.87 and want to be the first, go in this order and stop at the first message
you do not expect. Use a player you can spare, with nothing playing to an
audience, no rekordbox, Serato or other DJ program running, and only this one
player on USB:

```sh
python -m pip install hidapi
# 1. only looks, writes nothing
python modtools/install_mod.py --install memory --firmware C2KNXS2.UPD --check beat_jump_long
# 2. runs the helper routine with nothing to change, and takes it out again
python modtools/install_mod.py --install memory --firmware C2KNXS2.UPD --self-test beat_jump_long
# 3. with a track loaded and paused: the mod that only changes a table
python modtools/install_mod.py --install memory --firmware C2KNXS2.UPD beat_jump_long
# 4. out again, without switching the player off
python modtools/install_mod.py --install memory --firmware C2KNXS2.UPD --remove beat_jump_long
# 5. the mod that adds code
python modtools/install_mod.py --install memory --firmware C2KNXS2.UPD gate_cue
```

Then switch the player off and on, and run step 1 again: it has to say that
the code is as in the firmware file. Tell us what each step printed. If the
player hangs, switch it off; nothing of this is kept.

`C2KNXS2.UPD` is the update the player runs. The player is on the cable that
goes from its rear USB-B port to the computer. On Linux, reading a HID device
as a normal user needs a udev rule for vendor `2b73`.

What keeps it safe: the tool asks the player for its version and reads every
byte it is about to change, and stops when one is not what the firmware file
says. It can send five commands, none of which touches the flash, and writes
only inside the part of RAM the firmware runs from. The mod's routines go into
unused room and are read back before anything calls them; then a small helper
on the player (`modtools/memory/main_livepatch.s`) changes all the code in one go with
interrupts off, and only while no task of the player is in the middle of it.

The emulated player takes a mod the same way: start it with
`CDJ_USBF_HOST=27020` and give `install_mod.py` `--emulator 27020`.

`python modtools/install_mod.py --list` shows which way each mod can go.

The USB commands were first described by
[Thomas Geraghty](https://github.com/Thomas-Geraghty/pioneer-dj-usb-shell), and
[xdj-mod-studio](https://github.com/inter55/xdj-mod-studio) puts mods into an
XDJ-700's memory with them. Both were read, no code was taken over.

## Patching a real firmware update

In the browser: the [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/)
writes the same bytes as the command in this section, for the players in its
list. For the XDJ-RX3 [every file in the update is the same](#linux-player), but the
browser packs the changed one in its own way.

`three_band`, `phrase`, `phrase_grid`, `osc`, `usb_midi`, `ableton_link`, `tcnet`,
`gate_cue`, `smart_cue`, `beat_jump_long` and `track_filter` are firmware code patches, not emulator knobs: the launcher applies the display ones to a copy of
the display image at boot and the MAIN ones to a copy of the MAIN image
(`modtools/patch_image.py`), the same code a real update would carry.
`modtools/patch_update.py` makes the same patches to a real Pioneer `.UPD` file, so
they end up on an actual player instead of a copy this emulator throws away on
exit. If the disk fills or the run is stopped, no half-written file is left under
the output's name. Each mod's page gives its command, for example:

```sh
python modtools/patch_update.py C2KNXS2.UPD C2KNXS2-link.UPD ableton_link
```

An update whose container is a flat flash image (the CDJ-850 and CDJ-350) is
read and written through the converter its model profile names
(`MODEL_CONTAINER`). Two checks of the player's own updater matter when you
flash the result: its service-mode updater skips an update whose version string
equals the running one and reports it done, so give the output a bumped version
(`patch_update.py --model cdj850 --version 1.14 ...`); and the boot loader only
checks the 16-bit sum of the packed MAIN, which is why `validate.py` walks the
code the boot and the update mode still need.

MAIN has no scatter-load table of its own: it runs in place, so a mod's routine
goes straight into a run of erased flash inside its own address space rather
than being copied out to RAM the way a display patch is. A MAIN image with no
erased run worth the name gets its room from a cave instead (see
[Adding a mod](#adding-a-mod)).

Only a mod that is an actual firmware code patch is offered this way. An
emulator-only knob such as `high_fps` or `live_clock` has nothing to write into
a real update, and does not appear. `bpm_decimals` is refused, because it is not
[shown safe](../mods/bpm_decimals/README.md) for a real player. `python modtools/patch_update.py --list` shows
what is available (`--model xdj700 --list` for another player) and which firmware version it was verified against; a
mismatched version is refused unless you pass `--force-version`.

**Combining mods.** Name as many as you like in one command, e.g.
`python modtools/patch_update.py C2KNXS2.UPD mod/C2KNXS2.UPD three_band osc ableton_link`.
Each name brings every patch its `mod.conf` switches on. All routines
of one image are placed in a single pass into one free area, so they cannot
overlap, and mods that hook the same spot in the firmware share it: the spot
is replaced once by a stub that runs the original code and then each mod in
turn. The launcher combines the mods you switched on the same way.

**Labels and the way back.** On a player whose updater writes only a newer
version, the tool raises the label of each part it changes by a fourth digit
(`Ver1.871`); the program, and the version the player shows, stay the same.
`--keep-label` leaves the labels as they were. To go back to the maker's
program, make the maker's file with raised labels and install it like any
update:

```sh
python modtools/patch_update.py --raised-stock C2KNXS2.UPD back/C2KNXS2.UPD
```

**This is untested on real hardware.** No patched file has been tried on a real
player. A wrong flash can leave a player dead. If you put this file on your
player, you do so at your own risk. Keep the original file, and expect that a
mistake here could mean a trip through service mode's recovery path, or worse.

**A mod that changes the display is the bigger risk.** On the CDJ-2000NXS2 the
task that writes the display's flash is part of the display program it
replaces. If the update is cut off, or the changed program does not start, the
display may stay dark and the maker's file may not bring it back. This was read
in the firmware and not tried.

### What the player's updater does with the file

You install a patched file the way you install the maker's update: put it on a
USB stick under the name in the table, switch the player on with the two keys
held, and let it finish.

| player | keys held at power-on | file name on the stick | does it install a version it already has? | keys that install any version |
|---|---|---|---|---|
| CDJ-2000NXS2 | MEDIA SELECT/USB and RELOOP | `C2KNXS2.UPD` | no, only a newer one | MEDIA SELECT/USB, RELOOP and USB STOP |
| CDJ-2000NXS | USB and RELOOP/EXIT | `C2KNXS.UPD` | no, only a newer one | USB, RELOOP/EXIT and USB STOP |
| XDJ-700 | IN and RELOOP/EXIT | `XDJ700.UPD` | no, only a newer one | IN, RELOOP/EXIT and USB STOP |
| CDJ-850 | USB and RELOOP/EXIT | `C850MAIN.UPD` | no, only a different one | BACK and RELOOP/EXIT |
| XDJ-RX3 | USB1 STOP and RELOOP/EXIT | `XDJRX3.UPD` | yes | not needed |
| XDJ-XZ | USB1 STOP and the right deck's RELOOP/EXIT | `XDJXZ.UPD` | no, only a newer one | USB1 STOP and the right deck's CALL ► |

A player that does not install a file leaves its firmware as it was. Nothing
breaks, but the mod is not there either.

**Only a newer one.** The patched file therefore has to look newer than the
firmware on the player. The tool and the patch page add a digit to the version
of each part they change, 1.87 to 1.871. The player still shows 1.87, it takes
the next patched file too, and the maker's next update still counts as newer.

To remove the mod, install the maker's file with the same digit added. The
unchanged maker's file is skipped, because 1.87 is not newer than 1.871.
`patch_update.py --raised-stock` and the patch page both make that file.

**The whole file at once.** The XDJ-XZ looks at one version for the whole file, and
a patched file keeps the maker's. On a player that runs that version already, use
the keys of the last column, both for a patched file and to put the maker's back.
No patched file is [offered for it](#a-linux-player) yet.

**Only a different one.** On the CDJ-850, give the patched file a version of its
own with `--version`. The maker's file then differs from it and installs over it.

**Installing any version.** Hold the keys in the last column instead of the usual
ones. The player then skips its version check and writes every part of the file,
so the unchanged maker's file goes back in this way too. On the CDJ-850 that
includes the program that starts the player, which the tool leaves as the maker
made it: a power cut during that write can leave the player dead.

**Panel and drive.** A CDJ-2000NXS2 file also holds firmware for the front panel
and the disc drive. The tool leaves both as the maker made them, and the player
does not write them again when it already has them. The keys for any version write
every part.

**How sure this is.** The rules come from reading the updaters' code, and most of
the keys from the maker's manuals and update guides. One owner
has reported installing their own modded file on a real XDJ-700 with the keys for any
version; the rest has not been tried on a real player. In the emulator, the CDJ-2000NXS2's own updater has installed a
patched main part; a patched display part has not been tried there. The XDJ-XZ's own
update program has installed patched files and put the maker's back, with the
player's flash and front-panel chips imitated.

**Checking an update someone else modded.** One command checks any `.UPD`
before you flash it, ours or not:

```sh
python modtools/validate.py downloaded.UPD
python modtools/validate.py --stock official/XDJ700.UPD downloaded.UPD   # name the official file yourself
```

The player and version are read from the file's own section labels (for the
CDJ-2000 and CDJ-900, whichever of their four files you name). If the file is
byte for byte the official update, it says so and passes. Otherwise it looks for
the official file of that player and version in the folder of the file, in `fw/`
and in the player's firmware folder, and compares. A modded file never has the
official checksums, so none are compared with the official ones: every
checksum in the file (S-record lines, section CRC-16, packed MAIN sum, emergency
image sum) is recomputed from the file's own bytes and has to agree with what
the file stores. Then it prints what changed (sections, size growth, the
firmware address ranges, whether our patcher writes the same bytes) and fails a
change that lands in code the boot, the updater, the panel, the display link or
the USB stick can run, a rewrite of existing code bigger than a call site, a
write into "erased" bytes that something points at or a task can reach, and a
packed MAIN that no longer fits the updater's window. A player nobody wrote
patches for is checked the same way, from the erased bytes and the tasks in the
image.

| exit | meaning |
|---|---|
| 0 | safe as far as this checks |
| 1 | a check failed; do not flash |
| 2 | not shown safe: nothing failed, but there is no official copy of that version to compare with (only the checksums and the updater's window were checked), or a write could not be proven |

NOT CHECKED, and printed after every run: indirect calls through RAM tables
(the code a task reaches is a lower bound), what the firmware itself writes
into a span at run time, that the boot loader and emergency updater in your
unit are the ones in the file, whether the updater takes an update of equal
version, and the display image's boot path (no call graph). Nothing here boots
the file. A pass does not replace testing on a real deck, with a way back
(the official file and service mode) at hand.

**Then run it.** `mod_check.py` boots a modified MAIN image beside the
installed stock one on a one-window deck, takes its pictures at the same points
in both (idle, the browser, a cued track, the menus), and passes when the image
matches stock outside the `--allow` regions the change is meant to touch:

```sh
python scripts/dev/test/mod_check.py --model cdj900nxs my_main.bin /tmp/check \
    --allow 131,144,662,262
```

`<out>/summary.txt` gives a verdict per picture and `<out>/diff/` marks every
difference; `mod_check.py --help` has the steps and the verdicts.

<a id="adding-a-mod"></a>

## Adding a mod

Everything about one mod sits in its own folder, with a folder per player it
patches:

```
mods/track_filter/
  mod.conf                  its row: knobs, on/off values, default, players, description
  README.md                 its page
  xdj700/
    patch.py                where each routine hooks the firmware and what it imports
    main_trackfilter.s      a MAIN routine (gui_<name>.s for the display)
    main_trackfilter.bin    the same, assembled (assemble.py)
```

The tools find mods by these folders: setup reads every `mod.conf`, and
`patch_image.py`, `patch_update.py` and the validator read every
`<player>/patch.py`. A `patch.py` holds a `MODS` dict, one `sigpatch.Mod` per
routine, keyed by the routine's name, whose knob is `CDJ_MAIN_<NAME>` or
`CDJ_GUI_<NAME>` (list them all in `MOD_ENV`, joined by `+`). What a mod finds
in the firmware by signature and needs only for itself stays in its own
`patch.py`. What several mods of one player share lives in
`players/<player>/firmware.py`, where each mod imports it from: the image profile,
a hook site two mods sit on (both are then called from one stub at that site),
and an address more than one mod imports (`malloc`, `free`, the tick word, the
UDP send wrapper, ...). Words a mod's routines hand each other at the end of
the free space (`FreeEnd`) belong to that mod; no two mods may take the same
bytes, which the tests check.

The pages that patch in a browser build their lists from the same folders.
`MOD_NAME`, `MOD_BLURB` (the sentence the mod is listed with) and `MOD_GUIDE`
(what a DJ needs to know: what shows, which keys, what a track needs) in
`mod.conf` are their words; left out, the name is made from the folder's and
`MOD_DESCRIPTION` stands for the two texts. `MOD_WITHHELD="<why>"` is for a mod
that is not ready for a player: the patch page lists it greyed with that reason,
and `patch_update.py` writes it into no player's update.
With `MOD_PAGE=no` the page does not list it at all. `CDJ_PATCH_WITHHELD=1` lets
it into an update after all, to try that in the emulator.

`MOD_STICK=keep` is for a mod that writes to the stick what its user wants to have:
a start with it on keeps what the player wrote (`MEDIA_COPY=keep`, [setup](setup.md)).

A mod stands on its own. For the rare one that is of no use without another,
`MOD_NEEDS=<mod>` names that other one. Setup offers it only once that one is
chosen, a start and `install_mod.py` refuse it alone, `patch_update.py` does so
unless the update holds the other one already, and on the patch page it can be
ticked only after the other one.

`MOD_MEMORY` in `mod.conf` names the players whose running firmware can take
the mod over USB (`install_mod.py`). Leave it out unless all of the mod is in
MAIN and nothing in it counts on start-up: a hook has to sit on code that runs
again and again, a table must be read at every use, and a routine must work
from whatever its `FreeEnd` words were left at. `check.json` then lists the
steps of that check as `"memory"` (without the mod, `{"memory": "install"}`,
with it, `{"memory": "remove"}`, without it) and `"restarted"`; a step with
`"never": true` passes when its conditions are not met.
`release_check.sh --mod <mod> --install memory` runs them. An emulator-only knob (`high_fps`) has just its
`mod.conf` and page.

<a id="linux-player"></a>

### A Linux player

A Linux player's program is patched in its virtual machine as it starts, by
the stand-in the guest loads into it ([Linux players](platforms.md#linux-players)),
not in its update file, which is encrypted. A mod adds rows to the player's
stand-in table, in its folder for that player:

```
mods/high_fps/
  mod.conf                  MOD_MODELS=cdj2000nxs2,xdjaz,...
  xdjaz/
    standins.tbl            rows added to the XDJ-AZ's stand-in table
```

The rows have the form of `linux/families/<family>/standins.tbl`, kind
`patch`: `sig=<words> off=<n> new=<word> knob=<name>` writes the 32-bit
instruction `new` at the word `off` bytes into the code `sig` names.
`knob=` is one of the knobs in the mod's `MOD_ENV`. The launcher passes the
knob on the guest's kernel command line and the stand-in writes the row only
while it is set and not 0, so switching the mod needs no new guest image.

A row names its site by the player's own instructions there, not by an
address, so a new update of the player needs no new row as long as that code
is still in it. `sig=` is a comma-separated list of 32-bit words as the
player holds them; a `?` is a hex digit the code may have otherwise (the
offset of a branch, `adrp` or literal load, which moves between builds) and
`*<n>` is n words of anything. `new=bl@<n>` writes a call to wherever the
call `n` bytes into the signature goes. When the launcher builds the guest
image it looks for the signature in the player's executable segments
(`linux/sites.py`) and puts the row in the guest's table with the address it
found and the two words before and at it. A signature found other than
exactly once leaves its row out, with `stand-in <row> left out: ...` on the
launcher's output, and the player starts without it. The stand-in in turn
writes a site only while the running player holds those two words there, and
otherwise logs `standin <row>: not the code the mod was made for ..., left
alone` to the player's console log (`logs/<model>.log`).

The XDJ-RX3 is the one Linux player `patch_update.py` can write an update for.
The update is encrypted, so it needs the key of your own player, the file setup
takes:

```sh
python modtools/patch_update.py --model xdjrx3 --key <key file> XDJRX3.UPD mod/XDJRX3.UPD sync_fix
```

`sync_fix` adds a check that is missing from the player's SYNC code, without
which it can stop at the first PLAY with two decks loaded. The emulator always
applies it; an update only gets it when you name it. Only the program changes
(`modtools/patch_linux.py`), and no other file of the update. The archive it is
in keeps its place when it fits there; else it goes to the end of the update,
which is then larger than the maker's. Before anything is written the result is opened again with
the key and compared with the original. An update of another version, or one
somebody else changed, is refused, and so is a mod that sets `MOD_WITHHELD`.

A mod with a library of its own for the player (`mods/<mod>/<player>/preload.c`)
has it there built as well, `preload.so`: copy it from what
`linux/standin/build.sh` makes. In an update it lies beside the program, and the
player's own start script starts
[`program.start`](../linux/program.start) in the program's
place. That tries the library on `/bin/true` first. After three starts that did
not last a minute it leaves the library out, so that a broken one cannot keep
the player from starting. The emulator does the same with the same two files while the mod
is on. The profile names the start script
(`MODEL_UPDATE_START`).

Before it writes anything, the player tests an update file for its model name
and a CRC-32 over the whole file, and no signature. That test, run from the
maker's update on a computer, accepts a patched file and refuses a damaged one.
The updater was only read: it [compares no
version](#what-the-players-updater-does-with-the-file), and it reads the player's
program back from the flash and compares it with the file. None of this was
tried on a player.

The updates of the CDJ-3000, CDJ-3000X, CDJ-1500X and OMNIS-DUO are signed by
their maker, and the players of the XDJ-AZ and OPUS-QUAD are built into the
kernel: none is made for those.

For the XDJ-XZ an update can be written, with the program of the mixer's own chip in
it as an option (`--without mixer_knobs` leaves that out), but `patch_update.py`
refuses unless `CDJ_PATCH_WITHHELD=1` is set, and the patch page does not offer it.
In the emulator the player's own update program wrote such a file, the player ran from
what it wrote, and the maker's file went back over it with the settings kept. The chip
that starts the update mode was only read. The mixer's chip does not check what was
written to it: a write that goes wrong there leaves the player without sound until the
file is written again.

What a failed update does to an XDJ-RX3 was read in its code and never tried:
its update mode is in the kernel, which is not changed, and a failed update
leaves the old kernel in use, so the player can still be given the maker's
update, but it does not start normally until then. Like every patched update
this one is [untested on real hardware](#patching-a-real-firmware-update).

To start the emulator from it, install it with setup's `--any-firmware`: setup
knows the maker's update by its checksum.

### What a mod author needs per player

| player | MAIN CPU | MAIN byte order | firmware mods target | update file(s) | DSP program mods |
|---|---|---|---|---|---|
| CDJ-2000NXS2 | SH-4A (SH7724) | little | 1.87 | `C2KNXS2.UPD` | yes (C6655 boot table) |
| CDJ-2000NXS | SH-4A | little | 1.44 | `C2KNXS.UPD` | no |
| CDJ-2000 | SH-4A | little | 4.33 | `C2KGUI.UPD`, `C2KDRIV.UPD`, `C2KMAIN.UPD`, `C2KPANL.UPD` | no |
| CDJ-900NXS | SH-4A (SH7724) | little | 1.31 | `C900NXS.UPD` | no |
| CDJ-900 | SH-4A | little | 4.32 | `C900GUI.UPD`, `C900DRIV.UPD`, `C900MAIN.UPD`, `C900PANL.UPD` | no |
| XDJ-1000 | SH-4A (SH7724) | little | 1.13 | `XDJ1000.UPD` | no |
| XDJ-1000MK2 | SH-4A (SH7724) | little | 1.45 | `XDJ1KMK2.UPD` | no |
| XDJ-700 | SH-4A (SH7724) | little | 1.15 | `XDJ700.UPD` | yes (one block) |
| CDJ-850 | SH7263 (SH-2A) | big | 1.13 | `C850MAIN.UPD`, one flat flash image | yes (DSP56371 SHI segments) |

The version column is the firmware a player's mods were verified against;
`patch_update.py` refuses another one without `--force-version`. Each player's
shared firmware addresses and image profile are in `players/<player>/firmware.py`.

<a id="mod-template"></a>

### Starting from the template

[`docs/mod-template/`](mod-template/README.md) is a CDJ-2000NXS2 mod that
does nothing yet: a `mod.conf`, a page, and a `cdj2000nxs2/` folder with a
`patch.py` that hooks one MAIN routine, `main_example.s`, on the status send
several mods already share, and its assembled `.bin`. Copy it to
`mods/<your_mod>/` and follow the steps at the top of its page. It sits under
`docs/` rather than `mods/` because every tool finds mods by globbing
`mods/*/mod.conf` and `mods/*/<player>/patch.py`: there it would be offered at
setup, patched in, exported to the browser page and tested as a real mod.

### Checking a mod on every push

`.github/workflows/mod-check.yml` runs the release check with a mod switched
on for each mod a push added or edited (a change to the shared patch tools
checks them all, a README alone none), on the players whose update is public.
It takes the Linux package of an earlier `release.yml` run made of the same
sources, and builds one when there is none.
Without a `check.json` in the mod's folder a mod is checked on every player of
its `MOD_MODELS`: the player has to start, load a track, move its playhead and
play with sound with the mod on, and the patcher must not report a site it
did not find. To check what the mod does, list its steps:

```json
{
 "players": {
  "cdj2000nxs2": {
   "steps": [
    {"name": "pause", "press": "play_pause", "expect": ["stops"], "mark": "cue"},
    {"name": "pad A held, then let go", "press": "hot_cue_a", "hold_s": 3, "expect": ["returns:cue"]}
   ]
  }
 }
}
```

`players` is a list of player ids for a boot-only check, or an object of
their entries (`steps`, `regions` and any of the player's own `check.json`
keys); the steps are the ones in `players/<id>/check.json` and replace the
player's own. `"ci": false` leaves the mod out of the hosted check. Locally,
`bash scripts/dev/test/release_check.sh --mod gate_cue --only cdj2000nxs2`.

<a id="caches"></a>

### What the emulator does not show: the caches

The emulated CPU reads and writes memory directly; the real one has an
instruction and an operand cache. Code that is changed without a write-back
(`ocbp`) and an invalidation (`icbi`) works in the emulator and can crash the
player. `--cache` runs MAIN beside a model of those caches and reports each
place where the real chip could have read other bytes:

```sh
bash scripts/cache/build_plugin.sh                 # once: a C compiler, pkg-config, GLib
bash scripts/dev/test/release_check.sh --only cdj2000nxs2 --mod gate_cue --install memory --cache
```

The run is several times slower than real time. The report is
`<run>-cache.txt` in the results folder. The model covers the CDJ-2000NXS2's
MAIN CPU, not the display board.

<a id="before-you-flash"></a>

### Before you flash

A mod goes onto a real deck as a patched `.UPD`, and a broken one can leave
the deck needing service mode's recovery. Two kinds of check come first.

**Static, no firmware run.** These need no emulator and run anywhere:

```sh
python3 modtools/assemble.py main                  # .s -> .bin (gui for a display routine, dsp for a DSP one)
python3 modtools/assemble.py --check main gui      # every .bin is its .s assembled (also a CI job, with dsp)
python3 -m pytest tests/mods tests/launcher/test_launcher_mods.py tests/web
python3 modtools/patch_update.py C2KNXS2.UPD mod/C2KNXS2.UPD <your_mod>
python3 modtools/validate.py mod/C2KNXS2.UPD
```

`patch_update.py` runs the validator on what it is about to write and writes
nothing when that fails; `validate.py` on its own checks any `.UPD`, yours
or someone else's ([Checking an update someone else
modded](#patching-a-real-firmware-update) has what it checks and its exit
codes). It also says whether the patched bytes are the ones our patcher
writes, which is what ties the file to the dynamic check below.

**Dynamic: does the deck still boot, load and play.** The validator never
boots anything. `scripts/run/mod_gate.sh` does, on the emulator:

```sh
bash scripts/run/mod_gate.sh <your_mod> stick.img        # or a folder of tracks
bash scripts/run/mod_gate.sh <your_mod> stick.img --runs 3 --out gate-out
```

It runs `scripts/run/probe.sh` for two arms of `--runs` runs each (two by
default, never fewer): first with every knob of the mod at its `MOD_OFF`
value, the control, then at its `MOD_ON` value, with every other mod the same
in both. Each run boots the player headless on a copy of the stick, loads the
first track and plays it. The gate passes (exit 0) only when, in both arms,
every run loaded the track and played it, judged by the minimap playhead
moving (`score_playhead.py`), and the runs of each arm agree. Runs that
disagree fail the gate with "run it again", not with a verdict on the mod.
For a firmware patch the on arm's logs must also show the patcher doing
something the off arm's do not, and no `not applied` line the off arm lacks:
a patch left out would turn the on arm into a second control. Whether a
waveform is drawn and whether REMAIN counts down are in each arm's report
but decide nothing; REMAIN can change on screen without the deck playing.
`<out>/gate.json` has the verdict and its reasons, and `<out>/off/` and
`<out>/on/` each arm's `report.json` and run logs. Every run is a full boot
of the player, one at a time, so the default four take a while.

The gate boots the launcher's own patch of the installed image (the same
patch code `patch_update.py` writes into a `.UPD`), not the `.UPD` itself;
`validate.py`'s comparison with our patcher's bytes covers that gap. It can
only boot the CDJ-2000NXS2 for now, and refuses a mod whose `MOD_MODELS`
does not list it. For another player, `mod_check.py` (under [Then run
it](#patching-a-real-firmware-update)) compares a modified MAIN with stock
picture by picture.

**Where it can run.** The dynamic gate needs the player's firmware, which this
project does not ship and must not fetch: setup installs it from your own
copy. So it cannot run on GitHub-hosted runners. Run it on your own machine,
or as a job on a self-hosted runner that has the firmware installed; the
hosted `tests` workflow runs only the static checks and the unit tests, which
need no firmware. Passing both is not the same as working on a real deck: the
emulator is not the hardware, and nobody has yet flashed a patched update
into an actual player.

### Finding room for a routine

Every MAIN image is an `ImageProfile` in its player file. Where the image has
a long enough run of erased flash, routines are placed there. Where it has not
(the XDJ-700, the CDJ-850: the `0xFF` runs are data or overlap runtime
buffers), the profile names a `Cave`: the handlers of the kernel's debug shell
(`show semaphore info` and its neighbours), which only the shell's command
table points to. The patcher finds the cave by those name strings, checks that
its bytes still hash to the stock value, and refuses another firmware version
or a second claimant. The CDJ-850's cave is six handlers, 1,118 bytes.

### Hooking code

A `sigpatch.Mod` replaces a span of firmware code, found by its own
instructions, with a jump to a routine in the free space. `sig` is the list of
instruction halfwords around the span, in the CPU's byte order; a PC-relative
`mov.l` matches on opcode and register, whatever its displacement. With
`hook=True` the span is moved into a trampoline shared by every selected mod
on the same site: it runs the original span first (its PC-relative loads
rewritten to the trampoline's own pool), saves `r0` to `r7` on the stack, and
calls each hook with `r4` pointing at the saved registers (`@(4*n,r4)` is
`rn`; storing there changes what the firmware sees on return) and `r5` the
stack pointer as the span left it. The jump needs 12 bytes, so `sig[start:end]`
must cover that much; on the SH-2A the 32-bit instructions (`movi20`, the
12-bit-displacement `mov`, the bit operations) must stay whole inside it.

For a change to a constant, a table or a conditional branch, a `DataPatch`
needs no routine: `table` is a byte string that occurs once and is not itself
edited, `before` and `reach` bound the window searched around it, and each
`Edit(old, new)` rewrites bytes inside that window. `kind='data'` marks a
block the firmware reads as data (a USB descriptor), which may be larger than
a call site.

### Mods in the audio DSP program

Where a player has a DSP profile in its player file, `dsppatch.DspMod` edits
the program MAIN carries as data. Each edit names a 24- or 32-bit word of the
program by its DSP address and the stock value it holds, and code goes into
the program's own free space; a mod found half applied is left out. How the
program sits in MAIN differs: the NXS2's is a boot table, the XDJ-700's one
block, and the CDJ-850's four DSP56371 segments uploaded over SHI
(`DspShiProfile`, found by the first words of the blob). On the CDJ-850,
segments 1 to 3 are stage loaders that re-enter the DSP's bootstrap ROM and
segment 4 is the application, with the zeroed words `P:$0080` to `P:$00FE`
free for mod code (`code=((0x0080, 'name'),)`). `dspfind.verify_shi_boot()`
checks after patching that segments 1 to 3 still end in `JMP $FF0000`, that
segment 4's reset vector is non-zero and that no stock instruction refers to
the claimed space.

### Boot-critical code

`modtools/bootcrit.py` walks the call graph from the hardware vectors and from
the tasks that boot the deck, run the update mode, talk to the panel and
display and mount the USB stick, and `validate.py` fails any patch that lands
in what it reaches. A player's tasks are found by name in its task table; a
player without a task of a given name simply lacks that root.

### Commands

```sh
python3 modtools/patch_update.py --model cdj850 --list        # mods of one player
python3 modtools/assemble.py main                             # .s -> .bin after editing a routine
python3 modtools/patch_update.py --model cdj850 C850MAIN.UPD C850MAIN_MOD.UPD tempo_wide dsp_probe
python3 modtools/validate.py --model cdj850 --stock C850MAIN.UPD C850MAIN_MOD.UPD
python3 modtools/patch_image.py --model cdj850 --flash extract/cdj850/flash_cdj850.bin flash_mod.bin tempowide
```

The last line patches an installed flash image for the emulator to boot
instead of a real update. `python3 -m pytest tests/mods/test_cdj850_mods.py` runs a
player's mod tests, which include a live boot under `-icount`.

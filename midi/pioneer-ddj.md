# The Pioneer DJ DDJ-FLX4 and DDJ-400

**Not tried on the unit yet.** Both layouts were made from a published mapping,
without either controller at hand. Expect some control to be wrong. If you
have one, [what to press](#what-to-press-and-what-to-send-us) takes ten minutes
and tells us all we need.

The layouts play the CDJs and the XDJ-1000, XDJ-700 and XDJ-1000MK2. The Linux
players (CDJ-3000, XDJ-AZ and the others) take a mapping of their own, which
these two do not have yet.

## Connect and start

1. Plug the controller into the computer by USB, not by Bluetooth, and close
   rekordbox and any other DJ program: on Windows only one program can have the
   controller.
2. Run `./setup.sh --reconfigure`. It finds the controller by its name and
   offers `pioneer-ddj-flx4` or `pioneer-ddj-400`. On Windows it may ask you to
   install two Python packages first; it prints the command.
3. Run `./start.sh`. The left side plays deck 1, the right side deck 2 (start two
   decks for that).

To see that the computer finds the controller, and to check the layout without
starting a deck:

```
python midi/learn.py ports
python midi/bridge.py --controller pioneer-ddj-flx4 --dry-run
```

The sound comes from the computer, not from the controller's outputs, and the
controller's mixer half does nothing to it.

To load a track: press LOAD on the side you want, turn and press the rotary
selector, and press it again on the track.

## Every control

"Unsure" marks a key the player's firmware reads but that has not been pressed
in the emulator with any controller. The two units are the same except where a
row says so.

### Each deck

| control | on the virtual deck | with SHIFT |
|---|---|---|
| PLAY/PAUSE | PLAY/PAUSE | SLIP REVERSE while held |
| CUE | CUE | TRACK SEARCH back: to the start of the track |
| jog wheel, top | the platter: scratch in VINYL mode, bend in CDJ mode | not mapped: the unit sends a fast search, which a CDJ's jog does not have |
| jog wheel, touching the top | the platter's touch | the same, so a hand that lets go with SHIFT down is noticed |
| jog wheel, side | the platter, without the touch: bends the tempo | as without, if the unit sends the same |
| TEMPO slider | tempo slider, in 128 steps | nothing of its own |
| BEAT SYNC | SYNC | TEMPO RANGE |
| BEAT SYNC, held | MASTER (unsure) | |
| IN (DDJ-400: IN/-4BEAT) | LOOP IN | not mapped: moving a loop's ends is done with LOOP IN and the jog on a CDJ |
| OUT | LOOP OUT | not mapped, as above |
| RELOOP/EXIT (DDJ-FLX4: 4BEAT/EXIT) | RELOOP/EXIT | not mapped: a CDJ has no reloop-and-stop |
| CUE/LOOP CALL ◄ | CALL ◄ (unsure) | DELETE (unsure) |
| CUE/LOOP CALL ► | CALL ► (unsure) | MEMORY |
| SHIFT | nothing by itself: the unit sends other messages while it is down | |
| pad mode buttons | nothing on the deck: the unit switches its own pads | |

### The pads

The pads send different messages in each mode, so each mode is a page of keys.
With SHIFT held no pad is mapped: on a CDJ a hot cue is cleared with CALL/DELETE
and the hot cue button.

| mode | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| HOT CUE | hot cue A | B | C | D | TRACK ◄ | TRACK ► | SEARCH ◄ | SEARCH ► |
| SAMPLER | BROWSE | TAG LIST | INFO | MENU | SLIP | MASTER TEMPO | JOG MODE | TIME MODE (unsure) |
| BEAT JUMP | USB | LINK (unsure) | TEMPO RESET (unsure) | DIRECTION: reverse while held | | | | |
| BEAT LOOP | | | | | 4-beat loop (unsure) | | | |

The empty pads are not mapped, since the player has no key left for them: a
CDJ-2000NXS2 has four hot cue buttons, and its beat jumps and other beat loops
are on its touch screen. KEYBOARD, PAD FX 1, PAD FX 2 and KEY SHIFT are not
mapped for the same reason.

### Browsing

| control | on the virtual deck | with SHIFT |
|---|---|---|
| rotary selector, turned | the rotary selector of the deck LOAD last picked | not mapped (DDJ-FLX4: the unit sends a zoom) |
| rotary selector, pressed | presses it: opens a folder, loads a track | BACK |
| LOAD, left and right | picks which deck the rotary selector drives. It does not load | nothing of its own |

### Mixer and effects

None of these is mapped. The players have no mixer: at a club that is a separate
box, and each deck's sound goes straight to the computer.

| control | in the layout file | note |
|---|---|---|
| TRIM, EQ HI/MID/LOW, channel faders, crossfader | yes, unbound | |
| FILTER (DDJ-FLX4: CFX) | yes, unbound | |
| headphone CUE, and with SHIFT | yes, unbound | with SHIFT the original mapping has QUANTIZE, which is on the CDJ-2000NXS2's touch screen |
| BEAT FX: SELECT, BEAT ◄ ►, channel switch, LEVEL/DEPTH, ON/OFF | yes, unbound | the DDJ-FLX4 sends ON/OFF differently for channel 2 |
| HEADPHONES LEVEL (DDJ-400), HEADPHONES MIXING (DDJ-FLX4) | yes, unbound | |
| MASTER LEVEL, MASTER CUE, microphone level, and the headphone knob not named above | no | the source mapping has no message for them |
| SMART CFX, SMART FADER (DDJ-FLX4) | no | the source mapping has no message for them |

### Lights

| light | shows |
|---|---|
| PLAY/PAUSE, CUE | the player's own PLAY and CUE lamps, blinking as they do |
| SAMPLER pads 5 and 6 | the player's SLIP and MASTER TEMPO lamps |
| the other mapped HOT CUE, SAMPLER and BEAT LOOP pads | always lit: this pad does something. A lit hot cue pad does not mean a cue is set |
| BEAT JUMP pads | not driven: the source mapping lights none of them |
| BEAT SYNC | not driven: which signal is the player's SYNC lamp is not known |
| IN, OUT, RELOOP/EXIT, headphone CUE, BEAT FX ON/OFF | not driven |
| channel level meters | not driven |
| pad mode buttons | the unit's own |
| any of these with SHIFT held | not driven: the unit has a second set of lights for SHIFT |

## Where the numbers come from

**From Mixxx:** every MIDI number and message type, how the jog, the rotary
selector and the lights work, the message each unit is sent at the start (the
DDJ-FLX4 gets it every 200 ms, to keep it awake), and the jog's 720 steps a turn,
which is what Mixxx reckons with. The files are `Pioneer-DDJ-400.midi.xml` and
`Pioneer-DDJ-400-script.js` by Warker, nschloe, dj3730, jusko and tiesjan, and
`Pioneer-DDJ-FLX4.midi.xml` and `Pioneer-DDJ-FLX4-script.js` by Robert904, after
the DDJ-400's. [Mixxx](https://mixxx.org) is free software under the GNU General
Public License, version 2 or later, as this project is.

**From the maker's MIDI list:** nothing. We found no list for either unit that we
could read, so the numbers have not been checked against one.

**Our own choice:** which key of the player each control presses.

## Correct a wrong control

Two files hold a layout: `midi/controllers/pioneer-ddj-flx4.json` (what the unit
sends) and `midi/mappings/pioneer-ddj-flx4.json` (what the deck does with it);
the DDJ-400's are named alike.

**The control does nothing, or another one answers.** See what it really sends:

```
python midi/learn.py watch --controller pioneer-ddj-flx4 --seconds 30
```

Press it and read the line: `note_on ch0 note 11` is type `note`, channel 0,
number 11; `cc ch1 cc 34` is type `cc`, channel 1, number 34. Find the control by
name in the controllers file and put those numbers in:

```json
"deck1/play": {
  "behaviour": "button",
  "channel": 0,
  "led": true,
  "number": 11,
  "type": "note"
}
```

**It does the wrong thing.** Change its `action` in the mappings file.
`python midi/learn.py actions` lists every action. To turn an encoder round, give
it `"scale": -1`.

**The jog runs too fast or too slow.** Change `jog_ticks_per_turn` in the
controllers file: a larger number makes the platter slower. Start the bridge by
hand with `--jog-debug` to see the speed it makes of a turn; at 33 turns a minute
it should read 100 %.

Check the files with `--dry-run` as above and start again.

## What to press, and what to send us

Start one deck with a track loaded, then on the left side:

1. PLAY, PLAY again, CUE. Do the lights follow the screen?
2. LOAD left, turn the rotary selector both ways, press it, SHIFT and press it.
3. The jog: the side both ways, the top both ways, a hand resting on it. Then
   touch the top, press SHIFT, let go of the jog, and release SHIFT: does the
   track play on?
4. The TEMPO slider, up and down. Does down mean faster?
5. BEAT SYNC short, held, and with SHIFT.
6. IN, OUT, RELOOP/EXIT, both CUE/LOOP CALL arrows, and the arrows with SHIFT.
7. SHIFT and PLAY, SHIFT and CUE.
8. HOT CUE pads 1 to 8, SAMPLER pads 1 to 8, BEAT JUMP pads 1 to 4, BEAT LOOP
   pad 5. Which pads are lit?
9. Leave it alone for five minutes, then press PLAY once more.
10. With two decks, PLAY, CUE, the jog and pad 1 on the right side.

Then open an issue on the project page with:

- the controller, its firmware version, and Windows, macOS or Linux;
- the player you started;
- what `python midi/learn.py ports` prints;
- for each step, "right" or what happened instead;
- for a wrong control, its lines from `learn.py watch`;
- `logs/bridge.log`, after reading it through: it holds folder names of your
  computer.

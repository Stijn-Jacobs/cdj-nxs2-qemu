# Driving the virtual CDJs from a MIDI controller

A controller plays the all-in-ones (XDJ-RX3, XDJ-RX2, XDJ-RX, XDJ-RR, XDJ-XZ, XDJ-AZ,
OPUS-QUAD and OMNIS-DUO) and every CDJ and XDJ except the CDJ-800MK2, though not each has
[all of its keys](#what-a-player-has-not). Of the CDJs and XDJs other than the
CDJ-2000NXS2, these have been tried, with a program that sends what a DJ-202 sends: the
CDJ-2000NXS, CDJ-2000, CDJ-900NXS, CDJ-900, CDJ-850, CDJ-350, XDJ-1000MK2, XDJ-1000 and XDJ-700.

Any MIDI controller can play the emulated decks. The bridge knows nothing about
a particular unit: a controller is a **profile** (what the hardware sends) plus
a **mapping** (which CDJ key each control presses), both plain JSON. The
Roland DJ-202 ships with both and is the reference, with
[a page for the all-in-one players](dj-202.md); the
[DDJ-FLX4 and DDJ-400](#pioneer-dj-ddj-flx4-and-ddj-400) have both but were not tried
on the units yet; another controller is two commands away (see *Adding your
controller*).

The path has three pieces, and each knows only its own half of the problem:

```
controller --MIDI--> midi/bridge.py --TCP--> scripts/run/midi_relay.py --UDP--> machine
                     (where the USB        (runs with the decks;            cdj_panelkeys.h
                      device enumerates)    a dumb pipe)
```

`bridge.py` holds the profile and the mapping and no transport detail;
`midi_relay.py` holds the transport and no map knowledge. It forwards
`<tag> <off>:<val>:<dur_ms>:<op>` lines verbatim, so it can be driven by hand
for a sweep:

```
printf 'show1 0x12:16:150:or\n' | nc 127.0.0.1 7202
```

`tag` is what selects the deck: each machine binds its own panel socket named
after the tag it launched with (`show1`, `show2`). Two tags, two decks. That is
the whole of the "two virtual CDJs" mechanism. `./start.sh` starts the relay
with the decks and, when a controller is configured, the bridge too.

## Profiles, mappings and actions

| file | holds | comes from |
|---|---|---|
| `controllers/<name>.json` | the **profile**: every control by name, with its MIDI port, type (`note` / `cc` / `pitch`), channel, number and behaviour; the port-name word the bridge looks for (`match`); the LED output port, if the unit has lamps | **captured off the device** by `learn.py` |
| `mappings/<name>.json` | the **mapping**: control name → CDJ action and deck. No MIDI numbers in it | written by `learn.py map`, or by hand |
| `cdj_actions.py` | every CDJ action and how sure this project is that it works; the frame actions a Linux player's actions are made of | the firmware's own panel decoder and key-name table |
| `players/<model>/face.json` | an older player's keys, jog, tempo slider and lamps, each where its own panel report has it; `FACE_KEYS` in `cdj_actions.py` has the action of each key's name | the player's firmware |
| `players/<model>/actions.py` | a Linux player's actions (`ACTIONS`) and lamps (`LAMPS`), as fields of its sub-MCU frames; a mapping whose `"model"` is `<model>`, or whose `"models"` has it, uses it (`players/xdjaz/actions.py`: the XDJ-AZ) | the player's own frame parsers |

Re-learning a controller rewrites its profile and the mapping keeps working.
The numbers come from the hardware in front of you, not from a published chart.
The exceptions are the two DDJ profiles, which say so in their `status`.

A profile may also have `jog_ticks_per_turn` (what one turn of its platter sends;
the DJ-202's 288 without it) and `sysex`, a message the unit wants when a program
opens it, repeated every `repeat_ms` if that is given. A control without a `port`
is on any of the controller's ports, and without `led_output_port` the lamps are
on the first output whose name has the `match` word.

A control's **behaviour** is one of `button` (note on/off; held for as long as
your finger is), `absolute` (a fader or knob, 7-bit CC or 14-bit pitchwheel),
or a relative encoder in one of three encodings: `relative` (two's complement,
1 = +1, 127 = −1), `relative_offset` (65 = +1, 63 = −1) or `relative_signbit`
(1 = +1, 65 = −1). `learn.py` works out which from what the control sends.

**Every CDJ key is mappable**, including the ones nothing binds today.
`python midi/learn.py actions` prints the full catalogue:

| status | meaning |
|---|---|
| `confirmed` | seen to move the firmware's own state in this emulator (Cue, Browse, Sync, Track/Scan, Loop In/Out, the select knob and its push, the jog …) |
| `partial` | does something, but not all its name implies (Play/Pause, the tempo slider, the touch screen tap) |
| `decoded` | the firmware's panel decoder reads the bit into a setter the firmware itself names (Master, Delete, Eject, Call </>, Dev Link, Time/A.Cue …), but nothing here has pressed it yet |
| `guess` | a raw bit with no name yet |
| `unbound` | named by the firmware, but no report field is known (the needle strip) |

Beyond the named actions, `key_0xOFF_0xMASK` presses any single bit of the
front-panel report (for example `key_0x1a_0x04`), `level_0xOFF` sets any whole
analogue byte and `rot_0xOFF` turns any counter byte. `touch_tap` taps the
touch screen at a pixel given in the mapping entry. So a controller can reach a
key before anyone has worked out what it is called, and binding an unnamed bit
is exactly how the next one gets named.

### The mapping format

```json
{
  "controller": "pioneer-ddj-400",
  "decks": {"cdjA": "show1", "cdjB": "show2"},
  "focus": "cdjA",
  "bindings": {
    "left/play":      {"action": "play_pause",   "deck": "cdjA"},
    "left/cue":       {"action": "cue",          "deck": "cdjA"},
    "left/jog":       {"action": "jog",          "deck": "cdjA"},
    "left/tempo":     {"action": "tempo",        "deck": "cdjA"},
    "left/pad_1":     {"action": "hot_cue_a",    "deck": "cdjA"},
    "left/pad_8":     {"action": "touch_tap",    "deck": "cdjA", "x": 700, "y": 60},
    "left/load":      {"action": "set_focus",    "deck": "cdjA"},
    "right/load":     {"action": "set_focus",    "deck": "cdjB"},
    "browse/turn":    {"action": "select_turn",  "deck": "focus", "scale": 1},
    "browse/push":    {"action": "rotary_push",  "deck": "focus"}
  },
  "leds": {
    "cdjA": {"play": "left/play", "cue": "left/cue", "beat": ["left/pad_5", "left/pad_6", "left/pad_7", "left/pad_8"]}
  }
}
```

`decks` names the machines by their tags; `bridge.py --prefix <name>` rewrites
them to `<name>1` / `<name>2`, which is how `start.sh` points a mapping at the
deck name you chose. `deck` is a deck id, or `focus`: the deck the last
`set_focus` control picked (a CDJ pair shares one browse knob in practice, so
LOAD chooses which deck it drives). `scale` multiplies an encoder's detents.
`leds` is optional and binds the lamp roles in `leds.py` to controls whose
lights answer to the note they send; a controller that lights differently
simply leaves it out.

### Mappings for the all-in-one players

The XDJ-RX3, XDJ-RX2, XDJ-RX, XDJ-RR, XDJ-XZ, XDJ-AZ, OPUS-QUAD and OMNIS-DUO take
a mapping of their own, because a controller with two decks and a mixer can play
theirs.
`mappings/<controller>-<model>.json` is for one player,
`mappings/<controller>-allinone.json` for every player in its `"models"`. Setup
offers a controller that has either, and `start.sh` picks it; by hand it is
`bridge.py --controller <name> --model xdjrx3`. Such a mapping may also have:

| in the mapping | means |
|---|---|
| `"<tag>1"` in `decks` | the player's own word on its panel port, and the deck's number |
| `"action": ["source", "usb1"]` | the first of these the player has. A binding none of whose actions it has is left out, and the bridge says so |
| `"action": {"3": "pad_mode_hot_cue", "19": "pad_mode_beat_loop"}` | one note whose velocity says which key it is |
| `"needs": "pad_mode_beat_jump"` | only on a player with this action |
| `"step": 1`, `"stop": "master"` | a button that turns a selector this many stops, or puts it on the stop of this name (`stops` in the player's `actions.py`) |
| `"per_step": 8` | a knob that turns a selector: one stop for every 8 it moves |
| `"shift": "back"` | what the control does with the controller's SHIFT held: an action, a list, or an object with its own `action`, `step`, `with` and so on. Without it, or on a player that has none of its actions, SHIFT changes nothing |
| `"tap": true` on SHIFT itself | its action is pressed when SHIFT is let go within half a second and nothing else was used |
| `"with": "shift"` | the player's key of this name is held around the control's own |
| `"wakes": "color_fx_filter"` | on a COLOR knob: this key is pressed first when the player's lamps say that no SOUND COLOR FX is on |
| `"layers"` | the controller's deck switches: for each, the `deck` it is on, the `controls` that change with it (by the start of their names), the player's `keys` for its two decks, and in `swap` what the side's actions become. Only for a player that has the keys or the swapped actions |
| `"invert": true` | a fader or knob that runs the other way |

In the profile, `shift_control` names SHIFT, and a control's `shifted` is the number
it sends while SHIFT is held, for a unit that sends another one. `layer_channels`
says on which channels a unit's second deck layer sends (`{"0": 2}`: channel 2 in
place of 0), and a control's `layered` its number there if that differs.

**A fader or knob takes the player's over where the player's stands.** Until it
has been there, or passed it, it moves nothing and the bridge prints where the
player's is. The player's levels at the start are the `rest` of the controls in
its `face.json`, and every later one is what was last sent. A CDJ's tempo slider
is sent as it is.

The panel port takes one connection. With the virtual deck window and a
controller both on, `launcher/panel_share.py` holds it and passes on the lines of
both; each hears of the levels the other sets, so the window draws the fader you
move.

`bridge.py --midi-file <file>` plays MIDI messages from a file (or a named pipe)
instead of a controller and prints the lights it would get, one message a line as
mido writes them, each `time` seconds after the one before:

```
note_on channel=0 note=11 velocity=127 time=0.5
```

## What a player has not

`mappings/<name>.json` is written for the CDJ-2000NXS2. On another CDJ or XDJ the bridge
looks up each action by its name, so there is nothing to map, and it says at the start which
ones that player has no key for. With the DJ-202 those are:

| player | does nothing |
|---|---|
| CDJ-3000, CDJ-3000X | nothing |
| CDJ-2000NXS2 | pads 5 to 8 |
| CDJ-2000NXS | pads 4 to 8 |
| CDJ-2000 | pads 4 to 8, SLIP, SYNC, MASTER, QUANTIZE |
| CDJ-900NXS | the pads |
| CDJ-900 | the pads, SYNC, MASTER, QUANTIZE |
| CDJ-850 | the pads, SLIP, SYNC, MASTER, QUANTIZE, PLAYLIST |
| CDJ-400 | the pads, SLIP, SYNC, MASTER, QUANTIZE, BROWSE, TAG LIST, PLAYLIST, CALL back |
| CDJ-350 | the pads, SLIP, SYNC, MASTER, QUANTIZE, BROWSE, TAG LIST, CALL, MEMORY, reverse |
| XDJ-1000MK2 | the pads, PLAYLIST, CALL, MEMORY |
| XDJ-1000, XDJ-700 | the same, and QUANTIZE and reverse |
| CDJ-1500X | SLIP, SYNC, MASTER, QUANTIZE, MASTER TEMPO, TEMPO RANGE, TRACK, BEAT JUMP, JOG MODE, BROWSE, TAG LIST, PLAYLIST, MENU, CALL, MEMORY, reverse, the source |

On the three XDJs the bridge presses the keys their touch screen always shows: USB, LINK,
BROWSE, TAG LIST, INFO, MENU, SLIP, SYNC and MASTER. The CDJ-1500X has most of its missing
keys on its touch screen, which the bridge does not press.

## A whole booth on one controller

A booth (`./setup.sh --booth`) has one controller for its players and its mixer:
the left side plays the player on channel 1, the right side the one on channel 2,
and the mixer half works the mixer. Setup asks for it, and `./start.sh --booth`
starts the bridge. Plug the controller in or out whenever you like: the bridge waits
for it, and for each machine, by itself. Its output is in `logs/booth-controller.log`.
A booth has not been tried with a real controller yet.

There is no mapping to write. `booth.py` takes the one for the all-in-ones and looks up each
action by its name: what the player on that side has goes to the player, the rest to
the mixer. So every mixer whose controls are known works, and so does a mix of players. A
controller that has only a mapping for a pair of CDJs plays the decks and not the
mixer. What differs from an all-in-one:

- **LOAD** first takes the browse knob to its deck; pressed again it loads the track
  that is selected there, however long it is held. Each player has a browse list of its
  own. The browse knob itself is the player's: held for a third of a second it opens a
  CDJ-2000NXS2's jump mode instead of loading.
- **USB 1** is the player's USB key, and **USB 2** its LINK key, which opens the stick
  of the other player over Pro DJ Link.
- **Channels 3 and 4** need a controller with deck switches, like the DJ-202's DECK 3 and
  DECK 4: the side goes to that channel's player and strip, and back. The DDJ-400 and
  DDJ-FLX4 have none, so they reach channels 1 and 2.
- **The tempo sliders** wait until they meet the player's too, as every fader does.
- The pads are the hot cues A to D. A CDJ has no pad modes.

What a mixer does not take yet does nothing, and the bridge says which controls those are
when it starts. The DJM-900NXS2 takes all of them but the BEAT FX channel selector.

The drawn controls and the controller follow each other through the relays
(`launcher/mixer_relay.py` and `scripts/run/midi_relay.py`). Each client hears what the others
send, as `<tag> sent <datagram>`, and one that connects later first gets the last
value of every fader and knob.

By hand, `--booth` once for each unit (channel, model, tag and port; channel 0 is the
mixer), and `--dry-run` to see what is bound:

```
python midi/bridge.py --controller roland-dj-202 --booth 0:djm900nxs2:mx1:7220 --booth 1:cdj2000nxs2:booth11:7203
```

## Adding your controller

On the machine the controller is plugged into (on Windows, a native Python
from python.org or the Microsoft Store, not MSYS2's, with
`py -3 -m pip install mido python-rtmidi`; on macOS, a venv, since Homebrew's
Python refuses a plain `pip install`: `python3 -m venv .venv &&
.venv/bin/python -m pip install mido python-rtmidi`, then `.venv/bin/python`
in place of `python` below):

```
python midi/learn.py ports                        # is it there? note a word from its port name
python midi/learn.py new                          # name it, then move each control and name it
python midi/learn.py map --controller <name>      # bind controls to CDJ actions ('?' lists them)
python midi/bridge.py --controller <name> --dry-run   # check: prints every binding it resolved
```

`new` writes `controllers/<name>.json`; `map` writes `mappings/<name>.json`
(move a control or type its name, then pick an action and a deck; `all` walks
every control). `show` prints a mapping as a table. `./setup.sh --reconfigure`
offers the same walk-through under *Controller → learn a new one*.

Without `--controller`, the bridge picks the profile whose `match` word appears
in a connected MIDI port's name, and falls back to the DJ-202.

## Running it

Plug the controller in before `./setup.sh`. Setup recognises a controller it
has a profile for (or offers to learn a new one) and saves your choice, and from
then on `./start.sh` starts the bridge together with the decks. With two decks
the controller's left side plays deck 1 and its right side deck 2. The bridge's
own output is in `logs/bridge.log`.

The downloaded program brings all that the bridge needs. From source on Windows it runs
on a normal Windows Python (python.org or the Microsoft Store) with `mido` and `python-rtmidi`
installed, because MSYS2's Python cannot open MIDI devices; setup finds it and
prints the one `pip` command it needs if the packages are missing. On macOS the
packages go into the checkout's `.venv/` (setup prints that command too), and the
bridge reaches the controller through Core MIDI.

```
./start.sh                                        # decks + relay (+ the bridge, if configured)

# or by hand, in a second shell once the deck windows are up:
python -u midi/bridge.py --relay 127.0.0.1:7202 --prefix show
```

`bridge.py --dry-run` decodes and prints without sending, which is the right
way to check a fresh profile before any machine is running; with nothing
plugged in it still loads the profile and mapping and resolves every binding.

## Pioneer DJ DDJ-FLX4 and DDJ-400

**Not tried on the units yet**, so a control may be wrong. Plug the controller in by
USB and run `./setup.sh --reconfigure`, which offers `pioneer-ddj-flx4` or
`pioneer-ddj-400`. `python midi/learn.py show --controller pioneer-ddj-flx4` lists what
each control does.

- **On a CDJ**, LOAD picks the deck, and the rotary selector browses and loads. The
  mixer half does nothing: a CDJ has no mixer.
- **On an all-in-one**, LOAD loads and the mixer is the player's own. SHIFT and the left
  headphone CUE open the stick (on the XDJ-RX3 and XDJ-AZ, the list of sources). SHIFT
  with IN, OUT and RELOOP/EXIT is SLIP, MASTER TEMPO and QUANTIZE.

If a control does something else, `python midi/learn.py watch --controller
pioneer-ddj-flx4` shows what it sends. Its numbers are in `controllers/`, its action in
`mappings/`.

---

# The Roland DJ-202, in detail

The DJ-202 enumerates on Windows (`VID_0582&PID_0205`) as two MIDI ports,
`DJ-202 0` (the surface) and `DJ-202 1` (its LEDs). Its profile is
`controllers/roland-dj-202.json`, its learn checklist
`controllers/roland-dj-202.checklist.txt` and its mapping
`mappings/roland-dj-202.json`.

## The surface

The DJ-202 splits cleanly by MIDI channel, which is what makes two decks easy:

```
ch15  shared: browse encoder (cc 0, relative), its push (note 6),
      LOAD deck 1 (note 2), LOAD deck 2 (note 3), SHIFT (note 0)
ch0   deck 1: PLAY note 0, CUE note 1, SYNC 2, SLIP 7, KEY LOCK 13,
      headphone CUE 27                              ch1  deck 2, same numbers
ch4   deck 1 pads, note == pad number (1-8)         ch5  deck 2 pads
ch8   deck 1 FX 1-3 notes 0/1/2, TAP 4              ch9  deck 2
```

The unit uses two relative encodings: the browse encoder is two's complement
(`1` = +1, `127` = −1) and the platters are offset-64 (`65` = +1, `63` = −1).
The platters also send a redundant `pitchwheel` stream, which the bridge
ignores in favour of `cc 6`. The unit free-runs MIDI clock, and the pad-mode
buttons send ch4/5 `note 0` with velocity 3/19/32/51; the learn tool drops
both. Pads send different notes per pad mode (+16 and +32 in the other modes);
the capture was taken in **HOT CUE** mode, so switch back to it or re-learn.

## The mapping

The CDJ has panel keys the DJ-202 has no button for, so each deck's pads
become that deck's panel:

```
pad 1 Browse    pad 2 Menu      pad 3 USB       pad 4 Back
pad 5 TrackRev  pad 6 TrackFwd  pad 7 ScanRev   pad 8 ScanFwd
```

On deck 1, pads 7 and 8 are TEMPO RANGE and MASTER TEMPO instead, two keys
whose effect is visible on the screen at once. PLAY, CUE, SYNC, SLIP and the
tempo slider map to their CDJ namesakes; KEY LOCK is the NXS2's MASTER TEMPO;
FX TAP toggles JOG MODE (VINYL/CDJ). LOAD does not load (on a CDJ the rotary
push loads): it picks which deck the shared browse knob drives, and the bridge
prints the focus change. The mixer section (faders, EQ, filter, crossfader)
does nothing on a CDJ alone: it has no mixer. In
[a booth](#a-whole-booth-on-one-controller) it works the DJM.

**The jog.** The platter's ticks drive a 16-bit position counter (report bytes
8–9) and a pulse period (bytes 10–11) that the firmware's own jog engine
reads, plus the `JogMov` / `JogRoundFwd` level bits at byte `0x0F`. `JogTouch`
is bound separately to the platter's touch sensor, so a resting hand does not
claim motion. `--jog-nominal` sets which tick rate counts as nominal platter
speed, in place of the profile's ticks per turn.

**Held keys.** A key is a bit that is set while held. The bridge sends a
`hold` when the note goes down and a `rel` when it comes up, so a tap is as
long as your finger: BROWSE tapped toggles the browse screen, BROWSE held
jumps to the category shortcut, as on the hardware.

**Analogue fields.** The panel decoder reads two whole bytes as values:
`0x02` (release/start, setter `0x084E1654`) and `0x04` (tempo slider, setter
`0x084E1668`). An `or` key op cannot express a value, so these use the `lvl`
op, which assigns the byte and holds it until changed.

**On the all-in-ones** it has another mapping, `mappings/roland-dj-202-allinone.json`:
[its own page](dj-202.md) has every control.

## LEDs

The DJ-202 lights a button when it receives the same channel and note that
button sends, on `DJ-202 1`: velocity 127 on, 0 off. So an LED is addressed
by its control's name and needs no numbers of its own.

What to light comes from the deck, over the relay's TCP link in reverse. Each
machine publishes its state to `/tmp/cdj-panel-state-<tag>.sock` (override
with `CDJ_PANEL_STATESOCK`), which the relay binds and forwards as
`<tag> state ...` lines. Two datagrams, each sent on change, re-sent every
second and throttled to 50 Hz:

* `frm beat bars tempo bpm`: read off the MAIN→display heartbeat, so `beat` is
  the box the screen lights;
* `pnl <hex>`: MAIN's 40-byte frame to the panel microcontroller, which
  carries the NXS2's own lamps. MAIN blinks a lamp by toggling its bit, so
  mirroring the bit reproduces the NXS2's own blink rate.

| frame bits | lamp | firmware slot / setter |
|---|---|---|
| byte 0 bit 0 | PLAY: steady while playing, blinking while paused | `0x0B54C05C` / `0x084DC2D8` |
| byte 0 bit 1 | CUE: blinks at twice PLAY's rate while paused | `0x0B54C060` / `0x084DC2E0` |
| byte 0 bit 7 | SLIP | `0x0B54C08C` / `0x084DC32C` |
| byte 1 bit 2 | MASTER TEMPO | getter `0x084DC628` |
| byte 2 bits 3:2, 1:0 | jog ring light, two 2-bit levels | slots `0x0B54C09C` / `0x0B54C0A0`, set from JOG BRIGHTNESS (`0x0A35F6E0`) |
| byte 7 | centre jog display cue mark, 1-85 (0 with no cue) | `0x08450270` |
| byte 8 | centre jog display flags: 0x40 audio memory (blinks while loading), 0x08 VINYL (0x10 is set and cleared with it, by the same lamp command, so it says nothing more), 0x20 jog touch | `0x08450270` |
| byte 9 | centre jog display pointer, 135 positions | `0x08450270` |
| byte 2 bit 0x10 | TEMPO RESET indicator | not yet traced |
| byte 3 bit 0x02 | SD source lamp | `0x084DC1C0` family |
| byte 3 bit 0x20 | LINK source lamp | `0x084DC1C0` family |
| byte 3 bit 0x80 | rekordbox (PC) source lamp | not yet traced |
| byte 4 bit 0x80 | DISC source lamp | `0x084DC0E8` family |
| byte 5 bit 0x80, byte 5 bit 0x20 | BROWSE and TAG LIST lamps | frame builder `0x0844F808` |
| bytes 0x16-0x18 | USB port indicator, a colour | `0x084DC0E8`/`0x084DC1C0` family |

Each of those four source bits is steady on exactly while its source is
selected, and off otherwise -- pressing one clears whichever of the other
three was set. USB's own signal is not yet measured -- "none of the other
four are lit" was tried and shipped once, then retracted, since that is an
inference, not something the firmware was seen to send.

The operating instructions (Pioneer, CDJ-2000NXS2, "Part names and
functions" > "Control panel", p.13) describe two more lamps: a USB
indicator and an SD memory card indicator, each next to its slot (not the
source-select button). No SD hardware is modelled in this emulator, so the SD
indicator cannot be measured here.

The USB port indicator is bytes 0x16-0x18, a colour: (2, 2, 2) grey while
nothing is mounted (no stick, or after USB STOP), brighter once one is. MAIN
blinks it while it reads a stick and while a track from the stick is loaded.
Wired as `usb_indicator`, lit while any of the three is above the grey. Byte 5
bits 0x80 and 0x20 are the BROWSE and TAG LIST lamps (`browse`, `tag_list`),
lit while their screen is up.

The frame is built by `0x0844F808`. `midi/leds.py` renders it, with roles
bound in the mapping's `"leds"`:

| role | LEDs | shows |
|---|---|---|
| play | PLAY | the NXS2's PLAY lamp |
| cue | CUE | the NXS2's CUE lamp |
| slip | SLIP | the NXS2's SLIP lamp |
| master_tempo | KEY LOCK | the NXS2's MASTER TEMPO lamp |
| ring | headphone CUE | the jog ring light, lit at any level |
| source_sd, source_disc, source_link, source_pc | (virtual-deck app face only; no DJ-202 control bound) | which of SD/DISC/LINK/rekordbox is selected |
| tempo_reset | (virtual-deck app face only; no DJ-202 control bound) | the NXS2's TEMPO RESET indicator |
| beat | FX 1, FX 2, FX 3, TAP | the firmware's beat in the bar; in the last bar of a phrase they fill 1, 1-2, 1-2-3, all |
| (pads) | every pad with a binding | lit, so the unit shows what it can do. On an all-in-one a pad is lit while the player's own is, and a pad bound to another key shows that key's lamp |

`--no-leds` leaves the lamps alone, and `midi/led_replay.py <log>` replays a
recorded state log through the LED rules offline.

## The deck's own USB-MIDI port

Everything above drives the deck from a controller. The deck also has a USB-B
port on its back, and the emulated one enumerates as a USB-MIDI device: the
`usb_midi` mod sends Start / Stop / Continue and Timing Clocks out of it, and
software can send MIDI in. `scripts/net/usb_midi_port.py` is the computer on
the other end of that cable. It receives the port's traffic over UDP on
localhost (27020 for deck 1, 27021 for deck 2) and shows it as a MIDI port:

    python3 scripts/net/usb_midi_port.py

On macOS and Linux that creates a virtual port called "CDJ-2000NXS2 MIDI" for
your DAW or DJ software to pick. Windows cannot create virtual ports, so make a
loopMIDI port with that name first; a second port, named with `--in-port-name`,
carries MIDI back to the deck. To check the port without any MIDI library,
`--monitor` prints every message with a timestamp and `--count` prints how many
of each status byte arrived per second (24 `F8` clocks per beat, `FA`/`FB`/`FC`
on transport changes).

## The deck's own USB HID port (rekordbox mode)

The same USB-B port also carries the deck's HID channel, which is how a real
CDJ plugged into a laptop appears to rekordbox. [HID mode](../docs/hid-mode.md)
says how to run `scripts/net/usb_hid_port.py` on it and on which systems real
software can open it.

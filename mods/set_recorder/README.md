# set_recorder

Records the set you play with everything the decks did, and on the XDJ-RX3 the
mixer too, and writes it as a project for a DAW: each track on the time line, with
the tempo and the faders as lanes you can edit.

- **XDJ-RX3** (1.20): **MASTER REC** starts and stops it.
- **CDJ-2000NXS2** (1.87): hold **TAG LIST** and **INFO** together for a second to
  start, and again to stop. With two decks, do it on either one.

[Recording a set](../../docs/using-the-deck.md#recording-a-set) says where a set
goes and what is in its folder.

| | |
|---|---|
| knob | `CDJ_SET_RECORDER` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run,
`CDJ_SET_RECORDER=1 ./start.sh`. Without it these keys do what they do on the
player and nothing else. `./start.sh --record <folder>` records from the start to
the end without it.

**What it changes.** For now the emulator reads from outside what the player does
and writes the set down. On the CDJ-2000NXS2 it switches Pro DJ Link and the
[tcnet mod](../tcnet/README.md) on, which send what it reads. The aim is a
recorder in the player itself, and on the XDJ-RX3 there is one beside it, below.
None of this has run on a real player: the mod is for the emulated player only, and
`modtools/patch_update.py` does not have it.

**In this folder**

| | |
|---|---|
| `daw/` | the programs that write a project from a set folder. They need Python and nothing else, and can be run again at any time, also for sets recorded with an earlier version |
| `xdjrx3/record.json` | what the XDJ-RX3 is asked, and how that becomes a set log |
| `xdjrx3/preload.c` | the recorder in the XDJ-RX3. Setup builds it with the emulator's own guest files |
| `xdjrx3/recset.py` | makes a set folder of what that recorder leaves on the stick |

## In the XDJ-RX3

With a USB stick in the player's second port, MASTER REC makes the player write its
own `PIONEER REC/RECnnn.WAV`. With the mod on, a small library in the player writes
`RECnnn.SET` beside it: where both decks are, and every loop, tempo, fader, EQ and
effect, counted in the frames of the WAV. TRACK MARK starts a new WAV, as it does
without the mod; one `.SET` goes with all WAVs of a recording and has the first
one's name.

    python mods/set_recorder/xdjrx3/recset.py "<stick>/PIONEER REC/REC001.SET" my-set --usb1 <the stick with the tracks>
    python mods/set_recorder/daw/set2flp.py my-set

The library is loaded in front of the player's program with `LD_PRELOAD` and changes
nothing in it. It knows version 1.20 by the program's size and checksum and does
nothing in any other. A log that cannot be written, because the stick is full or gone,
ends by itself; the player's WAV does not depend on it.

In the emulator the stick is put back as it was when the player stops, the WAV and the
`.SET` with it, so there the set folder the emulator writes is the one to use.

## FL Studio

    python mods/set_recorder/daw/set2flp.py <set folder> [out.flp] [--full-paths]

turns a set folder into an FL Studio project, written beside
it. FL Studio is not needed to write one. It is written as FL Studio 2024 saves a
project; a registered FL Studio is needed to open a project again after saving.

### What is in the project

- **Each track on its own playlist lane**, named after it, grouped under its
  deck. A clip starts where the track came in; a loop or a cue jump is a cut.
  A deck with key lock on is stretched without changing pitch, one without is
  resampled, as on the player.
- **The tempo** of the set as automation: that of the deck that has played
  longest. A grid analysed at half or double the speed of the others (102.5
  beside 205) counts as the same tempo.
- **A marker** for each TRACK MARK.
- **Lanes to edit** for the trim, EQ, fader and crossfader of each deck and for
  MASTER, each only if it moved. A control that did not move sets its knob in
  the mixer. Every deck has its own inserts: trim and EQ, then fader, then
  crossfader, then a MASTER bus.
- **The exact sound**, muted: the recorded master cut at the transitions, on bar
  lines, and the unmixed deck channels if the player gave them. Mute the deck
  lanes and unmute these to hear the set as it was played.

The sound files are named from the project's folder, so the set folder can be
moved as a whole. `--full-paths` names them by their full path instead.

### Limits

- The EQ is shaped to the XDJ-RX3's: within 1.4 dB from 60 Hz up at half and at
  full down. Between those points and turning a knob up are not measured.
  Each EQ lane drives the same band on the deck's `trim + EQ` and `fader`
  inserts, so edit the lane and not one of the two.
- The colour filter, colour FX and beat FX are in the recorded master only.
- A set of the CDJ-2000NXS2 has no mixer and no recorded sound, so it has no
  lanes to edit but the tempo, and nothing to hear scratches or reverse play in.

## DAWproject

    python mods/set_recorder/daw/set2dawproject.py <set folder> [out.dawproject] [--embed | --full-paths]

writes the same set as a [DAWproject](https://github.com/bitwig/dawproject) 1.0
file, the open exchange format that its makers list for Bitwig Studio, Studio One,
Cubase and others. It follows the published format; **no DAW has been tried with
it yet**.

- **One track a deck**, with a clip for each stretch it played, over the whole
  file, so a clip can be pulled longer.
- **The tempo**, the markers and, for controls that moved, lanes for the same
  things as above. TRIM and the EQ are on the deck's track; the fader, the
  crossfader and MASTER are groups round it, each only if it did something.
- **The recorded master**, muted, past the MASTER group.
- The sound files are named from the project's folder. `--embed` puts them into
  the project file, for a DAW that does not take files from outside it.

Look at these after opening one:

- A deck without key lock changes pitch with its speed. The format leaves the name
  of that clip mode to each DAW, so set it in the clip (`repitch`, resample) if the
  pitch is not what was played.
- An MP3 may start up to 50 ms early or late, as DAWs count its first frames
  differently. WAV, AIFF and FLAC have no such difference.
- The EQ is one shelf or bell for each knob, within 2.3 dB of the XDJ-RX3's at half
  and full down.

## The set log

`set.jsonl` has one JSON object a line: `t`, seconds since the recording
started; `deck`, 1 to 4, or 0 for the mixer and the set; `event`; `value`. Sound
files are named from the set folder.

| event | value |
|---|---|
| `audio` | `{"file", "role": "master" or "deck", "start"}`: a recording and when it starts |
| `load` | `{"file", "title", "bpm", "duration", "beats": [[beat in the bar, seconds]]}` |
| `play`, `pos`, `stop` | seconds into the track; `pos` ten times a second or more |
| `jump` | `{"from", "to", "why"}` |
| `keylock` | true or false |
| `trim`, `fader`, `xfader_gain`, `master` | linear gain |
| `eq_low`, `eq_mid`, `eq_high` | dB |

A track without a `bpm` plays at the speed it was played, unstretched; a set of
such tracks alone gets a project tempo of 120. `mark` (deck 0) is a TRACK MARK.
`loop`, `rate`, `xfader`, `color`, `color_fx` and `beatfx` may be in the log; the
projects do not use them.

Back to the [mods](../../docs/mods.md).

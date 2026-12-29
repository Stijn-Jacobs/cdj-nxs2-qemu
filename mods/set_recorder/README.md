# set_recorder

Records the set you play with everything the decks did, and on the XDJ-RX3 the
mixer too, and writes it as a project for a DAW: each track on the time line, with
the tempo and the faders as lanes you can edit.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/set_recorder-dark.webp">
<img src="../../docs/img/mods/set_recorder-light.webp" alt="An XDJ-RX3 above the set played on it, opened in FL Studio: the tracks of both decks as clips, their faders and low EQ as lanes, and the recording at the bottom" width="880">
</picture>

<!-- players:start -->
| player | firmware | recording | mixer in the set |
|---|---|---|---|
| CDJ-2000NXS2 | 1.87 | TAG LIST and INFO held together for a second start and stop it, on any deck; it also switches Pro DJ Link and the tcnet mod on | none |
| XDJ-RX3 | 1.20 | MASTER REC starts and stops it | faders, EQ, effects and its sound |
<!-- players:end -->

[Recording a set](../../docs/using-the-deck.md#recording-a-set) says where a set
goes and what is in its folder.

| | |
|---|---|
| knob | `CDJ_SET_RECORDER` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run,
`CDJ_SET_RECORDER=1 ./start.sh`. The player's keys then start and stop a recording;
without the mod they do what they do on the player and nothing else.

`./start.sh --record <folder>` is the same mod, switched on for that start and
recording into that folder from the start until the player is closed.

**What it changes.** The emulator reads from outside what the player does and writes
the set down; on the CDJ-2000NXS2 it switches Pro DJ Link and the
[tcnet mod](../tcnet/README.md) on, which send what it reads. The aim is a recorder in
the player itself, and on the XDJ-RX3 there is one beside it, below. None of this has
run on a real player: the mod is for the emulated player only, and
`modtools/patch_update.py` does not have it.

**In this folder**

| | |
|---|---|
| `<player>/record.json` | what recording needs to know of a player. A player with this file has the mod |
| `<player>/setfile.py` | reads what a recorder in the player itself leaves on the stick |
| `xdjrx3/preload.c` | the recorder in the XDJ-RX3. Setup builds it with the emulator's own guest files |
| `recset.py` | makes a set folder of what such a recorder left |
| `settings.json` | what setup asks when the mod is on |
| `daw/<DAW>.json` | what a DAW has and how it counts |
| `daw/` | the programs that write a project from a set folder. They need Python and nothing else, and can be run again at any time, also for sets recorded with an earlier version |
| `recorder/` | the recorder in the emulator |
| [`SETLOG.md`](SETLOG.md) | the format of `set.jsonl`, which is all that a player and a DAW have in common |
| `tables.py` | writes the tables on this page from those files |

## In the XDJ-RX3

With a USB stick in the player's second port, MASTER REC makes the player write its
own `PIONEER REC/RECnnn.WAV`. With the mod on, a small library in the player writes
`RECnnn.SET` beside it: where both decks are, and every loop, tempo, fader, EQ and
effect, counted in the frames of the WAV. TRACK MARK starts a new WAV, as it does
without the mod; one `.SET` goes with all WAVs of a recording and has the first
one's name.

    python mods/set_recorder/recset.py "<stick>/PIONEER REC/REC001.SET" my-set --stick usb1=<the stick with the tracks>
    python mods/set_recorder/daw/set2flp.py my-set

The library is loaded in front of the player's program with `LD_PRELOAD` and changes
nothing in it. It knows version 1.20 by the program's size and checksum and does
nothing in any other. A log that cannot be written, because the stick is full or gone,
ends by itself; the player's WAV does not depend on it.

In the emulator the stick is put back as it was when the player stops, the WAV and the
`.SET` with it, so there the set folder the emulator writes is the one to use.

## The DAWs

<!-- daws:start -->
| DAW | file | written by | after each recording |
|---|---|---|---|
| DAWproject | `.dawproject` | `daw/set2dawproject.py` | no |
| FL Studio | `.flp` | `daw/set2flp.py` | yes |
<!-- daws:end -->

A deck without a mixer gives a project of its tracks alone.

**Effects, scratches and reverse play.** While SOUND COLOR FX or BEAT FX works on a
deck, until its tail has died away, and while you scratch or play backwards, the
project plays the deck as you heard it, on the track *Deck n effects*. The tracks of
that moment lie muted on *Deck n without effects*. For BEAT FX on the master it is
the recorded master, for all decks. Everything before and after stays editable.

Scratches and reverse play are covered until the deck runs forward by itself again.
Nudging a deck and moving its tempo are not kept as sound: the track's clips follow
them. The samplers, the microphone and AUX are in the recording only.

The XDJ-RX3 turns its own recording down where the decks together are louder than full
scale. The project does not, so it is louder than the recording there: turn the DAW's
master down if it clips.

That sound takes about 21 MB for each minute of a deck. To leave
both out, answer `none` when setup asks, or set `CDJ_SET_EFFECTS=none`. Of a set
recorded with its effects a project without them can be written later with
`--effects none`:

    python mods/set_recorder/daw/set2flp.py my-set my-set/plain.flp --effects none

Where each effect is in the project:

<!-- effects:start -->
| player |  | effect | kind | DAWproject | FL Studio |
|---|---|---|---|---|---|
| XDJ-RX3 | SOUND COLOR FX | SPACE | reverb | as recorded | as recorded |
| XDJ-RX3 | SOUND COLOR FX | DUB ECHO | delay | as recorded | as recorded |
| XDJ-RX3 | SOUND COLOR FX | SWEEP | other | as recorded | as recorded |
| XDJ-RX3 | SOUND COLOR FX | NOISE | other | as recorded | as recorded |
| XDJ-RX3 | SOUND COLOR FX | CRUSH | other | as recorded | as recorded |
| XDJ-RX3 | SOUND COLOR FX | FILTER | filter | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | DELAY | delay | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | ECHO | delay | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | PING PONG | other | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | SPIRAL | other | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | HELIX | other | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | REVERB | reverb | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | FLANGER | flanger | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | PHASER | phaser | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | FILTER | moving filter | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | TRANS | gate | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | ROLL | repeat | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | SLIP ROLL | repeat | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | PITCH | other | as recorded | as recorded |
| XDJ-RX3 | BEAT FX | VINYL BRAKE | speed | as recorded | as recorded |
<!-- effects:end -->

## FL Studio

    python mods/set_recorder/daw/set2flp.py <set folder> [out.flp] [--follow-tempo] [--effects recorded|none] [--full-paths]

turns a set folder into an FL Studio project, written beside
it. FL Studio is not needed to write one. It is written as FL Studio 2024 saves a
project; a registered FL Studio is needed to open a project again after saving.

### What is in the project

- **Each track on its own playlist lane**, named after it, grouped under its
  deck. A clip starts where the track came in; a loop or a cue jump is a cut.
  A track at its own speed is not stretched. One that was played faster or slower
  is stretched, without changing pitch if key lock was on, resampled if it was off.
- **One tempo**: the one the set held longest. Only a deck that held its speed for
  five seconds counts, so CUE presses and jog moves do not. A grid analysed at half
  or double the speed of the others (102.5 beside 205) counts as the same tempo.
  Where the set went faster or slower the tracks still play as they did, off the
  project's bar lines.
- With `--follow-tempo` the project's tempo moves with yours and every bar is on a
  bar line. FL Studio stretches every stretched track again at each change of tempo,
  so use it for a set with few of them.
- **Your CUE presses**, where they could be heard. Plays under two and a half
  seconds with the deck's fader, crossfader or trim closed are left out.
- **A marker** for each TRACK MARK.
- **Lanes to edit** for the trim, EQ, fader and crossfader of each deck and for
  MASTER, each only if it moved. A control that did not move sets its knob in
  the mixer. Every deck has its own inserts: trim and EQ, then fader, then
  crossfader, then a MASTER bus.
- **The recording**, muted, on the track `RECORDING`: the sound of the
  set as it was played, cut at the transitions, and the unmixed deck channels if the
  player gave them. **Solo it to hear it.** If you only unmute it, the deck tracks
  play the same music beside it and everything is heard twice, which sounds like an
  effect. `master.wav` in the set folder is the same recording for any music player.

The sound files are named from the project's folder, so the set folder can be
moved as a whole. `--full-paths` names them by their full path instead.

### Limits

- The EQ is shaped to the player's where that was measured, on the XDJ-RX3: within
  1.4 dB from 60 Hz up at half and at full down. Between those points and turning a
  knob up are not measured. Any other mixer gets FL Studio's plain bands.
  Each EQ lane drives the same band on the deck's `trim + EQ` and `fader`
  inserts, so edit the lane and not one of the two.
- The effects are recorded sound: their knobs are not lanes you can edit. A deck's
  own faders and EQ do not work on such a piece either, as they are in it already.
- A set of a deck without a mixer has no recorded sound and no lanes to edit, and
  nothing to hear scratches or reverse play in.

## DAWproject

    python mods/set_recorder/daw/set2dawproject.py <set folder> [out.dawproject] [--follow-tempo] [--embed | --full-paths]

writes the same set as a [DAWproject](https://github.com/bitwig/dawproject) 1.0
file, the open exchange format that its makers list for Bitwig Studio, Studio One,
Cubase and others. It follows the published format; **no DAW has been tried with
it yet**.

- **One track a deck**, with a clip for each stretch it played, over the whole
  file, so a clip can be pulled longer.
- **One tempo**, or yours with `--follow-tempo`, and the CUE presses that were
  heard, as above.
- **The markers** and, for controls that moved, lanes for the same things as above.
  TRIM and the EQ are on the deck's track; the fader, the crossfader and MASTER are
  groups round it, each only if it did something.
- **The recording**, muted, as `RECORDING`, past the MASTER group. Solo it:
  unmuted beside the deck tracks everything is heard twice.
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

Back to the [mods](../../docs/mods.md).

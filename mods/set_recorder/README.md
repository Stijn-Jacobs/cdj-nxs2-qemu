# set_recorder

Records the set you play with everything the decks did, and on the XDJ-RX3 and
XDJ-XZ the mixer too, and writes it as a project for a DAW: each track on the time
line, with the tempo and the faders as lanes you can edit.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/set_recorder-dark.webp">
<img src="../../docs/img/mods/set_recorder-light.webp" alt="An XDJ-RX3 above the set played on it, opened in FL Studio: the tracks of both decks as clips, their faders and low EQ as lanes, and the recording at the bottom" width="880">
</picture>

<!-- players:start -->
| player | firmware | recording | mixer in the set |
|---|---|---|---|
| CDJ-2000NXS2 | 1.87 | TAG LIST and INFO held together for a second start and stop it, on each deck, which writes a log to its own stick; its DISC EJECT lamp blinks meanwhile | none |
| XDJ-RX3 | 1.20 | MASTER REC starts and stops it | faders, EQ, effects and its sound |
| XDJ-XZ | 1.26 | MASTER REC starts and stops it | trims and faders, with [`mixer_knobs`](../mixer_knobs/README.md) |
<!-- players:end -->

The player does the recording itself and writes it to its USB stick. Afterwards a
program on your computer, `recset.py`, makes the project from that stick. You need no
other mod, and a deck records just as well alone.

The mod has only been used on the emulated player, never on a real one. The patch page
and `modtools/patch_update.py` can write it into the player's own firmware update, but
not yet for the XDJ-XZ.
Use a stick with plenty of free space.

**If you patched a CDJ-2000NXS2 with v0.0.18, patch it again with the new file.** With
the recorder of v0.0.18, starting a recording on a full FAT32 stick stops the screen for
up to half a minute, and a jump in the track meanwhile silences the music for seconds.
The new one does not start on a stick that full.

## Switching it on

Say yes to it in `./setup.sh`, or in `./setup.sh --reconfigure` when the player is set
up already. For one start only:

    CDJ_SET_RECORDER=1 ./start.sh

With the mod on, the start gives the player a copy of each stick and keeps it. Your own
stick is only read. The start boots the player from power-on, so it takes a little longer.

## Recording on the XDJ-RX3 and the XDJ-XZ

1. Start the player with the mod on. Your stick is in USB 1. In USB 2 there is an empty
   one of 8 GB, which takes up to about 2 GB of your disk for an hour of recording.
   `MEDIA_IMG_SRC2=<image>` puts a stick of your own there.
2. Press **MASTER REC** and play your set. **TRACK MARK** puts a mark in it.
3. Press **MASTER REC** again to stop, and wait until its lamp is out.
4. Close the player. The start says where the sticks are: two files in the folder
   `sticks` beside `cdj.conf`. The recording is on the one that ends in `usb2.img`.
5. Make the set, with the stick your tracks are on after `--stick usb1=`:

       python mods/set_recorder/recset.py sticks/<name>-usb2.img my-set --stick usb1=sticks/<name>-usb1.img

   When the start named no `usb1` file the player wrote nothing to that stick: name
   the stick's own image there.

The XDJ-XZ's mixer is a chip of its own, which does not tell the player where its
knobs and faders are. The option [`mixer_knobs`](../mixer_knobs/README.md), on with this
mod, makes it tell. The project then has lanes for the trims, the faders and the
crossfader. The EQ and the effects are in the set, but not in the project: they were not
matched to a DAW's. While a start uses the simple mix, because setup has not built
[the mixer's module](../../docs/dsp-module.md), the recording is silent and there are no
knobs in the set.

**Room on the stick.** The player's own WAV takes 635 MB an hour. The log is small, except on
the XDJ-RX3 while an effect works on a deck, while it is scratched or plays backwards, and
for five seconds after that: then the deck's sound goes in as well, which is 1.3 GB for an hour of
it, for each deck. A stick that needs more than half of the time to write the log gets no
more of that sound for the rest of the recording, so that the WAV can go on; those effects
are then not in the project, and the program says which.

## Recording on the CDJ-2000NXS2

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/set_recorder-keys-dark.webp">
<img src="../../docs/img/mods/set_recorder-keys-light.webp" alt="The top of a CDJ-2000NXS2 with a track playing: TAG LIST and INFO, held together for a second to start and stop the recording, and DISC EJECT, which blinks while it records, are outlined" width="880">
</picture>

1. Start the deck with the mod on. It needs a stick that it can write to.
   A nearly full stick can stall the player while it looks for room, and this may
   interrupt the music. So on a FAT32 stick the recorder does not start with less than
   about 1 % free, or when it finds no room close to where the player writes next. It ends
   the recording when half of that 1 % is left, or no room is close any more.
2. Hold **TAG LIST** and **INFO** together for a second. The **DISC EJECT** lamp
   blinks for as long as the deck records.
3. Play your set. The two keys held together do not open their own screens; pressed
   alone they do, 0.12 s later than without this mod.
4. Hold the two keys again to stop. The lamp stops blinking.
5. Close the deck. The start says where its stick is: a file in the folder `sticks`
   beside `cdj.conf`.
6. Make the set:

       python mods/set_recorder/recset.py sticks/<name>-usb1.img my-set

The deck has no mixer, so its set has no faders, EQ, effects or sound: the project is
made of your own tracks.

If the lamp does not blink, the deck does not record: it has no stick or SD card, or one
that is locked, not FAT, or too full (step 1). The
player's screen says nothing about it, so look at the lamp.

Writing to an SD card is untried: the emulated player has no SD slot.

**Two or more decks.** Every deck needs a stick or an SD card of its own to record to,
also one that plays a track from another deck's stick. Link the decks
(`CDJ_DJLINK=1`), start and stop the recording on each, and give all the sticks at once:

    python mods/set_recorder/recset.py <stick 1> <stick 2> my-set

A linked deck also notes the beats of the others, and `recset.py` lays the recordings
together by those. The tracks need a beat grid for it. It says how far the beats are from
the place it found; look at the project before you rely on it.

With the mod on, a linked deck tells the others every two seconds that it has the mod,
and four times a second while it records, in a small packet on UDP port 50077. The other
decks with the mod answer that; a CDJ-2000NXS2 without it throws the packet away.

The player shows nothing about a linked deck that does not have the mod. `recset.py` names
the decks that were linked and that no log has anything of.

## Making the set

`recset.py` needs Python, and not the player. In the portable program, run it with the
Python that comes with it, from the program's folder:

    runtime\python\python.exe app\mods\set_recorder\recset.py <stick> my-set

| | |
|---|---|
| `<stick>` | a kept stick, a real stick or a folder with its files |
| `my-set` | the new folder for the set |
| `--log <name>` | another recording than the last one on the stick, such as `REC001.SET` |
| `--stick <name>=<stick>` | where the tracks are, when they are not on the stick with the recording |
| `--effects daw` | makes the effects that the DAW has itself with its own plugins, where that is possible |
| `--effects similar` | the same, and also the effects that come out only similar to the player's |
| `--effects none` | leaves the effects out of the project |

It copies the tracks you played, writes `set.jsonl` with all that happened, and makes
the FL Studio project. [What you get](../../docs/using-the-deck.md#what-you-get) lists
the folder's files. For another DAW, run [its writer](#the-daws) on that folder.

The kept sticks stay until you delete them. One is as large as your stick, and every
start in which the player wrote something leaves another.

## When something goes wrong

- **The power goes, or the player is closed while it records.** What was written until
  then is there. On the CDJ-2000NXS2 the last 5 seconds can be missing.
- **The stick is full, or its free room is too scattered.** The recording ends by itself,
  the DISC EJECT lamp of a CDJ-2000NXS2 stops blinking, and what was recorded until then is
  kept. The music goes on. On an XDJ-RX3 the player's own WAV can be left empty then: the
  set is still made, and is silent for as long as that WAV was.
- **The stick is pulled out.** The recording ends. Let a computer check that stick, as
  with any stick pulled out while it is written.
- **The disk of your computer has little room.** The start says so before you play.

The mod makes files of its own and does not write to the rekordbox library.

## The DAWs

<!-- daws:start -->
| DAW | file | written by | by recset.py |
|---|---|---|---|
| Ableton Live | `.als` | `daw/set2als.py` | no |
| DAWproject | `.dawproject` | `daw/set2dawproject.py` | no |
| FL Studio | `.flp` | `daw/set2flp.py` | yes |
<!-- daws:end -->

A deck without a mixer gives a project of its tracks alone.

**Scratches, backspins, reverse play and the VINYL brake.** No clip of a DAW plays
backwards or at a speed that changes all the time. For each of these moves the program
makes a sound file in the set's `scratches` folder: the track itself, read at the places
where the player says it was. It lies on the deck's own track, named *scratch* with its
time, and the fader, the EQ and the rest work on it as on the clips beside it. Key lock
does nothing there, as on the player. A move with the fader closed is left out. This
needs numpy, and for anything but a WAV also ffmpeg, pygame or macOS.

Where that cannot be done, for example because the track is not on the stick, the project
has the player's own recording of the move, and the program says why.

**Effects.** While SOUND COLOR FX or BEAT FX works on a
deck, until its tail has died away, the project plays the deck as you heard it, with
any scratch in it, on the track *Deck n effects*. The tracks of
that moment lie muted on *Deck n without effects*. For BEAT FX on the master it is
the recorded master, for all decks. Everything before and after stays editable.

Where you nudge a deck or move its tempo, the track is cut into clips at the speeds the
deck had.

A set without that sound, such as an older one, has the DAW's own effects where the
table below names one, and the program says which effects are missing.

The samplers, the microphone and AUX are in the recording only.

The XDJ-RX3 turns its own recording down where the decks together are louder than full
scale. The project does not, so it is louder than the recording there: turn the DAW's
master down if it clips.

That sound takes about 21 MB for each minute of a deck. To leave
both out, give `recset.py` `--effects none`, or write a project without them later:

    python mods/set_recorder/daw/set2flp.py my-set my-set/plain.flp --effects none

**The DAW's own effects.** With `--effects daw`, for `recset.py` or for the writer
of a DAW, the project makes an effect with a plugin of the DAW where this
table names one. The deck's track then plays through the effect, and what you did with
its knobs is on lanes you can edit. A ROLL is clips of the same stretch of the track,
again and again. Where another effect worked on the deck in the same
stretch, the whole stretch is as you heard it.

Effects that the table calls *similar* have the player's timing and about its tone, but
not its exact sound, so `--effects daw` leaves them as recorded. `--effects similar`
takes them too. Listen to those before you use the project. A set without any recorded
effects gets them without asking, as there is nothing else to play.

An effect that sweeps from the beat is made only where the log says which beat that
was: with QUANTIZE on, and not switched on in the middle between two. The program
says of each stretch it left as recorded why it did.

Where each effect is in the project. *Compared* means that the effect was worked out from
the same track and knobs and held against a recording of the player itself. *By
calculation* means that it only follows what the player's program does: nobody has yet
held it against the player's sound, and the program says so when it uses one.

<!-- effects:start -->
| player |  | effect | kind | Ableton Live | DAWproject | FL Studio | checked |
|---|---|---|---|---|---|---|---|
| XDJ-RX3 | SOUND COLOR FX | SPACE | reverb | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | SOUND COLOR FX | DUB ECHO | delay | as recorded | as recorded | 6 Fruity Free Filter and 3 Fruity Delay 2 and the insert's volume, similar | compared |
| XDJ-RX3 | SOUND COLOR FX | SWEEP | other | 4 Auto Filter | as recorded | 4 Fruity Free Filter | compared |
| XDJ-RX3 | SOUND COLOR FX | NOISE | other | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | SOUND COLOR FX | CRUSH | other | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | SOUND COLOR FX | FILTER | filter | Auto Filter | as recorded | Fruity Free Filter | compared |
| XDJ-RX3 | BEAT FX | DELAY | delay | Delay | as recorded | Fruity Delay 2 | compared |
| XDJ-RX3 | BEAT FX | ECHO | delay | Delay | as recorded | Fruity Delay 2 | compared |
| XDJ-RX3 | BEAT FX | PING PONG | other | Delay | as recorded | 2 Fruity Delay 2 | compared |
| XDJ-RX3 | BEAT FX | SPIRAL | other | as recorded | as recorded | 4 Fruity Free Filter and 2 Fruity Delay 2 and the insert's volume, similar | compared |
| XDJ-RX3 | BEAT FX | HELIX | other | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | BEAT FX | REVERB | reverb | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | BEAT FX | FLANGER | flanger | as recorded | as recorded | Fruity Flanger | compared |
| XDJ-RX3 | BEAT FX | PHASER | phaser | as recorded | as recorded | Fruity Phaser | compared |
| XDJ-RX3 | BEAT FX | FILTER | moving filter | as recorded | as recorded | the insert's volume and 3 Fruity Free Filter, similar | compared: 0.6 to 0.8 dB apart, 1.0 to 1.4 dB with LEVEL/DEPTH at 0.9 |
| XDJ-RX3 | BEAT FX | TRANS | gate | Utility | as recorded | the insert's volume | compared |
| XDJ-RX3 | BEAT FX | ROLL | repeat | clips | clips | clips | compared |
| XDJ-RX3 | BEAT FX | SLIP ROLL | repeat | clips | clips | clips | compared |
| XDJ-RX3 | BEAT FX | PITCH | other | as recorded | as recorded | as recorded |  |
| XDJ-RX3 | BEAT FX | VINYL BRAKE | speed | clips and Auto Filter, similar | as recorded | clips and Fruity Free Filter, similar | compared |
| XDJ-XZ | SOUND COLOR FX | SPACE | reverb | as recorded | as recorded | as recorded |  |
| XDJ-XZ | SOUND COLOR FX | DUB ECHO | delay | as recorded | as recorded | as recorded |  |
| XDJ-XZ | SOUND COLOR FX | SWEEP | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | SOUND COLOR FX | NOISE | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | SOUND COLOR FX | CRUSH | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | SOUND COLOR FX | FILTER | filter | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | DELAY | delay | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | ECHO | delay | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | PING PONG | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | SPIRAL | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | HELIX | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | REVERB | reverb | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | FLANGER | flanger | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | PHASER | phaser | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | FILTER | moving filter | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | TRANS | gate | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | ROLL | repeat | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | SLIP ROLL | repeat | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | PITCH | other | as recorded | as recorded | as recorded |  |
| XDJ-XZ | BEAT FX | VINYL BRAKE | speed | as recorded | as recorded | as recorded |  |
<!-- effects:end -->

## FL Studio

    python mods/set_recorder/daw/set2flp.py <set folder> [out.flp] [--follow-tempo] [--effects recorded|daw|similar|none] [--full-paths]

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
  crossfader, then a MASTER bus. The top of a lane is the control all the way open and
  the bottom is all the way shut; an EQ lane has 0 dB in the middle. Projects made with an
  earlier version show a fader that is open at 80%. Run the command above on the same set
  folder to make one again; it sounds the same.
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
  knob up are not measured. That is for the player's EQ setting. A recording
  made with an earlier version of the mod does not say whether it was EQ or ISOLATOR: it is
  taken as EQ, unless a knob goes deeper than an EQ can. With ISOLATOR, or a
  mixer whose EQ is not known, the EQ is left out of the project and the program says so.
  Each EQ lane drives the same band on the deck's `trim + EQ` and `fader`
  inserts, so edit the lane and not one of the two.
- Effects as recorded are sound: their knobs are not lanes you can edit. A deck's
  own faders and EQ do not work on such a piece either, as they are in it already.
- A set of a deck without a mixer has no recorded sound and no lanes to edit, and
  nothing to hear reverse play in.

## Ableton Live

    python mods/set_recorder/daw/set2als.py <set folder> [out.als] [--follow-tempo] [--effects recorded|daw|similar|none] [--no-eq]

writes the same set as a Live Set, for Live 11 and later. Ableton does not document the
file; this one has the parts that sets saved by Live 11.0 have. Live 12 opens it, and
one listener found a set the same as its recording.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/set_recorder-live-dark.webp">
<img src="../../docs/img/mods/set_recorder-live-light.webp" alt="A set of two decks opened in Ableton Live 12: the four tracks as clips on two deck tracks, the faders and the low EQ as lanes, and the muted recording at the bottom" width="880">
</picture>

- **What is in it**: the tracks, groups, lanes, markers and the muted recording listed under
  [DAWproject](#dawproject), with the markers as locators. Live 10 and older cannot open it.
- **How it opens**: in the Arrangement view with automation shown, and under each track a lane for
  each control that moved.
- **Clips**: a track at its own speed is not warped. Any other is, at the speed it was
  played at: in Complex Pro with key lock, in Re-Pitch without.
- **A track that is not on the computer**: Live opens the set all the same and shows its clip as
  "Sample Offline"; the rest plays.
- **Exporting a long set**: Live first needs about 45 MB a minute of free space on its own drive,
  3.3 GB for 75 minutes.
- **Which Live**: EQ Eight comes with Standard and Suite. For Intro or Lite write the set with
  `--no-eq`, which leaves the EQ knobs out; all the rest is in every edition. Intro holds
  16 audio tracks and Lite 8, and both two return tracks.
- **Faders**: the lane of a fader or crossfader that moved is at its top when that is all the way
  open. Live's own fader goes 6 dB further, so a Utility before it takes those off again; keep the two together.
- **EQ**: an EQ Eight on the deck's track. One of its bands ends at 15 dB, so each knob is
  two bands set alike, on two lanes: edit both. By a measurement of Live's filters it is within
  3 dB of the XDJ-RX3's at half and full down.
- **With `--effects daw`**, FILTER is an Auto Filter on the deck's track. Close to the middle of the
  knob, where the player mixes the filter in, it differs by up to 2 dB from 60 Hz to 10 kHz and more
  above that. SWEEP is four of them one after the other. Where the player damps a filter
  more than Auto Filter can, an EQ Eight with one bell after it makes up for that. ECHO,
  DELAY and PING PONG are a Delay on a return track. Where their knob goes past the point
  from which it turns the deck down, that return has a MASTER lane of its own: edit both.
  TRANS is the gain of a Utility. VINYL BRAKE ends a little early in a fast set, as Live
  takes no clip above 999 BPM. DUB ECHO, SPIRAL and the FILTER of BEAT FX need chains side
  by side, which are not made here; FLANGER and PHASER were not fitted to Live's.
- The sound files are named by their full path and from the set's folder.

## DAWproject

    python mods/set_recorder/daw/set2dawproject.py <set folder> [out.dawproject] [--follow-tempo] [--effects recorded|daw|similar|none] [--embed | --full-paths]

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
  groups round it, each only if it did something. A volume lane goes as far above 0 dB as
  the DAW's own fader, so a fader that is all the way open is not at its top.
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

## How it works

| | |
|---|---|
| knobs | `CDJ_SET_RECORDER`, `CDJ_MAIN_SETLOG`, `CDJ_MAIN_SETKEYS`, `CDJ_MAIN_SETKEYSINFO` |
| on / off | `1` / `0` |
| default | off |

**XDJ-RX3.** The player's own recorder writes `PIONEER REC/RECnnn.WAV`. A small library,
loaded in front of the player's program with `LD_PRELOAD`, writes `RECnnn.SET` beside
it: where both decks are, and every loop, tempo, fader, EQ and effect, counted in the
frames of the WAV. A TRACK MARK starts a new WAV, as it does without the mod; one `.SET`
goes with all WAVs of a recording and has the first one's name. The library changes
nothing in the program. It knows version 1.20 by the program's size and a checksum of
all but its instructions, and does nothing in any other. The WAV does not depend on it.

In an update the library would lie beside the program, and a
[script](../../linux/program.start) starts the two. It counts the
starts with the library that did not last a minute, in one small file where the player
keeps its settings. After three of them it starts the player without the library, and a
start that lasts sets the count back. Installing the same update again does not: the way
out is an update with another version of the library, or the maker's own, which has none.

**XDJ-XZ.** The same library, with what is this player's own in `xdjxz/facts.h`. It finds
the functions of the program by their names, in version 1.26. The WAV is what the mixer's
DSP sends back to the player, so it is behind the decks. `recset.py` measures by how much
from the sound and moves the recording by that. It needs numpy and ffmpeg for it, and says
so when it could not.

**CDJ-2000NXS2.** A patch of the MAIN firmware writes `CDJ-SET/0001.SET` and on to the
USB stick, or to the SD card when no stick is in: the tracks with their path, play and
stop, the position and every jump, the loops, the tempo and MASTER TEMPO. It puts the
log on the stick every 5 seconds. DISC EJECT is dark otherwise without a disc, and lit
with one.

**In this folder**

| | |
|---|---|
| `<player>/record.json` | what reading a player's log needs to know. A player with this file has the mod |
| `xdjrx3/preload.c` | the recorder in the XDJ-RX3 |
| `xdjrx3/preload.so` | the same, built |
| `xdjxz/preload.c`, `facts.h`, `preload.so` | the recorder in the XDJ-XZ |
| `cdj2000nxs2/main_setlog.s` | the recorder in the CDJ-2000NXS2 |
| `recset.py` | makes a set and its project of what the player left on its stick |
| `recorder/` | the readers of the logs, for `recset.py` |
| `daw/<DAW>.json` | what a DAW has and how it counts |
| `daw/` | the programs that write a project from a set folder. They can be run again at any time, also for sets recorded with an earlier version |
| [`SETLOG.md`](SETLOG.md) | the format of `set.jsonl`, which is all that a player and a DAW have in common |
| `tables.py` | writes the tables on this page from those files |

Back to the [mods](../../docs/mods.md).

# A recorded set in FL Studio

[Front page](../README.md) › [Documentation](../docs/README.md) › DAW export

    python daw/set2flp.py <set folder> [out.flp] [--full-paths]

turns a set folder (`set.jsonl` and the sound it names) into an FL Studio
project, written beside it. Python's standard library is all it needs, and FL
Studio is not needed to write one. It is written as FL Studio 2024 saves a
project; a registered FL Studio is needed to open a project again after saving.

## What is in the project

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

## Limits

- The EQ is shaped to the XDJ-RX3's: within 1.4 dB from 60 Hz up at half and at
  full down. Between those points and turning a knob up are not measured.
  Each EQ lane drives the same band on the deck's `trim + EQ` and `fader`
  inserts, so edit the lane and not one of the two.
- The colour filter, colour FX and beat FX are in the recorded master only.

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
`loop`, `rate`,
`xfader`, `color`, `color_fx` and `beatfx` may be in the log; the project does
not use them.

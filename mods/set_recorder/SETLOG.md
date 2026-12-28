# The set log

`set.jsonl` in a set's folder is what the recorders write and the DAW writers read:
what the decks and the mixer did, one JSON object a line, in the order of their times.
Neither side knows the other. A new player only has to write this file, and a new DAW
only has to read it.

    {"t": 12.345678, "deck": 1, "event": "play", "value": 30.0}

`t` is in seconds since the recording started; `deck` is 1 to 4, or 0 for the mixer and
the whole set. Sound files are named from the set's folder. A line may have more than
these four keys; a reader leaves the ones it does not know.

**Version 1.** A reader skips an event it does not know. So a new event, or a new key in
a value, does not raise the version. It is raised only when an older reader would make
something wrong of the log, and a reader refuses a log that is newer than itself.

## Every log

| event | value |
|---|---|
| `set` | the first line, on deck 0: `{"version", "player", "clock"}`, the player by the name on the unit |
| `load` | `{"file", "title", "artist", "bpm", "duration", "beats": [[beat in the bar, seconds]]}`; only `file` is needed |
| `unload` | null |
| `play`, `pos`, `stop` | seconds into the track; `pos` ten times a second or more while it plays |
| `jump` | `{"from", "to", "why"}`; `why` is `loop`, `cue`, `hotcue` or `?` |

A track without a `bpm` plays at the speed it was played, unstretched; a set of such
tracks alone gets a project tempo of 120.

## When the player has it

| event | value |
|---|---|
| `keylock` | true or false; false without it |
| `rate` | the deck's speed, 1.0 is the track's own |
| `loop` | `{"in", "out"}` in seconds, null when it ends |
| `mark` | a TRACK MARK, on deck 0 |
| `audio` | `{"file", "role": "master" or "deck", "start"}`: recorded sound and when it starts |

## A player with a mixer

A deck without one leaves all of these out; its project then has no lanes and no mixer
settings.

| event | value |
|---|---|
| `mixer` | how to rebuild this mixer in a DAW, below, on deck 0 before the first value |
| `trim`, `fader`, `xfader_gain`, and `master` on deck 0 | linear gain, 1 leaves the sound as it is |
| `eq_low`, `eq_mid`, `eq_high` | dB |
| `xfader` | the crossfader, -1 to 1, on deck 0 |
| `color` | the SOUND COLOR FX knob, -1 to 1 |
| `color_fx` | the effect's name, null when it is off |
| `beatfx` | `{"name", "on", "deck", "time_ms", "depth"}` on deck 0; `deck` is where it works, 0 the master |

The `mixer` line makes a set complete: a project can be written from it anywhere,
without the player's files.

    {"eq": {"knob_db": [half down, full down],
            "<daw>": {"bands": [low, mid, high], "set_db": [[at half, at full], ...]}},
     "effects": {"color_fx": {name: kind}, "beat_fx": {name: kind}}}

`knob_db` is what `eq_low` and the others say with a knob at half and at full down.
`bands` is what one DAW (`daw/<daw>.json`) stores for the band or bands that stand for a
knob, and `set_db` what they are set to at those two points. A DAW that is not in it uses
its own plain bands. An effect's kind is `filter`, `moving filter`, `delay`, `reverb`,
`flanger`, `phaser`, `gate`, `repeat`, `speed` or `other`.

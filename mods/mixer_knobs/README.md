# mixer_knobs

The knobs and faders of the XDJ-XZ for [`set_recorder`](../set_recorder/README.md):
TRIM, EQ, COLOR, the channel faders, the crossfader, MASTER and BEAT FX LEVEL/DEPTH,
and which SOUND COLOR FX is on. An option of the
set recorder: it goes on and off with it, unless you turn this one off. Without it a recording has the
tracks, the tempo, the loops and cues, BEAT FX and the crossfader's assign switches.

| | |
|---|---|
| knob | `CDJ_MIXER_KNOBS` |
| on / off | `1` / `0` |
| default | on |

The XDJ-XZ's mixer is run by a chip of its own, which tells the player only the
switches. `xdjxz/mixer_knobs.s` is a routine in that chip's program (`MIXER.bin`,
firmware 1.26) that puts four of its values in every frame to the player, in words
that were unused. In the emulator it needs the mixer's chip to run (`CDJ_MIXER_DSP=1`).

It replaces the program of the mixer, and the player does not check that write. It is
not offered for an update of a real player yet.

Back to the [mods](../../docs/mods.md).

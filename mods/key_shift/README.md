# key_shift

Key shift, as on the CDJ-3000: the key of the playing track moves in
semitones while the tempo stays where the tempo fader puts it. Hold MASTER
TEMPO and press hot cue pad A to move the key a semitone down, pad B a
semitone up, pad C to reset it; the shift goes to plus or minus 12 and
resets on every load. While a shift is set, the key in the title bar shows
the shifted key and the shift: an Em track shifted up two reads F#m+2.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/key_shift-dark.webp">
<img src="../../docs/img/mods/key_shift-light.webp" alt="The title bar of a CDJ-2000NXS2 with a track in A minor: the key reads Am without the mod, and Bm+2 with it after two presses of pad B" width="880">
</picture>
</p>

<p align="center"><sub>A track in Am on a CDJ-2000NXS2: its key as loaded, and shifted up two semitones with <code>key_shift</code></sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

Stock firmware 1.87 has no key shift: with MASTER TEMPO on the key holds, and
without it the key follows the tempo.

| | |
|---|---|
| knobs | `CDJ_MAIN_KEYSHIFT`, `CDJ_MAIN_KEYSHIFTPAD`, `CDJ_MAIN_KEYSHIFTLOAD`, `CDJ_MAIN_KEYSHIFTDSP`, `CDJ_MAIN_KEYSHIFTKEY` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the five
knobs to `1` in the environment. In the virtual deck app (`--app`), hold the
MASTER TEMPO key and click the hot cue pads; on a controller, use the keys
mapped to MASTER TEMPO and pads A to C.

**What it changes.** Four MAIN hooks and a DSP program change. `keyshift`
sits where MAIN builds the block it sends the DSP each frame and writes the
shift into the block's second word, in semitones. `keyshiftpad` sits at the
pad mode switch and turns pads A to C into the key controls while MASTER TEMPO
is held; the pads are not passed on as hot cue presses then. `keyshiftload`
clears the shift when a track loads. `keyshiftkey`, on the pad pass after
`keyshiftpad`, rewrites the key field of the display model the title bar is
drawn from: it keeps the track's own key, spells the shifted one (classic names
such as C#m, Ebm and F# from one table, or Camelot names such as 8A when the
export uses them) with the shift after it, and asks the display task to send
the field; with no shift the track's own key goes back. On the DSP,
`keyshiftdsp` (in `cdj2000nxs2/dsp_keyshiftdsp.s`) runs in code the program never reaches,
within the boot table's own length: it keeps MASTER TEMPO's time-stretch engine
running whenever the shift is not zero, also with MASTER TEMPO off, and
resamples its output by 2^(n/12) so the pitch moves and the tempo does not.
`python modtools/patch_update.py C2KNXS2.UPD out.UPD key_shift` writes all five
into a real update (firmware 1.87).

A shift costs the DSP what MASTER TEMPO costs, so a host that cannot hold MASTER
TEMPO in real time cannot hold a shift either. The title bar has room for five
characters after the key's symbol, so a shift of 10 or more after a
three-character key (G#m) shows the shifted key alone. Not tried on a real deck.

**On the XDJ-700** (firmware 1.15). The same control, on the PERFORM screen:
hold MASTER TEMPO and touch hot cue pad A, B or C. The firmware ignores the
touch screen while MASTER TEMPO is held, so `keyshiftpad` reads the touch
position itself, once a frame, and the pads store and recall no cues while the
key is down. This model has no key readout, so `CDJ_MAIN_KEYSHIFTKEY` does not
apply. `python modtools/patch_update.py --model xdj700 XDJ700.UPD out.UPD key_shift`
writes the four parts into a real update (firmware 1.15). Not tried on a real deck.

Back to the [mods](../../docs/mods.md).

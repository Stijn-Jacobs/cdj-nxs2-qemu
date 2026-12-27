# bpm_decimals

Shows the BPM with two decimals: 126.05 where the player shows 126.1. The
player works the BPM out to far more than it shows; this only shows more of it.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/bpm_decimals-dark.webp">
<img src="../../docs/img/mods/bpm_decimals-light.webp" alt="The BPM readout of a CDJ-2000NXS2 on a 126.05 BPM track: 126.1 without the mod, 126.05 with it" width="880">
</picture>
</p>

<p align="center"><sub>The BPM of a 126.05 BPM track on a CDJ-2000NXS2, without and with <code>bpm_decimals</code></sub></p>

The digits of the readout move a little to the left to make room, which works
as long as the first one is a 1 or not there. From 200 BPM up the readout stays
the player's own, with one decimal.

| | |
|---|---|
| knobs | `CDJ_MAIN_BPM100`, `CDJ_GUI_BPMDRAW`, `CDJ_GUI_BPMTAKE` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the three
knobs to `1` in the environment.

**What it changes.** One MAIN routine and two display routines
(`cdj2000nxs2/patch.py`). `bpm100` puts the BPM to hundredths into a half of a
word MAIN already sends the display and that the display does not use, `bpmtake`
takes it out again as it arrives, and `bpmdraw` draws the readout from it. With
one board patched and the other not, the readout is the player's own.
They are for MAIN 1.87 and display 1.81.

**Limits.** The hundredths come from the message before, so while the tempo
moves they are a moment behind. MAIN's own setting of the brightness takes them
out of the word again and again; the display keeps the last ones for up to 100
messages, and goes back to one decimal when none come, as on a dimmed screen.
Every picture the display draws goes through `bpmdraw`, those of its first
screens too, so a fault in it would show from power-on. That is not shown safe,
so `patch_update.py` writes no update with this mod: it is for the emulated
player only.

After a mod by [Matthew Salcido](https://github.com/salcido).

Tried on an emulated CDJ-2000NXS2, in the white readout and in the tempo
master's orange one. Not tried on a real deck.

Back to the [mods](../../docs/mods.md).

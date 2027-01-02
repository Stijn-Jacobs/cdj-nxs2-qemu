# beat_jump

Beat jump for the original CDJ-2000NXS, which never had it. Hold QUANTIZE and
press a pair of arrow keys: the track jumps that many beats back or forward and
plays on, on the beat and without a gap.

| hold QUANTIZE and press | jump |
|---|---|
| CUE/LOOP CALL ◄ ► | 4 beats |
| SEARCH ◄◄ ►► | 8 beats |
| TRACK SEARCH ◄◄ ►► | 16 beats |
| LOOP IN / LOOP OUT | 32 beats (IN back, OUT forward) |

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

Hold QUANTIZE first, then press; press again for another jump. While QUANTIZE
is held those keys do nothing else; without it they work as always. QUANTIZE
pressed by itself still switches quantize on and off, and after a jump it is as
it was before you held it.

A jump keeps your place inside the beat, so a track that is in the mix stays in
the mix. It follows the track's own beat grid, also where the tempo changes. A
track without a grid does not jump, and neither does a paused deck. Right after
a track starts, or after a long jump, the player may not have read far enough
yet; a jump past what it holds does nothing, so press again a moment later.

While a loop plays the keys are the player's own: CUE/LOOP CALL halves and
doubles the loop, and nothing jumps.

| | |
|---|---|
| knobs | `CDJ_MAIN_BEATJUMP`, `CDJ_MAIN_BEATJUMPSEND`, `CDJ_MAIN_BEATJUMPREACH` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the three
knobs to `1` in the environment.

**What it changes.** Two MAIN hooks and two constants of the DSP program
(`cdj2000nxs/patch.py`). `beatjump` sits where the player's UI task takes over
the panel's key state: while QUANTIZE is held it takes the arrow keys out,
there and in the panel task's note of which keys were already down, and it
notes the jump. `beatjumpsend` sits in the task that feeds the DSP: it reads
the time from the beat playing now to the beat asked for from the grid, and
sends the DSP that distance. The stock DSP program already has a command that
moves the play position inside the sound it holds in memory; the player never
uses it. `beatjumpreach` lets that command move by up to 44 seconds instead of
4.
`python modtools/patch_update.py --model cdj2000nxs C2KNXS.UPD out.UPD beat_jump`
writes all three into a real update (firmware 1.44).

Not tried on a real deck.

Back to the [mods](../../docs/mods.md).

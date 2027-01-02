# phrase_grid

Marks every 32 beats of a track, counted from its beat grid, so the phrases of
a track show without phrase analysis:

- On the zoomed waveform the downbeat that starts a phrase has a green tick
  instead of a red one.
- Under the overview the white markers stand at the start of each phrase
  instead of at each minute, and the phrases between them are blue bands in
  four shades in turn. The lower of a hot cue's two tags becomes a thin bar
  under the markers, so it does not cover them.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/phrase_grid-dark.webp">
<img src="../../docs/img/mods/phrase_grid-light.webp" alt="The same track on a CDJ-2000NXS2 without and with phrase_grid: with it every fourth downbeat tick over the zoomed waveform is green instead of red, and under the overview blue bands and white markers show the phrases" width="880">
</picture>
</p>

<p align="center"><sub>A CDJ-2000NXS2 without and with <code>phrase_grid</code>: green ticks at each phrase start, and the phrases as blue bands under the overview</sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

The count starts at hot cue A when it is set, else at the grid's first
downbeat: put A on the first beat of the music to have a track with a long
intro counted from there. A track without a beat grid keeps its minute markers.

| | |
|---|---|
| knobs | `CDJ_GUI_GRIDTICK`, `CDJ_GUI_GRIDSTRIP`, `CDJ_GUI_GRIDNEW`, `CDJ_GUI_GRIDTAG` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the four
knobs to `1` in the environment.

**With [`phrase`](../phrase/README.md).** That mod draws the phrases rekordbox
found, as a band inside the overview; this one counts bars and draws under the
overview. Both can be on.

**What it changes.** Four display routines (`cdj2000nxs2/patch.py`), no MAIN
code: `gridtick` in place of the downbeat tick, `gridstrip` in place of the
minute markers, `gridtag` in place of the drawing of a hot cue's tag, and
`gridnew`, which has the overview drawn again when a beat grid arrives after
it. `python modtools/patch_update.py C2KNXS2.UPD out.UPD phrase_grid` writes them
into a real update (display 1.81).

**Limits.** A phrase is always 32 beats. A track whose phrases are not is
marked wrong from the first odd one on.

After a mod by [Matthew Salcido](https://github.com/salcido).

Not tried on a real deck.

Back to the [mods](../../docs/mods.md).

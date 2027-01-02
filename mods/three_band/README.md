# three_band

Draws the centre waveform and the overview strip in three bands, CDJ-3000
style: low in blue, mid in amber, high in white, from the track's own 3-band
data in its `.2EX` analysis file (the `PWV7` detail and `PWV6` overview tags
rekordbox writes). A track without that data, or whose `PWV7` does not match
its colour waveform in length, keeps the stock colours.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/pair-three-band-dark.webp">
<img src="../../docs/img/pair-three-band-light.webp" alt="The same track with the stock colours and with three_band, side by side" width="880">
</picture>
</p>

<p align="center"><sub>Left, the stock colours; right, three_band on the same track: low in blue, mid in amber, high in white, in the centre waveform and the overview strip.</sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

| | |
|---|---|
| knobs | `CDJ_GUI_WAVE3`, `CDJ_GUI_WAVE3OV`, `CDJ_MAIN_WAVE3DATA`, `CDJ_MAIN_WAVE3DETAIL`, `CDJ_MAIN_WAVE3OVFETCH`, `CDJ_MAIN_WAVE3OVDATA` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf` (under `CDJ_GUI_WAVE3`; the other five follow it). `./setup.sh
--reconfigure` asks again. For one run, set all six knobs to `1` in the
environment.

**What it changes.** It patches both firmware images, under one on/off choice:

- MAIN reads `PWV7` when it builds the detail waveform and `PWV6` when it reads
  the colour preview. The detail bands are written, as words flagged so the
  display can tell them from stock ones, over the entries of the waveform
  record once the firmware has re-encoded it (that step clears the bits the
  flag uses, so it has to come after). The overview bands replace the colour
  preview in the overview payload MAIN sends to the display. Nothing about the
  link to the display changes.
- The display firmware draws a flagged column or overview record in three
  bands, and everything else exactly the stock way. The waveform therefore
  falls back to stock per track, with no state to reset.

It is a real code patch: `python modtools/patch_update.py C2KNXS2.UPD out.UPD
three_band` writes all six into a real update. The display patches are verified against display firmware 1.81, the MAIN patches against
1.87.

Not tried on a real deck.

Back to the [mods](../../docs/mods.md).

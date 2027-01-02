# tempo_wide

WIDE tempo on USB for the CDJ-850, which offers it for CDs only. TEMPO RANGE
then steps ±6 % → ±10 % → ±16 % → WIDE (±100 %) → ±6 % on a USB stick too.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/tempo_wide-dark.webp">
<img src="../../docs/img/mods/tempo_wide-light.webp" alt="The tempo range column of a CDJ-850 playing from USB after two presses of TEMPO RANGE: without the mod the range is back at 6 percent, with it WIDE is lit above 16, 10 and 6" width="880">
</picture>
</p>

<p align="center"><sub>The CDJ-850's tempo ranges on a USB stick, without and with <code>tempo_wide</code></sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

| | |
|---|---|
| knobs | `CDJ_MAIN_TEMPOWIDE`, `CDJ_MAIN_TEMPOWIDEMATH1`, `CDJ_MAIN_TEMPOWIDEMATH2` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh --model cdj850` asks about it in step 7 and saves
the answer to `cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set
the three knobs to 1.

**Why the player lacks it.** The maker limited it on purpose: the manual (page
23) says "[WIDE] can only be selected when playing music CDs (CD-DA)". The
firmware keeps to that. For a USB stick or a disc with files TEMPO RANGE goes
from ±16 % back to ±6 %, and a range left on WIDE by a CD is set to ±16 %. The
manual gives no reason. The CDJ-850's files can be MP3, AAC, WAV or AIFF; the
limit is the same for all of them.

**What it changes.** Three places in MAIN (`cdj850/patch.py`). `tempowide` sits in
the TEMPO RANGE handler and gives USB the CD's table of steps. `tempowidemath1`
and `tempowidemath2` make the two places that scale the pitch take the multiplier
that does not overflow at ±100 %, which the firmware keeps for CDs.
`python modtools/patch_update.py --model cdj850 C850MAIN.UPD out.UPD tempo_wide`
writes them into a real update (firmware 1.13).

Back to the [mods](../../docs/mods.md).

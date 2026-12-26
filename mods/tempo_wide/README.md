# tempo_wide

WIDE tempo on USB for the CDJ-850, which offers it for CDs only. TEMPO RANGE
then steps ±6 % → ±10 % → ±16 % → WIDE (±100 %) → ±6 % on a USB stick too.

| | |
|---|---|
| knobs | `CDJ_MAIN_TEMPOWIDE`, `CDJ_MAIN_TEMPOWIDEMATH1`, `CDJ_MAIN_TEMPOWIDEMATH2` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh --model cdj850` asks about it in step 7 and saves
the answer to `cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set
the three knobs to 1.

**What it changes.** Three places in MAIN (`cdj850/patch.py`). `tempowide` sits in
the TEMPO RANGE handler and gives USB the CD's table of steps. `tempowidemath1`
and `tempowidemath2` make the two places that scale the pitch take the multiplier
that does not overflow at ±100 %, which the firmware keeps for CDs.
`python modtools/patch_update.py --model cdj850 C850MAIN.UPD out.UPD tempo_wide`
writes them into a real update (firmware 1.13).

Back to the [mods](../../docs/mods.md).

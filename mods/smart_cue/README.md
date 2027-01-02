# smart_cue

Smart Cue, as on the CDJ-3000X: a hot cue that is called also becomes the cue
point, so CUE returns to the hot cue the deck last played from. Setting a hot
cue on an empty pad does the same.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/smart_cue-dark.webp">
<img src="../../docs/img/mods/smart_cue-light.webp" alt="A CDJ-2000NXS2 after hot cue A was called and CUE pressed: without the mod the deck is back at the start of the track, REMAIN 03:04.320; with it the deck is at hot cue A, REMAIN 02:48.588" width="880">
</picture>
</p>

<p align="center"><sub>After a call of hot cue A, CUE goes back to hot cue A with <code>smart_cue</code> instead of to the start of the track</sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

Stock firmware 1.87 keeps the two apart. After a hot cue, CUE goes back to
wherever the cue point was set before.

| | |
|---|---|
| knobs | `CDJ_MAIN_SMARTCUE`, `CDJ_MAIN_SMARTCUECALL`, `CDJ_MAIN_SMARTCUESET` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the three
knobs to `1` in the environment.

**Using it.** Press a hot cue pad, while the deck plays or while it is paused:
the deck does what it always did, and the cue point moves to that hot cue. The
cue point that was there before is gone, as when you set a new one yourself. A
hot loop puts the cue point at its loop-in point, without the loop. Memory cues
and the hot cues themselves are not changed. With
[`gate_cue`](../gate_cue/README.md) on as well, a pad held from pause also
moves the cue point.

The CDJ-3000X can show a hot cue's colour on the CUE button; the CDJ-2000NXS2's
button has one colour and stays as it is.

**What it changes.** Three MAIN hooks (`cdj2000nxs2/patch.py`). `smartcuecall`
sits at the entry of the hot cue recall and `smartcueset` at the end of the hot
cue set; each notes the pad. `smartcue` sits in the pad pass, which runs on
every pass of the player task: once the deck plays from the noted hot cue and
the player task has no command under way, it posts the firmware's own command
that copies one cue to another, the one that stores the cue point on an empty
pad, from the pad to the cue point. The playhead is not moved.
`python modtools/patch_update.py C2KNXS2.UPD out.UPD smart_cue` writes all three
into a real update (firmware 1.87).

Not tried on a real deck.

It can also go into the memory of a running player over USB, until that is
switched off: `python modtools/install_mod.py --install memory smart_cue`
([two ways](../../docs/mods.md#two-ways-to-put-a-mod-on-a-real-player)).

Back to the [mods](../../docs/mods.md).

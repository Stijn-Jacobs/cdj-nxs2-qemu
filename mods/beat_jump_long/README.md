# beat_jump_long

Long beat jumps, as on the CDJ-3000: the 2 beat jumps jump 32 beats and the 4
beat jumps jump 64. The 1, 8 and 16 beat jumps are unchanged. The player only
jumps into what it has already loaded, so the keys are **not always long**, and
64 beats forward seldom are: see below.

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/beat_jump_long-dark.webp">
<img src="../../docs/img/mods/beat_jump_long-light.webp" alt="The BEAT JUMP row just before and just after a touch of the backward 2 key" width="880">
</picture>
</p>

<p align="center"><sub>The BEAT JUMP row on a 200 BPM track, before and a second after a touch of the backward 2 key: REMAIN goes from 1:48.9 to 1:57.7, a jump of 32 beats (9.6 s) back less the time between the two frames.</sub></p>

The [patch page](https://stijn-jacobs.github.io/cdj-nxs2-qemu/patch/) puts it into the official
update of your own player, in the browser and at your own risk.

| | |
|---|---|
| knobs | `CDJ_MAIN_BEATJUMPLONG` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run, set the knob to
`1` in the environment.

**What it changes.** One place in MAIN (`beatjumplong` in
`cdj2000nxs2/patch.py`): where the player hands on a beat jump of 2 or 4 beats
that has passed its checks, a small routine (`cdj2000nxs2/main_beatjumplong.s`)
makes it 32 or 64 beats, if the player would take a jump that long. That holds
wherever the key comes from: the BEAT JUMP row of the touch screen and a
controller's beat jump. The keys still read 2 and 4 on the screen.
`python modtools/patch_update.py C2KNXS2.UPD out.UPD beat_jump_long` writes it
into a real update (firmware 1.87).

**Where the keys jump 2 and 4 beats as always.** The player refuses a long jump
in some places, and there the keys do what they do without the mod:

- on a track without a beat grid, where the player jumps 16 beats at most;
- on a track below 80 BPM, where it jumps 8 at most;
- near the start of a track: back is long from 32 or 64 beats into it, which is
  15 and 30 seconds at 128 BPM;
- near the end of a track, for a jump forward;
- where too little of the track is loaded, see the next part;
- inside a loop, where it jumps 4 beats at most.

**What is loaded.** At 128 BPM, 32 beats are 15 seconds and 64 beats are 30. A
jump back needs that much loaded behind the playhead. A jump forward needs 6
beats and 2 seconds more ahead of it: 20 and 35 seconds. While a track plays,
the player keeps about 25 to 30 seconds loaded ahead. So at 128 BPM:

- **2 forward** jumps 32 beats at the start of a track and while it plays. After
  a jump to another place, with the needle strip for example, it jumps 2 until
  the track has played on for a few seconds; on a paused deck it stays at 2;
- **4 forward** jumps 64 beats only just after a long jump back, when the part
  ahead is still loaded. Otherwise it jumps 4;
- **2 back** and **4 back** jump 32 and 64 beats. After a jump to another place
  about 30 seconds are loaded behind the playhead, just enough for 64 beats, and
  more as the track plays on. A second 4 back straight after the first can
  therefore jump 4.

On a slower track the same beats take longer, so the keys are long less often,
and on a faster one more often.

Not tried on a real deck.

It can also go into the memory of a running player over USB, until that is
switched off: `python modtools/install_mod.py --install memory beat_jump_long`
([two ways](../../docs/mods.md#two-ways-to-put-a-mod-on-a-real-player)).

Back to the [mods](../../docs/mods.md).

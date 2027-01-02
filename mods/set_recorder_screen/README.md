# set_recorder_screen

Shows on the CDJ-2000NXS2's own screen what [set_recorder](../set_recorder/README.md)
is doing. It works only together with that mod, which needs nothing of this one.

**It is not finished.** It changes the display's firmware as well as the main
program's, and it has not been on a player.

| | |
|---|---|
| knobs | `CDJ_MAIN_RECSEND`, `CDJ_GUI_RECTAKE`, `CDJ_GUI_RECSHOW`, `CDJ_GUI_RECCLOSE` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it after a yes to `set_recorder`. For one
run, set the four knobs and those of `set_recorder` to `1` in the environment.

## What it shows

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../../docs/img/mods/set_recorder_screen-dark.webp">
<img src="../../docs/img/mods/set_recorder_screen-light.webp" alt="Two screens of a CDJ-2000NXS2: one with the recorder's row at the bottom, and one with the message about players that have no recorder. Under them the row enlarged, what each row says, and what the boxes of the players and the mixer mean" width="880">
</picture>

One row at the bottom of the play screen, under everything the player draws there:

| row | meaning |
|---|---|
| SET RECORDER READY | nothing is recorded yet |
| red dot, REC and the time | this deck records |
| red ring, REC ON PLAYER 1 and the time | player 1 records this deck |
| red bar, RECORDING STOPPED | it stopped by itself: the stick is full, was taken out or could not be written |
| orange bar, NOT RECORDED - PLAYER 1 LOST | the deck that recorded this one no longer asks for its data |
| orange bar, PLAYER 1 STOPPED RECORDING | that deck stopped by itself, and why |

The numbers on the right are the players on the link:

| box | meaning |
|---|---|
| filled white | it has the set recorder, and its data comes in |
| filled grey | it has the set recorder, but nothing comes in |
| outlined | it has no set recorder, or another version: recorded roughly, from what every player broadcasts |
| red, struck through | it was there with the recorder and is gone |

M is the mixer: outlined when it is on the link, filled when its controls come in.

## The question at the start

When a recording starts while a player on the link has no set recorder, or another
version, a message names those players. The recording already runs. Without an answer it
goes on and the message leaves after 8 seconds. To stop it, let go of TAG LIST and INFO
and hold them again for a second. The log stays on the stick, marked as discarded, and
`recset.py` passes over it. The message takes no other key: PLAY, CUE and the browser work
as always. It is not shown again for the same players until the power goes off.

## How it works

| file | what it does |
|---|---|
| `main_recsend.s` | reads the recorder's status and sends it in eight words, in the unused half of the brightness value every deck state carries |
| `gui_rectake.s` | takes the words out as a deck state arrives |
| `gui_recshow.s` | draws the row and the message in windows of their own |
| `gui_recclose.s` | closes them when the player leaves the play screen |
| `gui_reclook.inc` | every place, colour and text |

[bpm_decimals](../bpm_decimals/README.md) uses the same half; the two take turns.
They are for MAIN 1.87 and display 1.81.

Back to the [mods](../../docs/mods.md).

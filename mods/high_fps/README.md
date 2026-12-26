# high_fps

On the CDJ-2000NXS2, draws the zoomed-in waveform about twice as often:
roughly 70 frames a second instead of 33. Zoomed fully in, the centre waveform
scrolls about 146 pixels a second, so at 33 frames it moves in visible steps;
at 70 it is smooth. At the default zoom it scrolls about 35 pixels a second
and there is little to gain (32 to 36 frames). The price is about 20 % of one
CPU core. On the XDJ-AZ it lets the player repaint on every refresh of its
panel instead of every second one (see below).

| | |
|---|---|
| knob | `CDJ_GUI_FRAME_MS` |
| on / off | `6` / `0` |
| default | on |

**Turning it on or off.** `./setup.sh` asks about it in step 7 and saves the
answer to `cdj.conf`; `./setup.sh --reconfigure` asks again. For one run,
`CDJ_GUI_FRAME_MS=0 ./start.sh` switches it off. Any value from 1 to 14 is a
shortest frame in milliseconds; 0 leaves the firmware's own 15.

**What it changes.** The display firmware's UI task sleeps out the rest of a
15 ms frame after drawing. The emulator rewrites the frame length the firmware
compares against and the sleep it takes to `<ms>`, in the display processor's
code before it runs. Animations that step once per frame would speed up with
it, so the BROWSE list's scrolling title is held to its old pace.

**On the Linux players.** The XDJ-AZ repaints its screen at most once every
two refreshes of its 59.24 Hz panel, 29.6 frames a second, which is what the
unit itself shows; with the mod on it repaints on every refresh, up to 59.2 a
second. The CDJ-1500X and the OPUS-QUAD run the same display timer. The
CDJ-3000X repaints every 21 ms (47.6 a second); with the mod on every 16 ms.
On these players the knob is on or off: any value but 0 is on. The stand-in in
the virtual machine rewrites one instruction of the player's display timer as
it starts (see `<model>/standins.tbl`). How close the emulated player gets
depends on the host, as it draws each frame in software on an emulated CPU:
on a 14-core host the XDJ-AZ and CDJ-3000X show 14 to 20 frames a second
playing a track whether the mod is on or off.

The i.MX6 players need no mod. The XDJ-XZ and XDJ-RX3 wait for the panel's
vertical sync before each flip, and the virtual machine answers that wait at
the next refresh of a 60 Hz panel, as the unit does. The XDJ-RR, XDJ-RX2 and
XDJ-RX sleep out 50 ms per frame, but in the virtual machine they draw only
3 to 9 frames a second anyway, so shortening that sleep gains nothing.

**Emulator only.** This is a knob of the emulated display board, not a firmware
patch: a real deck is paced by its own hardware, and the mod does not appear in
`modtools/patch_update.py`.

Back to the [mods](../../docs/mods.md).

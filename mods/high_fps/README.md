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

**On the XDJ-AZ.** The player repaints its screen at most once every two
refreshes of its 59.24 Hz panel, 29.6 frames a second, which is what the unit
itself shows. With the mod on it may repaint on every refresh, up to 59.2 a
second; a value from 17 up is a shortest frame in milliseconds as above, and
any value below one refresh (16.9 ms) means every refresh. The stand-in in
the virtual machine rewrites the panel rate the player paces its repaints by
(see `xdjaz/standins.tbl`). How close the emulated player
gets depends on the host, as it draws each frame in software on an emulated
CPU: on a 14-thread desktop about 29 frames a second with the mod off and 36
to 39 with it on, at no measurable cost to the audio.

**Emulator only.** This is a knob of the emulated display board, not a firmware
patch: a real deck is paced by its own hardware, and the mod does not appear in
`mods/patch_update.py`. No other player has it yet (`MOD_NOT_MODELS`).

Back to the [mods](../../docs/mods.md).

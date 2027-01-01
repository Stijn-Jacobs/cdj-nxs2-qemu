/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A deck's PCM on a TCP socket, for a host process that mixes several decks
 * (launcher/booth_hub.py). Off unless CDJ_BOOTH=<host>:<port>[:<channel>]
 * is set; then every frame the deck's host audio path is given also goes to
 * the hub, one stereo S16 frame at the deck's 44.1 kHz.
 *
 * On connecting the deck sends "CBTH", a version byte (2), its channel (0-3)
 * and its rate as a 16-bit value. After that comes a block of up to 256
 * frames at a time: the deck's own count of the first frame (32 bit), the
 * frame count (16 bit), 2 spare bytes, then the frames as int16 left, right.
 * Everything is little endian. Back comes, after each read of the hub, how many
 * frames it has had from this deck so far (32 bit).
 *
 * A deck that is AHEAD_FRAMES beyond that count waits: that is what keeps
 * decks and mixer in step when the booth is slower than real time. The socket
 * alone does not do it on macOS, which holds 2 s of sound whatever it is asked. A hub that is not listening yet is
 * retried about once a second; one that hangs up ends the tap.
 */
#ifndef CDJ_BOOTH_TAP_H
#define CDJ_BOOTH_TAP_H
#include "qemu/osdep.h"

typedef struct CdjBoothTap CdjBoothTap;

/* NULL when CDJ_BOOTH is unset or malformed. */
CdjBoothTap *cdj_booth_tap_open(const char *label, unsigned rate);

void cdj_booth_tap_put(CdjBoothTap *t, int16_t left, int16_t right);
#endif

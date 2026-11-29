/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef CDJ850_PANEL_WIRE_H
#define CDJ850_PANEL_WIRE_H

/* MAIN to panel frames, 16 bytes, byte 15 = 8-bit end-around-carry sum of
 * bytes 0..14. The first byte names the family:
 *   0x01 status page (built at 0x0C065D9E): 1 jog CUE marker (1..85, 0 off),
 *     2 jog lamps (0x08 VINYL, 0x20 JOG TOUCH, 0x40 audio memory blink),
 *     3 jog playhead (1..135, 0 or 0x88 blank), 4 track number (0xBB over
 *     99, 0xFF blank), 5..7 minutes, seconds, frames (0..74), 8..9 BPM
 *     (0xFFFF blank), 10..11 pitch magnitude in hundredths of a percent
 *     (tenths on WIDE).
 *   0x02 status page (0x0C065DF8): 4 elapsed column (0..100), 5 and 6 key
 *     LEDs, 7 beat loop and BROWSE/TAG LIST/INFO/MENU LEDs (0x0C063444), 8
 *     standby request, 9 end-of-track flash (bit 0 under 15 s, bit 1 under
 *     30 s, bit 2 lit phase), 10 cue/loop-in column on the blue strip,
 *     11 pitch sign (bits 1:0: 2 minus, 3 plus), MEMORY 0x10, red MT 0x80,
 *     12 A.CUE 0x01 and pitch decimals (0x10 hundredths, 0x20 tenths),
 *     13 REMAIN 0x01, 14 range badge 0x02 with 0x80 +-6, 0x40 +-10,
 *     0x20 +-16, 0x04 WIDE.
 *   0x80 text header, 0x81..0xAE 14-byte payload slices (0x0C066046): the
 *     header carries a sequence byte and the mode (1 three-row browser,
 *     7 dialog, 8 single centred message, 0x0A loaded track); the slices
 *     hold three row records [tag, 3 attributes, length, text], where
 *     tag & 3 is the row and tag & 0x20 the inverted row. In the loaded
 *     view row 1 is the title and a row 2 with attribute 0 = 7 the artist.
 *   0x60 a 100-bit MSB-first bitmap of memory cues and loops for the top
 *     red strip (0x0C06664E); 0x70..0x77 the 100 overview columns, height
 *     0..15 (0x0C0662AE), 12 samples in 0x70 and 14 in each of 0x71..0x76.
 */
#define PANEL_FRAME_LEN          16
#define PANEL_TX_MAX             64

/* One line per closed window, T <seq> <start ns> <end ns> <frame count>
 * followed by <frame ns>:<32 lowercase hex digits> for each MAIN TX frame. */
#define PANEL_CAPTURE_MAGIC      "CDJ850-SCIF1 1\n"
#define PANEL_CAPTURE_LIMIT      "LIMIT\n"
#define PANEL_CAPTURE_LINE_MAX   (80 + PANEL_TX_MAX * 55)
#define PANEL_CAPTURE_MAX_BYTES  (8 * 1024 * 1024)

#endif

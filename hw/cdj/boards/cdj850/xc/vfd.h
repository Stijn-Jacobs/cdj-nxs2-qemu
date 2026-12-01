/* SPDX-License-Identifier: GPL-2.0-or-later */
/* CDJ-850 DATA FL display reconstruction. */
#ifndef CDJ850_VFD_H
#define CDJ850_VFD_H
#include "cdj_common.h"
#include "panel_wire.h"
#include "vfd_display.h"
#include "vfd_pitch.h"
#include "vfd_playing.h"
#include "vfd_time.h"

/* Create the deck window. Safe headless (no window without a display). A NULL
 * display is the CDJ-850's DATA FL. */
void vfd_init(const char *title, const VfdDisplay *display);

/* The panel's own display state changed: redraw. */
void vfd_note_display_changed(void);

/* Forget the text rows the panel last sent. */
void vfd_reset_panel_text(void);

/* Legacy diagnostic accessor: two summary strings (not rendered content).
 * Always NUL-terminated; callers provide the buffers. */
void vfd_text(char *line0, unsigned n0, char *line1, unsigned n1);

/* Legacy DSP diagnostic stream; does not supply visible display content. */
void vfd_note_tx(uint8_t b);

/* Fed by panel_peer.c when MAIN->panel SCIF1 frames decode 3 display lines. */
void vfd_note_panel_text(uint8_t mode, const char *l0, const char *l1,
                         const char *l2);

/* Binary track number from a validated SCIF1 status frame. */
void vfd_note_track_number(bool known, uint8_t number);

/* Snapshot of the time digits and REMAIN mode from the SCIF1 status pages. */
void vfd_note_time(const Cdj850Time *time);

/* Whole BPM from a validated SCIF1 status frame. */
void vfd_note_bpm(bool known, uint16_t bpm);

/* Signed pitch and range from the SCIF1 status pages. */
void vfd_note_pitch(const Cdj850Pitch *pitch);

/* MASTER TEMPO lamp from the SCIF1 status flags. */
void vfd_note_master_tempo(bool enabled);

/* A.CUE lamp from the SCIF1 status flags. */
void vfd_note_auto_cue(bool enabled);

/* Navigation lamps from the SCIF1 status flags. */
void vfd_note_info(bool enabled);
void vfd_note_browse(bool enabled);
void vfd_note_tag_list(bool enabled);
void vfd_note_menu(bool enabled);

void vfd_note_playing(const Cdj850Playing *playing);

/* Selection tags decoded from the SCIF1 text records (bit 5 highlights). */
void vfd_note_panel_tags(const uint8_t tags[3]);

/* Legacy SSU0 DSP diagnostic framing; not a display protocol. */
#define VFD_FRAME_LEN 6
#define VFD_TX0_VALID 0x80
#endif

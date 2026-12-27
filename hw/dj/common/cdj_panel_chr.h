/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The boards a mixer's main CPU hears its controls from, each with a chardev
 * for its far end: a panel MCU that is an SPI slave and trades whole frames,
 * a fader board that sends frames to a UART and then pulls a line, and a
 * plain line. What is in a frame is the far end's business.
 */
#ifndef CDJ_PANEL_CHR_H
#define CDJ_PANEL_CHR_H

#include "hw/core/irq.h"
#include "chardev/char-fe.h"

#define PANEL_FRAME_MAX 256

/*
 * A slave on a byte-wide SPI. It answers from the frame it holds, so the
 * master never waits; a frame that arrives takes over at the next frame
 * boundary, and the held one is sent again until then. The master's own
 * frame goes to the chardev when its last byte is in.
 */
typedef struct PanelSpi PanelSpi;

PanelSpi *panel_spi_new(Chardev *chr, unsigned len);
uint8_t panel_spi_xfer(PanelSpi *p, uint8_t byte);

/*
 * A line driven by the chardev, '0' or '1' a byte, high until it says
 * otherwise. An edge ends a frame the SPI master left unfinished on `spi`
 * (or NULL).
 */
void panel_line_new(Chardev *chr, qemu_irq line, PanelSpi *spi);

/*
 * A board that sends len-byte frames to a UART and then pulls `line` low
 * for a moment. Returns the chardev the UART is to be created on. listening
 * says whether the CPU takes the line's interrupt yet; frames before that
 * are dropped, as the UART would lose them.
 */
Chardev *panel_uart_new(Chardev *chr, unsigned len, qemu_irq line,
                        bool (*listening)(void *opaque), void *opaque);

#endif

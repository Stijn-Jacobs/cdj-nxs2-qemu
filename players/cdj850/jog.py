# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ-850 JOG FL fields in the MAIN-to-panel SCIF1 status frame."""

from app.jog_fl import JogDisplay as Fields

# MAIN 0x0c0ec350 sends (frame % 135) + 1 and 0x0c0ec224 round(cue phase *
# 84 / 134) + 1; 0x0c064d10 supplies VINYL (including the jog/brake
# indication) and 0x0c064118 drives the audio-memory blink in the status.


class JogDisplay:
    page = 1

    @staticmethod
    def from_frame(frame):
        # MAIN 0x0c065d9e copies the jog fields into bytes 1..3 of status page 1.
        # Only accept that page with its 8-bit end-around-carry checksum.
        if not frame or len(frame) != 16 or frame[0] != 1:
            return None
        total = sum(frame[:15])
        if (total - 1) % 255 + 1 != frame[15]:
            return None
        return Fields.from_fields(*frame[1:4])

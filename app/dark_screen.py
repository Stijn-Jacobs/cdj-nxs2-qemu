# SPDX-License-Identifier: GPL-2.0-or-later
"""The screen of a mixer whose display is not worked out yet: it stays dark.
It has the interface the face view wants of a screen (frames.Screen), and a
player's display.py takes it from here until it can draw one."""


class Display:
    connected = True
    dark = True                     # nothing on it to show larger
    status = "the display is not drawn yet"

    def __init__(self, link):
        self.link = link
        self.size = (1, 1)

    def start(self):
        pass

    close = start

    def trouble(self, now):
        return None

    def via(self):
        return "nothing yet"

    def pointer(self, x, y, down):
        pass

    def key(self, sym, down):
        pass

    def set_views(self, sizes):
        pass

    def take_frame(self):
        return None

    def health(self):
        """The status bar's (text, whether all is well)."""
        return "Drawn only: the mixer is not connected", False

# SPDX-License-Identifier: GPL-2.0-or-later
"""The screen of a mixer whose main CPU's words for it are not worked out: it
stays dark, and the status bar says whether the mixer is there. A player's
display.py names it, in the place of one that draws (frames.Screen's interface)."""

from PIL import Image

from app import segdisplay

GLASS = (4, 4, 6)


class DarkDisplay:
    connected = True
    dark = True                     # nothing on it to show larger
    status = "display not worked out"

    def __init__(self, link):
        self.link = link
        self.updates = segdisplay.Updates()
        self.size = None                # of the picture not yet taken

    def start(self):
        pass

    close = start

    def trouble(self, now):
        return None

    def via(self):
        return "nothing: it stays dark"

    def pointer(self, x, y, down):
        pass

    def key(self, sym, down):
        pass

    def set_views(self, sizes):
        self.size = tuple(sizes["face"])

    def take_frame(self):
        """{"face": the dark glass} once at each size, else None."""
        if self.size is None:
            return None
        picture = Image.new("RGB", self.size, GLASS)
        self.size = None
        return {"face": picture}

    def health(self):
        """The status bar's (text, whether all is well)."""
        if not self.link.connected:
            return "Waiting for the mixer", False
        return "Controls connected  ·  no lamps or display yet", True

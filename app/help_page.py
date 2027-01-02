# SPDX-License-Identifier: GPL-2.0-or-later
"""The booth window's page of shortcuts."""

from PIL import Image, ImageDraw

from app import gfx, painter as ART

BG, RULE, EDGE = (20, 22, 26), (52, 56, 64), (84, 176, 255)
TITLE, TEXT, DIM = (236, 239, 244), (190, 195, 203), (130, 136, 146)


class HelpPage:
    """How to play a first track, the window's own shortcuts and the deck's
    other keys, on one page over the window. A click closes it."""

    MANUAL = "https://github.com/Stijn-Jacobs/cdj-nxs2-qemu/blob/main/docs/using-the-deck.md#a-booth-in-one-window"

    START = [("Point at a deck", "your keys go to the one with the blue edge"),
             ("U", "opens the USB stick"),
             ("\u2191   \u2193", "choose a folder or a track (PgUp, PgDn: ten)"),
             ("Enter", "opens the folder, loads the track"),
             ("Space", "plays it, and pauses"),
             ("The mixer", "each deck has a fader there: up is loud, down is silent")]
    MORE = [("Esc", "back in the list"), ("C", "CUE, held as on the deck"), ("L   R   D", "LINK   REKORDBOX   DISC"),
            ("-   =", "nudge slower   faster (Shift: more)"), (",   .", "previous   next track"),
            ("[   ]", "search back   forward"), ("Q   W   E", "LOOP IN   OUT   RELOOP"),
            ("S   A", "SYNC   MASTER"), ("K   P", "MASTER TEMPO   TEMPO RANGE"),
            ("V   J   Z", "SLIP   JOG MODE   REVERSE"), ("B   M   T   I", "BROWSE   MENU   TAG LIST   INFO")]

    def __init__(self, app):
        mod = app.mod_name
        window = [(mod + "+1, 2, 3 ...", "makes that deck large; press again to go back"),
                  (mod + "+0", "the same for the mixer"), (mod + "+B", "shows all of them again"),
                  (mod + "+O", "a window of its own for the deck you point at, and back"),
                  ("F3", "only its screen in a window (F11: full screen),"),
                  ("", f"{mod}+F3 where F3 is a key of the player"),
                  ("F1", "this page")]
        found = app.line and app.line.health()
        if found:
            window.append(("Controller", found[1]))
        # Columns of (title, [(key, what it does)]) one under the other.
        self.columns = [[("Play a track", self.START), ("The window", window)],
                        [("More keys for the deck you point at", self.MORE)]]
        self.surf = None
        self.button = (0, 0, 0, 0)      # the one that opens the manual, points in the page

    LINE, HEAD, PAD, COLUMNS = 24, 42, 26, ((0, 142), (500, 96))

    def draw(self, ratio, room):
        """The page as large as it needs, smaller where `room` (points) is less."""
        tall = max(sum(self.HEAD + len(lines) * self.LINE for _, lines in col) for col in self.columns)
        w, h = 930, 2 * self.PAD + tall + 48
        z = min(1.0, (room[0] - 20) / w, (room[1] - 20) / h)
        r = ratio * z
        self.size = w * z, h * z
        img = Image.new("RGB", (round(w * r), round(h * r)), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, img.width - 1, img.height - 1], outline=RULE, width=max(1, round(r)))
        font, bold, head = ART.font(13 * r), ART.font(13 * r, True), ART.font(16 * r, True)
        for (x, gap), col in zip(self.COLUMNS, self.columns):
            x, y = x + self.PAD, self.PAD
            for title, lines in col:
                d.text((x * r, (y + 8) * r), title, font=head, fill=TITLE, anchor="lm")
                y += self.HEAD
                for key, does in lines:
                    d.text((x * r, y * r), key, font=bold, fill=EDGE, anchor="lm")
                    d.text(((x + gap) * r, y * r), does, font=font, fill=TEXT, anchor="lm")
                    y += self.LINE
        x, y = self.PAD, h - self.PAD - 8
        label = "Manual on the web"
        box = (x, y - 15, x + font.getlength(label) / r + 28, y + 15)
        d.rounded_rectangle([v * r for v in box], radius=5 * r, outline=EDGE, width=max(1, round(r)))
        d.text(((box[0] + box[2]) / 2 * r, y * r), label, font=font, fill=EDGE, anchor="mm")
        self.button = tuple(v * z for v in box)
        x = box[2] + 12
        d.text(((x + 8) * r, y * r), "Click anywhere else, or press F1, to close.", font=font, fill=DIM, anchor="lm")
        self.surf = gfx.surface(img)

    def on_manual(self, x, y):
        """Whether a point of the page is on the button that opens the manual."""
        x0, y0, x1, y1 = self.button
        return x0 <= x < x1 and y0 <= y < y1

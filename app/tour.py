# SPDX-License-Identifier: GPL-2.0-or-later
"""The booth's first-time tour and its page of shortcuts.

The tour is a band over the units, which make room for it, so it covers
nothing: every key, the mouse and the sound go on as without it. Each step
points at a place in the window and is done once the user has done it there,
on the keyboard or on a controller, or with Next.
"""


import pygame
from PIL import Image, ImageDraw

from app import gfx, painter as ART
from launcher.booth import RUNNING
from app.unit_window import monitors

BG, RULE, EDGE = (20, 22, 26), (52, 56, 64), (84, 176, 255)
TITLE, TEXT, DIM = (236, 239, 244), (190, 195, 203), (130, 136, 146)
POINT = (255, 178, 46)                  # the ring round what a step is about


def wrap(text, font, room):
    """`text` in lines no wider than `room`."""
    lines = [""]
    for word in text.split(" "):
        longer = (lines[-1] + " " + word).strip()
        if lines[-1] and font.getlength(longer) > room:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


class Step:
    """`words(app)` the title and the text; `point(app)` what it is about, as
    (view, box in face units, ""), or (view, None, the words of a sign on it), or
    None; `done(app, memo)`
    whether the user did it since the step began, `memo` a dict of its own."""

    def __init__(self, words, point, done):
        self.words, self.point, self.done = words, point, done


def _deck(app, i):
    """The first (0) or second (1) deck of the booth, or None."""
    decks = sorted((d for d in app.decks if d.number), key=lambda d: d.number)
    return decks[i] if i < len(decks) else None


def _mixer(app):
    return next((d for d in app.decks if not d.number), None)


def _or_controller(app, text):
    name = app.line and app.line.controller
    return " " + text % name if name else ""


def _pick_words(app):
    other = _deck(app, 1)
    return "Point at a deck to use it", (
        "Your keys go to the one with the blue edge. Try it: move the mouse to %s."
        % ("deck %d" % other.number if other else "the mixer")
        + _or_controller(app, "Or touch a deck on the %s."))


def _pick_done(app, memo):
    memo.setdefault("seen", set()).add(app.focus.number)
    return len(memo["seen"]) > 1


def _play_words(app):
    deck = _deck(app, 0)
    machine = next(m for m in app.machines if deck in m.decks)
    waits = "" if machine.told == RUNNING else "It is still starting, about a minute. "
    return "Play a track on deck %d" % deck.number, (
        waits + "Point at it. U opens the USB stick, \u2191 and \u2193 move through the list, Enter opens a folder "
        "or loads a track. Space plays it, or click PLAY, with the orange ring."
        + _or_controller(app, "Or do it on the %s."))


def _key_box(view, *names):
    """The box of the first key of the face with one of these names or actions."""
    face = view.face
    for k in getattr(face, "keys", None) or getattr(face, "controls", ()):
        if (getattr(k, "action", None) or "") in names or k.name in names:
            if k.circle:
                x, y, r = k.circle
                return x - r, y - r, x + r, y + r
            if k.rect:
                return tuple(k.rect)
    return None


def _play_point(app):
    deck = _deck(app, 0)
    box = _key_box(deck, "play_pause", "play", "PLAY/PAUSE")
    return (deck, box, "") if box else None


def _mix_words(app):
    other = _deck(app, 1)
    if other is None:
        return "Mix", ("On the mixer, drag the fader with the orange ring, channel %d's: it sets how loud the deck is." % _deck(app, 0).number
                       + _or_controller(app, "The %s has it too."))
    return "Bring in deck %d" % other.number, (
        "Play a track on it the same way. Then go from one to the other with their faders on the mixer: up is loud, "
        "down is silent. The orange ring shows deck %d's." % other.number
        + _or_controller(app, "The faders of the %s do the same."))


def _fader(app):
    deck, mixer = _deck(app, 1) or _deck(app, 0), _mixer(app)
    if mixer is None:
        return None, None
    name = "ch%d_fader" % deck.number
    return mixer, next((c for c in getattr(mixer.face, "controls", ()) if c.action == name), None)


def _mix_point(app):
    mixer, fader = _fader(app)
    if fader is None:
        return mixer and (mixer, None, "The mixer")
    line = [float(v) for v in fader.at]
    x0, y0, x1, y1 = min(line[0], line[2]), min(line[1], line[3]), max(line[0], line[2]), max(line[1], line[3])
    return mixer, (x0 - 30, y0 - 18, x1 + 30, y1 + 18), ""


def _mix_done(app, memo):
    mixer = _mixer(app)
    if memo.get("mixer") is not mixer:  # begun, or the mixer came up since: from where its faders are now
        memo.clear()
        memo["mixer"] = mixer
    levels = getattr(mixer, "levels", {}) if mixer else {}
    now = {c.name: levels[c.name].pos for c in getattr(mixer.face, "controls", ())
           if c.name in levels and c.action.endswith("_fader")} if mixer else {}
    return any(abs(now[k] - v) > 0.05 for k, v in memo.setdefault("was", now).items() if k in now)


def _large_words(app):
    n = _deck(app, 0).number
    return "Make one of them large", (
        "%s+%d makes deck %d large; press it again to go back. %s+0 does that for the mixer. "
        "Or click a name in the bar at the bottom." % (app.mod_name, n, n, app.mod_name))


def _large_done(app, memo):
    memo["was"] = memo.get("was") or app.big is not None
    return memo["was"] and app.big is None


def _own_words(app):
    return "Your second monitor, if you like", (
        "The small button beside a name below, or %s+O, gives that one a window of its own. Drag it to your other "
        "monitor. It opens there again the next time." % app.mod_name)


STEPS = [Step(_pick_words, lambda app: (_deck(app, 1) or _mixer(app), None, "Move the mouse here"), _pick_done),
         Step(_play_words, _play_point, lambda app, memo: _deck(app, 0).playing()),
         Step(_mix_words, _mix_point, _mix_done),
         Step(_large_words, lambda app: None, _large_done)]
# Only for who has one: nothing goes there by itself.
OWN_STEP = Step(_own_words, lambda app: None, lambda app, memo: bool(app.own))


class Tour:
    H = 78                              # points
    DONE_S = 1.6                        # "Done" stands this long before the next step
    END = "That is all", "The \u201c?\u201d at the bottom right, or F1, shows all keys and this tour again."
    END_S = 8.0

    def __init__(self, on_end, steps=None):
        self.steps, self.on_end = steps or STEPS + [OWN_STEP] * (len(monitors()) > 1), on_end
        self.at, self.memo, self.done_at = 0, {}, None
        self.shown = self.surf = None
        self.buttons = []               # (x0, y0, x1, y1, what), points
        self.signs = {}

    @property
    def over(self):
        return self.at >= len(self.steps)

    def tick(self, app, now):
        """On with the tour when its step was done."""
        if self.over:
            if self.done_at is None:
                self.done_at = now
            elif now - self.done_at > self.END_S:
                self.end()
            return
        if self.done_at is None:
            if self.steps[self.at].done(app, self.memo):
                self.done_at = now
        elif now - self.done_at > self.DONE_S:
            self.next()

    def next(self):
        if self.over:
            self.end()
            return
        self.at, self.memo, self.done_at = self.at + 1, {}, None

    def end(self):
        self.on_end()

    def point(self, app):
        """What the step is about (Step.point), or None."""
        return None if self.over or self.done_at is not None else self.steps[self.at].point(app)

    def sign(self, words, ratio):
        """A sign to stand on a deck: `words` on the ring's colour."""
        if (words, ratio) in self.signs:
            return self.signs[words, ratio]
        font = ART.font(14 * ratio, True)
        img = Image.new("RGBA", (round(font.getlength(words) + 28 * ratio), round(32 * ratio)), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=6 * ratio, fill=POINT)
        d.text((img.width / 2, img.height / 2), words, font=font, fill=(20, 14, 4), anchor="mm")
        self.signs[words, ratio] = pygame.image.frombuffer(img.tobytes(), img.size, "RGBA").copy()
        return self.signs[words, ratio]

    def click(self, x, y):
        what = next((b[4] for b in self.buttons if b[0] <= x < b[2] and b[1] <= y < b[3]), None)
        if what:
            what()

    def draw(self, app, width, ratio):
        """The band, `width` points wide; True when it is drawn anew."""
        title, text = self.END if self.over else self.steps[self.at].words(app)
        done = self.done_at is not None and not self.over
        state = (title, text, done, self.at, width, ratio)
        if state == self.shown:
            return False
        self.shown = state
        r = ratio
        img = Image.new("RGB", (max(1, round(width * r)), round(self.H * r)), BG)
        d = ImageDraw.Draw(img)
        d.line([(0, img.height - 1), (img.width, img.height - 1)], fill=RULE, width=max(1, round(r)))
        self.buttons, right = [], width - 16
        labels = [("Close", self.end)] if self.over else [("Next", self.next), ("Skip the tour", self.end)]
        font = ART.font(13 * r)
        for label, what in labels:
            w = font.getlength(label) / r + 26
            box = (right - w, self.H / 2 - 15, right, self.H / 2 + 15)
            first = what == labels[0][1]
            d.rounded_rectangle([v * r for v in box], radius=5 * r, fill=EDGE if first else None,
                                outline=EDGE if first else RULE, width=max(1, round(r)))
            d.text(((box[0] + box[2]) / 2 * r, self.H / 2 * r), label, font=font, fill=(8, 14, 22) if first else TEXT,
                   anchor="mm")
            self.buttons.append((*box, what))
            right -= w + 10
        x = 20
        if not self.over:
            d.text((x * r, 21 * r), "%d of %d" % (self.at + 1, len(self.steps)), font=ART.font(12 * r), fill=DIM,
                   anchor="lm")
            x += 58
        bold = ART.font(15 * r, True)
        d.text((x * r, 21 * r), title, font=bold, fill=TITLE, anchor="lm")
        if done:
            d.text((x * r + bold.getlength(title) + 14 * r, 21 * r), "Done", font=bold, fill=(92, 214, 120), anchor="lm")
        for size in (13, 12, 11, 10):   # three lines fit in the band, a narrow window's in smaller print
            font = ART.font(size * r)
            lines = wrap(text, font, (right - x - 14) * r)
            if len(lines) <= 3:
                break
        top, step = (42, 18) if len(lines) <= 2 else (38, 15)
        for i, line in enumerate(lines[:3]):
            d.text((x * r, (top + step * i) * r), line, font=font, fill=TEXT, anchor="lm")
        self.surf = gfx.surface(img)
        return True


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
        self.buttons = []               # (x0, y0, x1, y1, "tour" or "manual"), points in the page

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
        self.buttons = []
        for label, what in (("Show the tour", "tour"), ("Manual on the web", "manual")):
            box = (x, y - 15, x + font.getlength(label) / r + 28, y + 15)
            d.rounded_rectangle([v * r for v in box], radius=5 * r, outline=EDGE, width=max(1, round(r)))
            d.text(((box[0] + box[2]) / 2 * r, y * r), label, font=font, fill=EDGE, anchor="mm")
            self.buttons.append((*[v * z for v in box], what))
            x = box[2] + 12
        d.text(((x + 8) * r, y * r), "Click anywhere else, or press F1, to close.", font=font, fill=DIM, anchor="lm")
        self.surf = gfx.surface(img)

    def at(self, x, y):
        """The button under a point of the page, or ""."""
        return next((b[4] for b in self.buttons if b[0] <= x < b[2] and b[1] <= y < b[3]), "")

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The virtual deck: the emulated player drawn as a player, in one window.

    python app/virtual_deck.py [--decks 2] [--relay 127.0.0.1:7202]

`./start.sh --app` starts the decks with their screens on VNC and runs this.
Each deck N is the machine tagged <prefix>N (show1, show2), with its screen on
VNC port <vnc-base>+N and its panel through the relay. The decks need not be
up yet: the window shows them as they arrive.

CDJ_APP_DRIVE=<file> works the face from a script of clicks, drags and keys
on named controls, through the same events a user's mouse makes (drive.py);
the release check uses it. Without it nothing of that runs.

Keys typed into the window go to the deck under the mouse (the last one it
was over), through the same key map as the QEMU window: Space play/pause,
arrows browse, Enter load, - = nudge ... (docs/using-the-deck.md, "Keyboard").

The window is pygame's (SDL's). It is laid out in points, as the desktop
measures windows, and drawn in the display's own pixels -- two a point on a
Retina screen -- so the face is as sharp as the display.
"""

import argparse
import logging
import os
import sys
import time
import webbrowser

# Before pygame loads SDL: Windows then reports sizes in points too, and
# gives the window the display's real pixels instead of stretching it.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
os.environ.setdefault("SDL_WINDOWS_DPI_SCALING", "1")

import pygame  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.append(os.path.dirname(HERE))

import booth_layout as BL  # noqa: E402
from booth_link import Booth, BoothLine  # noqa: E402
import drive  # noqa: E402
import face as FACE  # noqa: E402
import gfx  # noqa: E402
from machine import Machine  # noqa: E402
from screen_view import ScreenWindow, StripView, fit  # noqa: E402
from status_bar import StatusBar  # noqa: E402
import tour as TOUR  # noqa: E402
import unit_window as UW  # noqa: E402

# A new frame is on screen within one tick. On Windows the sleep runs at the
# system tick (15.6 ms) unless the process asks for 1 ms (fine_timer below).
TICK_MS = 4
BG = (5, 5, 5)
STATUS_S = 0.5
# A resize redraws once the window has held still this long. Redrawing is a
# downscale of cached images (art.py, ~50 ms), so this can be short.
RESCALE_S = 0.06
KEEP_S = 1.0                            # after a window was moved, before its place is written down
# What the window's frame takes, for the first layout.
TITLE_BAR = 32


# What the booth's shortcuts are pressed with. macOS has Ctrl with a digit for
# its desktops, and Cmd with M, H, W and Q for its windows: those are not used.
MAC = sys.platform == "darwin"
MOD, MOD_NAME = (pygame.KMOD_META, "Cmd") if MAC else (pygame.KMOD_CTRL, "Ctrl")
MOD_KEYS = (pygame.K_LMETA, pygame.K_RMETA) if MAC else (pygame.K_LCTRL, pygame.K_RCTRL)
BOOTH_HINT = (f"{MOD_NAME}+1, 2 ... one deck large   {MOD_NAME}+0 the mixer   {MOD_NAME}+B all of them   F1 help",
              f"{MOD_NAME}+1, 2 ... one large   {MOD_NAME}+B all   F1 help", "F1 help")

log = logging.getLogger("app")


def _tail(path, n):
    try:
        with open(path, "rb") as f:
            text = f.read()[-8192:].decode("utf-8", "replace")
    except OSError:
        return []
    return [line for line in text.splitlines() if line.strip()][-n:]


def start_log(path, args):
    """The app's own log (--log): each screen's connection changes, for a
    report when a deck's screen never comes."""
    if not path:
        return
    try:
        handler = logging.FileHandler(path, "w", encoding="utf-8")
    except OSError as e:
        print(f"app log {path}: {e}", flush=True)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    log.info("started: %s on %s, Python %s, pygame %s",
             " ".join(sys.argv), sys.platform, sys.version.split()[0], pygame.version.ver)
    log.info("decks %d, VNC %s:%d+N, frame dir %r, display logs %r",
             args.decks, args.vnc_host, args.vnc_base, args.frame_dir, args.gui_logs)


def _shape(box):
    return box[2] - box[0], box[3] - box[1]


def work_area():
    """(x, y, w, h) in points: the part of the screen a window may use,
    without the taskbar where the system says where it is."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
                # In pixels; SDL's window sizes are in points (the DPI scaling hint).
                scale = ctypes.windll.user32.GetDpiForSystem() / 96.0
                return (round(r.left / scale), round(r.top / scale),
                        round((r.right - r.left) / scale), round((r.bottom - r.top) / scale))
        except (OSError, AttributeError):
            pass
    # Elsewhere SDL cannot see the menu bar or the dock; leave room for them.
    w, h = pygame.display.get_desktop_sizes()[0]
    return 0, 0, w, h - 90


def fine_timer():
    """Ask Windows for 1 ms timers while the window is up, or every frame
    waits for the next 15.6 ms tick and the screen tops out near 60 fps."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except (OSError, AttributeError):
            pass


class App:
    GAP = 6                             # points between faces and screens

    def __init__(self, args):
        fine_timer()
        pygame.display.init()
        self.args = args
        self.booth = Booth(args.booth) if args.booth else None
        self.line = BoothLine(args.booth_line) if args.booth and args.booth_line else None
        self.tour = self.help = None
        if self.booth:
            self.machines = [self._machine(u) for u in self.booth.units]
            title = self.booth.title
        else:
            self.machines = [Machine(args, self._hover, self.toggle_window)]
            title = (self.face.window_title or self.face.title) + " Virtual Deck"
        self.face_w, self.face_h = self.face.size
        self.window = pygame.Window(title, (640, 480), allow_high_dpi=True, resizable=True, hidden=True)
        self.focus = None
        self.hover_text = ""
        self.windows = {}               # deck number -> ScreenWindow
        self.own = {}                   # channel -> UnitWindow, of a booth's decks and mixer
        self.keep_at = None             # when to remember where the windows are
        self.stats_next = time.monotonic() + args.stats if args.stats else None
        self.running = True
        self.grab = None                # the view holding the mouse button
        self.mouse = (0, 0)             # the last mouse position, points, and the UnitWindow it was in
        self.mouse_in = None
        self.pressed = {}               # key -> the deck that got it down, or None: a shortcut's
        self.wheel_acc = 0.0
        self.rescale_at = None
        self.set_size = None            # the size this code last gave the window
        self.redraw = True
        self.no_screen = set()          # decks whose missing screen was reported

        self.focus = next((d for d in self.decks if d.number), self.decks[0])
        self.status = StatusBar()
        self.views = []                 # (view, origin in points), left to right

        # The first size: most of the work area, the frame and status included.
        wx, wy, ww, wh = work_area()
        self.room = (int(ww * 0.94), int(wh * 0.94) - TITLE_BAR - StatusBar.H)
        self.mode = args.screen if self.dock else "face"
        if self.mode == "auto":
            self.mode = "dock" if self._dock_fits(*self.room) else "face"
        if self.booth:
            # All of the work area: a booth is wide. In it the window shows all
            # units (big is None) or one of them large, by its channel.
            self.mode, self.big, self.recent = "booth", None, []
            self.speed = None           # of the whole booth, 1.0 real time
            self.pointed = None         # where the tour's ring or its sign is, likewise
            self.edged = None           # where the active unit's edge is drawn, window pixels
            self.room = ww, wh - TITLE_BAR - StatusBar.H
        self.ratio = self._ratio()
        self.arrange()
        w, h = self.content_size
        self._resize_window((w, h + StatusBar.H))
        self.window.position = (wx + max(0, (ww - w) // 2),
                                wy + max(0, (wh - TITLE_BAR - h - StatusBar.H) // 2))
        if not args.hidden:
            self.window.show()
        # Keys are keys here, not text: no input method, no accent pop-up.
        pygame.key.stop_text_input()
        if args.screen == "window":
            for d in self.decks:
                self.toggle_window(d)

        for m in self.machines:
            m.start()
        if self.line:
            self.line.start()
        if self.booth and self.booth.memory.path and not self.booth.memory.get("tour"):
            self.start_tour()
        if self.booth:
            self._reopen()
        # A script of clicks and keys, when CDJ_APP_DRIVE names one (drive.py).
        self.driver = drive.from_env(self)

    # -- the machines -----------------------------------------------------------

    @property
    def decks(self):
        return [d for m in self.machines for d in m.decks]

    # The one machine of a window that is not a booth's.

    @property
    def face(self):
        return self.machines[0].face

    @property
    def relay(self):
        return self.machines[0].relay

    @property
    def dock(self):
        return self.machines[0].dock

    def _machine(self, unit):
        """A unit of the booth with the ports its start wrote, or, before it
        has, as its face alone."""
        argv = self.booth.attached(unit)
        args = parse_args(["--model", unit["model"], "--decks", "1"] + (argv or []))
        m = Machine(args, self._hover, self.toggle_window, unit["channel"], argv is not None)
        m.argv = argv
        return m

    def _follow_booth(self):
        """Take in the machines that have come up since, or started again, and
        what the launcher says of each."""
        fresh = False
        for i, unit in enumerate(self.booth.units):
            old = self.machines[i]
            argv = self.booth.attached(unit)
            if argv is None or argv == old.argv:
                continue                # one that stopped keeps its last picture
            new = self.machines[i] = self._machine(unit)
            deck = old.decks[0]
            screen = self.windows.get(deck.number)
            if screen:
                self._keep_places()
                screen.close()
            if deck.number in self.own:
                self.own[deck.number].take(new.decks[0])
            if self.focus is deck:
                self.focus = new.decks[0]
            if self.grab in (deck, None) or getattr(self.grab, "deck", None) is deck:
                self.grab = None
            old.close()
            new.start()
            if screen:
                self.toggle_window(new.decks[0])
            fresh = True
        units, self.speed = self.booth.told()
        for m in self.machines:
            m.told = units.get(m.channel, "")
        if fresh:
            self.arrange(self._content())

    # -- layout ---------------------------------------------------------------
    #
    # The NXS2's screen is small on a tall deck, so a face that fits the
    # monitor's height shows it small. "dock" puts each deck's screen beside
    # the faces as well, as large as the height allows; "face" is the faces
    # alone; either way a screen can also have a window of its own (F3).

    # The docked screen at its own 800 x 480 points at most: sharp (each deck
    # pixel is whole display pixels) and no larger than the deck means it.
    SCREEN_MAX = 1.0
    FACE_MIN = 0.42                     # below this the face's print is unreadable

    def _scales(self, w, h):
        """(face scale, docked screen scale) for a w x h content area."""
        n = len(self.decks)
        gaps = self.GAP * (n - 1)
        if self.args.scale and self.mode != "dock":
            return self.args.scale, 0
        if self.mode != "dock":
            s = min(h / self.face_h, (w - gaps) / (n * self.face_w))
            return max(0.3, min(1.6, s)), 0
        # The dock's bezels and padding are in face units, so they scale with
        # s; its screens get whatever height the faces leave them.
        ew, eh, e1 = self.dock.overhead()
        lcd_w, lcd_h = self.face.frame
        s = h / self.face_h
        z = min(self.SCREEN_MAX, (h - s * (n * eh + e1)) / (n * lcd_h))
        if n * self.face_w * s + lcd_w * z + ew * s + self.GAP * n > w:
            s = (w - lcd_w * z - self.GAP * n) / (n * self.face_w + ew)
        if s < self.FACE_MIN:
            s = self.FACE_MIN
            z = (w - (n * self.face_w + ew) * s - self.GAP * n) / lcd_w
        if self.args.scale:
            s = self.args.scale
        return max(0.3, s), max(0.25, z)

    def _dock_fits(self, w, h):
        mode, self.mode = self.mode, "dock"
        s, z = self._scales(w, h)
        self.mode = mode
        return z >= 0.8 and s >= self.FACE_MIN

    def _ratio(self):
        """Display pixels a point: 2 on a Retina screen, 1 on most others."""
        return self.window.get_surface().get_width() / max(1, self.window.size[0])

    def arrange(self, room=None):
        """Lay the faces (and the dock) out to fill `room` (w, h points)."""
        w, h = room or self.room
        if self.booth:
            self._arrange_booth(w, h)
            return
        s, z = self._scales(w, h)
        for d in self.decks:
            if d.surf is None or abs(d.scale - s) > 0.005 or d.ratio != self.ratio:
                d.rescale(s, self.ratio)
        if self.mode == "dock":
            self.dock.place(self.decks, z, s, self.ratio)
            # One deck: face | screen. Two: face | screens | face.
            order = [self.decks[0], self.dock] + self.decks[1:]
        else:
            if self.dock:
                self.dock.clear(self.decks)
            order = self.decks
        self.views, x = [], 0
        for i, view in enumerate(order):
            if i:
                x += self.GAP
            self.views.append((view, (x, 0)))
            x += view.size[0]
        self.content_size = (x, max(v.size[1] for v, _ in self.views))
        self.redraw = True

    def _arrange_booth(self, w, h):
        """Every unit as its face or as its screen, where booth_layout puts it."""
        here = [m for m in self.machines if m.channel not in self.own]
        units = [BL.Unit(m.channel, FACE.size_mm(m.face), m.face.frame or _shape(m.face.lcd)) for m in here]
        if self.big in self.own:
            self.big = None
        top = TOUR.Tour.H if self.tour else 0
        room = w, h - top
        places = {p.number: p for p in (BL.large(units, room, self.big) if self.big is not None
                                        else BL.whole(units, room, self.recent))}
        mm = next(p.scale for p in places.values() if p.kind == "face")
        self.views = []
        for m in here:
            place, deck = places.get(m.channel), m.decks[0]
            on_window = place is not None and place.kind == "face"
            s = (place.scale if on_window else mm) / FACE.per_mm(m.face)
            if deck.surf is None or on_window and (abs(deck.scale - s) > 0.001 or deck.ratio != self.ratio):
                deck.rescale(s, self.ratio)
            if on_window:
                deck.show_face()
                self.views.append((deck, (round(place.x), top + round(place.y + place.h) - deck.size[1])))
                continue
            strip = place and StripView(deck, f"{m.name}  ·  {m.face.title}", (place.w, place.h), BL.CAPTION,
                                        self.ratio, self.bring_in)
            deck.show_as(strip and strip.slot)
            if strip:
                self.views.append((strip, (round(place.x), top + round(place.y))))
        self.content_size = (w, h)
        self.redraw = True

    def show_booth(self, big=None):
        """The whole booth, or unit `big` (its channel, 0 the mixer) large."""
        self.big = big
        if big:
            self._used(big)
        self.arrange(self._content())

    def bring_in(self, deck):
        """A deck shown as its screen takes the place of the one used longest
        ago, or, where one unit is large, of that one."""
        self._used(deck.number)
        self.show_booth(None if self.big is None else deck.number)

    def make_large(self, number):
        """Unit `number` large; the same again: the whole booth. One in a
        window of its own comes to the front."""
        if number in self.own:
            self.own[number].win.focus()
        elif number is not None and number in [m.channel for m in self.machines]:
            self.show_booth(None if self.big == number else number)

    def toggle_own(self, number):
        """Unit `number` to a window of its own, over this one until somebody
        moves it, or back. The last one stays here."""
        if number in self.own:
            self.own[number].close()
            return
        machine = next((m for m in self.machines if m.channel == number), None)
        if machine is None or len(self.own) == len(self.machines) - 1:
            return
        deck = machine.decks[0]
        h = max(300, round(self.window.size[1] * 0.7))
        size = round(h * deck.face.size[0] / deck.face.size[1]), h
        at = UW.place_of(self._kept("own").get(str(number)), self.window, size, len(self.own))
        self.own[number] = UW.UnitWindow(deck, f"{machine.name}  \u00b7  {self.booth.title}", at, self._own_closed,
                                         self.args.hidden)
        self._keep_places()
        self.arrange(self._content())

    def _own_closed(self, win):
        if self.running:
            self._keep_places()         # where it was, for the next time
        number = win.deck.number
        del self.own[number]
        if self.grab is win.deck:
            self.grab = None
        if self.running:
            self._keep_places()
            self.arrange(self._content())

    def _kept(self, kind):
        """{number: where its window was and whether it was open} of the "own"
        windows or the "screens"."""
        kept = self.booth.memory.get(kind) if self.booth else None
        return kept if isinstance(kept, dict) else {}

    def _keep_places(self):
        """Remember where the windows are, and which are open."""
        self.keep_at = None
        if not self.booth:
            return
        for kind, wins in (("own", self.own), ("screens", self.windows)):
            kept = {n: dict(k, open=False) for n, k in self._kept(kind).items() if isinstance(k, dict)}
            for n, win in wins.items():
                kept[str(n)] = dict(UW.keep(win.win), open=True)
            if kept:
                self.booth.memory.set(kind, kept)

    def _reopen(self):
        """The windows that were open the last time, where they were."""
        for kind, wins, toggle in (("own", self.own, self.toggle_own), ("screens", self.windows, lambda n: self.toggle_window(
                next(m for m in self.machines if m.channel == n).decks[0]))):
            opened = [n for n, k in self._kept(kind).items() if isinstance(k, dict) and k.get("open")]
            for m in self.machines:
                if str(m.channel) in opened and m.channel not in wins:     # --screen window may have opened it
                    toggle(m.channel)

    mod, mod_name = MOD, MOD_NAME

    def start_tour(self):
        self.help = None
        self.tour = TOUR.Tour(self._end_tour)
        self.arrange(self._content())

    def _end_tour(self):
        self.tour = None
        self.booth.memory.set("tour", "seen")
        self.arrange(self._content())

    def show_help(self):
        """The page of shortcuts, or away with it."""
        self.help = None if self.help else TOUR.HelpPage(self)
        if self.help:
            self.help.draw(self.ratio, self._content())
        self.redraw = True

    def _help_at(self):
        w, h = self._content()
        return (w - self.help.size[0]) / 2, (h - self.help.size[1]) / 2

    def _follow_line(self):
        """The unit touched on the controller becomes the active one, and the
        bridge hears which that is."""
        while self.line.touched:
            n = self.line.touched.popleft()
            self.focus = next((d for d in self.decks if d.number == n), self.focus)
            self._used(self.focus.number if not self.focus.away else 0)
        self.line.tell(self.focus.number, [d.number for d in self.decks if d.number and not d.away])

    def _used(self, number):
        """A deck was used: the last two used are the ones drawn large. The mixer always is."""
        if not number:
            return
        self.recent = [number] + [n for n in self.recent if n != number]

    def _resize_window(self, size):
        self.set_size = tuple(size)
        self.window.size = size

    def toggle_mode(self):
        """Dock or undock the screens, the window growing or shrinking to the
        new layout: laid out for the room the first window had."""
        if not self.dock:
            return
        self.mode = "face" if self.mode == "dock" else "dock"
        self.arrange(self.room)
        w, h = self.content_size
        self._resize_window((w, h + StatusBar.H))

    def toggle_window(self, deck):
        """Open this deck's screen in a window of its own, or close it."""
        if not deck.has_window():
            return
        win = self.windows.pop(deck.number, None)
        if win:
            win.close()
            return
        # At its own pixels, or as large as there is room for.
        size, (_, _, aw, ah) = deck.face.window_size, work_area()
        if size[0] > aw or size[1] > ah - TITLE_BAR:
            size = fit(size, aw * 0.9, (ah - TITLE_BAR) * 0.9)
        win = ScreenWindow(deck, self._window_closed, size, self.args.hidden)
        if self.booth:
            x, y, *big = UW.place_of(self._kept("screens").get(str(deck.number)), self.window, size,
                                     len(self.windows))
            win.win.size, win.win.position = big, (x, y)
            win.resized()
        self.windows[deck.number] = win
        deck.add_sink("window", win.view)
        self._keep_places()

    def _window_closed(self, win):
        self.windows.pop(win.deck.number, None)
        win.deck.drop_sink("window")
        if self.running:
            self._keep_places()

    def _content(self):
        w, h = self.window.size
        return w, h - StatusBar.H

    def _left(self):
        """Where the row of views starts: centred in the window."""
        return max(0, (self.window.size[0] - self.content_size[0]) // 2)

    # -- drawing ------------------------------------------------------------------

    def _present(self, status_due=False):
        """Put what changed on screen: the views' changed parts, and the status
        strip when it is due (every STATUS_S) and says something new."""
        surf = self.window.get_surface()
        r = self.ratio
        left = self._left()
        full, self.redraw = self.redraw, False
        flip = full
        if full:
            surf.fill(BG)
        for view, (x, y) in self.views:
            ox, oy = round((left + x) * r), round(y * r)
            rects = view.compose()
            if full:
                surf.blit(view.surf, (ox, oy))
            for rect in [] if full else rects:
                surf.blit(view.surf, rect.move(ox, oy), area=rect)
                flip = True
        if self.booth:
            flip = self._edge(surf, full) or flip
            flip = self._point_at(surf, full, flip) or flip
            if self.tour and (self.tour.draw(self, self.window.size[0], r) or full):
                surf.blit(self.tour.surf, (0, 0))
                flip = True
            if self.help and flip:
                surf.blit(self.help.surf, [round(v * r) for v in self._help_at()])
        if status_due or full:
            w, h = self.window.size
            waits = [m for m in self.machines if m.mixer_wait]
            banner = waits and waits[0].mixer_wait.words(
                time.monotonic(), any(d.screen.connected for d in waits[0].decks)) or None
            new = self.status.show(w, r, self._health(),
                                   self.hover_text or (BOOTH_HINT if self.booth else ""), banner, bool(self.booth),
                                   [m.channel in self.own for m in self.machines] if self.booth else ())
            if (new or full) and self.status.surf is not None:
                surf.blit(self.status.surf, (0, round((h - StatusBar.H) * r)))
                flip = True
        if flip:
            self.window.flip()

    EDGE = (84, 176, 255)

    def _edge(self, surf, full):
        """Draw the edge of the active unit, the one the keys go to, in the room
        round it; True when it moved."""
        place = next((pygame.Rect(self._left() + x, y, *v.size) for v, (x, y) in self.views
                      if v is self.focus or getattr(v, "deck", None) is self.focus), None)
        r = self.ratio
        rect = place and pygame.Rect(*[round(n * r) for n in place.inflate(8, 8)])
        if rect == self.edged and not full:
            return False
        width = max(2, round(2 * r))
        if self.edged and not full:
            pygame.draw.rect(surf, BG, self.edged, width)
        if rect:
            pygame.draw.rect(surf, self.EDGE, rect, width)
        self.edged = rect
        return True

    def _point_at(self, surf, full, drawn):
        """What the tour's step is about: a ring round a control, a small sign
        on a whole deck; True when it moved."""
        at, rect = self.tour and self.tour.point(self), None
        place = at and next((pos for v, pos in self.views if v is at[0]), None)
        if place and at[1]:
            s, r = at[0].scale, self.ratio
            x0, y0, x1, y1 = at[1]
            x, y = self._left() + place[0], place[1]
            rect = pygame.Rect(round((x + x0 * s - 4) * r), round((y + y0 * s - 4) * r),
                               round(((x1 - x0) * s + 8) * r), round(((y1 - y0) * s + 8) * r))
        elif place:
            sign = self.tour.sign(at[2], self.ratio)
            rect = sign.get_rect(midtop=(round((self._left() + place[0] + at[0].size[0] / 2) * self.ratio),
                                         round((place[1] + at[0].size[1] / 2) * self.ratio)))
        if rect == self.pointed and not (drawn or full):
            return False
        moved = rect != self.pointed
        if moved and self.pointed:      # what was under it comes back with the next picture
            self.redraw = True
        self.pointed = rect
        if rect and not at[1]:
            surf.blit(sign, rect)
        elif rect:
            pygame.draw.rect(surf, TOUR.POINT, rect, max(2, round(3 * self.ratio)), round(8 * self.ratio))
        return moved

    # Slower than this the sound stutters: said beside the mixer it comes from.
    # The machines of a booth all run at the speed of the slowest.
    REAL_TIME = 0.98

    def _health(self):
        """The status bar's (name, state, whether that is the normal one) of each deck."""
        out = [h for m in self.machines for h in m.health()]
        if self.booth and self.speed is not None and self.speed < self.REAL_TIME:
            name, words, _ = out[0]
            out[0] = name, f"{words}  ·  behind real time ({self.speed:.0%})", False
        found = self.line and self.line.health()
        if found:
            out.append(found)
        return out

    def _report_no_screen(self, now):
        """Say once in the terminal, where the launcher's own lines are, why a
        deck's screen has not come, and where the display board's log is."""
        for d, args in [(d, m.args) for m in self.machines if m.attached for d in m.decks]:
            why = d.screen.trouble(now)
            if why is None:
                self.no_screen.discard(d.number)
            elif d.number not in self.no_screen:
                self.no_screen.add(d.number)
                lines = [f"deck {d.number}: still no screen ({why}, "
                         f"{args.vnc_host}:{d.screen.rfb.addr[1]}). If the rig is up, "
                         f"the display board's QEMU has probably exited."]
                if args.gui_logs:
                    path = os.path.join(args.gui_logs, f"bridge-gui-{d.tag}.log")
                    lines.append(f"  the end of {path}:")
                    lines += ["    " + line for line in _tail(path, 12)] or ["    (none, or empty)"]
                for line in lines:
                    print(line, flush=True)
                    log.warning("%s", line)

    # -- the loop ---------------------------------------------------------------

    def run(self):
        # Ctrl-C in the terminal reaches this process as well as the decks
        # (start.sh stops those): it ends the app as closing the window does.
        try:
            self._loop()
        except KeyboardInterrupt:
            pass
        finally:
            self.close()

    def _loop(self):
        status_next = 0.0
        while self.running:
            for e in pygame.event.get():
                self._event(e)
            if not self.running:
                break
            now = time.monotonic()
            if self.rescale_at and now >= self.rescale_at:
                self.rescale_at = None
                self.arrange(self._content())
            ratio = self._ratio()
            if ratio != self.ratio:     # moved to a display of another density
                self.ratio = ratio
                self.arrange(self._content())
            self._tick(now)
            if self.line:
                self._follow_line()
            if self.tour:
                self.tour.tick(self, now)
            self._report_no_screen(now)
            if self.stats_next and now >= self.stats_next:
                self.stats_next = now + self.args.stats
                print(" | ".join(d.status() for d in self.decks), flush=True)
            status_due = now >= status_next
            if status_due and self.booth:
                self._follow_booth()
            if status_due:
                status_next = now + STATUS_S
            self._present(status_due)
            for win in list(self.windows.values()):
                win.present()
            for win in list(self.own.values()):
                win.present(now, self.EDGE if win.deck is self.focus else None)
            if self.keep_at and now >= self.keep_at:
                self._keep_places()
            if self.driver:
                self.driver.tick(now)
            pygame.time.wait(TICK_MS)

    def _tick(self, now):
        for d in self.decks:
            d.tick(now)
            if d.away:                  # nothing of its face is on the window
                d.dirty = []

    # -- events -------------------------------------------------------------------

    def _screen_window(self, e):
        wid = getattr(getattr(e, "window", None), "id", None)
        return next((w for w in self.windows.values() if w.id == wid), None)

    def _own_window(self, e):
        wid = getattr(getattr(e, "window", None), "id", None)
        return next((w for w in self.own.values() if w.id == wid), None)

    def _is_main(self, e):
        win = getattr(e, "window", None)
        return win is None or win.id == self.window.id

    def _view_at(self, pos):
        """(view, pos relative to it) under pos (window points), or (None, None)."""
        left = self._left()
        for view, (x, y) in self.views:
            vx, vy = pos[0] - left - x, pos[1] - y
            if 0 <= vx < view.size[0] and 0 <= vy < view.size[1]:
                return view, (vx, vy)
        return None, None

    def _local(self, view, pos):
        left = self._left()
        for v, (x, y) in self.views:
            if v is view:
                return pos[0] - left - x, pos[1] - y
        return pos

    def _event(self, e):
        t = e.type
        if t == pygame.QUIT:
            self.running = False
        elif t == pygame.WINDOWCLOSE:
            win = self._screen_window(e) or self._own_window(e)
            if win:
                win.close()             # its deck goes on, in the booth's window
            elif self._is_main(e) and not (self.booth and MAC and pygame.key.get_mods() & MOD):
                self.running = False    # but not by Cmd+W, meant for one unit, and so near the shortcuts
        elif t == pygame.WINDOWMOVED:
            if self._screen_window(e) or self._own_window(e):
                self.keep_at = time.monotonic() + KEEP_S
        elif self._own_window(e) and t in (pygame.WINDOWSIZECHANGED, pygame.WINDOWRESIZED, pygame.WINDOWEXPOSED,
                                           pygame.WINDOWDISPLAYCHANGED):
            win = self._own_window(e)
            win.redraw = True
            if t != pygame.WINDOWEXPOSED:
                win.due = time.monotonic() + RESCALE_S
                self.keep_at = time.monotonic() + KEEP_S
        elif t in (pygame.WINDOWSIZECHANGED, pygame.WINDOWRESIZED):
            win = self._screen_window(e)
            if win:
                win.resized()
                self.keep_at = time.monotonic() + KEEP_S
            elif self._is_main(e):
                self.redraw = True
                if tuple(self.window.size) != self.set_size:
                    self.set_size = None
                    self.rescale_at = time.monotonic() + RESCALE_S
        elif t in (pygame.WINDOWEXPOSED, pygame.WINDOWDISPLAYCHANGED):
            win = self._screen_window(e)
            if win:
                win.resized()
            else:
                self.redraw = True
        elif t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            self._mouse(e)
        elif t == pygame.MOUSEWHEEL:
            self._wheel(e)
        elif t in (pygame.KEYDOWN, pygame.KEYUP):
            self._key(e, t == pygame.KEYDOWN)

    def _mouse(self, e):
        win = self._screen_window(e)
        if win:
            self.focus = win.deck
            if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                win.down(e.pos)
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 1:
                win.up(e.pos)
            elif e.type == pygame.MOUSEMOTION:
                if e.buttons[0]:
                    win.drag(e.pos)
                else:
                    win.hover(e.pos)
            return
        own = self._own_window(e)
        if own:
            self._own_mouse(own, e)
            return
        if not self._is_main(e):
            return
        self.mouse, self.mouse_in = e.pos, None
        if self.booth and (self._over_mouse(e) or self._status_mouse(e)):
            return
        if e.type == pygame.MOUSEBUTTONDOWN:
            view, pos = self._view_at(e.pos)
            if view is None:
                return
            if self.booth and view in self.decks:
                self._used(view.number)
            if e.button == 1:
                self.grab = view
                view.down(pos)
            elif e.button in (2, 3):
                view.popup(pos)
        elif e.type == pygame.MOUSEBUTTONUP:
            if e.button == 1 and self.grab:
                grab, self.grab = self.grab, None
                grab.up(self._local(grab, e.pos))
        elif self.grab:
            self.grab.drag(self._local(self.grab, e.pos))
        else:
            view, pos = self._view_at(e.pos)
            if view is not None:
                view.hover(pos)
            elif self.hover_text:
                self.hover_text = ""

    def _own_mouse(self, win, e):
        """The mouse in a unit's own window: its view gets it as in this one."""
        deck, pos = win.deck, win.local(e.pos)
        self.mouse, self.mouse_in = e.pos, win
        self.focus = deck
        if e.type == pygame.MOUSEBUTTONDOWN:
            if e.button == 1:
                self.grab = deck
                deck.down(pos)
            elif e.button in (2, 3):
                deck.popup(pos)
        elif e.type == pygame.MOUSEBUTTONUP:
            if e.button == 1 and self.grab:
                grab, self.grab = self.grab, None
                grab.up(pos)
        elif self.grab:
            self.grab.drag(pos)
        else:
            deck.hover(pos)

    def _over_mouse(self, e):
        """The help page takes a click, which closes it; the tour its own band's."""
        click = e.type == pygame.MOUSEBUTTONDOWN and e.button == 1
        if self.help and e.type != pygame.MOUSEBUTTONUP:
            if click:
                x, y = self._help_at()
                what = self.help.at(e.pos[0] - x, e.pos[1] - y)
                if what == "tour":
                    self.start_tour()
                elif what == "manual":
                    webbrowser.open(TOUR.HelpPage.MANUAL)
                else:
                    self.show_help()
            return True
        if self.tour and not self.grab and e.pos[1] < self.tour.H:
            if click:
                self.tour.click(*e.pos)
            return True
        return False

    def _status_mouse(self, e):
        """The booth's status bar under the mouse: a click on a unit's name
        makes it large or the whole booth again, one on "?" shows the help."""
        if self.grab or e.pos[1] < self.window.size[1] - StatusBar.H:
            return False
        what = self.status.at(e.pos[0])
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            if what == StatusBar.HELP:
                self.show_help()
            elif isinstance(what, tuple):
                self.toggle_own(self.machines[what[1]].channel)
            elif what is not None and what < len(self.machines):
                self.make_large(self.machines[what].channel)
        elif e.type == pygame.MOUSEMOTION:
            self.hover_text = self._bar_words(what)
        return True

    def _bar_words(self, what):
        """What a click there in the status bar does."""
        if what == StatusBar.HELP:
            return "How to play, and all keys"
        if isinstance(what, tuple):
            m = self.machines[what[1]]
            if m.channel in self.own:
                return f"Put {m.name} back in this window"
            return f"{m.name} in a window of its own" if len(self.own) < len(self.machines) - 1 else "The last one stays here"
        if what is None or what >= len(self.machines):
            return ""
        m = self.machines[what]
        return (f"Show the window of {m.name}" if m.channel in self.own else
                "Show all of them again" if self.big == m.channel else f"Make {m.name} large")

    def _wheel(self, e):
        # A mouse wheel gives whole notches; a trackpad gives fractions of one,
        # which add up to a notch as they come.
        self.wheel_acc += getattr(e, "precise_y", e.y) or e.y
        steps = int(self.wheel_acc)
        if not steps:
            return
        self.wheel_acc -= steps
        if getattr(e, "flipped", False):
            steps = -steps
        view, pos = self._view_at(self.mouse)
        if self.mouse_in in self.own.values():
            view, pos = self.mouse_in.deck, self.mouse_in.local(self.mouse)
        if view is None:
            return
        sign = 1 if steps > 0 else -1
        for _ in range(abs(steps)):
            view.wheel(pos, sign)

    def _hover(self, deck, text):
        self.focus = deck
        self.hover_text = text

    # -- the keyboard, over VNC to the focused deck ------------------------------

    def window_for_focus(self):
        self.toggle_window(self.focus)

    def _app_key(self, e):
        """What the app itself does for a key, or None for one of the deck's: F2
        docks the screens of a face that has a dock, F3 opens the screen in a
        window. A player with four decks has F3 as a key of its own: there, as
        everywhere, MOD+F3 opens the window."""
        if e.key == pygame.K_F2 and self.focus.face.dock:
            return self.toggle_mode
        if e.key == pygame.K_F3 and self.focus.has_window() and (
                e.mod & MOD or "F3" not in getattr(self.focus, "key_rows", ())):
            return self.window_for_focus
        return None

    def _booth_key(self, e, down):
        """The booth's own shortcuts, all with MOD held but F1: no player's
        keyboard has those. True when the key was one, down and up."""
        if e.key in MOD_KEYS:
            return True
        if not down:
            return self.pressed.get(e.key, self) is None and self.pressed.pop(e.key, None) is None
        if e.key == pygame.K_F1:
            self.show_help()
        elif e.mod & MOD and not e.mod & pygame.KMOD_ALT:
            # The digits by their place on the keyboard: on a French one they need Shift.
            digit = next((n for n in range(10) if e.key in (getattr(pygame, f"K_{n}"), getattr(pygame, f"K_KP{n}"))
                          or e.scancode == getattr(pygame, f"KSCAN_{n}")), None)
            if digit is not None:
                self.make_large(digit)
            elif e.key == pygame.K_b:
                self.show_booth()
            elif e.key == pygame.K_o:
                self.toggle_own(self.focus.number)
            elif e.key == pygame.K_F3:
                self.window_for_focus()
        else:
            return False
        self.pressed[e.key] = None
        return True

    def _key(self, e, down):
        if self.booth and self._booth_key(e, down):
            return
        win = self._screen_window(e)
        if win and e.key == pygame.K_F11:
            if down:
                win.fullscreen()
            return
        action = self._app_key(e) if down else None
        if action:
            self.pressed[e.key] = None      # its release is not the deck's either
            action()
            return
        if not down and self.pressed.get(e.key, self) is None:
            del self.pressed[e.key]
            return
        # The release goes to the deck that got the press, wherever the mouse is by now.
        if down:
            deck = self.pressed.setdefault(e.key, self.focus)
            if self.booth and not deck.away:
                self._used(deck.number)
        else:
            deck = self.pressed.pop(e.key, None) or self.focus
        if e.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
            shift = getattr(deck, "shift", None)
            if shift:
                shift(down)
        dispatch = getattr(deck, "key", None)
        played = dispatch(e.key, down) if dispatch is not None else False
        sym = gfx.keysym(e.key)
        if sym is not None and not played:
            deck.screen.key(sym, down)

    def snapshot(self):
        """The window as it is drawn, faces, docked screens and status strip,
        at the display's pixels."""
        self.redraw = True
        self._present()
        return gfx.image(self.window.get_surface())

    def close(self):
        self.running = False
        self._keep_places()
        if self.driver:
            self.driver.close()
        for m in self.machines:
            m.close()
        if self.line:
            self.line.close()
        for win in list(self.windows.values()) + list(self.own.values()):
            win.close()
        # A Window still alive after pygame.quit() destroys its stale SDL
        # pointer when it is collected, which can be the next App's window.
        self.window.destroy()
        pygame.quit()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--decks", type=int, default=int(os.environ.get("CDJ_DECKS", "1")),
                    choices=(1, 2), help="how many decks (env CDJ_DECKS)")
    ap.add_argument("--model", default=os.environ.get("CDJ_APP_MODEL", "cdj2000nxs2"),
                    choices=FACE.models(),
                    help="the player to draw, one with a face in players/ (env CDJ_APP_MODEL)")
    ap.add_argument("--booth", default="", metavar="FILE",
                    help="draw the units this file names in one window, a mixer and "
                         "its players; each unit brings its own ports")
    ap.add_argument("--booth-line", type=int, default=0, metavar="PORT",
                    help="with --booth: where the bridge of the booth's MIDI controller listens")
    ap.add_argument("--panel-port", type=int, default=int(os.environ.get("CDJ_PANEL_KEYSOCK", "0") or 0),
                    help="an older player's panel key port, where its keys go "
                         "(env CDJ_PANEL_KEYSOCK)")
    ap.add_argument("--state-port", type=int, default=int(os.environ.get("CDJ_PANEL_STATESOCK", "0") or 0),
                    help="where an older player sends its panel frame, which lights "
                         "the face's lamps (env CDJ_PANEL_STATESOCK)")
    ap.add_argument("--prefix", default=os.environ.get("CDJ_NAME", "show"),
                    help="machine tag prefix; deck N is <prefix>N (env CDJ_NAME)")
    ap.add_argument("--relay",
                    default=f"127.0.0.1:{os.environ.get('RELAY_PORT', '7202')}",
                    help="host:port of scripts/run/midi_relay.py, or of a Linux "
                         "player's panel port (env RELAY_PORT)")
    ap.add_argument("--vnc-host", default="127.0.0.1")
    ap.add_argument("--vnc-base", type=int,
                    default=int(os.environ.get("CDJ_APP_VNC_BASE", "5920")),
                    help="deck N's screen is on VNC port <base>+N "
                         "(env CDJ_APP_VNC_BASE)")
    ap.add_argument("--jog-screen", action="append", default=[], metavar="DECK=PORT",
                    help="deck DECK's on-jog display is the LCD its own MCU "
                         "draws, on VNC port PORT (repeatable)")
    ap.add_argument("--frame-dir", default=os.environ.get("CDJ_APP_FRAME_DIR", ""),
                    help="where the display boards write cdj-lcd-<tag>.bin "
                         "(GUI_DISPLAY=vnc; env CDJ_APP_FRAME_DIR); without it "
                         "the screen comes over VNC, at up to 33 frames a second")
    ap.add_argument("--gui-logs", default=os.environ.get("CDJ_APP_GUI_LOGS", ""),
                    help="where the display boards log (bridge-gui-<tag>.log), "
                         "named when a screen never comes (env CDJ_APP_GUI_LOGS)")
    ap.add_argument("--log", default=os.environ.get("CDJ_APP_LOG", ""),
                    help="write the app's log here: each screen's connection "
                         "changes (env CDJ_APP_LOG)")
    ap.add_argument("--screen", default=os.environ.get("CDJ_APP_SCREEN", "face"),
                    choices=("face", "dock", "window", "auto"),
                    help="face (default): the decks alone, each with its screen in "
                         "it; dock: each deck's screen large beside the faces as "
                         "well; window: the screens in windows of their own; auto: "
                         "dock when the monitor has room (env CDJ_APP_SCREEN; F2 "
                         "and F3 switch while running)")
    ap.add_argument("--scale", type=float, default=0,
                    help="face scale in points a face unit, 1.0 = 972 x 1252 points "
                         "a deck (default: fit)")
    ap.add_argument("--stats", type=float, default=0, metavar="S",
                    help="print each deck's frame rate every S seconds")
    ap.add_argument("--mixer-wait", default="", metavar="AT:MASK,...",
                    help="say that the mixer is still starting until its lamp "
                         "frame sets these bits")
    # Draw without showing the window: tests render it and read snapshot().
    ap.add_argument("--hidden", action="store_true", default=os.environ.get("CDJ_APP_HIDDEN") == "1", help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def main(argv=None):
    try:
        args = parse_args(argv)
        start_log(args.log, args)
        app = App(args)
    except KeyboardInterrupt:          # Ctrl-C while the face is first drawn
        return
    app.run()


if __name__ == "__main__":
    main()

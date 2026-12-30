# SPDX-License-Identifier: GPL-2.0-or-later
"""Drive the app from a script: clicks, drags and keys on named face controls.

Inert unless CDJ_APP_DRIVE names a file. The app then reads that file as it
grows, one JSON object a line, and works each line in turn the way a user
would: it posts the mouse or key events to SDL's queue at the control's
place on the window, so they take the user's path (hit-test, control,
datagram) and a face whose geometry or mapping is wrong fails. What it did
goes to the same name with ".out" added, one JSON line each, carrying the
command's "id":

  {"id": 1, "click": "play", "hold_s": 0.3}   press a key of the face (its
                                              name in its layout.py or face.json)
  {"id": 2, "press": "usb_stop", "hold_s": 3} press it and keep it down; done
                                              after hold_s
  {"id": 3, "release": "usb_stop", "hold_s": 2}  let it go; done after hold_s
  {"id": 4, "key": "space", "hold_s": 0.3}    type a key (pygame's key name),
                                              once the deck's screen is up. With
                                              "mod" true Ctrl (Cmd on a Mac) is
                                              held, with "window" true it is typed
                                              in the deck's screen window (F3)
  {"id": 5, "slide": 0.1}                     drag the tempo slider's cap to
                                              0 (top) .. 1 (bottom)
  {"id": 7, "shot": "<file>.png"}             save the window as it is drawn;
                                              with "window" true that deck's screen
                                              window, and its "size" in points
  {"id": 6, "look": ["play", "cue"]}          each key's mean brightness on
                                              the window and on the unlit face,
                                              and what a drawn display shows

A look answers {"lamps": {name: {"drawn": d, "body": b, "changed": c,
"lit": l}}}: d and b are the mean brightness of the key's box on the
window as drawn and on the face's own body under it, 0-255, c the share of
its pixels drawn other than the body, 0-1, and l the lamp state the view
holds. On a player whose display the app draws from the status frame the
answer also has "display": {unit id: its lit parts, "" when dark}. The first line of the
.out file, {"ready": true, ...}, comes once the window is first drawn.
The release check uses it (launcher/app_check.py); it does not change what
the app draws.
"""

import json
import os
import time

import pygame

# How long a key waits for the deck's screen (keys go to the deck over VNC).
SCREEN_WAIT_S = 60
DRAG_STEPS = 6


def from_env(app):
    path = os.environ.get("CDJ_APP_DRIVE", "")
    return Driver(app, path) if path else None


def _centre(key):
    if key.circle:
        return key.circle[:2]
    x0, y0, x1, y1 = key.rect
    return (x0 + x1) / 2, (y0 + y1) / 2


def _bounds(key):
    if key.circle:
        cx, cy, r = key.circle
        return cx - r, cy - r, cx + r, cy + r
    return key.rect


class Driver:
    def __init__(self, app, path):
        self.app = app
        self.path = path
        self.out = open(path + ".out", "a", encoding="utf-8")
        self.at = 0
        self.pending = b""
        self.todo = []                  # commands read, not yet begun
        self.steps = []                 # (due, fn) of the command being worked
        self.cmd = None
        self.began = 0.0
        self.ready = False

    # -- geometry ---------------------------------------------------------------

    def _view(self, n=1):
        return next(d for d in self.app.decks if d.number == n)

    def _key(self, view, name):
        key = next((k for k in getattr(view.face, "keys", ()) if k.name == name), None)
        if key is None:
            raise KeyError("no key %r on this face" % name)
        return key

    def _origin(self, view):
        """The view's top left on the window, points."""
        left = self.app._left()
        return next((left + x, y) for v, (x, y) in self.app.views if v is view)

    def _point(self, view, ux, uy):
        ox, oy = self._origin(view)
        return round(ox + ux * view.scale), round(oy + uy * view.scale)

    def _slider(self, view):
        if not getattr(view, "slider", None):
            raise KeyError("this face's tempo slider is not wired")
        return view.face.slider[:3]

    # -- the events -------------------------------------------------------------

    @staticmethod
    def _post(kind, **attrs):
        pygame.event.post(pygame.event.Event(kind, **attrs))

    def _mouse(self, kind, pos, held=True):
        if kind == pygame.MOUSEMOTION:
            self._post(kind, pos=pos, rel=(0, 0), buttons=(1 if held else 0, 0, 0), touch=False)
        else:
            self._post(kind, pos=pos, button=1, touch=False)

    def _plan(self, cmd, now):
        """The command's events as (due, fn), or a reply now (no events)."""
        view = self._view(cmd.get("deck", 1))
        hold = float(cmd.get("hold_s", 0.3))
        if "click" in cmd:
            pos = self._point(view, *_centre(self._key(view, cmd["click"])))
            return [(now, lambda: self._mouse(pygame.MOUSEMOTION, pos, held=False)),
                    (now, lambda: self._mouse(pygame.MOUSEBUTTONDOWN, pos)),
                    (now + hold, lambda: self._mouse(pygame.MOUSEBUTTONUP, pos))]
        if "press" in cmd:
            pos = self._point(view, *_centre(self._key(view, cmd["press"])))
            return [(now, lambda: self._mouse(pygame.MOUSEMOTION, pos, held=False)),
                    (now, lambda: self._mouse(pygame.MOUSEBUTTONDOWN, pos)),
                    (now + hold, lambda: None)]
        if "release" in cmd:
            pos = self._point(view, *_centre(self._key(view, cmd["release"])))
            return [(now, lambda: self._mouse(pygame.MOUSEBUTTONUP, pos)),
                    (now + hold, lambda: None)]
        if "slide" in cmd:
            x, top, bottom = self._slider(view)
            y0 = top + view.slider.pos * (bottom - top)
            y1 = top + float(cmd["slide"]) * (bottom - top)
            pts = [self._point(view, x, y0 + (y1 - y0) * i / DRAG_STEPS) for i in range(DRAG_STEPS + 1)]
            out = [(now, lambda: self._mouse(pygame.MOUSEBUTTONDOWN, pts[0]))]
            out += [(now + 0.03 * i, lambda p=p: self._mouse(pygame.MOUSEMOTION, p)) for i, p in enumerate(pts[1:], 1)]
            return out + [(now + 0.03 * (DRAG_STEPS + 1), lambda: self._mouse(pygame.MOUSEBUTTONUP, pts[-1]))]
        if "key" in cmd:
            code = pygame.key.key_code(cmd["key"])
            self.app.focus = view
            at = {"key": code, "mod": self.app.mod if cmd.get("mod") else 0, "unicode": "", "scancode": 0}
            if cmd.get("window"):
                at["window"] = self.app.windows[view.number].win
            return [(now, lambda: self._post(pygame.KEYDOWN, **at)), (now + hold, lambda: self._post(pygame.KEYUP, **at))]
        if "shot" in cmd:
            window = self.app.windows[view.number].win if cmd.get("window") else self.app.window
            pygame.image.save(window.get_surface(), cmd["shot"])
            return {"size": list(window.size)}
        if "look" in cmd:
            state = getattr(view.screen, "state", {})
            return {"lamps": {name: self._look(view, name) for name in cmd["look"]},
                    "display": {uid: " ".join(sorted(map(str, lit))) for uid, lit in state.items()}}
        raise ValueError("nothing to do in %r" % cmd)

    # -- what is drawn ------------------------------------------------------------

    def _look(self, view, name):
        """The key's box as drawn on the window and as the face's body has it."""
        key = self._key(view, name)
        x0, y0, x1, y1 = _bounds(key)
        r = self.app.ratio
        ox, oy = self._origin(view)
        px = view.scale * r
        win = pygame.Rect(round(ox * r + x0 * px), round(oy * r + y0 * px),
                          max(1, round((x1 - x0) * px)), max(1, round((y1 - y0) * px)))
        local = win.move(-round(ox * r), -round(oy * r))
        drawn = _pixels(self.app.window.get_surface(), win)
        under = _pixels(view.body, local)
        return {"drawn": _mean(drawn), "body": _mean(under), "changed": _changed(drawn, under), "lit": name in view.lit}

    # -- the loop -----------------------------------------------------------------

    def _read(self):
        try:
            with open(self.path, "rb") as f:
                f.seek(self.at)
                data = f.read()
        except OSError:
            return
        self.at += len(data)
        *lines, self.pending = (self.pending + data).split(b"\n")
        for line in lines:
            if line.strip():
                try:
                    self.todo.append(json.loads(line))
                except ValueError as e:
                    self._reply({"error": "bad line %r: %s" % (line[:80], e)})

    def _reply(self, msg):
        self.out.write(json.dumps(msg) + "\n")
        self.out.flush()

    def tick(self, now):
        """Once a loop pass, after the window is drawn."""
        if not self.ready:
            self.ready = True
            self._reply({"ready": True, "decks": len(self.app.decks), "t": time.time()})
        self._read()
        if self.cmd is None:
            if not self.todo:
                return
            self.cmd, self.began = self.todo.pop(0), now
            if "key" in self.cmd and not self._view(self.cmd.get("deck", 1)).screen.connected:
                self.steps = None       # posted once the screen is up
            else:
                self._begin(now)
            return
        if self.steps is None:
            if self._view(self.cmd.get("deck", 1)).screen.connected:
                self._begin(now)
            elif now - self.began > SCREEN_WAIT_S:
                self._finish({"error": "the deck's screen never connected"})
            return
        if not self.steps:
            # The last events were posted a pass ago: the loop has taken them.
            self._finish({"done": True, "s": round(now - self.began, 2)})
            return
        self._due(now)

    def _begin(self, now):
        try:
            plan = self._plan(self.cmd, now)
        except (KeyError, ValueError, StopIteration) as e:
            self._finish({"error": str(e)})
            return
        if isinstance(plan, dict):
            self._finish(dict(plan, done=True))
        else:
            self.steps = plan
            self._due(now)

    def _due(self, now):
        while self.steps and self.steps[0][0] <= now:
            self.steps.pop(0)[1]()

    def _finish(self, msg):
        self._reply(dict(msg, id=self.cmd.get("id")))
        self.cmd, self.steps = None, []

    def close(self):
        self.out.close()


def _pixels(surf, rect):
    """The RGB bytes of rect of surf, clipped to it."""
    rect = rect.clip(surf.get_rect())
    return pygame.image.tobytes(surf.subsurface(rect), "RGB") if rect.w and rect.h else b""


def _mean(data):
    """Mean of R, G and B, 0-255."""
    return round(sum(data) / len(data), 1) if data else 0.0


# A pixel drawn other than the body under it: R, G and B apart by this much in all.
CHANGED = 48


def _changed(drawn, under):
    """The share of pixels drawn other than the body under them, 0-1."""
    n = min(len(drawn), len(under)) // 3
    if not n:
        return 0.0
    diff = sum(abs(drawn[i] - under[i]) + abs(drawn[i + 1] - under[i + 1]) + abs(drawn[i + 2] - under[i + 2]) > CHANGED
               for i in range(0, 3 * n, 3))
    return round(diff / n, 3)

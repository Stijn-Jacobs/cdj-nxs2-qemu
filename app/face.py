# SPDX-License-Identifier: GPL-2.0-or-later
"""A player's face as data: app/faces/<model>.json.

The CDJ-2000NXS2's face is laid out in layout.py and drawn by art.py. Every
other player gets a file instead: its size and the position of every part in
millimetres from the top left of the chassis (measured on the manual's
top-down drawing), and its controls. A control with `off` and `mask` sends
a report bit the firmware's panel decoder recognizes. A control with
`lamp` [byte, mask] lights while MAIN's frame to the panel MCU sets that bit;
a third value names the status page the bit is in, on a board that sends more
than one (`pnl<N>`). A standalone lamp has geometry and a `lamp` entry.
A knob with `level` sets that report byte to its position, 0-255.
A lever (`latch`) stays where it was put: a click holds its bit, the next one
lets go.

A chassis that is not drawn the common way names its art class in `art`, and
a jog with a display of its own names the decoder of that display's fields in
`jog.display`, both as "module.Class" of a module in the face's own folder,
app/faces/<model>/.

A player with more than one deck in it (an all-in-one: decks, a mixer and one
screen) has a console face instead: a file with `controls`, each of which names
the action of the player's own (midi/<actions>_actions.py) it drives and the
deck it drives it for, and the shape it has on the panel: a key (`rect` or
`circle`), a `knob`, a `fader` (from the end that reads 0 to the full one), a
`jog` or an `encoder`. A key with a `lamp` lights while the player's LAMPS role
of that name is on in its deck's lamp frame.
"""

import importlib
import json
import os
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))

# Face units a millimetre: a 320 mm chassis is then about as wide as the NXS2's
# 972-unit face, so the window scales both the same way.
UNITS_PER_MM = 3.0


@dataclass
class FaceKey:
    name: str
    label: str
    rect: tuple | None = None
    circle: tuple | None = None
    off: int | None = None
    mask: int | None = None
    keycap: str = ""
    kind: str = "rect"              # art.py's key look
    color: str = ""                 # layout.py's colour name
    symbol: str = ""
    font: int = 9
    latch: bool = False
    lamp: tuple | None = None       # (byte, mask) or (byte, mask, status page)
    level: int | None = None        # the report byte a knob sets to its position

    @property
    def wired(self):
        return self.off is not None

    def hit(self, x, y):
        if self.circle:
            cx, cy, r = self.circle
            return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1

    def datagram(self, op):
        return f"0x{self.off:02x}:{self.mask}:0:{op}"


@dataclass
class Face:
    title: str
    size: tuple
    panel: tuple
    screen: tuple
    needle: tuple | None            # the needle search strip, where the player has one
    rotary: tuple
    rotary_radius: float
    rotary_off: int | None          # the report byte the selector counts in, where it is known
    jog: tuple
    platter_radius: float
    slider: tuple                   # x, top and bottom of the cap's travel, cap w, h
    keys: list
    slots: list                     # recesses: the USB port, the SD slot
    printed: list                   # x, y, text, size
    pills: list                     # x, y, text
    badges: list                    # x, y, text, colour name
    frames: list                    # x, y, text
    rules: list                     # polylines
    standby: tuple | None           # the standby lamp
    touch: tuple | None = None      # the LCD's touch coordinate space, pixels
    touch_via: str = ""             # "panel": the panel MCU digitises it; "vnc": the display board's pointer
    usb_label: tuple | None = None  # the USB port's rating (text, y), where the NXS2's position is not the player's
    name_at: tuple | None = None    # x, y and width of the model name, where it sits on the panel
    slider_pad: tuple | None = None # the slider plate's margin above and below its scale
    zero_mark: bool = True          # the lamp at the slider's centre
    standby_icon: tuple = (-18.0, -29.0)    # the power symbol, from the standby lamp
    frame: tuple | None = None      # the LCD's pixels as the board draws them
    jog_counter: dict | None = None # the platter's report scale, where the jog counter has been measured
    slider_off: int | None = None   # the report byte of the tempo slider's position word, where it has been measured
    slider_invert: bool = False     # the slider's word falls as it moves towards '+'
    jog_display: str = ""           # the decoder of the jog's own display, "module.Class"
    art: str = ""                   # the art class of a chassis drawn its own way, "module.Class"

    @property
    def lcd(self):
        return _fit(self.screen, self.frame)

    @property
    def jog_mode_box(self):
        """The dark plate behind the JOG MODE key and its VINYL/CDJ lamps."""
        x0, y0, x1, y1 = self.key_named("JOG MODE").rect
        return x0 - 61, y0 - 8.5, x1 + 10, y1 + 8.5

    def key_named(self, name):
        return next(k for k in self.keys if k.name == name)

    def has_key(self, name):
        return any(k.name == name for k in self.keys)

    def turn_datagram(self, detents):
        return f"0x{self.rotary_off:02x}:{int(detents)}:0:rot" if self.rotary_off is not None else None


@dataclass
class Control:
    """One control of a console face. `at` is a key's rect, the centre and
    radius of a round key, knob, jog or encoder, or a fader's line from its 0
    end to its full one."""
    action: str
    deck: int
    shape: str                      # rect, circle, knob, fader, jog, encoder
    at: tuple
    label: str = ""
    kind: str = "rect"              # art.py's key look
    color: str = ""
    symbol: str = ""
    font: int = 9
    lamp: str = ""                  # the player's LAMPS role that lights it
    rest: float = 0.0               # a level's share of its travel until it is moved: the idle frame's
    cap: tuple = (10.0, 6.0)        # a fader cap's width across its line and length along it

    @property
    def name(self):
        return f"{self.action} {self.deck}"

    @property
    def rect(self):
        return self.at if self.shape == "rect" else None

    @property
    def circle(self):
        return self.at if self.shape != "rect" and self.shape != "fader" else None

    def hit(self, x, y):
        if self.shape == "fader":
            along, across, length = self._on_line(x, y)
            reach = self.cap[0] / 2
            return across <= reach and -reach <= along <= length + reach
        if self.shape == "rect":
            x0, y0, x1, y1 = self.at
            return x0 <= x <= x1 and y0 <= y <= y1
        cx, cy, r = self.at
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def share(self, x, y):
        """A fader's share of its travel at (x, y), 0 to 1."""
        along, _, length = self._on_line(x, y)
        return min(1.0, max(0.0, along / length))

    def _on_line(self, x, y):
        """How far (x, y) is along a fader's line and away from it, and its length."""
        x0, y0, x1, y1 = self.at
        dx, dy = x1 - x0, y1 - y0
        length = (dx * dx + dy * dy) ** 0.5
        return (((x - x0) * dx + (y - y0) * dy) / length, abs((x - x0) * dy - (y - y0) * dx) / length, length)


@dataclass
class Console:
    title: str
    size: tuple
    screen: tuple
    touch: tuple                    # the screen's pointer space, pixels
    actions: str                    # the player whose actions module the controls name
    tag: str                        # the panel port's deck tags: <tag>1 left, <tag>2 right
    controls: list
    plates: list                    # the sections' plates
    printed: list                   # x, y, text, size
    rules: list                     # polylines

    @property
    def frame(self):
        return self.touch

    @property
    def lcd(self):
        return _fit(self.screen, self.frame)


def _fit(screen, frame):
    """The part of `screen` the frame fills: the frame's own aspect, centred,
    with the bezel's black around it."""
    x0, y0, x1, y1 = screen
    if not frame:
        return screen
    w, h = x1 - x0, y1 - y0
    fw, fh = frame
    if w * fh > h * fw:
        w = h * fw / fh
    else:
        h = w * fh / fw
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def _read(model):
    with open(os.path.join(HERE, "faces", model + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _names():
    return sorted(f[:-5] for f in os.listdir(os.path.join(HERE, "faces")) if f.endswith(".json"))


def available():
    """The one-deck faces."""
    return [m for m in _names() if "controls" not in _read(m)]


def consoles():
    """The faces of the players with more than one deck in them."""
    return [m for m in _names() if "controls" in _read(m)]


def _units(values):
    return tuple(v * UNITS_PER_MM for v in values)


SHAPES = ("rect", "circle", "knob", "fader", "jog", "encoder")


def _control(c):
    shape = next(s for s in SHAPES if s in c)
    return Control(c["action"], c.get("deck", 1), shape, _units(c[shape]), label=c.get("label", ""),
                   kind=c.get("kind", "rect"), color=c.get("color", ""), symbol=c.get("symbol", ""),
                   font=c.get("font", 9), lamp=c.get("lamp", ""), rest=c.get("rest", 0.0),
                   cap=_units(c.get("cap", Control.cap)))


def _load_console(d):
    return Console(
        title=d["title"], size=_units(d["size"]), screen=_units(d["screen"]), touch=tuple(d["touch"]["size"]),
        actions=d["actions"], tag=d["tag"], controls=[_control(c) for c in d["controls"]],
        plates=[_units(box) for box in d.get("plates", [])],
        printed=[_units(t[:2]) + (t[2], t[3]) for t in d.get("print", [])],
        rules=[[_units(pt) for pt in line] for line in d.get("rules", [])])


def _own(model, ref):
    return "faces.%s.%s" % (model, ref) if ref else ""


def load(model):
    d = _read(model)
    if "controls" in d:
        return _load_console(d)
    keys = [FaceKey(k["name"], k["label"],
                    rect=_units(k["rect"]) if "rect" in k else None,
                    circle=_units(k["circle"]) if "circle" in k else None,
                    off=int(k["off"], 16) if k.get("off") else None, mask=k.get("mask"),
                    keycap=k.get("keycap", ""), kind=k.get("kind", "rect"), color=k.get("color", ""),
                    symbol=k.get("symbol", ""), font=k.get("font", 9), latch=k.get("latch", False),
                    lamp=(int(k["lamp"][0], 16), *k["lamp"][1:]) if "lamp" in k else None,
                    level=int(k["level"], 16) if k.get("level") else None)
            for k in d["keys"]]
    r, jog, sl, touch = d["rotary"], d["jog"], d["slider"], d.get("touch")
    return Face(
        title=d["title"], art=_own(model, d.get("art", "")), size=_units(d["size"]), panel=_units(d["panel"]), screen=_units(d["screen"]),
        needle=_units(d["needle"]) if d.get("needle") else None,
        rotary=_units(r["center"]), rotary_radius=r["radius"] * UNITS_PER_MM,
        rotary_off=int(r["turn_off"], 16) if "turn_off" in r else None,
        jog=_units(jog["center"] + [jog["radius"]]), platter_radius=jog["platter"] * UNITS_PER_MM,
        jog_counter=jog.get("counter"),
        jog_display=_own(model, jog.get("display", "")),
        slider=_units([sl["x"], sl["top"], sl["bottom"]] + sl["cap"]),
        slider_pad=_units(sl["pad"]) if "pad" in sl else None, zero_mark=sl.get("zero_mark", True),
        slider_off=int(sl["report"], 16) if "report" in sl else None,
        slider_invert=bool(sl.get("invert", False)),
        keys=keys,
        slots=[_units(box) for box in d["slots"]],
        printed=[_units(t[:2]) + (t[2], t[3]) for t in d["print"]],
        pills=[_units(t[:2]) + (t[2],) for t in d["pills"]],
        badges=[_units(t[:2]) + tuple(t[2:]) for t in d["badges"]],
        frames=[_units(t[:2]) + (t[2],) for t in d["frames"]],
        rules=[[_units(pt) for pt in line] for line in d["rules"]],
        standby=_units(d["standby"]) if d.get("standby") else None,
        touch=tuple(touch["size"]) if touch else None, touch_via=touch["via"] if touch else "",
        usb_label=(d["usb_label"]["text"], d["usb_label"]["y"] * UNITS_PER_MM) if "usb_label" in d else None,
        name_at=_units(d["name"]) if d.get("name") else None,
        standby_icon=_units(d["standby_icon"]) if "standby_icon" in d else Face.standby_icon,
        frame=tuple(d["frame"]) if "frame" in d else tuple(touch["size"]) if touch else None)


def named(ref):
    """The class a face names as "module.Class", from its folder in app/faces/."""
    module, _, name = ref.rpartition(".")
    return getattr(importlib.import_module(module), name)

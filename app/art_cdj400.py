# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-400's face art, drawn from faces/cdj400/faceplate.svg (svgart.py).

A face selects it with "art": "cdj400" (face_art.ART_CLASSES).
"""

import os
from collections import OrderedDict
from functools import lru_cache

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

import svgart
from art import Painter
from face import UNITS_PER_MM as L_MM
from face_art import FaceArt


@lru_cache(maxsize=None)
def _faceplate(path):
    return svgart.Svg(path)


def _shift(dx, dy):
    return (1, 0, 0, 1, dx, dy)


class CDJ400Art(FaceArt):
    """The CDJ-400, drawn from faces/cdj400/faceplate.svg (svgart.py).

    The artwork is the face: the body is the faceplate with every control at
    rest, and a control's sprite is its own group of the file drawn again lit
    or pressed. A lamp is one element of its control: lit it keeps the
    colour the file gives it, with a glow; unlit it is the same colour mixed
    towards its housing (the three effect lamps have their unlit colour in the
    file). Both the outer grip ring and the inner platter rotate together, and
    the 24-LED jog ring plus touch and status indicators follow the TX frame.
    """

    SVG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "faces", "cdj400", "faceplate.svg")
    JOG_PHASES = 15                     # the grips repeat every 15 degrees
    CENTRE_PHASES = 360                 # the platter + screws turn through the full circle
    CENTRE_CACHE_MAX = 90
    JOG_RING_SLICE = (108, 114)         # 24 amber-red rotary LEDs, 2 bits each, LSB-first
    JOG_RING_LEDS = 24
    JOG_RING_R = 61.35                  # mm, matches #jog-ring in faceplate.svg
    RING_CACHE_MAX = 256
    RING_LEVEL_RGB = (
        (205, 58, 26),
        (242, 102, 38),
        (255, 162, 82),
    )
    PRESS = 0.25                        # mm a pressed control sinks
    DARK = (30, 26, 24)                 # what an unlit lamp fades towards
    FADE = 0.62
    # control -> (colour lit if the file draws it unlit, colour unlit if the file
    # sets it, glow colour)
    LAMPS = {
        "USB": (None, None, (255, 190, 90)),
        "DISC": (None, None, (190, 235, 90)),
        "JET / BUBBLE": (None, (0x75, 0x33, 0x31), (255, 133, 89)),
        "ROLL / TRANS": ((255, 133, 89), None, (255, 133, 89)),
        "WAH": ((255, 133, 89), None, (255, 133, 89)),
        "DIRECTION REV": (None, None, (255, 120, 90)),
        "VINYL MODE": (None, None, (110, 150, 255)),
        "LOOP IN": (None, None, (255, 205, 90)),
        "LOOP OUT": (None, None, (255, 205, 90)),
        "RELOOP / EXIT": (None, None, (255, 205, 90)),
        "MASTER TEMPO": (None, None, (255, 120, 70)),
        "CUE": (None, None, (255, 190, 80)),
        "PLAY/PAUSE": (None, None, (190, 235, 90)),
    }
    # Standalone LED indicators (not clickable buttons):
    # svg id -> (tx byte, mask, lit colour or None, unlit colour or None, glow colour)
    INDICATORS = {
        "usb-memory-indicator": (106, 0x04, (255, 195, 95), (0x41, 0x37, 0x38), (255, 180, 80)),
        "pc-indicator": (106, 0x02, (255, 195, 95), (0x41, 0x37, 0x38), (255, 180, 80)),
        "beat-loop-indicator": (104, 0x02, None, None, (255, 205, 90)),
        "disc-in-indicator": (105, 0x20, (190, 235, 90), None, (165, 235, 90)),
        "jog-touch-top": (104, 0x01, (255, 96, 48), (0x29, 0x1a, 0x19), (255, 72, 32)),
        "jog-touch-bottom": (106, 0x01, (255, 96, 48), (0x29, 0x1a, 0x19), (255, 72, 32)),
    }

    def __init__(self, scale, face, deck_label):
        super().__init__(scale, face, deck_label)
        self.SLIDER_CAP = face.slider[3:]
        self.svg = _faceplate(self.SVG)
        self.k = scale * L_MM                  # pixels a millimetre
        self.ss = 3 if self.k < 4 else 2
        self.controls = self.svg.controls()
        self.lamps = {name: self._lamp_nodes(name, self.controls[name]) for name in self.LAMPS}
        self.indicator_nodes = {name: self.svg.ids[name] for name in self.INDICATORS}
        self._node_look = {node: self.LAMPS[name][:2]
                           for name, nodes in self.lamps.items() for node in nodes}
        for name, spec in self.INDICATORS.items():
            self._node_look[self.indicator_nodes[name]] = spec[2:4]
        wheel = self.svg.ids["jog-wheel"]
        parts = list(wheel)
        grips = next(n for n in parts if self.svg.tag(n) == "g")
        platter = next(n for n in parts if n.get("fill") == "url(#platter)")
        over = [
            n for n in parts[parts.index(grips) + 1:parts.index(platter)]
            if n.get("id") != "jog-ring"
            and not (self.svg.tag(n) == "circle" and n.get("stroke") == "#ff9b72")
        ]
        self.jog_parts = (parts[:parts.index(grips)], grips, over, parts[parts.index(platter):])
        self.cap_node = self.svg.ids["tempo-cap"]
        self._centre_cache = OrderedDict()
        self._ring_cache = OrderedDict()

    def _lamp_nodes(self, name, group):
        svg = self.svg
        rects, circles, texts = svg.find(group, "rect"), svg.find(group, "circle"), svg.find(group, "text")
        if name in ("JET / BUBBLE", "ROLL / TRANS", "WAH"):
            return [rects[-1]]
        if name in ("DIRECTION REV", "VINYL MODE", "USB", "DISC"):
            return texts
        if name in ("LOOP IN", "LOOP OUT"):
            return circles[1:]
        return circles if name != "RELOOP / EXIT" else circles[-1:]

    # -- drawing --------------------------------------------------------------

    def _draw(self, box, nodes=None, skip=None, paint=None, extra=None, dash=None):
        """The faceplate (or `nodes` of it) over a box in face units, RGBA,
        on the pixel grid the box's corners round to. Returns (image, position)."""
        x0, y0 = round(box[0] * self.scale), round(box[1] * self.scale)
        x1, y1 = round(box[2] * self.scale), round(box[3] * self.scale)
        size = (max(1, x1 - x0), max(1, y1 - y0))
        mm = (x0 / self.k, y0 / self.k, (x0 + size[0]) / self.k, (y0 + size[1]) / self.k)
        img = self.svg.render(mm, self.k, self.ss, nodes, skip, paint, extra, size, dash)
        return img, (x0, y0)

    def _look(self, lit=()):
        """paint(): the lamps of every control and indicator, those in `lit` on."""
        lit_nodes = set()
        for name in lit:
            if name in self.lamps:
                lit_nodes.update(self.lamps[name])
            elif name in self.indicator_nodes:
                lit_nodes.add(self.indicator_nodes[name])

        def paint(node, prop, p):
            spec = self._node_look.get(node)
            if spec is None:
                return p
            on, off = spec
            if node in lit_nodes:
                return ("color", on) if on else p
            return ("color", off) if off else svgart.tint(p, self.DARK, self.FADE)
        return paint

    def body(self, keys_rest=None):
        parts = {self.svg.ids["jog-wheel"], self.cap_node, self.controls["ROTARY PUSH"]}
        img, _ = self._draw((0, 0) + tuple(self.face.size),
                            skip=lambda n: n in parts, paint=self._look())
        p = Painter((0, 0) + tuple(self.face.size), self.scale)
        cx = self.face.jog[0]
        p.text(cx, 284.5 * L_MM, self.deck_label, 3.6 * L_MM, (150, 154, 160), bold=True)
        img.alpha_composite(p.finish())
        body = Image.new("RGB", img.size, (4, 4, 5))
        body.paste(img, mask=img.getchannel("A"))
        if self.face.slider_off is None:
            body.paste(self.slider_cap(), self.cap_pos(0.5), self.slider_cap())
        return body

    # The jog: what is under the grips, the grips (turned), what is over them.

    def jog_box(self):
        x, y, _ = self.face.jog
        r = 75.8 * L_MM
        return (x - r, y - r, x + r, y + r)

    def jog_sprite(self, phase):
        phase = int(phase) % self.JOG_PHASES
        if ("jog", phase) not in self._sprites:
            under, grips, over, _ = self.jog_parts
            box = self.jog_box()
            if "jog-fixed" not in self._sprites:
                self._sprites["jog-fixed"] = (
                    self._draw(box, under, paint=self._look()),
                    self._draw(box, over)[0],
                )
            (img, pos), top = self._sprites["jog-fixed"]
            img = img.copy()
            img.alpha_composite(self._draw(box, [grips], extra={grips: svgart.parse_transform(f"rotate({phase})")})[0])
            img.alpha_composite(top)
            self._sprites["jog", phase] = (img, pos)
        return self._sprites["jog", phase]

    def jog_ring_sprite(self, ring_bytes):
        """The 24-LED jog ring for the 6 TX ring bytes (tx[108..113])."""
        ring_bytes = bytes(ring_bytes or b"")[:6].ljust(6, b"\x00")
        cached = self._ring_cache.get(ring_bytes)
        if cached is not None:
            self._ring_cache.move_to_end(ring_bytes)
            return cached
        box = self.jog_box()
        x0, y0 = round(box[0] * self.scale), round(box[1] * self.scale)
        x1, y1 = round(box[2] * self.scale), round(box[3] * self.scale)
        size = (max(1, x1 - x0), max(1, y1 - y0))
        if not any(ring_bytes):
            res = (Image.new("RGBA", size, (0, 0, 0, 0)), (x0, y0))
        else:
            cx, cy, _ = self.face.jog
            ss = self.ss
            sw, sh = size[0] * ss, size[1] * ss
            cx_px = (cx * self.scale - x0) * ss
            cy_px = (cy * self.scale - y0) * ss
            r = self.JOG_RING_R * L_MM * self.scale * ss
            r_in = 61.0 * L_MM * self.scale * ss
            glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
            core = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
            dg, dc = ImageDraw.Draw(glow), ImageDraw.Draw(core)
            ring_bb = [cx_px - r, cy_px - r, cx_px + r, cy_px + r]
            rim_bb = [cx_px - r_in, cy_px - r_in, cx_px + r_in, cy_px + r_in]
            step = 360.0 / self.JOG_RING_LEDS
            glow_w = max(2, round(3.8 * self.k * ss))
            core_w = max(1, round(2.25 * self.k * ss))
            rim_w = max(1, round(0.48 * self.k * ss))
            glow_alpha = (75, 135, 200)
            core_alpha = (175, 225, 255)
            for idx in range(self.JOG_RING_LEDS):
                level = (ring_bytes[idx // 4] >> (2 * (idx % 4))) & 3
                if not level:
                    continue
                a0 = idx * step - 90.0 - step * 0.54
                a1 = idx * step - 90.0 + step * 0.54
                rgb = self.RING_LEVEL_RGB[level - 1]
                dg.arc(ring_bb, a0, a1, fill=(245, 72, 28, glow_alpha[level - 1]), width=glow_w)
                dc.arc(ring_bb, a0, a1, fill=(*rgb, core_alpha[level - 1]), width=core_w)
                if level >= 2:
                    dc.arc(rim_bb, a0, a1, fill=(255, 178, 122, 115 if level == 2 else 210), width=rim_w)
            glow = glow.filter(ImageFilter.GaussianBlur(1.4 * self.k * ss))
            glow.alpha_composite(core)
            img = glow.resize(size, Image.BOX) if ss > 1 else glow
            res = (img, (x0, y0))
        self._ring_cache[ring_bytes] = res
        if len(self._ring_cache) > self.RING_CACHE_MAX:
            self._ring_cache.popitem(last=False)
        return res

    def centre_sprite(self, live, angle=0):
        if "centre-base" not in self._sprites:
            x, y, _ = self.face.jog
            r = 58 * L_MM
            self._sprites["centre-base"] = self._draw((x - r, y - r, x + r, y + r), self.jog_parts[3])
        base, pos = self._sprites["centre-base"]
        deg = round(angle) % self.CENTRE_PHASES
        if deg == 0:
            return base, pos
        img = self._centre_cache.get(deg)
        if img is None:
            x, y, _ = self.face.jog
            center = (x * self.scale - pos[0], y * self.scale - pos[1])
            img = base.rotate(-deg, resample=Image.BICUBIC, center=center)
            self._centre_cache[deg] = img
            if len(self._centre_cache) > self.CENTRE_CACHE_MAX:
                self._centre_cache.popitem(last=False)
        else:
            self._centre_cache.move_to_end(deg)
        return img, pos

    def jog_display_sprite(self, display):
        raise NotImplementedError("the CDJ-400's jog has no display")

    # The rotary selector: its serrated ring turns with the detents.

    def select_sprite(self, phase, down):
        phase = int(phase) % 12
        key = ("select", phase, down)
        if key not in self._sprites:
            group = self.controls["ROTARY PUSH"]
            ring = next(n for n in self.svg.find(group, "circle") if n.get("stroke-dasharray"))
            x, y = self.face.rotary
            r = (self.face.rotary_radius + 2 * L_MM)
            img, pos = self._draw((x - r, y - r, x + r, y + r), [group],
                                  extra={group: _shift(0, self.PRESS if down else 0)},
                                  dash={ring: phase * 3.4})
            self._sprites[key] = (self._pressed(img) if down else img, pos)
        return self._sprites[key]

    @staticmethod
    def _pressed(img):
        r, g, b, a = img.split()
        rgb = ImageEnhance.Brightness(Image.merge("RGB", (r, g, b))).enhance(0.8)
        return Image.merge("RGBA", (*rgb.split(), a))

    # The tempo slider's cap.

    def slider_cap(self):
        if "cap" not in self._sprites:
            x, top, bottom = self.face.slider[:3]
            cap_w, cap_h = self.SLIDER_CAP
            pos = self.cap_pos(0.5)
            box = (pos[0] / self.scale, pos[1] / self.scale,
                   pos[0] / self.scale + cap_w + 8, pos[1] / self.scale + cap_h + 8)
            # The cap, drawn at the middle of the travel where the file has it.
            self._sprites["cap"] = self._draw(box, [self.cap_node])
        return self._sprites["cap"][0]

    # -- keys -----------------------------------------------------------------

    def key_sprite(self, key, lit, down, look):
        k = (key.name, lit, down)
        if k not in self._sprites:
            self._sprites[k] = self._key_image(key, lit, down)
        return self._sprites[k]

    def indicator_sprite(self, name):
        """A standalone TX indicator (not a clickable key), drawn lit with its glow."""
        k = ("indicator", name)
        if k not in self._sprites:
            node = self.indicator_nodes[name]
            box = self._indicator_box(name, node)
            img, pos = self._draw(box, [node], paint=self._look({name}))
            glow = self._glow_nodes([node], self.INDICATORS[name][4], box)
            glow.alpha_composite(img)
            self._sprites[k] = (glow, pos)
        return self._sprites[k]

    def _indicator_box(self, name, node):
        pad = 3.0 * L_MM
        if name == "jog-touch-top":
            cx, cy, _ = self.face.jog
            return (cx - 38 * L_MM, cy - 78 * L_MM, cx + 38 * L_MM, cy - 60 * L_MM)
        if name == "jog-touch-bottom":
            cx, cy, _ = self.face.jog
            return (cx - 38 * L_MM, cy + 60 * L_MM, cx + 38 * L_MM, cy + 78 * L_MM)
        x = float(node.get("x", 0)) * L_MM
        y = float(node.get("y", 0)) * L_MM
        w = float(node.get("width", 0)) * L_MM
        h = float(node.get("height", 0)) * L_MM
        return (x - pad, y - pad, x + w + pad, y + h + pad)

    def _key_image(self, key, lit, down):
        group = self.controls[key.name]
        box = self.key_box(self.keys[key.name])
        lit = {key.name} if lit and key.name in self.LAMPS else set()
        img, pos = self._draw(box, [group], paint=self._look(lit),
                              extra={group: _shift(0, self.PRESS)} if down else None)
        if down:
            img = self._pressed(img)
        if lit:
            extra = {group: _shift(0, self.PRESS)} if down else None
            glow = self._glow_nodes(self.lamps[key.name], self.LAMPS[key.name][2], box, [group], extra)
            glow.alpha_composite(img)
            img = glow
        return img, pos

    def _glow_nodes(self, nodes, colour, box, draw_nodes=None, extra=None):
        """A blurred glow round `nodes` in `colour`."""
        node_set = set(nodes)
        shapes = {"rect", "circle", "ellipse", "path", "text"}
        img, _ = self._draw(box, draw_nodes or nodes,
                            skip=lambda n: self.svg.tag(n) in shapes and n not in node_set,
                            paint=lambda n, prop, p: ("color", colour),
                            extra=extra)
        alpha = img.getchannel("A").filter(ImageFilter.GaussianBlur(1.1 * self.k))
        alpha = alpha.point(lambda v: min(255, round(v * 1.6)))
        out = Image.new("RGBA", img.size, (*colour, 0))
        out.putalpha(alpha.point(lambda v: round(v * 0.85)))
        return out

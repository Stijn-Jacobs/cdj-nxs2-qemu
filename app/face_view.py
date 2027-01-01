# SPDX-License-Identifier: GPL-2.0-or-later
"""One player on screen: a face from face.py with the live LCD in it.

The face is one image with sprites on top for whatever changes, composed into
a surface of the deck's own at the display's pixel density: a face laid out in
points is drawn with ratio pixels to the point (2 on a Retina screen), so it is
as sharp as the display. The LCD arrives over VNC or in a frame file
(frames.py); the keyboard goes to the display board over VNC, and the drawn
keys send panel datagrams to the MAIN emulator (panel_link.py), the NXS2's by
way of the relay (relay_link.py). A key lights while MAIN's frame to the panel
MCU sets the lamp bit measured for it; a control with no known report bit is
drawn dark and ignored. A player with a
touch screen gets the finger on its LCD: as panel datagrams where the panel
MCU digitises it (report bytes 0x16-0x19), or over VNC where the display
board takes a pointer. The jog turns under the mouse and, on
a player whose counter has been measured (the face's `counter`), sends the
platter's report fields; so does the tempo slider where the face names its
report byte. A jog with a display of its own shows the fields the face's
decoder reads from MAIN's panel frame, and a knob with a report byte (`level`)
sends its position as a level.
"""

import io
import math
import time
from dataclasses import replace

import pygame
from PIL import Image

from app import controls as C, face as F, gfx, jog_fl
from app.console_art import make_console_art
from app.face_art import make_face_art
from app.painter import POINTER_RED

DETENT_DEG = 15
# The on-jog display's playback point turns once in this many seconds of the
# track, as a record at 33 1/3: the NXS2 manual's 135 steps a turn at 75 a
# second.
POSITION_TURN_S = 1.8
# How long the LCD of a jog's MCU may be away before the face draws it.
JOG_LCD_GONE_S = 3
LEVEL_DRAG_UNITS = 180

# A pygame key code to the name a Linux player's KEYS table (cdj_actions) uses,
# so a key pressed in the window fires the same shortcut the guest's stand-in
# would. None for a key no row names.
_KEY_NAMES = {
    pygame.K_SPACE: "SPACE", pygame.K_RETURN: "ENTER", pygame.K_KP_ENTER: "ENTER",
    pygame.K_ESCAPE: "ESC", pygame.K_BACKSPACE: "BACKSPACE", pygame.K_TAB: "TAB",
    pygame.K_UP: "UP", pygame.K_DOWN: "DOWN", pygame.K_LEFT: "LEFT", pygame.K_RIGHT: "RIGHT",
    pygame.K_PAGEUP: "PAGEUP", pygame.K_PAGEDOWN: "PAGEDOWN",
    pygame.K_COMMA: "COMMA", pygame.K_PERIOD: "DOT", pygame.K_SLASH: "SLASH",
    pygame.K_MINUS: "MINUS", pygame.K_EQUALS: "EQUAL",
    pygame.K_LEFTBRACKET: "LEFTBRACE", pygame.K_RIGHTBRACKET: "RIGHTBRACE",
}
_KEY_NAMES.update({getattr(pygame, "K_" + c.lower()): c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"})
_KEY_NAMES.update({getattr(pygame, "K_" + n): n for n in "0123456789"})
_KEY_NAMES.update({getattr(pygame, "K_F%d" % n): "F%d" % n for n in range(1, 13)})
LEVEL_WHEEL_STEP = 8


def _angle(x, y, centre):
    return math.degrees(math.atan2(y - centre[1], x - centre[0]))


def _turned(angle, since):
    """The degrees from `since` to `angle`, the short way round."""
    return (angle - since + 180) % 360 - 180


class DeckScreen:
    """What both views below do when a deck is not drawn as its face: it is
    then `away`, and the window may show its screen in `stand_in`, a
    ScreenSlot, instead. The screen's source then makes that picture only."""

    away = False
    stand_in = None
    late = None                     # the face's picture, held back by FACE_MIRROR_S
    face_shown = 0.0

    # With the screen shown larger elsewhere, the face's small copy of it is
    # refreshed at most this often, leaving the UI thread to the large one.
    FACE_MIRROR_S = 1 / 30

    def show_as(self, slot):
        """Take the face off the window; `slot`, or None, shows the screen."""
        self.away, self.stand_in = True, slot
        self.views_changed()

    def show_face(self):
        """Draw the face on the window again, whole."""
        if self.away:
            self.away, self.stand_in = False, None
            self.views_changed()
            self.dirty = [self.surf.get_rect()]

    def _face_size(self):
        """The size of the picture its source calls "face"."""
        return self.stand_in.px_size if self.stand_in and self.stand_in.px_size else self.lcd_size

    def has_window(self):
        """Whether its screen can have a window of its own: one that is there
        and shows something."""
        x0, _, x1, _ = self.face.screen
        return x1 > x0 and not getattr(self.screen, "dark", False)

    def add_sink(self, name, view):
        """Show this deck's screen in `view` (a ScreenSlot) as well."""
        self.sinks[name] = view
        self.views_changed()

    def drop_sink(self, name):
        self.sinks.pop(name, None)
        self.views_changed()

    def views_changed(self):
        """Tell the frame source every size, in pixels, the screen is now shown at."""
        if self.lcd_size is None:
            return
        sizes = {"face": self._face_size()}
        sizes.update({n: v.px_size for n, v in self.sinks.items() if v.px_size})
        self.screen.set_views(sizes)

    def _show_lcd(self, views, now):
        """Show the new pictures by view name, or with None one held back."""
        if views is not None:
            for name, view in self.sinks.items():
                view.show(views.get(name))
            self.late = views.get("face")
        shown = self.late
        if shown is None:
            return
        if self.away:
            self.late = None
            if self.stand_in:
                self.stand_in.show(shown)
            return
        if self.sinks and now - self.face_shown < self.FACE_MIRROR_S:
            return
        self.late, self.face_shown = None, now
        if shown.size == self.lcd_size:
            self.lcd = gfx.surface(shown, self.surf)
            self.dirty.append(pygame.Rect(self.lcd_pos, self.lcd_size))

    def _screen_text(self):
        """What the mouse does on the screen, for the status bar."""
        touch = "Touch screen  ·  click and drag to use it, " if self.face.touch_screen else "Screen  ·  "
        return touch + "right-click opens it in a window" if self.has_window() else touch.rstrip(", ·")

    # PLAY's lamp is on while a deck plays and blinks while it is paused: lit
    # for longer than a blink, it plays.
    BLINK_S = 0.9
    play_dark = float("inf")

    def _watch_play(self, now, lit):
        if not lit:
            self.play_dark = now
        elif self.play_dark == float("inf"):
            self.play_dark = now        # seen first while lit

    def _turned_by(self, jog, degrees):
        """Turn the drawn platter along with a controller's; whether that shows."""
        phases, before = self.art.JOG_PHASES, jog.angle
        jog.angle += degrees
        return not self.away and int(jog.angle % phases) != int(before % phases)

    def playing(self):
        return time.monotonic() - self.play_dark > self.BLINK_S


class FaceDeckView(DeckScreen):
    """Positions handed in (the mouse) are in points from the face's top left."""

    def __init__(self, face, number, tag, link, screen, on_hover, on_popup=None):
        self.face = face
        self.number = number
        self.tag = tag
        self.link = link
        self.screen = screen
        self.on_hover = on_hover
        self.on_popup = on_popup
        self.sinks = {}                 # name -> ScreenSlot showing this screen too
        self.down_key = None
        self.latched = set()            # names of the levers held in
        self.turning = None             # the angle the selector was last at
        self.turn_acc = 0.0
        self.frames_shown = []
        self.jog = C.Jog(self.send, **face.jog_counter) if face.jog_counter else C.Jog(lambda datagram: None)
        if face.jog_counter:
            self.jog.start()
        self.far_jog = C.FarJog(self.jog.platter)
        self.grab_jog = None            # the angle the platter was last at
        self.slider = (None if face.slider_off is None else C.TempoSlider(self.send) if face.slider_bits == 7
                       else C.WordSlider(self.send, face.slider_off, invert=face.slider_invert))
        self.grab_slider = False
        self.level_keys = [k for k in face.keys if k.level is not None]
        self.levels = {k.name: None for k in self.level_keys}     # None until it is turned
        self.level_layers = {}
        self.grab_level = None          # (knob, the y it was grabbed at, its level then)
        self.needling = False           # the mouse is down on the needle search strip
        self.double_click = C.DoubleClick()
        self.jog_decoder = (jog_fl.PanelFields(**face.jog_display) if isinstance(face.jog_display, dict)
                            else F.named(face.jog_display) if face.jog_display else None)
        self.jog_display = None
        self.jog_display_layer = None
        self.pointer_step = None        # where the centre display's pointer is, of the face's jog_pointer
        self.pointer = None             # (gap polygon, marks) or None, pixels
        self.ring = (0, 0)              # the ring light's white and red levels, 0-3
        self.ring_layer = None
        self.led_ring = None            # the bytes of the art's JOG_RING_SLICE, as drawn
        self.led_ring_layer = None
        self.finger = False             # the mouse is down on the touch screen
        self.scale = self.ratio = None
        self.surf = None
        self.lcd_size = None
        self.lcd = None
        self.key_layers = {}            # key name -> (sprite, position), for keys down or lit
        self.far = C.FarKeys({C.key_place(k.datagram("hold")): k.name for k in face.keys if k.wired})
        self.lit = set()                # names of the keys whose lamp is on
        self.dim = set()                # and of those whose lamp is dim
        self.play_keys = {k.name for k in face.keys if k.name.lower().startswith("play")}
        self.key_rgb = {}               # key name -> the colour lit, for keys with `rgb`
        self.badge_layers = {}          # badge text or place -> (sprite, position), for lamp badges lit
        self.indicator_layers = {}      # indicator name -> (sprite, position), for the art's INDICATORS lit
        self.lit_indicators = set()
        self.select_layer = None
        self.detents = 0
        self.warm = []
        self.dirty = []

    def send(self, datagram):
        self.link.send(self.tag, datagram)

    @property
    def size(self):
        return round(self.face.size[0] * self.scale), round(self.face.size[1] * self.scale)

    @property
    def px(self):
        return self.scale * self.ratio

    def close(self):
        self.jog.stop()

    # -- drawing --------------------------------------------------------------

    def rescale(self, scale, ratio):
        self.scale, self.ratio = scale, ratio
        self.art = make_face_art(self.px, self.face, f"DECK {self.number}")
        self.body = gfx.surface(self.art.body())
        self.surf = self.body.copy()
        x0, y0, x1, y1 = [round(v * self.px) for v in self.face.lcd]
        self.lcd_size = (x1 - x0, y1 - y0)
        self.lcd_pos = (x0, y0)
        self.lcd = pygame.Surface(self.lcd_size) if self.face.lcd_black else None
        self.key_layers = {}
        self.badge_layers = {}
        self.indicator_layers = {}
        self.led_ring_layer = None
        self.views_changed()
        self._draw_jog()
        self._draw_cap()
        if self.art.CENTRE_PHASES <= 1:
            self._draw_centre()
        if self.led_ring:
            self._draw_led_ring()
        self.level_layers = {}
        for k in self.level_keys:
            self._draw_level(k)
        self._draw_jog_display()
        self._draw_pointer()
        self._draw_ring()
        # Draw the lamps' lit looks ahead, one a tick, so the first blink of a
        # lamp does not stall the screen while its sprite is made, and then the
        # jog's rotation phases, drawn the first time it turns otherwise.
        self.warm = [(self.art.key_sprite, (k, lit, down, k.look)) for k in self.face.keys
                     if (k.lamp or k.wired) and k.name != "ROTARY PUSH"
                     for lit, down in ((True, False), (False, True), (True, True))]
        self.warm += [(self.art.jog_sprite, (phase,)) for phase in range(1, self.art.JOG_PHASES)]
        self._draw_select(False)
        for name in self.latched | self.lit | self.dim:
            self._draw_key(self.face.key_named(name), name in self.latched)
        for name in self.lit_indicators:
            self._draw_indicator(name, True)
        self.dirty = [self.surf.get_rect()]

    def _draw_centre(self):
        if self.art.CENTRE_PHASES > 1:
            img, pos = self.art.centre_sprite(False, self.jog.angle)
        else:
            img, pos = self.art.centre_sprite(False)
        self.centre = (gfx.surface(img), pos)
        self.dirty.append(pygame.Rect(pos, img.size))

    def _draw_jog(self):
        img, pos = self.art.jog_sprite(self.jog.angle % self.art.JOG_PHASES)
        self.jog_layer = (gfx.surface(img), pos)
        self.dirty.append(pygame.Rect(pos, self.jog_layer[0].get_size()))
        if self.art.CENTRE_PHASES > 1:
            self._draw_centre()

    def _draw_led_ring(self):
        if self.led_ring_layer:
            sprite, pos = self.led_ring_layer
            self.dirty.append(pygame.Rect(pos, sprite.get_size()))
        self.led_ring_layer = None
        if self.led_ring and any(self.led_ring):
            img, pos = self.art.jog_ring_sprite(self.led_ring)
            self.led_ring_layer = (gfx.surface(img), pos)
            self.dirty.append(pygame.Rect(pos, img.size))

    def _draw_indicator(self, name, on):
        img, pos = self.art.indicator_sprite(name)
        if on:
            self.indicator_layers[name] = (gfx.surface(img), pos)
        else:
            self.indicator_layers.pop(name, None)
        self.dirty.append(pygame.Rect(pos, img.size))

    def _draw_cap(self):
        if not self.slider:
            self.cap_layer = None
            return
        sprite = gfx.surface(self.art.slider_cap())
        self.cap_layer = (sprite, self.art.cap_pos(self.slider.pos))
        self.dirty.append(pygame.Rect(self.cap_layer[1], sprite.get_size()))

    def _move_cap(self, y):
        top, bottom = self.face.slider[1:3]
        self._set_cap((y - top) / (bottom - top))

    def _set_cap(self, pos):
        self.slider.set(pos)
        self._cap_moved()

    def _cap_moved(self):
        old = self.cap_layer[1]
        self.dirty.append(pygame.Rect(old, self.cap_layer[0].get_size()))
        self._draw_cap()

    def _draw_level(self, key):
        img, pos = self.art.level_sprite(key, self._level(key))
        self.level_layers[key.name] = (gfx.surface(img), pos)
        self.dirty.append(pygame.Rect(pos, img.size))

    def _level(self, key):
        value = self.levels[key.name]
        return self.art.KNOB_REST if value is None else value

    def _set_level(self, key, value):
        value = min(255, max(0, round(value)))
        if value != self.levels[key.name]:
            self.levels[key.name] = value
            self.send(f"0x{key.level:02x}:{value}:0:lvl")
            self._draw_level(key)

    def _needle(self, x, down):
        """The finger on the needle search strip at x: its position, then the touch."""
        n = self.face.needle_report
        x0, _, x1, _ = self.face.needle
        value = round(min(max((x - x0) / (x1 - x0), 0.0), 1.0) * n["max"])
        self.send(f"0x{n['hi']:02x}:{value >> 8}:0:lvl")
        self.send(f"0x{n['lo']:02x}:{value & 0xFF}:0:lvl")
        if down:
            self.send(f"0x{n['touch'][0]:02x}:{n['touch'][1]}:0:hold")

    def _draw_jog_display(self):
        if self.jog_display is None:
            if self.jog_display_layer:
                sprite, pos = self.jog_display_layer
                self.dirty.append(pygame.Rect(pos, sprite.get_size()))
            self.jog_display_layer = None
        else:
            img, pos = self.art.jog_display_sprite(self.jog_display)
            self.jog_display_layer = (gfx.surface(img), pos)
            self.dirty.append(pygame.Rect(pos, img.size))

    def _pointer_rect(self):
        gap, marks = self.pointer
        xs, ys = zip(*gap, *(p for line in marks for p in line))
        pad = max(2, round(2 * self.px))
        return pygame.Rect(math.floor(min(xs)) - pad, math.floor(min(ys)) - pad,
                           math.ceil(max(xs) - min(xs)) + 2 * pad,
                           math.ceil(max(ys) - min(ys)) + 2 * pad)

    def _draw_pointer(self):
        """The centre display's pointer, which moves on the canvas: the
        display's other segments change seldom and are drawn into the disc."""
        if self.pointer:
            self.dirty.append(self._pointer_rect())
        self.pointer = None
        if self.pointer_step is not None:
            self.pointer = self.art.centre_pointer(self.pointer_step / self.face.jog_pointer[1])
            self.dirty.append(self._pointer_rect())

    def _draw_ring(self):
        if self.ring_layer:
            sprite, pos = self.ring_layer
            self.dirty.append(pygame.Rect(pos, sprite.get_size()))
        self.ring_layer = None
        if self.ring != (0, 0):
            img, pos = self.art.ring_sprite(*self.ring)
            self.ring_layer = (gfx.surface(img), pos)
            self.dirty.append(pygame.Rect(pos, img.size))

    def _draw_select(self, down):
        img, pos = self.art.select_sprite(self.detents, down)
        self.select_layer = (gfx.surface(img), pos)
        self.dirty.append(pygame.Rect(pos, self.select_layer[0].get_size()))

    def _turn_select(self, detents):
        self.detents += detents
        datagram = self.face.turn_datagram(detents)
        if datagram:
            self.send(datagram)
        self._draw_select(False)

    def _draw_key(self, key, down):
        if key.name == "ROTARY PUSH":
            self._draw_select(down)
            return
        lit = key.name in self.lit
        dim = key.name in self.dim and not down
        rgb = self.key_rgb.get(key.name)
        img, pos = (self.art.rgb_sprite(key, rgb, down) if rgb else self.art.dim_sprite(key, key.look) if dim
                    else self.art.key_sprite(key, lit, down, key.look))
        sprite = gfx.surface(img)
        if down or lit or dim:
            self.key_layers[key.name] = (sprite, pos)
        else:
            self.key_layers.pop(key.name, None)
        self.dirty.append(pygame.Rect(pos, sprite.get_size()))

    def _redraw(self, rect):
        s = self.surf
        s.set_clip(rect)
        s.blit(self.body, rect.topleft, area=rect)
        # A display with a pointer of its own is drawn with the centre in it.
        centre = None if self.pointer else self.centre
        for sprite, pos in filter(None, (self.jog_layer, self.ring_layer, self.led_ring_layer,
                                         self.cap_layer, centre,
                                         self.jog_display_layer, *self.level_layers.values())):
            s.blit(sprite, pos)
        if self.lcd:
            s.blit(self.lcd, self.lcd_pos)
        for sprite, pos in (*self.key_layers.values(), *self.badge_layers.values(),
                            *self.indicator_layers.values(), self.select_layer):
            s.blit(sprite, pos)
        if self.pointer:
            gap, marks = self.pointer
            pygame.draw.polygon(s, (0, 0, 0), gap)
            width = max(1, round(1.6 * self.px))
            for line in marks:
                pygame.draw.line(s, POINTER_RED, line[0], line[1], width)
        s.set_clip(None)

    def compose(self):
        bounds = self.surf.get_rect()
        rects = [r.clip(bounds) for r in self.dirty]
        self.dirty = []
        rects = [r for r in rects if r.w and r.h]
        for r in rects:
            self._redraw(r)
        return rects

    def snapshot(self):
        """What the face shows now, as a PIL image at the drawn pixel size."""
        self.compose()
        return gfx.image(self.surf)

    # -- the periodic update ------------------------------------------------------

    def _follow(self, now):
        """What a controller has done on this deck since the last frame, drawn."""
        for name in self.far.lapsed(now):
            self._draw_key(self.face.key_named(name), False)
        turned = 0.0
        for datagram in self.link.take(self.tag):
            degrees = self.far_jog.take(datagram)
            if degrees is not None:
                turned += degrees
                continue
            name = self.far.take(datagram, now)
            if name is not None:
                key, down = self.face.key_named(name), name in self.far
                if key.latch:
                    (self.latched.add if down else self.latched.discard)(name)
                self._draw_key(key, down)
                continue
            field, value, *_, op = datagram.split(":")
            if not field.startswith("0x"):
                continue
            field = int(field, 16)
            if op == "rot" and field == self.face.rotary_off:
                self.detents += int(value)
                self._draw_select(False)
            elif op == "lvl":
                if self.slider and self.slider.follow(field, int(value)):
                    self._cap_moved()
                for key in self.level_keys:
                    if key.level == field and self.levels[key.name] != int(value):
                        self.levels[key.name] = int(value)
                        self._draw_level(key)
        if turned and self._turned_by(self.jog, turned):
            self._draw_jog()

    def _light(self, now):
        face = self.face
        rgb = {k.name: color for k in face.keys for off, mask, color in k.rgb if self.link.lit(off, mask)}
        frame = self.link.latest_frame(time.monotonic())
        rgb.update((k.name, color) for k in face.keys if k.sent and (color := C.A.lamp_colour(frame, *k.sent)))
        lit = {k.name for k in face.keys if k.lamp and self.link.lit(*face.lamp_bits(k.lamp))} | set(rgb)
        dim = {k.name for k in face.keys if k.name not in lit and face.dim_bits(k)
               and self.link.lit(*face.dim_bits(k))}
        changed = (lit ^ self.lit) | (dim ^ self.dim) | {n for n in rgb if rgb[n] != self.key_rgb.get(n)}
        self.lit, self.dim, self.key_rgb = lit, dim, rgb
        held = self.down_key.name if self.down_key else None
        self._watch_play(now, bool(self.play_keys & lit))
        for name in changed:
            self._draw_key(self.face.key_named(name), name in self.latched or name == held or name in self.far)
        for x, y, text, color, lamp in self.face.badges:
            if not lamp:
                continue
            lit, layer = self.link.lit(*face.lamp_bits(lamp)), text or (x, y)
            if lit == (layer in self.badge_layers):
                continue
            if lit:
                img, pos = self.art.badge_sprite(x, y, text, color)
                self.badge_layers[layer] = (gfx.surface(img), pos)
            sprite, pos = self.badge_layers[layer] if lit else self.badge_layers.pop(layer)
            self.dirty.append(pygame.Rect(pos, sprite.get_size()))
        if self.art.INDICATORS:
            on = {name for name, spec in self.art.INDICATORS.items() if self.link.lit(spec[0], spec[1])}
            changed, self.lit_indicators = on ^ self.lit_indicators, on
            for name in changed:
                self._draw_indicator(name, name in on)

    def tick(self, now):
        if hasattr(self.link, "take"):
            self._follow(now)
        self._light(now)
        if self.jog_decoder:
            frame = self.link.latest_frame(now, self.jog_decoder.page)
            display = self.jog_decoder.from_frame(frame)
            if self.face.jog_pointer:
                byte, steps = self.face.jog_pointer
                step = frame[byte] % steps if display else None
                display = display and replace(display, position=None)
                if step != self.pointer_step:
                    self.pointer_step = step
                    self._draw_pointer()
            if display != self.jog_display:
                self.jog_display = display
                self._draw_jog_display()
        if self.face.jog_ring is not None:
            frame = self.link.latest_frame(now)
            b = frame[self.face.jog_ring] if frame and len(frame) > self.face.jog_ring else 0
            ring = tuple(b >> bit & 3 for bit in self.face.jog_ring_bits)
            if ring != self.ring:
                self.ring = ring
                self._draw_ring()
        if self.art.JOG_RING_SLICE:
            lo, hi = self.art.JOG_RING_SLICE
            frame = self.link.latest_frame(now)
            ring = bytes(frame[lo:hi]) if frame and len(frame) >= hi else b""
            if ring != self.led_ring:
                self.led_ring = ring
                self._draw_led_ring()
        views = self.screen.take_frame()
        self._show_lcd(views, now)
        if views is not None:
            self.frames_shown.append(now)
        elif self.warm:
            draw, args = self.warm.pop(0)
            draw(*args)
        self.frames_shown = [t for t in self.frames_shown if now - t < 2.0]

    def fps(self):
        return len(self.frames_shown) / 2.0

    def health(self):
        name = f"Deck {self.number}"
        if not self.screen.connected:
            why = self.screen.trouble(time.monotonic())
            return name, f"No screen  ·  {why}" if why else "Waiting for the screen", False
        why = self.link.trouble()
        if why:
            return name, why, False
        return name, f"Running  ·  {self.fps():.0f} fps", True

    def status(self):
        scr = self.screen
        screen = (f"screen via {scr.via()} {scr.updates.rate(time.monotonic()):.0f} upd/s, "
                  f"{self.fps():.0f} fps shown" if scr.connected else scr.status)
        return f"deck {self.number} ({self.tag}, {self.face.title}): {screen}"

    # -- the mouse, in points from the face's top left ----------------------------

    def units(self, pos):
        return pos[0] / self.scale, pos[1] / self.scale

    def _key_at(self, x, y):
        """The key under (x, y); the selector lies over the keys round it."""
        key = next((k for k in self.face.keys if k.hit(x, y)), None)
        if key and key.name != "ROTARY PUSH" and self._in_selector(x, y):
            return None
        return key

    def _in_jog(self, x, y):
        cx, cy, r = self.face.jog
        return math.hypot(x - cx, y - cy) <= r

    def _in_slider(self, x, y):
        sx, top, bottom = self.face.slider[:3]
        cap_w, cap_h = self.art.SLIDER_CAP
        x0, y0, x1, y1 = self.face.slider_frame or (sx - cap_w / 2, top - cap_h / 2, sx + cap_w / 2, bottom + cap_h / 2)
        return bool(self.slider) and x0 <= x <= x1 and y0 <= y <= y1

    def _in_selector(self, x, y):
        cx, cy = self.face.rotary
        return math.hypot(x - cx, y - cy) <= self.face.rotary_radius + self.face.rotary_reach

    def _in_needle(self, x, y):
        if not (self.face.needle and self.face.needle_report):
            return False
        x0, y0, x1, y1 = self.face.needle
        return x0 <= x <= x1 and y0 <= y <= y1

    def _in_lcd(self, x, y):
        x0, y0, x1, y1 = self.face.lcd
        return x0 <= x < x1 and y0 <= y < y1

    def _in_touch_screen(self, x, y):
        return bool(self.face.touch) and self._in_lcd(x, y)

    def _touch(self, x, y, down):
        """The finger at (x, y) in points-as-units."""
        x0, y0, x1, y1 = self.face.lcd
        w, h = self.face.touch
        self.touch_at((x - x0) / (x1 - x0) * w, (y - y0) / (y1 - y0) * h, down)

    def touch_at(self, x, y, down):
        """The finger at (x, y) in the LCD's own pixels."""
        w, h = self.face.touch
        px, py = min(max(int(x), 0), w - 1), min(max(int(y), 0), h - 1)
        if self.face.touch_via == "vnc":
            self.screen.pointer(px, py, down)
        else:
            self.send(f"{px}:{py}:{int(down)}:touch")

    def down(self, pos):
        x, y = self.units(pos)
        if self._in_touch_screen(x, y):
            self.finger = True
            self._touch(x, y, True)
            return
        if self._in_needle(x, y):
            self.needling = True
            self._needle(x, True)
            return
        key = self._key_at(x, y)
        if key is not None and key in self.level_keys and self.double_click.hit(key, pos, time.monotonic()):
            self._set_level(key, 0)
        elif key is not None and key in self.level_keys:
            self.grab_level = (key, y, self._level(key))
        elif key and key.wired and key.latch:
            self._other_throws(key)
            held = key.name not in self.latched
            self.latched.symmetric_difference_update({key.name})
            self.send(key.datagram("hold" if held else "rel"))
            self._draw_key(key, held)
        elif key and key.wired:
            self._other_throws(key)
            self.down_key = key
            self.send(key.datagram("hold"))
            self._draw_key(key, True)
        elif self._in_selector(x, y):
            self.turning = _angle(x, y, self.face.rotary)
            self.turn_acc = 0.0
        elif self._in_slider(x, y) and self.double_click.hit(self.slider, pos, time.monotonic()):
            self._set_cap(0.5)
        elif self._in_slider(x, y):
            self.grab_slider = True
            self._move_cap(y)
        elif self._in_jog(x, y):
            self.grab_jog = _angle(x, y, self.face.jog)
            if self.face.jog_counter:
                self.jog.touch(math.hypot(x - self.face.jog[0], y - self.face.jog[1]) <= self.face.platter_radius)

    def _other_throws(self, key):
        """A lever put to one throw leaves the one it was in."""
        for k in self.face.keys:
            if key.lever and k.lever == key.lever and k is not key and k.name in self.latched:
                self.latched.discard(k.name)
                self.send(k.datagram("rel"))
                self._draw_key(k, False)

    def drag(self, pos):
        x, y = self.units(pos)
        if self.finger:
            self._touch(x, y, True)
            return
        if self.grab_slider:
            self._move_cap(y)
            return
        if self.needling:
            self._needle(x, False)
            return
        if self.grab_level is not None:
            key, start_y, initial = self.grab_level
            self._set_level(key, initial + (start_y - y) * 255 / LEVEL_DRAG_UNITS)
            return
        if self.grab_jog is not None:
            angle = _angle(x, y, self.face.jog)
            self.jog.turn(_turned(angle, self.grab_jog), time.monotonic())
            self.grab_jog = angle
            self._draw_jog()
            return
        if self.turning is None:
            return
        angle = _angle(x, y, self.face.rotary)
        self.turn_acc += _turned(angle, self.turning)
        self.turning = angle
        detents = int(self.turn_acc / DETENT_DEG)
        if detents:
            self.turn_acc -= detents * DETENT_DEG
            self._turn_select(detents)

    def up(self, pos):
        if self.finger:
            self.finger = False
            self._touch(*self.units(pos), False)
        if self.grab_jog is not None and self.face.jog_counter:
            self.jog.touch(False)
            self.jog.release(time.monotonic())
        self.turning = self.grab_jog = None
        self.grab_slider = False
        self.grab_level = None
        if self.needling:
            self.needling = False
            touch = self.face.needle_report["touch"]
            self.send(f"0x{touch[0]:02x}:{touch[1]}:0:rel")
        key, self.down_key = self.down_key, None
        if key:
            self.send(key.datagram("rel"))
            self._draw_key(key, False)

    def wheel(self, pos, sign):
        """One notch: +1 up, -1 down; wheel up moves up the list, over the
        jog it nudges the platter."""
        x, y = self.units(pos)
        knob = next((k for k in self.level_keys if k.hit(x, y)), None)
        if knob:
            self._set_level(knob, self._level(knob) + sign * LEVEL_WHEEL_STEP)
        elif self._in_jog(x, y):
            self.jog.nudge(4.0 * sign, time.monotonic())
            self._draw_jog()
        else:
            self._turn_select(-sign)

    def hover(self, pos):
        x, y = self.units(pos)
        key = self._key_at(x, y)
        if key is not None and key in self.level_keys:
            text = f"{key.name.capitalize()}  ·  drag up/down or scroll to turn it"
        elif self._in_needle(x, y):
            text = "Needle search  ·  click or drag along the strip to jump there"
        elif key:
            parts = [key.name.replace("_", " ").capitalize()]
            if key.keycap:
                parts.append(f"key {key.keycap}")
            if key.latch:
                parts.append("click to flip it")
            if not (key.wired or key.lamp):
                parts.append("no known panel signal, not wired")
            text = "  ·  ".join(parts)
        elif self._in_lcd(x, y):
            text = self._screen_text()
        elif self._in_selector(x, y):
            text = "Rotary selector  ·  wheel or drag to turn, centre to push"
        elif self._in_slider(x, y):
            text = "Tempo  ·  drag to move the slider"
        elif self._in_jog(x, y) and self.face.jog_counter:
            text = "Jog  ·  drag round to bend or scrub, the top plate is touch-sensitive"
        elif self._in_jog(x, y):
            text = "Jog  ·  drag round to turn it, not wired on this player"
        else:
            text = ""
        self.on_hover(self, text)

    def popup(self, pos):
        if self.on_popup and self._in_lcd(*self.units(pos)):
            self.on_popup(self)


HOW = {F.Shape.JOG: "drag round to turn it", F.Shape.ENCODER: "wheel or drag to turn",
       F.Shape.KNOB: "drag up/down or scroll to turn it", F.Shape.FADER: "drag or scroll to move it",
       F.Shape.STRIP: "click and drag to touch it"}


class ConsoleView(DeckScreen):
    """A player with more than one deck in it, on a console face (face.Console):
    every control drives its action of the player's own for its deck, over the
    relay line to the player's panel port (`<tag><deck> <datagram>`), and a key
    lights while that deck's lamp frame has its LAMPS role on. A deck in
    jog_screens (deck number -> RfbClient) has its on-jog display drawn by
    its own MCU, and the face shows that LCD whole, as it does the display
    beside a deck (face.DeckScreen). The interface to the
    window is FaceDeckView's."""

    def __init__(self, face, number, tag, link, screen, on_hover, jog_screens=None, on_popup=None):
        self.face = face
        self.number = number
        self.tag = tag
        self.link = link
        self.screen = screen
        self.on_hover = on_hover
        self.on_popup = on_popup
        self.sinks = {}                 # name -> ScreenSlot showing this screen too
        self.player = C.A.player_actions(face.actions)
        self.looks = {c.name: C.look_for(c.action, face.actions) for c in face.controls}
        self.per_deck = {c.action for c in face.controls if c.deck != 1}
        self.rgb_lamps = getattr(self.player, "RGB_LAMPS", {})
        self.dim_lamps = getattr(self.player, "DIM_LAMPS", {})
        self.player_meters = getattr(self.player, "METERS", {})
        self.jog_pointer = getattr(self.player, "JOG_POINTER", None)
        self.jog_ring_byte = getattr(self.player, "JOG_RING", None)
        self.jog_lcd_turned = getattr(self.player, "JOG_LCD_TURNED", False)
        self.keys, self.levels, self.jogs, self.encoders, self.strips = {}, {}, {}, {}, {}
        self.far_jogs = {}              # deck -> [(its jog, how a controller turns it)]
        self.double_click = C.DoubleClick()
        for c in face.controls:
            send = self._sender(c.deck)
            if c.shape in (F.Shape.RECT, F.Shape.CIRCLE) and not c.positions:
                self.keys[c.name] = C.KeyControl(c.action, send, face.actions, c.tap)
            elif c.shape == F.Shape.STRIP:
                self.strips[c.name] = C.Strip(self.player.resolve(c.action), send)
            elif c.shape in (F.Shape.KNOB, F.Shape.FADER, F.Shape.RECT):
                self.levels[c.name] = C.Level(self.player.resolve(c.action), send, c.rest, center=c.center,
                                              stops=c.positions)
            elif c.shape == F.Shape.JOG:
                jog = C.Jog(send, self.player.resolve(c.action).platter())
                jog.start()
                self.jogs[c.name] = jog
                self.far_jogs.setdefault(c.deck, []).append((c, C.FarJog(jog.platter)))
            elif c.shape == F.Shape.ENCODER:
                self.encoders[c.name] = 0
        # Pads and pad-mode keys take their colour from a lamp role the player
        # sends as three RGB bytes; a jog with a centre display shows a pointer
        # host-drawn from the platter's own counter.
        self.pads = [c for c in face.controls if c.rgb]
        self.pad_rgb = {}               # name -> the (r, g, b) last shown
        self.jog_screens = jog_screens or {}
        for client in self.jog_screens.values():
            client.start()
        self.jog_displays = [c for c in face.controls if c.shape == F.Shape.JOG and c.display]
        self.jog_step = {}              # name -> the (pointer step, lit indicators, picture) last shown, or None
        self.jog_pictures = {}          # name -> (sequence number, image) of the player's own picture
        self.deck_screens = {}          # deck -> the change count of the picture shown on its own display
        self.jog_shown = []             # when each of the player's jog pictures went on screen
        # A screen jog's ring is its own layer, lit while the deck is up.
        self.jog_rings = [c for c in face.controls if c.shape == F.Shape.JOG and c.ring and c.display == "screen"]
        self.jog_ring_lit = {}          # name -> the (white, red) levels last shown
        # A jog whose player says which segments under its hub are lit.
        self.jog_lit = [c for c in face.controls if c.shape == F.Shape.JOG and (c.hub_rows or c.hub_segments)
                        and hasattr(self.player, "jog_lights")]
        self.jog_lights = {}            # layer name -> what it last showed, None while dark
        self.meter_seg = {}             # meter index -> the segments last lit
        self.led_level = {}             # led index -> the level last shown
        self.shifts = [c for c in face.controls if c.action == "shift" and c.name in self.keys]
        # The keyboard shortcuts: the player's KEYS table mapped to the controls
        # on this face, so a pressed key drives the same control a click does.
        by_action = {(c.action, c.deck): c for c in face.controls}
        self.key_rows = {}              # key name -> list of (control, value)
        for kname, deck, action, *value in getattr(self.player, "KEYS", C.A.KEYS):
            c = by_action.get((action, deck))
            if c is not None:
                self.key_rows.setdefault(kname, []).append((c, value[0] if value else None))
        self.by_name = {c.name: c for c in face.controls}
        self.far = {}                   # deck -> the keys a controller holds down on it
        for deck in {c.deck for c in face.controls}:
            places = {C.key_place(k.action.hold_datagram()): name for name, k in self.keys.items()
                      if self.by_name[name].deck == deck and isinstance(k.action, (C.A.KeyAction, C.A.FrameKey))}
            self.far[deck] = C.FarKeys(places)
        self.held = None                # the control the mouse holds
        self.chosen = {}                # key group -> the name of its key lit
        self.grab = None                # where its drag is: an angle, or a knob's (y, pos) at the start
        self.turn_acc = 0.0
        self.finger = False
        self.lit = set()
        self.dim = set()                # the keys whose lamp is dim
        self.frames_shown = []
        self.scale = self.ratio = None
        self.surf = None
        self.lcd_size = None
        self.lcd = None
        self.layers = {}                # control name -> (sprite, position)
        self.dirty = []

    def _sender(self, deck):
        tag = f"{self.tag}{deck}"
        # A control with no place in the player's frame yet has no datagram to send.
        return lambda datagram: bool(datagram) and self.link.send(tag, datagram)

    @property
    def size(self):
        return round(self.face.size[0] * self.scale), round(self.face.size[1] * self.scale)

    @property
    def px(self):
        return self.scale * self.ratio

    def close(self):
        for jog in self.jogs.values():
            jog.stop()
        for client in self.jog_screens.values():
            client.close()

    # -- drawing --------------------------------------------------------------

    def rescale(self, scale, ratio):
        self.scale, self.ratio = scale, ratio
        self.art = make_console_art(self.px, self.face, self.looks)
        self.body = gfx.surface(self.art.body())
        self.surf = self.body.copy()
        x0, y0, x1, y1 = [round(v * self.px) for v in self.face.lcd]
        self.lcd_size = (x1 - x0, y1 - y0)
        self.lcd_pos = (x0, y0)
        self.lcd = None
        self.views_changed()
        self.layers = {}
        self.pad_rgb = {}
        self.jog_step = {}
        self.deck_screens = {}
        self.jog_ring_lit = {}
        self.jog_lights = {}
        self.meter_seg = {}
        self.led_level = {}
        for c in self.face.controls:
            self._draw(c)
        self.dirty = [self.surf.get_rect()]

    def _set_layer(self, key, sprite, pos):
        old = self.layers.get(key)
        if old:
            self.dirty.append(pygame.Rect(old[1], old[0].get_size()))
        self.layers[key] = (sprite, pos)
        self.dirty.append(pygame.Rect(pos, sprite.get_size()))

    def _drop_layer(self, key):
        old = self.layers.pop(key, None)
        if old:
            self.dirty.append(pygame.Rect(old[1], old[0].get_size()))

    def _draw(self, c, down=False):
        """Put a control's moving part, or its pressed, lit or colour-lit key,
        in its layer; drop the layer when a key is neither held nor lit nor dim."""
        if c.shape == F.Shape.STRIP:
            return
        if c.shape == F.Shape.JOG:
            img, pos = self.art.platter_sprite(c, self.jogs[c.name].angle % self.art.JOG_PHASES)
        elif c.shape == F.Shape.ENCODER:
            img, pos = self.art.encoder_sprite(c, self.encoders[c.name], down)
        elif c.shape == F.Shape.KNOB:
            img, pos = self.art.knob_sprite(c, self.levels[c.name].pos)
        elif c.shape == F.Shape.FADER:
            img, pos = self.art.cap_sprite(c, self.levels[c.name].pos)
        elif c.name in self.levels:
            img, pos = self.art.slide_sprite(c, self.levels[c.name].pos)
        elif c.rgb:
            rgb = self.pad_rgb.get(c.name, (0, 0, 0))
            if not (any(rgb) or down):
                self._drop_layer(c.name)
                return
            img, pos = self.art.rgb_sprite(c, rgb, down)
        else:
            lit = c.name in self.lit
            dim = c.name in self.dim and not down
            if not (lit or down or dim):
                self._drop_layer(c.name)
                return
            img, pos = self.art.dim_sprite(c, "live") if dim else self.art.key_sprite(c, lit, down, "live")
        self._set_layer(c.name, gfx.surface(img), pos)

    def _redraw(self, rect):
        s = self.surf
        s.set_clip(rect)
        s.blit(self.body, rect.topleft, area=rect)
        if self.lcd:
            s.blit(self.lcd, self.lcd_pos)
        for sprite, pos in self.layers.values():
            s.blit(sprite, pos)
        s.set_clip(None)

    def compose(self):
        bounds = self.surf.get_rect()
        rects = [r.clip(bounds) for r in self.dirty]
        self.dirty = []
        rects = [r for r in rects if r.w and r.h]
        for r in rects:
            self._redraw(r)
        return rects

    def _lamp_state(self, role, deck):
        """The state page a lamp role is read from: the page the player names
        for its mixer's lamps (MIXER_LAMP_PAGE, with the roles in
        MIXER_LAMP_ROLES), else the deck's own."""
        page = getattr(self.player, "MIXER_LAMP_PAGE", None)
        mixer = page and role in getattr(self.player, "MIXER_LAMP_ROLES", ())
        return self.link.state(f"{self.tag}{page if mixer else deck}")

    def _light(self):
        """The lit and the dim keys, as the player says. Only while nobody sends a key's
        lamp is the last one chosen of its group lit instead: a mixer blinks
        the lamp of the effect that is on, which a steady light would hide."""
        lit, dim = set(), set()
        for c in self.face.controls:
            if not c.lamp:
                continue
            state = self._lamp_state(c.lamp, c.deck)
            if state.live and state.pnl is not None:
                on = state.lamp(c.lamp, self.player.LAMPS)
            else:
                on = self.chosen.get(c.group) == c.name
            if on:
                lit.add(c.name)
            elif state.lamp(c.lamp, self.dim_lamps):
                dim.add(c.name)
        changed = (lit ^ self.lit) | (dim ^ self.dim)
        self.lit, self.dim = lit, dim
        for c in self.face.controls:
            if c.name in changed:
                self._draw(c, self._down(c))

    def _down(self, c):
        """Whether a control is drawn pressed: held by the mouse, or a lever left over."""
        return (c is self.held or (c.name in self.keys and self.keys[c.name].down)
                or (c.deck in self.far and c.name in self.far[c.deck]))

    def _colour_pads(self):
        """Pads and pad-mode keys lit in the RGB their lamp role carries in the
        deck's frame; black is unlit."""
        for c in self.pads:
            st = self.link.state(f"{self.tag}{c.deck}")
            off = self.rgb_lamps.get(c.rgb)
            rgb = (self.player.pad_rgb(st.pnl, off)
                   if st.live and st.pnl is not None and off is not None else (0, 0, 0))
            if rgb != self.pad_rgb.get(c.name, (0, 0, 0)):
                self.pad_rgb[c.name] = rgb
                self._draw(c, self._down(c))

    def _jog_ring(self):
        """A screen jog's ring light, at the levels the player sends in its
        JOG_RING byte; without one lit white while the deck is up, or as a
        deck that sends its jog's light has it: red while it is on air, and
        dark now and then as the end of the track warning."""
        for c in self.jog_rings:
            st = self.link.state(f"{self.tag}{c.deck}")
            if self.jog_ring_byte is not None:
                lit = st.ring(self.jog_ring_byte)
            else:
                lit = {0: (0, 0), 2: (0, 2)}.get(st.jog_lit, (2, 0)) if st.live else (0, 0)
            if lit == self.jog_ring_lit.get(c.name):
                continue
            self.jog_ring_lit[c.name] = lit
            if lit == (0, 0):
                self._drop_layer(c.name + " ring")
            else:
                img, pos = self.art.ring_light_sprite(c, *lit)
                self._set_layer(c.name + " ring", gfx.surface(img), pos)

    def _jog_lights(self):
        """The segments under a jog's hub and the ring round it, lit as the
        player's own lamp frame says, each row a layer."""
        for c in self.jog_lit:
            st = self.link.state(f"{self.tag}{c.deck}")
            rows, ring = self.player.jog_lights(st.pnl if st.live and st.pnl is not None else b"")
            for i, (segments, color) in enumerate(rows):
                self._jog_light(f"{c.name} row {i}", self.art.hub_row_sprite, c, i, segments, color, on=segments)
            if c.light_ring:
                self._jog_light(f"{c.name} light ring", self.art.light_ring_sprite, c, ring, on=any(ring))

    def _jog_light(self, key, sprite, c, *args, on):
        shown = args if on else None
        if shown == self.jog_lights.get(key):
            return
        self.jog_lights[key] = shown
        if on:
            img, pos = sprite(c, *args)
            self._set_layer(key, gfx.surface(img), pos)
        else:
            self._drop_layer(key)

    def _jog_centre(self):
        """The jog's centre display: its pointer at the playback position the
        deck sends its display, or where the player's lamp frame puts it, else
        at the platter counter's position, while the deck is up, host-drawn
        over the platter."""
        steps = self.art.JOG_POINTER_STEPS
        for c in self.jog_displays:
            st = self.link.state(f"{self.tag}{c.deck}")
            lit = frozenset(r for r in self.art.JOG_SCREEN_ROLES if st.lamp(r, self.player.LAMPS))
            client = self._mcu_client(c.deck)
            if client:
                c = replace(c, picture="panel")
            picture = self._mcu_lcd(c.name, client) if client else self._jog_picture(c, st)
            # Until the deck is up, and on a display the player draws until its
            # first picture, the glass stays dark as on the unit.
            panel = c.picture == "panel"
            if panel:
                step = 0
            elif st.jog_pos is not None:
                step = round(st.jog_pos / 1000 / POSITION_TURN_S * steps) % steps
            elif self.jog_pointer and st.pointer_turns(*self.jog_pointer) is not None:
                step = round(st.pointer_turns(*self.jog_pointer) * steps) % steps
            else:
                step = round(self.jogs[c.name].angle / 360 * steps) % steps
            shown = (step, lit, picture and picture[0]) if st.live and (picture or not panel) else None
            if shown == self.jog_step.get(c.name):
                continue
            self.jog_step[c.name] = shown
            if shown is None:
                self._drop_layer(c.name + " display")
            else:
                img, pos = self.art.jog_display_sprite(c, shown[0] / steps, lit, picture and picture[1])
                self._set_layer(c.name + " display", gfx.surface(img), pos)
                if picture:
                    now = time.monotonic()
                    self.jog_shown = [t for t in self.jog_shown if now - t < 2.0] + [now]

    def _deck_screens(self):
        """The displays beside the decks, each its MCU's LCD fitted to its
        glass. Before the chip has set the LCD up, QEMU sends a picture of
        another size, which is not shown."""
        for s in self.face.deck_screens:
            client = self._mcu_client(s.deck)
            changed, picture = (client and self._mcu_lcd(f"deck screen {s.deck}", client)) or (None, None)
            if changed is not None and picture.size != s.size:
                changed = None
            if changed == self.deck_screens.get(s.deck):
                continue
            self.deck_screens[s.deck] = changed
            if changed is None:
                self._drop_layer(f"deck screen {s.deck}")
                continue
            x0, y0, x1, y1 = [round(v * self.px) for v in s.box]
            if s.turned:
                picture = picture.transpose(Image.Transpose.ROTATE_180)
            img = picture.resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR)
            self._set_layer(f"deck screen {s.deck}", gfx.surface(img), (x0, y0))

    def _mcu_client(self, deck):
        """The LCD a deck's MCU draws, or None: without one, or once it
        stopped. A jog's display is then drawn by the face."""
        client = self.jog_screens.get(deck)
        if client and not client.connected and time.monotonic() - client.down_since > JOG_LCD_GONE_S:
            return None
        return client

    def _jog_picture(self, c, st):
        """(sequence number, PIL image) of what the player last sent of this
        jog's display, or None: then the face draws it itself. The whole
        picture is decoded once and each changed part sent since is put over
        it in turn."""
        if not c.picture or st.jog is None:
            return None
        fmt, data, seq = st.jog
        patches = st.jog_patches
        held = self.jog_pictures.get(c.name)
        try:
            if held is None or held[1] != seq:
                held = [seq, seq, Image.open(io.BytesIO(data)).convert("RGB")]
            fresh = [p for p in patches if p[3] > held[0]]
            if fresh:
                picture = held[2].copy()
                for x, y, part, n in fresh:
                    picture.paste(Image.open(io.BytesIO(part)).convert("RGB"), (x, y))
                held = [fresh[-1][3], seq, picture]
        except (OSError, ValueError):
            return None if held is None else (held[0], held[2])
        self.jog_pictures[c.name] = held
        return held[0], held[2]

    def _mcu_lcd(self, name, client):
        """(its change count, PIL image) of the LCD a deck's MCU draws, or
        None until it has drawn. Where the panel is mounted upside down in the
        platter the MCU draws its picture that way round."""
        with client.lock:
            if client.frame is None:
                return None
            held = self.jog_pictures.get(name)
            if held is None or client.dirty:
                client.dirty = False
                frame = client.frame
                picture = frame.transpose(Image.Transpose.ROTATE_180) if self.jog_lcd_turned else frame.copy()
                held = (held[0] + 1 if held else 1, picture)
        self.jog_pictures[name] = held
        return held

    def _meters(self):
        """The level meters: each follows its `level` role, of its deck's state,
        lit in segments from the bottom, or of the player's METER_LAMPS, a lamp
        for each segment; the body holds the dark bar beneath. While nobody sends
        those lamps a role of its METER_LEVELS shows the level sent for it."""
        bars = getattr(self.player, "METER_LAMPS", {})
        levels = getattr(self.player, "METER_LEVELS", {})
        page = self.link.state(f"{self.tag}{self.player.MIXER_LAMP_PAGE}") if bars else None
        for i, m in enumerate(self.face.meters):
            if not m.level:
                continue
            if m.level in bars and (page.live or m.level not in levels):
                segs = dict(enumerate(bars[m.level]))
                lit = tuple(n for n in segs if page.lamp(n, segs))
            elif m.level in bars:
                deck, side = levels[m.level]
                share = self.link.state(f"{self.tag}{deck}").meter(side)
                lit = tuple(range(round(max(0.0, min(1.0, share)) * m.segments)))
            else:
                share = self.link.state(f"{self.tag}{m.deck}").meter(m.level, self.player_meters)
                lit = tuple(range(round(max(0.0, min(1.0, share)) * m.segments)))
            if lit == self.meter_seg.get(i):
                continue
            self.meter_seg[i] = lit
            if not lit:
                self._drop_layer(f"meter {i}")
            else:
                img, pos = self.art.meter_sprite(m, lit)
                self._set_layer(f"meter {i}", gfx.surface(img), pos)

    def _leds(self):
        """The status lights with a lamp role: lit or dim while their deck's
        frame has them so, else at their resting level, which the body holds."""
        for i, led in enumerate(self.face.leds):
            if not led.lamp:
                continue
            st = self._lamp_state(led.lamp, led.deck)
            level = (F.LampLevel.LIT if st.lamp(led.lamp, self.player.LAMPS)
                     else F.LampLevel.DIM if st.lamp(led.lamp, self.dim_lamps)
                     else F.LampLevel.OFF if st.live and led.lamp in self.dim_lamps else led.rest)
            if level == self.led_level.get(i, led.rest):
                continue
            self.led_level[i] = level
            if level == led.rest:
                self._drop_layer(f"led {i}")
            else:
                img, pos = self.art.led_sprite(led, level)
                self._set_layer(f"led {i}", gfx.surface(img), pos)

    def _follow(self, now):
        """What a controller has done since the last frame, drawn."""
        for deck, far in self.far.items():
            for name in far.lapsed(now):
                self._draw(self.by_name[name], self._down(self.by_name[name]))
            for datagram in self.link.take(f"{self.tag}{deck}"):
                turned = [(c, far_jog.take(datagram)) for c, far_jog in self.far_jogs.get(deck, ())]
                if any(degrees is not None for _, degrees in turned):
                    for c, degrees in turned:
                        if degrees and self._turned_by(self.jogs[c.name], degrees):
                            self._draw(c)
                    continue
                name = far.take(datagram, now)
                if name is not None:
                    self._draw(self.by_name[name], self._down(self.by_name[name]))
                    continue
                for c in self.face.controls:
                    if c.name in self.levels and c.deck == deck and self.levels[c.name].follow(datagram):
                        self._draw(c)

    def tick(self, now):
        if hasattr(self.link, "take"):
            self._follow(now)
        self._light()
        self._watch_play(now, any(c.name in self.lit for c in self.face.controls if c.action == "play_pause"))
        self._colour_pads()
        self._jog_ring()
        self._jog_lights()
        self._jog_centre()
        self._deck_screens()
        self._meters()
        self._leds()
        views = self.screen.take_frame()
        self._show_lcd(views, now)
        if views is not None:
            self.frames_shown = [t for t in self.frames_shown if now - t < 2.0] + [now]

    def fps(self):
        return len(self.frames_shown) / 2.0

    def health(self):
        if hasattr(self.screen, "health"):      # a stand-in for a screen speaks for itself
            return self.face.title, *self.screen.health()
        if not self.screen.connected:
            why = self.screen.trouble(time.monotonic())
            return self.face.title, f"No screen  ·  {why}" if why else "Waiting for the screen", False
        return self.face.title, f"Running  ·  {self.fps():.0f} fps  ·  {self.link.status}", True

    def status(self):
        scr, now = self.screen, time.monotonic()
        screen = (f"screen via {scr.via()} {scr.updates.rate(now):.0f} upd/s, "
                  f"{self.fps():.0f} fps shown" if scr.connected else scr.status)
        recent = sum(1 for t in self.jog_shown if now - t < 2.0)
        jog = f", jog {recent / 2.0:.0f} fps shown" if self.jog_shown else ""
        return f"{self.face.title}: {screen}{jog}; {self.link.status}"

    # -- the mouse, in points from the face's top left ----------------------------

    def units(self, pos):
        return pos[0] / self.scale, pos[1] / self.scale

    def _at(self, x, y, keys=True):
        """The control under (x, y): a key before the encoder or jog it sits
        in, or with keys=False the encoder or jog."""
        hits = [c for c in self.face.controls if c.hit(x, y) and (keys or c.name not in self.keys)]
        return next((c for c in hits if c.name in self.keys), hits[0] if hits else None)

    def _in_screen(self, x, y):
        x0, y0, x1, y1 = self.face.lcd
        return x0 <= x < x1 and y0 <= y < y1

    def _touch(self, x, y, down):
        x0, y0, x1, y1 = self.face.lcd
        w, h = self.face.touch
        self.touch_at((x - x0) / (x1 - x0) * w, (y - y0) / (y1 - y0) * h, down)

    def touch_at(self, x, y, down):
        """The finger at (x, y) in the screen's own pixels."""
        w, h = self.face.touch
        self.screen.pointer(min(max(int(x), 0), w - 1), min(max(int(y), 0), h - 1), down)

    def down(self, pos):
        x, y = self.units(pos)
        if self._in_screen(x, y):
            self.finger = self.face.touch_screen
            if self.finger:
                self._touch(x, y, True)
            return
        c = self._at(x, y)
        if c is None:
            return
        self.held = c
        if c.name in self.keys and c.kind == "lever" and self.keys[c.name].down:
            # A lever stays where it was put: the click that moved it over
            # left its bit held, and the next click puts it back.
            self.held = None
            if self.keys[c.name].release():
                self._draw(c, False)
        elif c.name in self.keys:
            if c.group:
                self.chosen[c.group] = None if self.chosen.get(c.group) == c.name else c.name
                self._light()
            if self.keys[c.name].press():
                self._draw(c, True)
        elif c.shape in (F.Shape.JOG, F.Shape.ENCODER):
            self.grab = _angle(x, y, c.at)
            self.turn_acc = 0.0
            if c.shape == F.Shape.JOG:
                cx, cy, r = c.at
                self.jogs[c.name].touch(math.hypot(x - cx, y - cy) <= r * self.art.platter_edge(c)[1])
        elif c.shape == F.Shape.STRIP:
            self.strips[c.name].touch(c.share(x, y))
        elif self.double_click.hit(c, pos, time.monotonic()):
            self.held = None
            self.levels[c.name].set(c.rest)
            self._draw(c)
        elif c.shape in (F.Shape.FADER, F.Shape.RECT):
            self._level(c, x, y)
        else:
            self.grab = (y, self.levels[c.name].pos)

    def _level(self, c, x, y):
        level = self.levels[c.name]
        if c.shape in (F.Shape.FADER, F.Shape.RECT):
            level.set(c.share(x, y))
        else:
            start_y, initial = self.grab
            level.set(initial + (start_y - y) / LEVEL_DRAG_UNITS)
        self._draw(c)

    def drag(self, pos):
        x, y = self.units(pos)
        c = self.held
        if self.finger:
            self._touch(x, y, True)
        elif c is None or c.name in self.keys:
            return
        elif c.shape == F.Shape.STRIP:
            self.strips[c.name].touch(c.share(x, y))
        elif c.shape == F.Shape.JOG:
            angle = _angle(x, y, c.at)
            self.jogs[c.name].turn(_turned(angle, self.grab), time.monotonic())
            self.grab = angle
            self._draw(c)
        elif c.shape == F.Shape.ENCODER:
            angle = _angle(x, y, c.at)
            self.turn_acc += _turned(angle, self.grab)
            self.grab = angle
            detents = int(self.turn_acc / DETENT_DEG)
            if detents:
                self.turn_acc -= detents * DETENT_DEG
                self._turn(c, detents)
        else:
            self._level(c, x, y)

    def _turn(self, c, detents):
        self.encoders[c.name] += detents
        self._sender(c.deck)(self.player.resolve(c.action).datagram(detents))
        self._draw(c)

    def up(self, pos):
        if self.finger:
            self.finger = False
            self._touch(*self.units(pos), False)
        c, self.held = self.held, None
        self.grab = None
        if c is None:
            return
        if c.name in self.keys:
            if c.kind != "lever" and self.keys[c.name].release():
                self._draw(c, False)
        elif c.shape == F.Shape.JOG:
            self.jogs[c.name].release(time.monotonic())
            self.jogs[c.name].touch(False)
        elif c.shape == F.Shape.STRIP:
            self.strips[c.name].release()

    def shift(self, down):
        """The keyboard's Shift key holds the face's SHIFT control down, the
        same as pressing the button, so Shift matches the hardware's."""
        for c in self.shifts:
            kc = self.keys[c.name]
            if kc.press() if down else kc.release():
                self._draw(c, down)

    def key(self, sym, down):
        """A keyboard shortcut: fire the player's KEYS row(s) for this key down
        the relay, the same path a click takes, so the deck plays from the
        keyboard too. True when the key drove a control: the window then keeps
        it from the guest, whose own key table would play it a second time."""
        rows = self.key_rows.get(_KEY_NAMES.get(sym), ())
        for c, value in rows:
            self._key_control(c, value, down)
        return bool(rows)

    def _key_control(self, c, value, down):
        if c.name in self.keys:
            kc = self.keys[c.name]
            if kc.press() if down else kc.release():
                self._draw(c, down)
        elif not down:
            return
        elif c.shape == F.Shape.ENCODER:
            self._turn(c, value or 1)
        elif c.shape == F.Shape.JOG:
            self.jogs[c.name].nudge(4.0 * (value or 1), time.monotonic())
            self._draw(c)
        elif c.name in self.levels:
            level = self.levels[c.name]
            if isinstance(value, C.A.Step):
                level.nudge(value / 255)
            else:
                level.set((value or 0) / 127)
            self._draw(c)

    def wheel(self, pos, sign):
        """One notch: +1 up. Over a level it moves it, over a jog it nudges
        the platter, over an encoder it turns it down the list."""
        x, y = self.units(pos)
        c = self._at(x, y, keys=False)
        if c is None:
            return
        if c.shape == F.Shape.JOG:
            self.jogs[c.name].nudge(4.0 * sign, time.monotonic())
            self._draw(c)
        elif c.shape == F.Shape.ENCODER:
            self._turn(c, -sign)
        elif c.shape != F.Shape.STRIP:
            self.levels[c.name].nudge(sign * LEVEL_WHEEL_STEP / 255)
            self._draw(c)

    def hover(self, pos):
        x, y = self.units(pos)
        c = self._at(x, y)
        if c is not None:
            parts = [c.action.replace("_", " ").capitalize()]
            if c.action in self.per_deck:
                parts.append(f"deck {c.deck}")
            if c.shape in HOW:
                parts.append(HOW[c.shape])
            if self.looks[c.name] == C.INERT:
                parts.append("no known panel signal, not wired")
            text = "  ·  ".join(parts)
        elif self._in_screen(x, y):
            text = self._screen_text()
        else:
            text = ""
        self.on_hover(self, text)

    def popup(self, pos):
        if self.on_popup and self._in_screen(*self.units(pos)):
            self.on_popup(self)

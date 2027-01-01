#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A player's face for the browser page: its geometry as JSON and its art as PNGs.

    python -m app.export_face <dir> [model ...]

writes into <dir>, for each model (default cdj2000nxs2; the others are the
names in players/):

  * face-<model>.json: the face's geometry in face units, each key's look,
    its keycap, its lamp and its sprites, and the lamp table, so the page
    retypes none of them;
  * body-<model>.png: the face at rest, drawn by its art.py or face_art.py
    exactly as the app draws it (the body, the jog, the selector, the centre
    display), at art.REF_SCALE pixels a unit;
  * keys/<model>-<key>-<state>.png: each working key pressed ("down") and,
    for a key with a lamp, lit ("lit") and both ("lit_down"), placed on the
    body at the pixel position the JSON gives. A lamp with a dim level has
    "dim" too, a key lit in several colours "rgb0", "rgb1"... for each, and one
    whose colour the player sends "light" and "light_down", each lit in black and
    in white: every colour lies between those two, channel by channel. A knob
    has its cap at 0 ("cap"), for the page to turn;
  * keys/<model>-badge<n>.png and keys/<model>-ring-<white|red>.png: a printed
    badge that is a lamp, lit, and the jog's ring light at its highest level;
  * keys/<model>-cap.png: the tempo slider's cap, placed at both its ends.

The page draws only what changes on top of these. web_deck.py runs the export
when it starts and scripts/web/build_site.sh for the hosted page; the files
are plain static files, so any web server can serve them.
"""

import json
import os
import re
import sys

from app import controls as C, face as F
from app.art import REF_SCALE
from app.face_art import make_face_art

NXS2 = "cdj2000nxs2"
STATES = {"down": (False, True), "lit": (True, False), "lit_down": (True, True)}


def face_name(model):
    return f"face-{model}.json"


def body_name(model):
    return f"body-{model}.png"


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _shape(circle, box):
    # Key.hit's margins baked into the shape the page hit-tests.
    if circle:
        cx, cy, r = circle
        return {"circle": [cx, cy, r + 3]}
    x0, y0, x1, y1 = box
    return {"box": [x0 - 2, y0 - 2, x1 + 2, y1 + 2]}


def _drawn(face):
    """The face's keys, but for a selector's push with no look of its own:
    the page has that one itself."""
    return [k for k in face.keys if k.kind != "bare"]


def _key(face, k):
    doc = dict(name=k.name, kind=k.kind, look=k.look, keycap=k.keycap,
               lamp=(k.lamp if face.lamps else k.name) if k.lamp else None, **_shape(k.circle, k.rect))
    if k.rgb:
        doc["rgb"] = [[off, mask] for off, mask, _ in k.rgb]
    if k.sent:
        doc["sent"] = list(k.sent)
    if k.latch:
        doc["latch"] = True
    if k.lever:
        doc["lever"] = k.lever
    return doc


def face(model, scale, sprites, badges=(), ring=None):
    """The face's JSON document; sprites: key name -> {state: [file, x, y]},
    badges and ring as _badges() and _ring() give them."""
    f = F.load(model)
    keys = [_key(f, k) for k in _drawn(f)]
    for k in keys:
        if k["name"] in sprites:
            k["sprites"] = sprites[k["name"]]
    lcd = f.lcd
    doc = {
        "model": model,
        "title": f.title,
        "units": list(f.size),
        "scale": scale,
        "body": body_name(model),
        "lcd": list(lcd),
        # A player whose frame size is unmeasured gets a canvas a unit a pixel.
        "lcd_pixels": list(f.frame) if f.frame else [round(lcd[2] - lcd[0]), round(lcd[3] - lcd[1])],
        "jog": list(f.jog),
        "select": list(f.rotary) + [f.rotary_radius],
        "slider": list(f.slider[:3]),
        "keys": keys,
        "lamps": {name: list(bits) for name, bits in
                  (f.lamps or {k.name: k.lamp for k in f.keys if k.lamp}).items()},
        "dims": {k.lamp if f.lamps else k.name: list(f.dim_bits(k)) for k in f.keys if k.lamp and f.dim_bits(k)},
        "badges": badges,
    }
    if ring:
        doc["ring"] = dict(at=f.jog_ring, bits=list(f.jog_ring_bits), sprites=ring)
    if f.slider_frame:
        doc.update(jog_top=f.platter_radius, slider_frame=list(f.slider_frame))
    return doc


def _paste(base, sprite):
    img, pos = sprite
    base.paste(img, tuple(pos), img if img.mode == "RGBA" else None)


def _sprites(out_dir, model, art, face, keys):
    """Write the sprites of each key that works or lights; key name ->
    {state: [file, x, y]}."""
    sprites = {}
    for key in keys:
        states = {}
        for state, (lit, down) in STATES.items():
            if lit and not key.lamp or down and key.look == C.INERT:
                continue
            states[state] = art.key_sprite(key, lit, down, key.look)
        if key.lamp and face.dim_bits(key):
            states["dim"] = art.dim_sprite(key, key.look)
        for i, (_, _, color) in enumerate(key.rgb):
            states[f"rgb{i}"] = art.rgb_sprite(key, color, False)
            states[f"rgb{i}_down"] = art.rgb_sprite(key, color, True)
        for state, down in (("light", False), ("light_down", True)):
            if key.sent and not (down and key.look == C.INERT):
                states[f"{state}_black"], states[f"{state}_white"] = art.light_sprites(key, down)
        if key.level is not None:
            states["cap"] = art.level_sprite(key, 0)
        if not states:
            continue
        sprites[key.name] = {state: _save(out_dir, f"{model}-{_slug(key.name)}-{state}", sprite)
                             for state, sprite in states.items()}
    return sprites


def _save(out_dir, name, sprite):
    img, pos = sprite
    name = f"keys/{name}.png"
    img.save(os.path.join(out_dir, name))
    return [name, *pos]


def _badges(out_dir, model, art, face):
    """The badges that are lamps: where the lamp is, and the lit badge."""
    return [dict(lamp=list(face.lamp_bits(lamp)),
                 sprite=_save(out_dir, f"{model}-badge{i}", art.badge_sprite(x, y, text, color)))
            for i, (x, y, text, color, lamp) in enumerate(face.badges) if lamp]


def _ring(out_dir, model, art, face):
    """The ring light's two colours at their highest level, 3, or None."""
    if face.jog_ring is None:
        return None
    return [_save(out_dir, f"{model}-ring-{name}", art.ring_sprite(*levels))
            for name, levels in (("white", (3, 0)), ("red", (0, 3)))]


def export(out_dir, model=NXS2, deck_label="DECK 1"):
    """Write one model's face into out_dir; the path of its JSON."""
    os.makedirs(os.path.join(out_dir, "keys"), exist_ok=True)
    scale = REF_SCALE
    f = F.load(model)
    art = make_face_art(scale, f, deck_label)
    body = art.body().convert("RGBA")
    _paste(body, art.jog_sprite(0))
    _paste(body, art.select_sprite(0, False))
    _paste(body, art.centre_sprite(False))
    body.convert("RGB").save(os.path.join(out_dir, body_name(model)))
    doc = face(model, scale, _sprites(out_dir, model, art, f, _drawn(f)),
               _badges(out_dir, model, art, f), _ring(out_dir, model, art, f))
    if f.slider_off is not None:
        doc["cap"] = [_save(out_dir, f"{model}-cap", (art.slider_cap(), art.cap_pos(end))) for end in (0, 1)]
    for k in doc["keys"]:
        if f.key_named(k["name"]).level is not None:
            k["level"] = dict(rest=art.KNOB_REST, turn=art.KNOB_TURN)
    path = os.path.join(out_dir, face_name(model))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    return path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python -m app.export_face <dir> [model ...]")
    for m in sys.argv[2:] or [NXS2]:
        print(export(sys.argv[1], m))

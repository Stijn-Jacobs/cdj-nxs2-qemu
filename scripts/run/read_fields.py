#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read what a deck shows about the loaded track from its screen captures:
whether the title, key and BPM fields are drawn, a signature of each (so two
runs of the same track on two sticks can be compared field by field), and
what kind of waveform is drawn, in colour, in blue, or none, and whether
it fills in only as the track plays.

There is no OCR: a field is "shown" when its rectangle holds its ink, and its
signature is a hash of the ink's shape (null while a title scrolls). Each
field is also written out as a PNG in --crops, for a person to read.

The regions are per player, and a player's map holds only the fields its
track view shows; a --model without a map prints {"regions": null}, and so
does a film that ends with the clock standing still.

  usage: read_fields.py --model ID [--crops DIR] <frame> [<frame> ...]
         prints one JSON object; each text field is read from the last frame,
         with first_frame the number of frames it came after the deck had
         the track up (0: with it; a deck that analyses a track itself
         draws the BPM only once it is done); the waveform class is the
         class of the frame with the most waveform
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from launcher import screen  # noqa: E402

# The regions are the "fields" of players/<id>/screen.json (x0, y0, x1, y1):
#   title   the track title, after the note glyph, up to the key box
#   key     the key's text, right of the key box's flat/sharp icon
#   bpm     the large BPM digits, inside their box's border and above its
#           label: a track without analysis leaves the box empty, and the
#           border and label alone must not read as a BPM
#   detail  the zoomed waveform between the beat-grid tick rows
#   overview the overview strip, as score_playhead.py's wave
# and its "ink" is the colour a text field is written in, as the lowest and
# highest R, G, B, where the field's ground is itself bright (a title bar, an
# inverted row); without one, any lit pixel is ink.
TEXT_FIELDS = ("title", "key", "bpm")
WAVE_FIELDS = ("detail", "overview")
# A text field with fewer ink pixels than this is empty. The empty fields
# read 0; the smallest text measured, a one-letter key, is 31.
TEXT_MIN = 15
# A title is read as standing still when this many last frames show it alike.
STILL = 3
# A waveform is drawn when it has a lit pixel in this share of its region's
# columns, however quiet the track. A full overview reads 0.7 and up (a dot
# matrix has gaps), the zoomed waveform 0.5 at the start of a track; a deck
# that draws the overview itself as it plays, with no analysis file, had 0.09
# after 17 s, and an empty region, with its playhead, 0.02.
WAVE_COLUMNS = 0.25
# A lit waveform pixel has a channel above this: the darkest blue a waveform is
# drawn in (a bass tone on the XDJs and the CDJ-900NXS) is (0, 24, 98), an
# unlit dot of the CDJ-850's glass (35, 66, 81).
WAVE_LIT = 90
# The clock is blank, its labels alone, below this share of its last frame's lit
# pixels: blank it reads at most 0.18, and the fewest segments 0.5 of the most.
CLOCK_BLANK = 1 / 3
# The overview "fills while playing" when its last frame has this many times the
# lit pixels of its first, and at least GROW_PX more: a CDJ-2000NXS with no
# analysis file for the track draws the overview only up to the playhead.
GROW = 1.5
GROW_PX = 50
# A waveform is in colour when more than this share of its lit pixels is
# neither blue nor white/grey: the NXS2's blue waveform is blue with white
# peaks, its colour waveforms are red, orange, green, pink and blue.
COLOUR_SHARE = 0.15


def lit(px):
    return max(px) > 100


def classify(img, rect):
    """'colour', 'blue' or 'none', and the lit pixel count."""
    n = coloured = 0
    x0, y0, x1, y1 = rect
    px = img.load()
    columns = set()
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = px[x, y]
            if max(r, g, b) <= WAVE_LIT:
                continue
            n += 1
            columns.add(x)
            # Blue the strongest channel and well above red: the NXS2's blue
            # (b far over r and g) and the CDJ-2000NXS's pale blue (213, 238, 255).
            blue = b >= g and b >= r and b > r + 20
            grey = max(r, g, b) - min(r, g, b) < 40
            if not blue and not grey:
                coloured += 1
    if len(columns) < (x1 - x0) * WAVE_COLUMNS:
        return "none", n
    return ("colour" if coloured > n * COLOUR_SHARE else "blue"), n


def text_field(img, rect, ink=None):
    """The ink pixels of a text field: how many, a hash of the shape they
    make wherever it stands in the field (a list shows the loaded track on
    any of its rows), and the rightmost column in screen x, or -1. The NXS2
    clips a long title short of its box (a 48-character title ends at x=541
    of 680) without an ellipsis, so a clip cannot be seen in one frame; two
    sticks' titles of the same track that end at different columns were drawn
    differently."""
    x0, y0, x1, y1 = rect
    px = img.load()
    if ink:
        lo, hi = ink

        def inked(p):
            return all(a <= v <= b for a, v, b in zip(lo, p, hi))
    else:
        inked = lit
    dots = [(x, y) for y in range(y0, y1) for x in range(x0, x1) if inked(px[x, y])]
    if not dots:
        return 0, hashlib.sha1(b"").hexdigest()[:12], -1
    left, top = min(x for x, _ in dots), min(y for _, y in dots)
    shape = ";".join("%d,%d" % (x - left, y - top) for x, y in dots)
    return len(dots), hashlib.sha1(shape.encode()).hexdigest()[:12], max(x for x, _ in dots)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--crops")
    ap.add_argument("frames", nargs="+")
    a = ap.parse_args()
    view = screen.load(a.model) or {}
    regions = {f: tuple(box) for f, box in view.get("fields", {}).items()}
    if not regions:
        print(json.dumps({"regions": None, "note": "no screen region map for %s" % a.model}))
        return
    ink = view.get("ink", {})
    images = [Image.open(path).convert("RGB") for path in a.frames]
    clock = [img.crop(tuple(view["remain"])) for img in images]
    if len(clock) > 1 and clock[-1].tobytes() == clock[-2].tobytes():
        # A slow run can end while the deck still steps through the track's
        # cues, its BPM and zoomed waveform not drawn yet.
        print(json.dumps({"regions": None, "note": "the track was not playing at the end of the film"}))
        return
    out = {"regions": a.model, "frame": os.path.basename(a.frames[-1])}
    # The deck has the track up once its clock shows, and its zoomed waveform if
    # it draws one: it steps through a track's cues first, for up to ten frames
    # with an empty BPM box, and draws all three when it is back at the start.
    digits = [text_field(c, (0, 0) + c.size)[0] for c in clock]
    up = max((i + 1 for i, n in enumerate(digits) if n < digits[-1] * CLOCK_BLANK), default=0)
    for f in WAVE_FIELDS:
        if f not in regions:
            continue
        # per frame, (class, lit pixels)
        seen = [classify(img, regions[f]) for img in images]
        # the kind of waveform is the kind in the frame that holds the most of it
        out["wave_" + f], out["wave_%s_lit_max" % f] = max(seen, key=lambda c: c[1])
        out["wave_%s_frames" % f] = dict(Counter(cls for cls, _ in seen))
        if f == "detail":
            up = max(up, next((i for i, (cls, _) in enumerate(seen) if cls != "none"), 0))
        else:
            # Only the overview can fill in: the detail strip scrolls, and its pixel
            # count follows the music's loudness. From the second frame: the first is
            # the instant of the load, before the deck has drawn its waveforms.
            first_n, last_n = seen[1 if len(seen) > 2 else 0][1], seen[-1][1]
            out["wave_overview_fills_while_playing"] = last_n >= first_n * GROW and last_n - first_n >= GROW_PX
    for f in TEXT_FIELDS:
        if f not in regions:
            continue
        reads = [text_field(img, regions[f], ink.get(f)) for img in images]
        first = next((max(0, i - up) for i, r in enumerate(reads) if r[0] >= TEXT_MIN), None)
        n, sig, right = reads[-1]
        still = len({r[1] for r in reads[-STILL:]}) == 1
        out[f] = {"shown": n >= TEXT_MIN, "lit": n, "sig": sig if still else None, "first_frame": first,
                  "right_x": right}
        if a.crops:
            os.makedirs(a.crops, exist_ok=True)
            name = os.path.join(a.crops, f + ".png")
            images[-1].crop(regions[f]).save(name)
            out[f]["crop"] = name
    print(json.dumps(out))


if __name__ == "__main__":
    main()

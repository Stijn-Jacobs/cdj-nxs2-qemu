#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read what a deck shows about the loaded track from its screen captures:
whether the title, key and BPM fields are drawn, a signature of each (so two
runs of the same track on two sticks can be compared field by field), and
what kind of waveform is drawn, in colour, in blue, or none, and whether
it fills in only as the track plays.

There is no OCR: a field is "shown" when its rectangle holds lit pixels, and
its signature is a hash of the rectangle in the frame named. Each field is
also written out as a PNG in --crops, for a person to read.

The regions are per player: the CDJ-2000NXS2's 800x480 deck screen and the
CDJ-2000NXS's 480x255 one; another --model prints {"regions": null}.

  usage: read_fields.py --model ID [--crops DIR] <frame> [<frame> ...]
         prints one JSON object; each text field is read from the last frame,
         with first_frame the index of the first frame that shows it (a deck
         that analyses a track itself draws the BPM only once it is done); the
         waveform class is the class of the frame with the most waveform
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
#   title   the track title bar, after the note glyph, up to the key box
#   key     the key's text, right of the key box's flat/sharp icon
#   bpm     the large BPM digits, inside their box's border and above its
#           label: a track without analysis leaves the box empty, and the
#           border and label alone must not read as a BPM
#   detail  the zoomed waveform between the beat-grid tick rows
#   overview the overview strip, as score_playhead.py's wave
TEXT_FIELDS = ("title", "key", "bpm")
WAVE_FIELDS = ("detail", "overview")
# A text field with fewer lit pixels than this is empty; a glyph or two of the
# smallest font is about 60.
TEXT_MIN = 40
# A waveform region with fewer lit pixels than this holds none. The overview
# strip is the smaller: a full one reads about 5400 on the CDJ-2000NXS and
# 16000 on the NXS2, and an empty one about 50 (its baseline).
WAVE_MIN = {"detail": 300, "overview": 100}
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


def classify(img, rect, minimum):
    """'colour', 'blue' or 'none', and the lit pixel count."""
    n = coloured = 0
    for r, g, b in img.crop(rect).getdata():
        if max(r, g, b) <= 100:
            continue
        n += 1
        # Blue the strongest channel and well above red: the NXS2's blue
        # (b far over r and g) and the CDJ-2000NXS's pale blue (213, 238, 255).
        blue = b >= g and b >= r and b > r + 20
        grey = max(r, g, b) - min(r, g, b) < 40
        if not blue and not grey:
            coloured += 1
    if n < minimum:
        return "none", n
    return ("colour" if coloured > n * COLOUR_SHARE else "blue"), n


def text_field(img, rect):
    crop = img.crop(rect)
    n = sum(1 for p in crop.getdata() if lit(p))
    return n, hashlib.sha1(crop.tobytes()).hexdigest()[:12]


def right_edge(img, rect):
    """The rightmost lit column of a field, in screen x, or -1. The NXS2 clips
    a long title short of its box (a 48-character title ends at x=541 of 680) without an
    ellipsis, so a clip cannot be seen in one frame; two sticks' titles of the
    same track that end at different columns were drawn differently."""
    x0, y0, x1, y1 = rect
    px = img.load()
    for x in range(x1 - 1, x0 - 1, -1):
        if any(lit(px[x, y]) for y in range(y0, y1)):
            return x
    return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--crops")
    ap.add_argument("frames", nargs="+")
    a = ap.parse_args()
    regions = {f: tuple(box) for f, box in ((screen.load(a.model) or {}).get("fields") or {}).items()}
    if not regions:
        print(json.dumps({"regions": None, "note": "no screen region map for %s" % a.model}))
        return
    out = {"regions": a.model, "frame": os.path.basename(a.frames[-1])}
    classes = {f: Counter() for f in WAVE_FIELDS}
    # per field, each frame's (class, lit pixels)
    seen = {f: [] for f in WAVE_FIELDS}
    first = {f: None for f in TEXT_FIELDS}
    for i, path in enumerate(a.frames):
        img = Image.open(path).convert("RGB")
        for f in TEXT_FIELDS:
            if first[f] is None and text_field(img, regions[f])[0] >= TEXT_MIN:
                first[f] = i
        for f in WAVE_FIELDS:
            cls, n = classify(img, regions[f], WAVE_MIN[f])
            classes[f][cls] += 1
            seen[f].append((cls, n))
    for f in WAVE_FIELDS:
        # the kind of waveform is the kind in the frame that holds the most of it
        cls, most = max(seen[f], key=lambda c: c[1])
        out["wave_" + f] = cls
        out["wave_%s_frames" % f] = dict(classes[f])
        out["wave_%s_lit_max" % f] = most
    # Only the overview can fill in: the detail strip scrolls, and its pixel
    # count follows the music's loudness. From the second frame: the first is
    # the instant of the load, before the deck has drawn its waveforms.
    ov = seen["overview"]
    first_n, last_n = ov[1 if len(ov) > 2 else 0][1], ov[-1][1]
    out["wave_overview_fills_while_playing"] = last_n >= first_n * GROW and last_n - first_n >= GROW_PX
    last = Image.open(a.frames[-1]).convert("RGB")
    for f in TEXT_FIELDS:
        n, sig = text_field(last, regions[f])
        out[f] = {"shown": n >= TEXT_MIN, "lit": n, "sig": sig, "first_frame": first[f]}
        out[f]["right_x"] = right_edge(last, regions[f])
        if a.crops:
            os.makedirs(a.crops, exist_ok=True)
            name = os.path.join(a.crops, f + ".png")
            last.crop(regions[f]).save(name)
            out[f]["crop"] = name
    print(json.dumps(out))


if __name__ == "__main__":
    main()

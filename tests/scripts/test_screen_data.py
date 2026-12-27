# SPDX-License-Identifier: GPL-2.0-or-later
"""players/<id>/screen.json against the tables the scorers kept in code before
it: screen_before.json holds every model's layout, the right-hand deck, the
read_fields regions (the NXS2 title since narrowed past its note glyph, its
overview to above the baseline), the probe's marker view and the colour players as they
were then."""
import json
import os
from collections import namedtuple

from helpers import lift
from launcher import screen

BEFORE = json.load(open(os.path.join(os.path.dirname(__file__), "screen_before.json"), encoding="utf-8"))
LAYOUT = lift("scripts/run/score_playhead.py", ["Layout", "layout"], {"namedtuple": namedtuple, "screen": screen})["layout"]


def flat(lay):
    return [list(lay.size), list(lay.wave), list(lay.remain), lay.marker, lay.head and list(lay.head), lay.lit]


def test_every_model_keeps_its_layout():
    assert {m: flat(LAYOUT(m)) for m in BEFORE["models"]} == BEFORE["models"]
    assert screen.players("size") >= set(BEFORE["models"])         # and the players added since


def test_the_right_hand_deck_keeps_its_layout():
    assert {m: flat(LAYOUT(m, 2)) for m in BEFORE["right"]} == BEFORE["right"]
    assert screen.players("right") >= set(BEFORE["right"])


def test_field_regions_marker_view_and_colour_players_are_kept():
    assert {m: screen.load(m)["fields"] for m in BEFORE["regions"]} == BEFORE["regions"]
    assert screen.players("fields") >= set(BEFORE["regions"]) == set(BEFORE["maps"])       # and those mapped since
    views = {m: [screen.load(m)["wave"], screen.load(m)["marker"]] for m in screen.players("loaded_view")}
    assert views == BEFORE["deck_view"]
    assert screen.players("colour") == set(BEFORE["colour"])

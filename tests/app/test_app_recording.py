# SPDX-License-Identifier: GPL-2.0-or-later
"""What the app shows of a set being recorded, on an all-in-one's face and a deck's."""
import os
import sys
import types

import pytest

pytest.importorskip("PIL.Image")
pytest.importorskip("pygame")

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(EMU, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import face_view  # noqa: E402
import virtual_deck  # noqa: E402
from relay_link import DeckLink, RelayLink  # noqa: E402

LAMP = (0x39, 0x80)


def bar(link):
    return virtual_deck.App._recording(types.SimpleNamespace(decks=[types.SimpleNamespace(link=link)]))


def console(link):
    """A console face's lamps and nothing else: one MASTER REC key."""
    view = object.__new__(face_view.ConsoleView)
    view.link, view.tag, view.lit, view.chosen, view.drawn = link, "rx3", set(), {}, []
    view.player = types.SimpleNamespace(LAMPS={"master_rec": LAMP})
    view.face = types.SimpleNamespace(controls=[types.SimpleNamespace(name="rec", lamp="master_rec", deck=1,
                                                                     group=None)])
    view._down = lambda c: False
    view._draw = lambda c, down: view.drawn.append(c.name)
    return view


@pytest.mark.parametrize("of_deck", [False, True])
def test_the_status_bar_shows_a_recording_on_either_kind_of_face(of_deck):
    relay = RelayLink("127.0.0.1", 0)
    link = DeckLink(relay, "rx3") if of_deck else relay
    assert bar(link) == []
    relay._feed("- rec 83 emulator 57 128")
    (name, words, _), = bar(link)
    assert "REC" in name and words.startswith("1:23")
    relay._feed("- rec off")
    assert bar(link) == []


def test_the_app_lights_the_key_only_where_the_emulator_records():
    link = RelayLink("127.0.0.1", 0)
    view = console(link)
    link._feed("- rec 1 player 57 128")
    view._light()
    assert not view.lit
    link._feed("- rec 1 emulator 57 128")
    view._light()
    assert view.lit == {"rec"}
    link._feed("- rec off")
    view._light()
    assert not view.lit
    assert DeckLink(link, "rx3").lit(*LAMP) is False
    link._feed("- rec 1 emulator 57 128")
    assert DeckLink(link, "rx3").lit(*LAMP) is True

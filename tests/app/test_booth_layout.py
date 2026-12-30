# SPDX-License-Identifier: GPL-2.0-or-later
"""app/booth_layout.py: where the units of a booth go."""
import os
import sys

import pytest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import booth_layout as BL  # noqa: E402

DECK, SMALL_MIXER, BIG_MIXER = (320, 412), (230, 305), (333, 396.7)
ROOMS = [(2560, 1334), (1920, 974), (1366, 670), (900, 500)]


def booth(players, mixer=SMALL_MIXER):
    return [BL.Unit(0, mixer)] + [BL.Unit(n, DECK, (800, 480)) for n in players]


def check(places, room):
    """All on the window, none over another; faces at one scale on one line."""
    for p in places:
        assert p.x >= 0 and p.y >= 0 and p.x + p.w <= room[0] + 0.01 and p.y + p.h <= room[1] + 0.01, p
    for i, a in enumerate(places):
        for b in places[i + 1:]:
            assert a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y, (a, b)
    faces = [p for p in places if p.kind == "face"]
    assert len({round(p.scale, 6) for p in faces}) == 1
    assert len({round(p.y + p.h, 3) for p in faces}) == 1


def row(places):
    return [p.number for p in sorted(places, key=lambda p: p.x) if p.kind == "face"]


@pytest.mark.parametrize("players,order", [([1], [1, 0]), ([1, 2], [1, 0, 2]), ([2, 3], [2, 0, 3]),
                                           ([1, 2, 3], [3, 1, 0, 2]), ([1, 2, 3, 4], [3, 1, 0, 2, 4])])
def test_the_mixer_stands_in_the_middle_in_channel_order(players, order):
    assert [u.number for u in BL.in_order(booth(players))] == order


@pytest.mark.parametrize("room", ROOMS)
@pytest.mark.parametrize("mixer", [SMALL_MIXER, BIG_MIXER])
@pytest.mark.parametrize("players", [[1], [1, 2], [1, 2, 3], [1, 2, 3, 4], [1, 2, 3, 4, 5, 6]])
def test_every_unit_is_on_the_window_at_every_size(room, mixer, players):
    units = booth(players, mixer)
    places = BL.whole(units, room)
    check(places, room)
    assert {p.number for p in places} == {0, *players}
    for n in [0] + players:
        check(BL.large(units, room, n), room)


def test_two_players_are_always_drawn_whole():
    assert row(BL.whole(booth([1, 2], BIG_MIXER), (900, 500))) == [1, 0, 2]


def test_four_players_keep_the_two_in_use_and_the_mixer_in_the_row():
    units = booth([1, 2, 3, 4])
    assert row(BL.whole(units, (2560, 1334))) == [1, 0, 2]
    assert row(BL.whole(units, (2560, 1334), [3])) == [3, 0, 1]
    assert row(BL.whole(units, (2560, 1334), [4, 3])) == [3, 0, 4]


def test_three_players_all_stand_in_the_row_where_they_are_large_enough():
    units = booth([1, 2, 3])
    assert row(BL.whole(units, (2560, 1334))) == [3, 1, 0, 2]
    assert len(row(BL.whole(units, (1920, 974)))) == 3


def test_a_large_unit_fills_the_height_with_the_other_decks_beside_it():
    room = (2560, 1334)
    places = BL.large(booth([1, 2, 3]), room, 2)
    big = next(p for p in places if p.kind == "face")
    assert big.number == 2 and big.h == pytest.approx(room[1] - 2 * BL.MARGIN)
    assert [p.number for p in places if p.kind == "screen"] == [1, 3]

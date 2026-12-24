# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj400/vfd.py: the CDJ-400's VFD drawn from the panel frame -- the
bit table (decode), the small SVG reader, and the picture."""
import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (EMU, os.path.join(EMU, "app")):
    if path not in sys.path:
        sys.path.insert(0, path)

import svgart  # noqa: E402
from players.cdj400 import vfd as V  # noqa: E402


class FakeLink:
    def __init__(self, frame=None):
        self.frame = frame

    def latest_frame(self, now, page=1):
        return self.frame


def frame(**bytes_):
    f = bytearray(V.FRAME_LEN)
    for off, val in bytes_.items():
        f[int(off[1:])] = val
    return f


def art(rows):
    """The dots of a 7-line picture of '#' and '.', one-based (row, column)."""
    return frozenset((r, c) for r, line in enumerate(rows, 1) for c, ch in enumerate(line, 1) if ch == "#")


E_ROWS = ["#####", "#....", "#....", "####.", "#....", "#....", "#####"]
T_ROWS = ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."]


def test_the_E_glyph_lights_the_dots_of_an_E_in_its_cell():
    f = frame()
    f[0:6] = bytes.fromhex("1f420fe10700")
    state = V.decode(f)
    assert state["matrix-1"] == art(E_ROWS)
    assert all(not state[f"matrix-{n}"] for n in range(2, 13))
    # The second glyph of a group is at +6, the next group at +18.
    f[6:12] = bytes.fromhex("1f420fe10700")
    f[18:24] = bytes.fromhex("1f420fe10700")
    f[36:42] = bytes.fromhex("1f420fe10700")
    state = V.decode(f)
    assert [n for n in range(1, 13) if state[f"matrix-{n}"]] == [1, 2, 3, 5]


def test_a_glyph_is_stored_bottom_row_first():
    # The firmware's own T: a bar in the first row of the glyph is the bottom of the character.
    assert V.glyph_dots(int.from_bytes(bytes.fromhex("841042c807"), "little")) == art(T_ROWS)


def test_a_digit_byte_lights_its_segments():
    assert V.digit_segments(0x7F) == frozenset("abcdefg")
    assert V.digit_segments(0x12) == frozenset("bc")                  # the firmware's 1
    assert V.digit_segments(0x08) == frozenset("g")                   # '-'
    assert V.digit_segments(0) == frozenset()
    state = V.decode(frame(b12=0x7F, b68=0x12, b30=0x6B))
    assert state["track-3"] == frozenset("abcdefg")
    assert state["tempo-1"] == frozenset("bc")
    assert state["minutes-3"] == frozenset("abdeg")                   # 2
    assert not state["track-1"]


def test_every_digit_has_its_byte():
    for uid, off in V.DIGITS.items():
        f = frame()
        f[off] = 0x7F
        lit = [u for u, parts in V.decode(f).items() if u in V.DIGITS and parts]
        assert lit == [uid]


def test_bars_are_the_bits_of_a_little_endian_word():
    f = frame()
    f[84:88] = (0b101 | 1 << 31 | 1 << 8).to_bytes(4, "little")
    lit = {n for n in range(1, 33) if V.decode(f)[f"bar-{n}"]}
    assert lit == {32, 30, 24, 1}


def test_the_bars_fill_from_the_left_and_empty_from_the_left():
    # What the deck sends 0:48 into a 2:57 track: the elapsed time, then the remaining time.
    f = frame()
    f[84:88] = bytes.fromhex("000080ff")
    assert [n for n in range(1, 33) if V.decode(f)[f"bar-{n}"]] == list(range(1, 10))
    f[84:88] = bytes.fromhex("ffff7f00")
    assert [n for n in range(1, 33) if V.decode(f)[f"bar-{n}"]] == list(range(10, 33))


def test_half_of_the_bars_are_lit_by_two_bytes():
    f = frame()
    f[84:88] = b"\xff\xff\x00\x00"
    assert sum(1 for n in range(1, 33) if V.decode(f)[f"bar-{n}"]) == 16


def test_annunciators_follow_their_bits():
    cases = [("remain", 34, 0x40), ("auto-cue", 88, 0x40), ("master-tempo", 103, 0x08),
             ("range-6", 102, 0x02), ("range-10", 102, 0x04), ("range-16", 102, 0x08),
             ("wide", 102, 0x40), ("memory", 16, 0x80), ("separator-3", 103, 0x20),
             ("separator-4", 103, 0x10)]
    for uid, off, mask in cases:
        f = frame()
        f[off] = mask
        assert V.decode(f)[uid] == {"on"}, uid
        expected = [uid, "auto-cue-outline"] if uid == "auto-cue" else [uid]
        assert [u for u, p in V.decode(f).items() if p and u in V.FLAGS] == expected
    state = V.decode(frame(b103=0x80))
    assert state["tempo-leading-one"] == frozenset("bc")
    assert V.decode(frame(b103=0x02))["tempo-sign"] == {"minus"}
    assert V.decode(frame(b103=0x03))["tempo-sign"] == {"plus"}
    assert V.decode(frame(b103=0x00))["tempo-sign"] == frozenset()


def test_no_frame_is_everything_unlit_and_a_short_frame_is_padded():
    assert not any(V.decode(None).values())
    assert V.decode(b"\xff" * 20)["track-3"] == frozenset("abcdefg")
    assert not V.decode(b"\xff" * 20)["bpm-1"]


def test_the_skew_in_a_digit_transform_is_read_by_the_shared_svg_reader():
    m = svgart.parse_transform("translate(73 54) scale(1.06 1.28) skewX(-7)")
    x, y = svgart.apply(m, 0, 10)
    assert y == pytest.approx(54 + 12.8)
    assert x < 73                       # skewX(-7) leans the top to the right, so the bottom left


@pytest.fixture(scope="module")
def artwork():
    return V.Artwork()


def test_the_artwork_has_a_unit_for_everything_decode_names(artwork):
    assert artwork.size == (800, 320)
    assert set(V.decode(None)) == set(artwork.units)
    assert set(artwork.units["track-1"].parts) == set("abcdefg")
    assert len(artwork.units["matrix-1"].parts) == 35
    assert set(artwork.units["bar-1"].parts) == {"on"} and len(artwork.units["bar-1"].parts["on"]) == 3
    assert set(artwork.units["tempo-sign"].parts) == {"plus", "minus"}


def lit_at(img, vfd, uid, part=None):
    """True where the part's centre is its lit colour, False where its unlit one."""
    unit = vfd.art.units[uid]
    lit = svgart.parse_color(unit.lit)
    if any(vfd.art.svg.tag(n) == "text" for n in unit.nodes()):   # a letter's box is mostly gap: is any of it lit?
        x0, y0, x1, y1 = unit.box
        return any(sum((a - b) ** 2 for a, b in zip(img.getpixel((x, y)), lit)) < 900
                   for x in range(x0, x1) for y in range(y0, y1))
    x, y = vfd.part_center(uid, part)
    px = img.getpixel((round(x), round(y)))
    unlit = svgart.parse_color(V.UNLIT_OF.get(uid, V.UNLIT))
    d_lit = sum((a - b) ** 2 for a, b in zip(px, lit))
    d_unlit = sum((a - b) ** 2 for a, b in zip(px, unlit))
    return d_lit < d_unlit


def test_the_picture_follows_the_frame():
    vfd = V.Vfd400(FakeLink())
    f = frame(b12=0x7F, b34=0x40, b88=0x40, b103=0x08 | 0x20 | 0x03)
    f[0:6] = bytes.fromhex("1f420fe10700")
    f[84:88] = b"\x00\x00\x00\xf0"
    img = vfd.render(f)
    assert img.size == (800, 320)
    assert all(lit_at(img, vfd, "track-3", s) for s in "abcdefg")
    assert not any(lit_at(img, vfd, "track-2", s) for s in "abcdefg")
    assert lit_at(img, vfd, "matrix-1", (1, 1)) and not lit_at(img, vfd, "matrix-1", (2, 5))
    assert lit_at(img, vfd, "matrix-1", (4, 4)) and not lit_at(img, vfd, "matrix-1", (4, 5))
    assert lit_at(img, vfd, "bar-4") and not lit_at(img, vfd, "bar-5")
    assert lit_at(img, vfd, "master-tempo") and not lit_at(img, vfd, "wide")
    assert lit_at(img, vfd, "separator-3") and not lit_at(img, vfd, "separator-4")
    assert lit_at(img, vfd, "remain")
    assert lit_at(img, vfd, "tempo-sign", "plus") and not lit_at(img, vfd, "tempo-sign", "minus")
    assert img.getpixel((73, 154)) == svgart.parse_color("#a3b5b7")   # auto-cue-outline lit with A.CUE
    # The unlit parts are the artwork's dark colour, not black: the tube shows through.
    assert img.getpixel(tuple(round(v) for v in vfd.part_center("bpm-1", "a"))) == svgart.parse_color(V.UNLIT)


def test_a_changed_frame_repaints_only_what_changed_and_equals_a_full_repaint():
    link = FakeLink(bytes(V.FRAME_LEN))
    vfd = V.Vfd400(link)
    first = vfd.take_frame()
    assert first["face"].size == (800, 320)
    assert vfd.take_frame() is None                                    # nothing new
    f = frame(b12=0x7F, b13=0x12, b34=0x40)
    f[18:24] = bytes.fromhex("1f420fe10700")
    f[84:88] = b"\xff\xff\xff\x7f"
    link.frame = bytes(f)
    second = vfd.take_frame()["face"]
    assert vfd.take_frame() is None
    link.frame = bytes(V.FRAME_LEN)                                    # text cell and bars go dark again
    third = vfd.take_frame()["face"]
    assert third.tobytes() == first["face"].tobytes()
    assert second.tobytes() != third.tobytes()
    fresh = V.Vfd400(FakeLink(bytes(f)))
    assert fresh.take_frame()["face"].tobytes() == second.tobytes()


def test_a_stale_or_missing_frame_draws_everything_unlit():
    link = FakeLink(bytes([0xFF]) * V.FRAME_LEN)
    vfd = V.Vfd400(link)
    lit = vfd.take_frame()["face"]
    link.frame = None                                                  # PanelLink.latest_frame: older than STALE_S
    dark = vfd.take_frame()["face"]
    assert lit.tobytes() != dark.tobytes()
    assert dark.tobytes() == V.Vfd400(FakeLink(None)).take_frame()["face"].tobytes()
    # The static labels stay: the units and the %.
    assert lit_static_label(dark)


def lit_static_label(img):
    # "TEMPO" near (583, 65) is the light group colour, not the dark tube.
    return max(img.getpixel((x, 62))[0] for x in range(560, 606)) > 150


def test_the_screen_takes_the_size_the_face_gives_it():
    vfd = V.Vfd400(FakeLink(bytes(V.FRAME_LEN)))
    vfd.set_views({"face": (378, 151)})
    shown = vfd.take_frame()["face"]
    assert shown.size == (378, 151)
    assert vfd.take_frame() is None
    vfd.set_views({"face": (378, 151)})
    assert vfd.take_frame() is None
    vfd.set_views({"face": (200, 80)})
    assert vfd.take_frame()["face"].size == (200, 80)
    assert vfd.connected and vfd.trouble(0) is None
    vfd.pointer(1, 2, True)
    vfd.key(65, True)

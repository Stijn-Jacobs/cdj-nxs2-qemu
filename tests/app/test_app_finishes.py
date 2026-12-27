# SPDX-License-Identifier: GPL-2.0-or-later
"""The finishes a console face names by word (app/finish_art.py)."""

import os
import sys

import pytest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import club_art  # noqa: E402
import face as FACE  # noqa: E402
import finish_art  # noqa: E402
import keys as K  # noqa: E402
from PIL import Image, ImageStat  # noqa: E402
from painter import PLAIN, TRACKING, Painter, text_width  # noqa: E402
from console_art import make_console_art  # noqa: E402

SCALE = 0.5


@pytest.fixture(scope="module")
def art():
    return make_console_art(SCALE, FACE.load("opusquad"), {})


def grey(img, x, y):
    return sum(img.convert("RGB").getpixel((x, y))) / 3


@pytest.mark.parametrize("kind", ["bordered", "well", "halo", "cue_line", "lamp_ring", "lamp_dish", "lamp_cap"])
def test_a_key_with_a_light_is_brighter_lit(art, kind):
    round_key = kind in ("halo", "lamp_ring", "lamp_dish", "lamp_cap")
    key = K.Key("k", kind, None, box=None if round_key else (10, 10, 60, 40), circle=(35, 25, 20) if round_key else None,
                label="A", color=K.WHITE)

    def total(lit):
        p = Painter((0, 0, 70, 50), SCALE, PLAIN)
        getattr(art, "_k_" + kind)(p, key, lit, False)
        return ImageStat.Stat(p.finish().convert("L")).sum[0]
    assert total(True) > total(False) * 1.02


@pytest.mark.parametrize("kind", finish_art.Finishes.CAPS)
def test_a_knob_turns_its_pointer(art, kind):
    left, right = (art._cap_sprite(20, a, kind) for a in (3.1416, 0.0))
    w, h = left.size
    at = round(20 * 0.54 * SCALE)
    assert grey(left, w // 2 - at, h // 2) > grey(right, w // 2 - at, h // 2) + 60


# The lobed one is metal all over, its line no brighter than the rest.
@pytest.mark.parametrize("kind", [k for k in club_art.ClubParts.CLUB_KNOBS if k != club_art.LOBED])
def test_a_club_mixers_knob_turns_its_pointer(art, kind):
    left, right = (art._club_knob(20, a, kind) for a in (3.1416, 0.0))
    w, h = left.size
    at = round(20 * 0.54 * SCALE)
    assert grey(left, w // 2 - at, h // 2) > grey(right, w // 2 - at, h // 2) + 25


def test_a_meters_segment_can_be_two_bars(art):
    meter = FACE.Meter((0, 0, 4, 60), 3, bars=2)
    for segment, bars in ((s, art._bars(meter, s)) for s, _ in art._segments(meter)):
        assert len(bars) == 2 and bars[0][3] < bars[1][1]
        assert (bars[0][1], bars[1][3]) == pytest.approx((segment[1], segment[3]))


def test_a_round_ended_meters_segments_have_no_corners():
    art = make_console_art(4, FACE.load("opusquad"), {})
    square, round_ended = (FACE.Meter((0, 0, 6, 60), 3, round=r) for r in (False, True))
    x0, y0, _, _ = next(iter(art._segments(square)))[0]

    def corner(meter):
        art._sprites.clear()
        img, (left, top) = art.meter_sprite(meter, frozenset(range(3)))
        return img.getpixel((round(x0 * art.scale - left) + 2, round(y0 * art.scale - top) + 2))[3]
    assert corner(square) > 200 and corner(round_ended) == 0


@pytest.mark.parametrize("kind", ["slide_lever", "slide_sunk"])
def test_a_slide_switch_moves_its_bright_part_with_its_stop(art, kind):
    def middle(stop):
        p = Painter((-20, -4, 90, 40), SCALE)
        getattr(art, "_k_" + kind)(p, K.Key("k", kind, None, box=(0, 0, 70, 36), thumb=(stop, 3)), False, False)
        img = p.finish().convert("L")
        row = [img.getpixel((x, img.height // 2)) for x in range(img.width)]
        return row.index(max(row))
    assert middle(0) < middle(1) < middle(2)


@pytest.mark.parametrize("wide", [12, 40])
def test_fitted_print_keeps_its_height(art, wide):
    def ink(draw):
        p = Painter((-60, -20, 60, 20), 2)
        draw(p)
        return p.finish().getchannel("A").point(lambda v: 255 if v > 120 else 0).getbbox()
    plain = ink(lambda p: p.text(0, 0, "LEVEL", 12, (255, 255, 255)))
    fitted = ink(lambda p: art._fitted(p, 0, 0, "LEVEL", 12, wide, (255, 255, 255), False))
    assert abs((fitted[3] - fitted[1]) - (plain[3] - plain[1])) <= 2
    assert fitted[2] - fitted[0] == pytest.approx(wide * 2, abs=6)


@pytest.mark.parametrize("scale", [0.4, 0.5, 0.73, 1.0, 1.37, 2.0])
@pytest.mark.parametrize("model", ["opusquad", "omnisduo"])
def test_a_knob_at_its_centre_points_straight_up(model, scale):
    face = FACE.load(model)
    art = make_console_art(scale, face, {})
    for c in {(c.at[2], c.kind): c for c in face.controls + face.parts if c.shape == FACE.Shape.KNOB}.values():
        img = art._cap_sprite(c.at[2], art._knob_angle(0.5, c.sweep), c.kind)
        img = Image.alpha_composite(Image.new("RGBA", img.size, (0, 0, 0, 255)), img)
        # Its pointer is the brightest there is, the copper is not in blue.
        blue = img.getchannel("B")
        bright = blue.point(lambda v, least=blue.getextrema()[1] * 0.85: 255 if v > least else 0)
        rows = [bright.crop((0, y, img.width, y + 1)).getbbox() for y in range(img.height)]
        middles = [row[0] + row[2] for row in rows if row]
        # In half pixels: a highlight can lie against the line.
        assert max(middles) - min(middles) <= 1 and abs(middles[0] - img.width) <= 1, (c.name, c.kind)


def test_a_face_in_the_plain_cut_has_no_letter_spacing():
    word = "TEMPO"
    assert text_width(word, 20) - text_width(word, 20, narrow=PLAIN) == pytest.approx(TRACKING * 20 * 4)


@pytest.mark.parametrize("model", ["opusquad", "omnisduo"])
def test_the_screen_glass_is_plain_black(model):
    face = FACE.load(model)
    p = Painter((0, 0, *face.size), 0.25)
    make_console_art(0.25, face, {})._bare_glass(p)
    x0, y0, x1, y1 = (round(v * 0.25) for v in face.screen)
    img = p.finish().convert("RGB").crop((x0 + 2, y0 + 2, x1 - 2, y1 - 2))
    assert max(high for _, high in img.getextrema()) <= 4


@pytest.fixture
def opus_view(tmp_path, monkeypatch):
    pytest.importorskip("pygame")
    import virtual_deck as V
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    app = V.App(V.parse_args(["--model", "opusquad", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                              "--hidden"]))
    view = app.decks[0]

    def show(deck, block):
        view.link._feed(f"{view.tag}{deck} state pnl {bytes(block).hex()}")
        view.tick(0)
    view.show = show
    yield view
    app.close()


def test_every_light_of_the_opusquads_decks_is_drawn_from_its_lamp_block(opus_view):
    view = opus_view
    dark = set(view.layers)
    view.show(1, bytes(0x42))
    assert set(view.layers) == dark
    view.show(1, bytes([0xFF] * 0x42))
    # The sections' own lights, and nothing of the right one.
    assert {n for n in set(view.layers) - dark} == {
        *(f"{key} 1" for key in ("quantize", "loop_in", "loop_out", "slip_reverse", "cue", "play_pause", "jog_mode",
                                 "sync", "master", "key_sync", "master_tempo", "tempo_reset", "deck_select",
                                 "deck_select_3_4", "load_1", *(f"pad_{i}" for i in range(1, 9)))),
        *(f"jog 1 row {i}" for i in range(4)), "jog 1 light ring"}
    view.show(1, bytes(0x42))
    assert set(view.layers) == dark


def test_the_opusquads_mixer_lights_are_drawn_from_the_mixer_mcus_page(opus_view):
    view = opus_view
    dark = set(view.layers)
    view.show("mix", bytes(8) + bytes([2] * 13) + bytes(7) + bytes([0xFE, 0x2E] * 6))
    names = ("ch1_cue", "ch2_cue", "ch3_cue", "ch4_cue", "beat_fx_on", "color_fx_space", "color_fx_dub_echo",
             "color_fx_crush", "color_fx_sweep", "color_fx_noise", "color_fx_filter")
    assert set(view.layers) - dark == {*(name + " 1" for name in names), "led 0", *("meter %d" % i for i in range(6))}
    assert [view.meter_seg[i] for i in range(6)] == [tuple(range(11))] * 6
    # Channel 1's level at two segments and its peak at the top.
    view.show("mix", bytes(0x1C) + bytes([0x02, 0x28]) + bytes(10))
    assert set(view.layers) - dark == {"meter 1"} and view.meter_seg[1] == (0, 1, 10)
    view.show("mix", bytes(0x28))
    assert set(view.layers) == dark


def test_the_opusquads_jog_lights_move_with_the_playback_position(opus_view):
    view, block = opus_view, bytearray(0x42)

    def bright(position):
        block[0x16] = position
        view.show(1, block)
        surf, (x, y) = view.layers["jog 1 row 0"]
        cx, cy, r = next(c for c in view.face.controls if c.name == "jog 1").at
        at = {}
        for name, dx, dy in (("top", 0.0436, -1), ("right", 1, 0.0436), ("foot", 0.0436, 1)):
            px = [round((v + d * r * 0.243) * view.px) for v, d in ((cx, dx), (cy, dy))]
            near = [surf.get_at((px[0] - x + i, px[1] - y + j)) for i in range(-2, 3) for j in range(-2, 3)]
            at[name] = max(c.a for c in near) > 200
        return [name for name in at if at[name]]
    assert bright(1) == ["top"]
    assert bright(10) == ["right"]
    assert bright(19) == ["foot"]
    assert bright(0xFF) == ["top", "right", "foot"]
    block[0x16] = 0
    view.show(1, block)
    assert "jog 1 row 0" not in view.layers


def test_the_opusquads_unlit_hub_has_thirty_six_pairs_and_a_mark_for_each():
    jog = next(c for c in FACE.load("opusquad").controls if c.shape == FACE.Shape.JOG)
    assert [row[0] for row in jog.hub_rows] == [72, 36, 8, 1]

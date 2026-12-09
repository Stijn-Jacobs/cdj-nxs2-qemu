"""The on-jog display's picture: the relay lines that carry it and the
face's window it is drawn in."""

import base64
import io
import math
import os
import sys

import pytest

Image = pytest.importorskip("PIL.Image")

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(EMU, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import face as FACE  # noqa: E402
from relay_link import RelayLink  # noqa: E402


def jpeg(colour):
    out = io.BytesIO()
    Image.new("RGB", (240, 240), colour).save(out, "JPEG")
    return out.getvalue()


def lines(tag, seq, data, part_len=1000):
    b64 = base64.b64encode(data).decode()
    parts = [b64[i:i + part_len] for i in range(0, len(b64), part_len)]
    return [f"{tag} jog jpeg {seq} {i} {len(parts)} {p}" for i, p in enumerate(parts)]


def test_a_picture_in_parts_is_whole_only_after_its_last_part():
    link = RelayLink("127.0.0.1", 0)
    pic = jpeg((200, 40, 160))
    parts = lines("az1", 7, pic)
    assert len(parts) > 1
    for line in parts[:-1]:
        link._feed(line)
    assert link.state("az1").jog is None
    link._feed(parts[-1])
    fmt, data, seq = link.state("az1").jog
    assert (fmt, data, seq) == ("jpeg", pic, 7)
    assert Image.open(io.BytesIO(data)).getpixel((120, 120))[0] > 150


def test_a_lost_part_drops_that_picture_and_keeps_the_last():
    link = RelayLink("127.0.0.1", 0)
    first = jpeg((10, 200, 10))
    for line in lines("az2", 1, first):
        link._feed(line)
    second = lines("az2", 2, jpeg((10, 10, 200)))
    for line in second[:1] + second[2:]:
        link._feed(line)
    assert link.state("az2").jog[2] == 1


def test_the_rx3_jog_window_is_square_and_carries_three_labels():
    face = FACE.load("xdjrx3")
    jogs = [c for c in face.controls if c.action == "jog"]
    assert [c.screen for c in jogs] == [("square", 0.42, ("MODE", "VINYL", "BEAT SYNC"))] * 2
    az = [c for c in FACE.load("xdjaz").controls if c.action == "jog"]
    assert all(c.screen == ("round", 0.0, None) and c.picture == "art" for c in az)


def art(model):
    import controls as C
    from face_art import ConsoleArt

    face = FACE.load(model)
    return face, ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})


@pytest.mark.parametrize("model", ["cdj3000x", "xdjaz", "xdjrx3"])
def test_a_jog_display_at_rest_is_dark_glass(model):
    # Until the deck is up the face shows the display off, as the unit does,
    # not its own drawing of a lit one.
    face, a = art(model)
    jog = next(c for c in face.controls if c.action == "jog")
    platter, _ = a.platter_sprite(jog, 0)
    w, h = platter.size
    assert all(max(platter.getpixel((w // 2 + dx, h // 2 + dy))[:3]) < 20
               for dx in (-6, 0, 6) for dy in (-6, 0, 6))


def test_the_players_panel_picture_lies_over_the_printed_labels():
    face, a = art("cdj3000x")
    jog = next(c for c in face.controls if c.action == "jog")
    green = Image.new("RGB", (320, 240), (0, 200, 0))
    img, _ = a.jog_display_sprite(jog, 0.0, frozenset({"slip", "master"}), green)
    # SLIP and MASTER sit inside the picture's corners: it covers them.
    _, _, radius, _ = a._screen_box(jog)
    for deg in (132, 312):
        rad = math.radians(deg - 90)
        x = img.width / 2 + radius * 0.86 * math.cos(rad) * 0.5
        y = img.height / 2 + radius * 0.86 * math.sin(rad) * 0.5
        assert img.getpixel((round(x), round(y)))[:3] == (0, 200, 0)

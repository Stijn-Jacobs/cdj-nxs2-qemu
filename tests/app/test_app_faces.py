# SPDX-License-Identifier: GPL-2.0-or-later
"""app/ faces for the older players: the face file against the board's key
table, and the window drawn off screen with the mouse driven by posted events."""
import dataclasses
import json
import math
import os
import re
import time
import types

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import face as FACE, virtual_deck as V  # noqa: E402
from app.face_art import make_face_art  # noqa: E402
from PIL import Image  # noqa: E402


def board_keys(source, table):
    """{key name: (report byte, bit)} from a CdjGuiKey table in a board's source."""
    with open(os.path.join(EMU, "hw", "dj", "boards", *source.split("/")), encoding="utf-8") as f:
        text = f.read()
    body = text[text.index("%s[] = {" % table):]
    body = body[:body.index("};")]
    return {name: (int(off, 16), int(mask, 16)) for off, mask, name in
            re.findall(r'Q_KEY_CODE_\w+,\s*(0x\w+),\s*(0x\w+),\s*"([^"]+)"', body)}


SH7724_KEYS = ("xdj1000/board.c", "sh7724_deck_keys")

# The model's key table, and the entries in it that the player has no key for.
KEY_TABLES = {
    "cdj2000nxs": ("cdj2000/display_bf531.c", "cdj_bf531_nxs_keys", set()),
    "cdj2000": ("cdj2000/display_bf531.c", "cdj_bf531_keys", set()),
    "xdj1000": (*SH7724_KEYS, {"USB"}),
    "xdj1000mk2": (*SH7724_KEYS, {"USB"}),
    "xdj700": (*SH7724_KEYS, {"USB"}),
    "cdj900nxs": (*SH7724_KEYS, set()),
    "cdj900": ("cdj900/display_m16c.c", "cdj900_keys", set()),
}


@pytest.mark.parametrize("model", sorted(KEY_TABLES))
def test_wired_keys_are_the_boards_key_table(model):
    source, table_name, absent = KEY_TABLES[model]
    face = FACE.load(model)
    table = board_keys(source, table_name)
    wired = {k.name: (k.off, k.mask) for k in face.keys if k.wired}
    assert wired and set(table) - set(wired) == absent, "a key in the board's table is missing from the face"
    assert {n: wired[n] for n in table if n in wired} == {n: table[n] for n in table if n in wired}


@pytest.mark.parametrize("model", ["cdj2000nxs", "cdj2000"])
def test_no_two_controls_share_a_report_bit(model):
    bits = [(k.off, k.mask) for k in FACE.load(model).keys if k.wired]
    assert len(bits) == len(set(bits))


# The controls that are no key: the two pots are bytes of the report, and JOG
# ADJUST is mechanical, with nothing in the report.
UNKEYED = {"TOUCH/BRAKE": 0x02, "RELEASE/START": 0x03, "JOG ADJUST": None}
LATCHED = {"cdj2000nxs": {"DIRECTION"}, "cdj2000": {"DIRECTION", "UNLOCK/LOCK"}}


@pytest.mark.parametrize("model", ["cdj2000nxs", "cdj2000"])
def test_the_knobs_carry_no_report_bit(model):
    face = FACE.load(model)
    assert {k.name: k.level for k in face.keys if not k.wired} == UNKEYED
    assert all(k.mask is None for k in face.keys if not k.wired)
    assert {k.name for k in face.keys if k.latch} == LATCHED[model]


def test_each_player_wires_its_own_bits():
    nxs, older = FACE.load("cdj2000nxs"), FACE.load("cdj2000")
    assert {"SYNC", "MASTER", "QUANTIZE", "SLIP", "LOOP MODE", "PC"} <= {k.name for k in nxs.keys if k.wired}
    assert not any(k.name in ("SYNC", "MASTER", "QUANTIZE", "SLIP", "LOOP MODE", "PC") for k in older.keys)
    assert (nxs.key_named("SLIP").off, nxs.key_named("SLIP").mask) == (0x11, 0x08)
    assert (older.key_named("MASTER TEMPO").off, older.key_named("MASTER TEMPO").mask) == (0x13, 0x40)


def test_the_cdj900nxs_top_row_and_select_knob_send_what_the_cdj2000nxs_ones_do():
    # The same four keys over the screen, at the CDJ-2000NXS's places (INFO and
    # MENU print LINK INFO and UTILITY above them), and the same knob byte.
    nxs, older = FACE.load("cdj900nxs"), FACE.load("cdj2000nxs")
    for name in ("BROWSE", "TAG LIST", "INFO", "MENU"):
        a, b = nxs.key_named(name), older.key_named(name)
        assert (a.off, a.mask) == (b.off, b.mask)
        assert abs(a.rect[0] - b.rect[0]) < 3 * FACE.UNITS_PER_MM
    assert nxs.turn_datagram(1) == older.turn_datagram(1) == "0x0e:1:0:rot"


def test_every_face_file_loads_with_its_controls_inside_it():
    for name in FACE.available():
        face = FACE.load(name)
        w, h = face.size
        for k in face.keys:
            x0, y0, x1, y1 = (k.circle[0] - k.circle[2], k.circle[1] - k.circle[2],
                              k.circle[0] + k.circle[2], k.circle[1] + k.circle[2]) if k.circle else k.rect
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, (name, k.name)


def make_app(model):
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--panel-port", "1", "--vnc-base", "1", "--hidden"]))
    deck = a.decks[0]
    deck.sent = []
    deck.link.send = lambda tag, dg: deck.sent.append(dg)
    return a


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = make_app("cdj2000nxs")
    yield a
    a.close()


@pytest.fixture
def dark_app(tmp_path, monkeypatch):
    """A deck whose tempo slider has no measured word yet."""
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    load = FACE.load
    monkeypatch.setattr(FACE, "load", lambda name: dataclasses.replace(load(name), slider_off=None))
    a = make_app("cdj900")
    yield a
    a.close()


def post(app, kind, **kw):
    kw.setdefault("window", app.window)
    app._event(pygame.event.Event(kind, **kw))


def at(app, x, y):
    s = app.decks[0].scale
    return app._left() + x * s, y * s


def test_the_older_deck_gets_its_own_face_and_title(app):
    assert app.window.title == "CDJ-2000NXS Virtual Deck"
    assert (app.face_w, app.face_h) == FACE.load("cdj2000nxs").size
    assert app.mode == "face"
    assert app.snapshot().size[0] > 100


def test_a_click_holds_and_releases_the_keys_report_bit(app):
    face = app.decks[0].face
    key = face.key_named("PLAY/PAUSE")
    pos = at(app, key.circle[0], key.circle[1])
    post(app, pygame.MOUSEBUTTONDOWN, pos=pos, button=1)
    post(app, pygame.MOUSEBUTTONUP, pos=pos, button=1)
    assert app.decks[0].sent == ["0x10:1:0:hold", "0x10:1:0:rel"]


def test_a_newly_wired_key_holds_its_firmware_bit(app):
    key = app.decks[0].face.key_named("SYNC")
    pos = at(app, key.circle[0], key.circle[1])
    post(app, pygame.MOUSEBUTTONDOWN, pos=pos, button=1)
    post(app, pygame.MOUSEBUTTONUP, pos=pos, button=1)
    assert app.decks[0].sent == ["0x15:2:0:hold", "0x15:2:0:rel"]


def test_the_direction_lever_stays_where_it_is_put(app):
    deck = app.decks[0]
    key = deck.face.key_named("DIRECTION")
    x0, y0, x1, y1 = key.rect
    pos = at(app, (x0 + x1) / 2, (y0 + y1) / 2)
    for _ in range(2):
        post(app, pygame.MOUSEBUTTONDOWN, pos=pos, button=1)
        post(app, pygame.MOUSEBUTTONUP, pos=pos, button=1)
    assert deck.sent == ["0x0f:2:0:hold", "0x0f:2:0:rel"]
    assert deck.latched == set()


def test_a_dark_key_sends_nothing(app):
    key = app.decks[0].face.key_named("JOG ADJUST")
    pos = at(app, key.circle[0], key.circle[1])
    post(app, pygame.MOUSEBUTTONDOWN, pos=pos, button=1)
    post(app, pygame.MOUSEBUTTONUP, pos=pos, button=1)
    assert app.decks[0].sent == []


def test_the_wheel_turns_the_selector_down_the_list(app):
    cx, cy = app.decks[0].face.rotary
    app.mouse = at(app, cx, cy)
    post(app, pygame.MOUSEWHEEL, x=0, y=-1, flipped=False)
    assert app.decks[0].sent == ["0x0e:1:0:rot"]


def test_the_nxs2_keeps_its_own_face():
    a = V.parse_args(["--decks", "1"])
    assert a.model == "cdj2000nxs2"


def test_cdj2000nxs_face_is_the_specified_chassis_in_millimetres():
    face = FACE.load("cdj2000nxs")
    assert face.size == pytest.approx((320 * FACE.UNITS_PER_MM, 405.7 * FACE.UNITS_PER_MM))


def test_the_face_body_is_drawn_at_the_chassis_size_with_printed_labels(app):
    deck = app.decks[0]
    assert deck.body.get_size() == deck.surf.get_size() == tuple(round(v * deck.px) for v in deck.face.size)
    assert deck.face.printed and deck.face.slots


def test_a_pressed_key_is_drawn_down_and_restored_on_release(app):
    deck = app.decks[0]
    key = deck.face.key_named("PLAY/PAUSE")
    x, y, r = key.circle
    px = (round(x * deck.px), round(y * deck.px))
    rest = deck.surf.get_at(px)
    deck.down((x * deck.scale, y * deck.scale))
    deck.compose()
    deck.up((x * deck.scale, y * deck.scale))
    deck.compose()
    assert deck.surf.get_at(px) == rest


def test_every_deck_with_a_face_names_it_in_its_profile():
    from launcher import model
    for mid in FACE.available():
        assert model.load(mid).app_face == mid


def drag_jog(deck, radius_share):
    cx, cy, r = deck.face.jog
    deck.down(((cx + r * radius_share) * deck.scale, cy * deck.scale))
    deck.drag(((cx + r * radius_share * 0.9) * deck.scale, (cy + r * radius_share * 0.43) * deck.scale))
    deck.up((0, 0))
    until = time.monotonic() + 5        # the platter follows the hand a moment later
    while (deck.jog.moves or deck.jog.touched) and time.monotonic() < until:
        time.sleep(0.01)


def test_dragging_the_platter_sends_the_counter_with_a_touch(app):
    deck = app.decks[0]
    drag_jog(deck, 0.2)
    assert deck.jog.angle != 0
    assert any(dg.startswith("0x08:") for dg in deck.sent)
    assert any(dg.startswith("0x0a:") for dg in deck.sent)
    assert "0x0f:32:0:hold" in deck.sent and "0x0f:32:0:rel" in deck.sent


def test_dragging_the_ring_bends_without_a_touch(app):
    deck = app.decks[0]
    drag_jog(deck, 0.95)
    assert any(dg.startswith("0x08:") for dg in deck.sent)
    assert "0x0f:32:0:hold" not in deck.sent


def test_dragging_the_slider_sends_the_position_word_after_the_centre(app):
    deck = app.decks[0]
    x, top, bottom = deck.face.slider[:3]
    deck.down((x * deck.scale, bottom * deck.scale))
    deck.up((0, 0))
    assert deck.sent == ["0x06:128:0:lvl", "0x07:0:0:lvl", "0x04:255:0:lvl", "0x05:255:0:lvl"]
    deck.sent.clear()
    deck.down((x * deck.scale, (top + bottom) / 2 * deck.scale))
    deck.up((0, 0))
    assert deck.sent == ["0x04:128:0:lvl", "0x05:0:0:lvl"]


def test_the_slider_of_a_player_without_a_measured_word_does_not_move(dark_app):
    deck = dark_app.decks[0]
    x, top, bottom = deck.face.slider[:3]
    deck.down((x * deck.scale, bottom * deck.scale))
    deck.up((0, 0))
    assert deck.sent == []


def test_the_jog_and_slider_are_wired_where_they_were_measured():
    measured = {"cdj350", "cdj400", "cdj850", "cdj2000nxs", "cdj2000", "xdj1000", "xdj1000mk2", "xdj700",
                "cdj900", "cdj900nxs"}
    assert measured <= {m for m in FACE.available() if FACE.load(m).jog_counter}
    assert {m for m in FACE.available() if FACE.load(m).slider_off is not None} == measured


def test_cdj350_face_uses_its_own_report_bytes():
    app = make_app("cdj350")
    try:
        deck = app.decks[0]
        for name, off, mask in (
            ("USB", "0x16", 1), ("TRACK +", "0x13", 4),
            ("PLAYLIST", "0x15", 4), ("BPM LOCK", "0x12", 1),
        ):
            key = deck.face.key_named(name)
            x0, y0, x1, y1 = key.rect or (
                key.circle[0] - key.circle[2], key.circle[1] - key.circle[2],
                key.circle[0] + key.circle[2], key.circle[1] + key.circle[2],
            )
            pos = ((x0 + x1) * deck.scale / 2, (y0 + y1) * deck.scale / 2)
            deck.down(pos)
            deck.up(pos)
            assert deck.sent[-2:] == [f"{off}:{mask}:0:hold", f"{off}:{mask}:0:rel"]
    finally:
        app.close()


def test_cdj350_face_lamps_follow_page_four():
    app = make_app("cdj350")
    try:
        deck = app.decks[0]
        # Each lamp has its own bit, including the shared beat loop lens.
        for off, mask, name in (
            (9, 0x02, "USB STOP"), (9, 0x04, "COMPUTER"),
            (9, 0x08, "CUE"), (9, 0x10, "PLAY/PAUSE"),
            (9, 0x20, "LOOP IN"), (9, 0x40, "LOOP OUT"), (9, 0x80, "USB"),
            (10, 0x01, "RELOOP / EXIT"), (10, 0x02, "DISC"),
            (10, 0x08, "BEAT LOOP"), (10, 0x10, "MASTER TEMPO"),
            (10, 0x20, "VINYL MODE"), (10, 0x40, "DISC EJECT"),
        ):
            frame = bytearray(16)
            frame[0] = 0x42
            frame[off] = mask
            deck.link.pages[1] = bytes(frame), time.monotonic()
            deck.tick(time.monotonic())
            assert deck.lit == {name, "POWER"}

        frame, seen = deck.link.pages[1]
        deck.link.pages[1] = frame, seen - 10
        deck.tick(time.monotonic())
        assert not deck.lit
    finally:
        app.close()


@pytest.fixture
def cdj850_app():
    a = make_app("cdj850")
    try:
        yield a
    finally:
        a.close()


def test_cdj850_jog_tracks_touch_on_the_top_plate_only(cdj850_app):
    deck = cdj850_app.decks[0]
    drag_jog(deck, 0.75)
    assert "0x0d:32:0:hold" in deck.sent
    assert "0x0d:32:0:rel" in deck.sent
    deck.sent.clear()
    drag_jog(deck, 0.95)
    assert "0x0d:32:0:hold" not in deck.sent


def test_cdj850_vinyl_knob_turns_and_sends_its_analog_level(cdj850_app):
    deck = cdj850_app.decks[0]
    knob = deck.level_keys[0]
    x, y, _ = knob.circle
    at_knob = (x * deck.scale, y * deck.scale)
    before = pygame.image.tobytes(deck.level_layers[knob.name][0], "RGBA")
    deck.hover(at_knob)
    assert "Vinyl speed adjust" in cdj850_app.hover_text
    deck.down(at_knob)
    deck.drag((at_knob[0], -100))
    deck.up((at_knob[0], -100))
    assert deck.sent == ["0x18:255:0:lvl"]
    assert pygame.image.tobytes(deck.level_layers[knob.name][0], "RGBA") != before
    deck.wheel(at_knob, -1)
    assert deck.sent[-1] == "0x18:247:0:lvl"
    deck.rescale(deck.scale, deck.ratio)
    assert deck.levels[knob.name] == 247


def test_cdj2000nxs_vinyl_knobs_each_send_their_own_byte(app):
    deck = app.decks[0]
    for name, off in (("TOUCH/BRAKE", 0x02), ("RELEASE/START", 0x03)):
        x, y, _ = deck.face.key_named(name).circle
        deck.wheel((x * deck.scale, y * deck.scale), 1)
        assert deck.sent[-1] == "0x%02x:136:0:lvl" % off      # drawn at twelve o'clock until it is turned
    assert deck.levels == {"TOUCH/BRAKE": 136, "RELEASE/START": 136}


def test_cdj2000nxs_needle_strip_jumps_with_a_touch(app):
    deck = app.decks[0]
    x0, y0, x1, y1 = deck.face.needle
    y = (y0 + y1) / 2 * deck.scale
    deck.down((x1 * deck.scale, y))
    deck.drag(((x0 + x1) / 2 * deck.scale, y))
    deck.up(((x0 + x1) / 2 * deck.scale, y))
    assert deck.sent == ["0x0c:1:0:lvl", "0x0d:141:0:lvl", "0x0c:128:0:hold",
                         "0x0c:0:0:lvl", "0x0d:198:0:lvl", "0x0c:128:0:rel"]


def test_cdj850_jog_display_uses_panel_state_without_a_lcd_frame(cdj850_app):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    now = time.monotonic()
    # MAIN page 1 captures after LOOP IN and after PLAY brakes to a stop.
    deck.link.pages[1] = bytes.fromhex("010f581901001c420080000000000061"), now
    deck.tick(now)
    active = deck.jog_display
    assert active.position == 24 and active.cue == 14
    assert active.vinyl and active.audio_memory and not active.touch
    before = pygame.image.tobytes(deck.jog_display_layer[0], "RGBA")

    deck.link.pages[1] = bytes.fromhex("010f784001001a2a008000000000008e"), now
    deck.tick(now)
    assert deck.jog_display.position == 63 and deck.jog_display.touch
    assert pygame.image.tobytes(deck.jog_display_layer[0], "RGBA") != before
    layer = deck.jog_display_layer
    deck.tick(now + 1)
    assert deck.jog_display_layer is layer

    # Firmware turns the memory ring off briefly while buffering the track.
    deck.link.pages[1] = bytes.fromhex("0100180101001f0000800000000000ba"), now
    deck.tick(now + 1)
    assert deck.jog_display.position == 0 and not deck.jog_display.audio_memory
    assert deck.jog_display.vinyl
    deck.link.pages[1] = bytes.fromhex("01004027010015250080000000000024"), now
    deck.tick(now + 1)
    assert deck.jog_display.audio_memory and not deck.jog_display.vinyl
    deck.tick(now + 4)
    assert deck.jog_display_layer is None


# Where each older player's MAIN puts the jog display's three bytes in its panel frame.
JOG_DISPLAY_AT = {"cdj2000": 6, "cdj900": 6, "cdj2000nxs": 7, "cdj900nxs": 7, "xdj1000": 7, "xdj1000mk2": 7}


@pytest.mark.parametrize("model", sorted(JOG_DISPLAY_AT))
def test_jog_display_lights_from_mains_panel_frame(model):
    app = make_app(model)
    try:
        deck = app.decks[0]
        deck.screen.take_frame = lambda: None
        at = JOG_DISPLAY_AT[model]
        now = time.monotonic()
        frame = bytearray(32)
        # Captured on the MK2: the cue set at position 119, VINYL, the platter touched.
        frame[at:at + 3] = bytes((0x4b, 0x78, 0x19))
        deck.link.pages[1] = bytes(frame), now
        deck.tick(now)
        shown = deck.jog_display
        assert (shown.position, shown.cue) == (24, 74)
        assert shown.vinyl and shown.touch and shown.audio_memory
        lit = pygame.image.tobytes(deck.jog_display_layer[0], "RGBA")

        frame[at:at + 3] = bytes((0x4b, 0x40, 0x1a))
        deck.link.pages[1] = bytes(frame), now
        deck.tick(now)
        assert deck.jog_display.position == 25 and not deck.jog_display.vinyl
        assert pygame.image.tobytes(deck.jog_display_layer[0], "RGBA") != lit
        deck.tick(now + 4)
        assert deck.jog_display_layer is None
    finally:
        app.close()


@pytest.mark.parametrize("model, at", [("cdj2000", 0x02), ("cdj2000nxs", 0x03)])
def test_the_vinyl_and_cdj_badges_beside_jog_mode_are_its_lamps(model, at):
    app = make_app(model)
    try:
        deck = app.decks[0]
        deck.screen.take_frame = lambda: None
        lamps = {text: lamp for _, _, text, _, lamp in deck.face.badges if text in ("VINYL", "CDJ")}
        assert set(lamps) == {"VINYL", "CDJ"} and {off for off, _ in lamps.values()} == {at}
        assert not deck.face.key_named("JOG MODE").lamp
        frame = bytearray(40)
        frame[at] = lamps["VINYL"][1]
        deck.link.pages[1] = bytes(frame), time.monotonic()
        deck.tick(time.monotonic())
        assert set(deck.badge_layers) == {"VINYL"}
        frame[at] = lamps["CDJ"][1]
        deck.link.pages[1] = bytes(frame), time.monotonic()
        deck.tick(time.monotonic())
        assert set(deck.badge_layers) == {"CDJ"}
        assert deck.compose()
    finally:
        app.close()


def test_a_player_without_a_jog_display_draws_none():
    face = FACE.load("xdj700")
    assert not face.jog_display
    img, _ = make_face_art(1.0, face, "DECK 1").centre_sprite(True)
    shown = Image.new("RGB", img.size)
    shown.paste(img, mask=img.getchannel("A"))
    # A plain grey top: no lit ticks, no blue centre.
    assert max(hi for _, hi in shown.getextrema()) < 90


def test_cdj850_mode_lamps_and_rev_button_follow_firmware(cdj850_app):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    rev = deck.face.key_named("DIRECTION REV")
    x0, y0, x1, y1 = rev.rect
    pos = ((x0 + x1) * deck.scale / 2, (y0 + y1) * deck.scale / 2)
    rev_pixel = (round((x0 + 2) * deck.px), round((y0 + y1) * deck.px / 2))
    modes = {rev.name, "VINYL", "MASTER TEMPO"}

    def show(frame_hex):
        now = time.monotonic()
        deck.link.pages[2] = bytes.fromhex(frame_hex), now
        deck.tick(now)
        deck.compose()
        return deck.lit & modes

    assert show("0200581101f2204f00040010d02f4a2d") == {"VINYL"}
    dark_red = deck.surf.get_at(rev_pixel).r
    assert show("0200582702f2304f00040090d02f4ad4") == {"VINYL", "MASTER TEMPO"}
    assert show("0200404f03f2104f00020090d02f4ac3") == {"MASTER TEMPO"}

    # Each click sends a fresh press and release. The lamp follows the report.
    deck.down(pos)
    deck.up(pos)
    assert rev.name not in deck.key_layers
    assert show("0200401006f0184f00060090d02f4a91") == {rev.name, "MASTER TEMPO"}
    assert deck.surf.get_at(rev_pixel).r > dark_red
    assert show("0200584003f0384f00040090d02f4af4") == modes
    assert show("0200581900f2284f00040010d02f4a3c") == {rev.name, "VINYL"}
    deck.down(pos)
    deck.up(pos)
    assert rev.name in deck.key_layers
    assert show("0200580101f2204f00040010d02f4a1d") == {"VINYL"}
    assert deck.surf.get_at(rev_pixel).r == dark_red
    assert deck.sent == ["0x12:32:0:hold", "0x12:32:0:rel"] * 2


def test_cdj850_transport_lamps_follow_captured_page_two(cdj850_app, monkeypatch):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    beat_lamps = {f"AUTO BEAT LOOP {beats}" for beats in (1, 2, 4, 8)}
    transport = beat_lamps | {"PLAY/PAUSE", "CUE", "LOOP IN", "LOOP OUT", "RELOOP/EXIT"}

    def show(frame_hex):
        now = time.monotonic()
        deck.link.pages[2] = bytes.fromhex(frame_hex), now
        deck.tick(now)
        return deck.lit & transport

    draw = deck.art._k_big
    painted = []

    def record(p, key, lit, down):
        painted.append((key.name, lit, down))
        draw(p, key, lit, down)

    monkeypatch.setattr(deck.art, "_k_big", record)
    assert show("0200583602f2204f00040010d02f4a53") == beat_lamps | {
        "PLAY/PAUSE", "LOOP IN", "LOOP OUT"}
    key = deck.face.key_named("PLAY/PAUSE")
    pos = tuple(x * deck.scale for x in key.circle[:2])
    deck.down(pos)
    # PLAY/PAUSE turns off on the next pause phase, even with the button held.
    assert show("0200783107e8204f00060010d02f4a6b") == beat_lamps | {
        "CUE", "LOOP IN", "LOOP OUT"}
    assert ("PLAY/PAUSE", False, True) in painted
    deck.up(pos)
    assert "PLAY/PAUSE" not in deck.key_layers
    assert "PLAY/PAUSE" in show("021f583107f8204f00020810d82f4a86")
    # Fine-adjusting the cue point has CUE on and off phases of its own.
    assert "CUE" in show("021f788705ea204f00020810d82f4aec")
    assert "CUE" not in show("021f788705e0204f00020810d82f4ae2")

    assert show("023058050bb8214f00060a10d82f4a36") == beat_lamps | {
        "PLAY/PAUSE", "CUE", "LOOP IN", "RELOOP/EXIT"}
    assert show("023058590998214700060a10d82f4a60") == (beat_lamps - {"AUTO BEAT LOOP 8"}) | {
        "PLAY/PAUSE", "CUE", "RELOOP/EXIT"}
    assert show("0230580d0cd8214f00020a10d82f4a5b") == beat_lamps | {
        "PLAY/PAUSE", "CUE", "LOOP OUT", "RELOOP/EXIT"}
    assert show("020c58361398214b00061310d82f4a30") == (beat_lamps - {"AUTO BEAT LOOP 4"}) | {
        "PLAY/PAUSE", "CUE", "RELOOP/EXIT"}


def test_cdj850_source_and_usb_activity_lamps_follow_captured_page_two(cdj850_app):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    activity = deck.face.key_named("USB ACTIVITY")
    x0, y0, x1, y1 = activity.rect
    pixel = tuple(round(v * deck.px / 2) for v in (x0 + x1, y0 + y1))
    sources = {"DISC", "USB", "PC", activity.name}

    def show(frame_hex):
        now = time.monotonic()
        deck.link.pages[2] = bytes.fromhex(frame_hex), now
        deck.tick(now)
        deck.compose()
        return deck.lit & sources

    # The stick can be accessed even while DISC is selected.
    assert show("020058000062221f00000004502f4acb") == {"DISC", activity.name}
    lit_red = deck.surf.get_at(pixel).r
    assert show("020058000060221f00000004502f4ac9") == {"DISC"}
    assert deck.surf.get_at(pixel).r < lit_red
    assert show("0200580000e2201f00000004502f4a4a") == {"USB", activity.name}
    # After USB STOP, USB remains selected while the activity light goes out.
    assert show("0200580000e0204000000000d02f4ae5") == {"USB"}
    # PC flashes while the firmware asks for confirmation.
    assert show("0200584208f4204f00060010d02f4a69") == {"USB", "PC"}
    assert show("0200584c09f0204f00060010d02f4a70") == {"USB"}
    assert show("020058880064200000000000502f4a31") == {"PC"}
    pos = ((x0 + x1) * deck.scale / 2, (y0 + y1) * deck.scale / 2)
    deck.down(pos)
    deck.up(pos)
    assert deck.sent == []


def test_cdj850_navigation_buttons_light_from_page_two(cdj850_app):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    navigation = {"BROWSE", "TAG LIST", "INFO", "MENU"}
    x0, y0, x1, y1 = deck.face.key_named("BROWSE").rect
    pixel = (round((x0 + x1) * deck.px / 2), round((y0 + 0.35) * deck.px))

    def show(frame_hex, expected):
        now = time.monotonic()
        deck.link.pages[2] = bytes.fromhex(frame_hex), now
        deck.tick(now)
        deck.compose()
        assert deck.lit & navigation == expected

    show("0200581101f2204f00040010d02f4a2d", {"INFO"})
    dark = deck.surf.get_at(pixel).g
    pos = ((x0 + x1) * deck.scale / 2, (y0 + y1) * deck.scale / 2)
    deck.down(pos)
    deck.compose()
    held = deck.surf.get_at(pixel).g
    deck.up(pos)

    show("0200582202f2201f00040014502f4a92", {"BROWSE"})
    assert deck.surf.get_at(pixel).g > max(dark, held)
    show("0200585303f2202f00020018502f4ad6", {"TAG LIST"})
    assert deck.surf.get_at(pixel).g == dark
    # LIST MENU keeps TAG LIST lit. UTILITY lights MENU on its own.
    show("0200584708f020af00060018502f4a52", {"TAG LIST", "MENU"})
    show("0200583a0ef0208f00020018502f4a27", {"MENU"})
    show("020058880064200000000000502f4a31", set())


def test_cdj850_eject_and_standby_lamps_follow_firmware(cdj850_app):
    deck = cdj850_app.decks[0]
    deck.screen.take_frame = lambda: None
    eject = deck.face.key_named("DISC EJECT")
    standby = deck.face.key_named("STANDBY")
    eject_pos = tuple(v * deck.scale for v in eject.circle[:2])
    standby_pos = tuple(v * deck.scale for v in standby.circle[:2])
    standby_pixel = tuple(round(v * deck.px) for v in standby.circle[:2])
    lamps = {eject.name, standby.name}

    def show(frame_hex, expected):
        now = time.monotonic()
        deck.link.pages[2] = bytes.fromhex(frame_hex), now
        deck.tick(now)
        deck.compose()
        assert deck.lit & lamps == expected

    # The homing sequence flashes the eject symbol and then leaves it dark.
    show("0200588a0060621f00000004502f4a94", {eject.name})
    show("0200588a0060221f00000004502f4a54", set())
    idle_red = deck.surf.get_at(standby_pixel).r

    deck.down(eject_pos)
    assert eject.name not in deck.lit
    show("020058000060621f00000004502f4a0a", {eject.name})
    show("0200588a0060221f00000004502f4a54", set())
    deck.up(eject_pos)

    # MAIN requests standby only after the idle timer expires.
    show("020058000060221f01000004502f4aca", {standby.name})
    assert deck.surf.get_at(standby_pixel).r > idle_red
    deck.down(standby_pos)
    deck.up(standby_pos)
    assert deck.sent == ["0x13:1:0:hold", "0x13:1:0:rel"]
    show("020058000060221f00000004402f4ab9", set())
    assert deck.surf.get_at(standby_pixel).r == idle_red


@pytest.mark.parametrize("model", FACE.available())
def test_no_label_or_key_runs_into_the_jog_surround(model):
    import math
    from app.painter import text_width
    face = FACE.load(model)
    cx, cy, r = face.jog
    labels = [(x, y, text, size) for x, y, text, size in face.printed]
    labels += [(x, y, text, 7.5) for x, y, text in face.pills + face.frames]
    for x, y, text, size in labels:
        w = max(text_width(line, size) for line in text.split("\n"))
        h = size * 1.12 * (text.count("\n") + 1)
        nearest = math.hypot(min(max(cx, x - w / 2), x + w / 2) - cx, min(max(cy, y - h / 2), y + h / 2) - cy)
        assert nearest >= r, (model, text)
    for k in face.keys:
        if k.circle:
            assert math.hypot(k.circle[0] - cx, k.circle[1] - cy) - k.circle[2] >= r, (model, k.name)


def test_a_touch_screen_sends_the_finger_in_lcd_pixels(app):
    deck = app.decks[0]
    deck.face = FACE.load("xdj1000")
    x0, y0, x1, y1 = deck.face.lcd
    deck.down(((x0 + x1) / 2 * deck.scale, (y0 + y1) / 2 * deck.scale))
    corner = ((x1 - 0.01) * deck.scale, (y1 - 0.01) * deck.scale)
    deck.drag(corner)
    deck.up(corner)
    assert deck.sent == ["400:240:1:touch", "799:479:1:touch", "799:479:0:touch"]


def test_a_finger_in_the_screens_own_window_is_the_panels_touch(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    app = make_app("xdj1000mk2")
    deck = app.decks[0]
    app.toggle_window(deck)
    slot = app.windows[1].view
    slot.touch((slot.size[0] / 2, slot.size[1] / 2), True)
    slot.touch((-5, slot.size[1] * 2), False)
    assert deck.sent == ["400:240:1:touch", "0:479:0:touch"]
    app.close()


def test_a_player_without_a_touch_screen_ignores_the_lcd(app):
    deck = app.decks[0]
    x0, y0, x1, y1 = deck.face.screen
    deck.down(((x0 + x1) / 2 * deck.scale, (y0 + y1) / 2 * deck.scale))
    deck.up((0, 0))
    assert deck.sent == []


@pytest.mark.parametrize("model", ["xdj1000", "xdj1000mk2", "xdj700", "cdj900nxs", "cdj2000", "cdj2000nxs"])
def test_the_lcd_is_shown_at_the_aspect_of_the_boards_frame(model):
    face = FACE.load(model)
    x0, y0, x1, y1 = face.lcd
    fw, fh = face.frame
    assert (x1 - x0) / (y1 - y0) == pytest.approx(fw / fh)
    sx0, sy0, sx1, sy1 = face.screen
    assert sx0 <= x0 and sy0 <= y0 and x1 <= sx1 and y1 <= sy1


@pytest.mark.parametrize("model", sorted(FACE.available()))
def test_no_control_straddles_a_seam_between_the_panel_plates(model):
    face = FACE.load(model)
    x0, y0, x1, y1 = face.panel
    h = face.size[1]
    boxes = {k.name: k.rect or (k.circle[0] - k.circle[2], k.circle[1] - k.circle[2],
                                k.circle[0] + k.circle[2], k.circle[1] + k.circle[2]) for k in face.keys}
    if face.has_key("JOG MODE"):
        boxes["JOG MODE box"] = face.jog_mode_box
    for name, (a, b, c, d) in boxes.items():
        for seam in (x0, x1):
            assert not (a < seam < c and d > y0 and b < h), (model, name, "crosses the side plate edge")
        assert not (a < x1 and c > x0 and b < y1 < d), (model, name, "crosses the panel's lower edge")


@pytest.fixture
def mk2_app(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = make_app("xdj1000mk2")
    yield a
    a.close()


def publish(deck, *bits):
    frame = bytearray(32)
    for off, mask in bits:
        frame[off] |= mask
    deck.link.pages[1] = bytes(frame), time.monotonic()
    deck.tick(time.monotonic())


def test_a_key_lights_while_the_panel_frame_sets_its_lamp_bit(mk2_app):
    deck = mk2_app.decks[0]
    publish(deck, (0x00, 0x01))
    assert deck.lit == {"PLAY/PAUSE"} and "PLAY/PAUSE" in deck.key_layers
    publish(deck, (0x00, 0x02), (0x01, 0x04))
    assert deck.lit == {"CUE", "MASTER TEMPO"} and "PLAY/PAUSE" not in deck.key_layers


def test_the_lamps_go_dark_when_the_deck_stops_publishing(mk2_app):
    deck = mk2_app.decks[0]
    publish(deck, (0x00, 0x03))
    frame, seen = deck.link.pages[1]
    deck.link.pages[1] = frame, seen - 10
    deck.tick(time.monotonic())
    assert deck.lit == set() and deck.key_layers == {}


def test_a_lamp_lit_under_a_held_key_stays_lit_on_release(mk2_app):
    deck = mk2_app.decks[0]
    key = deck.face.key_named("CUE")
    publish(deck, (0x00, 0x02))
    deck.down((key.circle[0] * deck.scale, key.circle[1] * deck.scale))
    deck.up((key.circle[0] * deck.scale, key.circle[1] * deck.scale))
    assert "CUE" in deck.key_layers


def test_the_mk2_lamps_are_the_bits_measured_on_its_panel_frame():
    lamps = {k.name: k.lamp for k in FACE.load("xdj1000mk2").keys if k.lamp}
    assert lamps == {"PLAY/PAUSE": (0x00, 0x01), "CUE": (0x00, 0x02), "DIRECTION REV": (0x00, 0x04),
                     "LOOP IN": (0x00, 0x10), "LOOP OUT": (0x00, 0x20), "RELOOP/EXIT": (0x00, 0x40),
                     "MASTER TEMPO": (0x01, 0x04), "QUANTIZE": (0x01, 0x08), "JOG MODE VINYL": (0x01, 0x02)}


def test_the_panel_link_reads_the_frame_main_publishes():
    import socket
    from app import panel_link
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    link = panel_link.PanelLink(1, port)
    link.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as main:
            deadline = time.monotonic() + 5
            while not link.lit(0x05, 0x10, 2) and time.monotonic() < deadline:
                main.sendto(b"pnl 0201" + b"00" * 30, ("127.0.0.1", port))
                main.sendto(b"pnl2 0200583602f2204f00040010d02f4a53", ("127.0.0.1", port))
                time.sleep(0.05)
        assert link.lit(0x00, 0x02) and link.lit(0x01, 0x01) and not link.lit(0x00, 0x01)
        assert link.lit(0x05, 0x10, 2) and not link.lit(0x05, 0x10)
        frame, seen = link.pages[2]
        link.pages[2] = frame, seen - 4
        assert link.lit(0x00, 0x02) and not link.lit(0x05, 0x10, 2)
    finally:
        link.close()


@pytest.mark.parametrize("model", ["xdj1000", "xdj1000mk2", "xdj700"])
def test_the_xdj_select_knob_counts_in_the_byte_the_browse_list_follows(model):
    assert FACE.load(model).turn_datagram(-1) == "0x0e:-1:0:rot"


@pytest.mark.parametrize("model", ["xdj1000", "xdj700"])
def test_the_xdj1000_and_xdj700_lamps_are_the_bits_of_their_panel_frame(model):
    """Measured, but for DIRECTION REV: MAIN's code that builds the frame has that."""
    lamps = {k.name: k.lamp for k in FACE.load(model).keys if k.lamp}
    vinyl = {"xdj1000": "VINYL", "xdj700": "VINYL MODE"}[model]
    assert lamps == {"PLAY/PAUSE": (0x02, 0x40), "CUE": (0x02, 0x20), "LOOP IN": (0x01, 0x02),
                     "LOOP OUT": (0x01, 0x04), "RELOOP/EXIT": (0x02, 0x80), "MASTER TEMPO": (0x02, 0x08),
                     vinyl: (0x03, 0x04), **({"DIRECTION REV": (0x01, 0x40)} if model == "xdj1000" else {})}


def test_the_cdj900nxs_lamps_are_the_bits_of_its_own_panel_layout():
    lamps = {k.name: k.lamp for k in FACE.load("cdj900nxs").keys if k.lamp}
    assert lamps == {"PLAY/PAUSE": (0x00, 0x01), "CUE": (0x00, 0x02), "DIRECTION REV": (0x00, 0x04),
                     "LOOP IN": (0x00, 0x10), "LOOP OUT": (0x00, 0x20), "RELOOP/EXIT": (0x00, 0x40),
                     "SLIP": (0x00, 0x80), "DISC EJECT": (0x01, 0x01), "VINYL": (0x01, 0x02),
                     "MASTER TEMPO": (0x01, 0x04), "SYNC": (0x03, 0x02), "MASTER": (0x03, 0x08),
                     "BEAT DIVIDE 3/4": (0x04, 0x02), "BEAT DIVIDE 1/3": (0x04, 0x08), "BEAT DIVIDE 1/2": (0x04, 0x20),
                     "BEAT DIVIDE 1/4": (0x04, 0x80), "BEAT DIVIDE 1/8": (0x05, 0x02)}


# JOG ADJUST is mechanical. The XDJ-1000's MAIN takes DIRECTION REV only from a
# panel that names its version in the first report, which the board does not.
NOT_WIRED = {"cdj2000": {"JOG ADJUST"}, "cdj2000nxs": {"JOG ADJUST"}, "xdj1000": {"DIRECTION REV"}}


@pytest.mark.parametrize("model", ["cdj900", "cdj900nxs", "cdj2000", "cdj2000nxs", "xdj1000", "xdj1000mk2", "xdj700"])
def test_every_key_and_knob_on_the_face_sends_something_of_its_own(model):
    face = FACE.load(model)
    assert {k.name for k in face.keys if not k.wired and k.level is None} == NOT_WIRED.get(model, set())
    sent = [(k.off, k.mask) for k in face.keys if k.wired] + [(k.level,) for k in face.keys if k.level is not None]
    assert len(set(sent)) == len(sent)


def test_the_two_vinyl_knobs_of_the_cdj2000_turn_on_their_own(monkeypatch):
    a = make_app("cdj2000")
    try:
        deck = a.decks[0]
        at = {n: tuple(v * deck.scale for v in deck.face.key_named(n).circle[:2]) for n in deck.levels}
        assert set(at) == {"TOUCH/BRAKE", "RELEASE/START"} and deck.sent == []
        deck.down(at["RELEASE/START"])
        deck.drag((at["RELEASE/START"][0], -1000))
        deck.up((0, 0))
        deck.wheel(at["TOUCH/BRAKE"], -1)
        assert deck.sent == ["0x03:255:0:lvl", "0x02:120:0:lvl"]     # drawn at twelve o'clock until moved
        assert deck.levels == {"RELEASE/START": 255, "TOUCH/BRAKE": 120}
    finally:
        a.close()


def test_the_cdj2000nxs_lamps_are_the_bits_of_its_panel_frame():
    """Measured, but for the second half: MAIN's code that builds the frame has those."""
    lamps = {k.name: k.lamp for k in FACE.load("cdj2000nxs").keys if k.lamp}
    assert lamps == {"PLAY/PAUSE": (0x02, 0x40), "CUE": (0x02, 0x20), "LOOP IN": (0x01, 0x02),
                     "LOOP OUT": (0x01, 0x04), "RELOOP/EXIT": (0x02, 0x80), "MASTER TEMPO": (0x02, 0x08),
                     "QUANTIZE": (0x01, 0x10), "SYNC": (0x0D, 0x02), "TEMPO RESET": (0x03, 0x01),
                     "LINK": (0x04, 0x80), "SD": (0x04, 0x08), "DISC": (0x04, 0x02), "PC": (0x03, 0x80),
                     "SLIP": (0x01, 0x08), "MASTER": (0x0D, 0x08), "USB": (0x04, 0x20), "BROWSE": (0x05, 0x02),
                     "TAG LIST": (0x05, 0x20), "INFO": (0x05, 0x08), "MENU": (0x05, 0x80),
                     "DISC EJECT": (0x02, 0x02)}


def test_the_cdj2000_lamps_are_the_bits_of_its_panel_frame():
    """Measured, but for the last six: MAIN's code that builds the frame has those."""
    lamps = {k.name: k.lamp for k in FACE.load("cdj2000").keys if k.lamp}
    assert lamps == {"PLAY/PAUSE": (0x01, 0x20), "CUE": (0x01, 0x10), "LOOP IN": (0x01, 0x02),
                     "LOOP OUT": (0x01, 0x04), "RELOOP/EXIT": (0x01, 0x40), "MASTER TEMPO": (0x02, 0x20),
                     "TEMPO RESET": (0x01, 0x80), "LINK": (0x03, 0x80), "SD": (0x03, 0x08), "DISC": (0x03, 0x02),
                     "USB": (0x03, 0x20), "BROWSE": (0x04, 0x02), "TAG LIST": (0x04, 0x20), "INFO": (0x04, 0x08),
                     "MENU": (0x04, 0x80), "DISC EJECT": (0x02, 0x10)}


def test_the_cdj900_lamps_are_the_bits_of_its_panel_frame():
    """SLIP and VINYL measured, the rest from MAIN's code that builds the frame."""
    lamps = {k.name: k.lamp for k in FACE.load("cdj900").keys if k.lamp}
    assert lamps == {"PLAY/PAUSE": (0x01, 0x20), "CUE": (0x01, 0x10), "LOOP IN": (0x01, 0x02),
                     "LOOP OUT": (0x01, 0x04), "RELOOP/EXIT": (0x01, 0x40), "DIRECTION REV": (0x01, 0x08),
                     "MASTER TEMPO": (0x02, 0x20), "SLIP": (0x02, 0x01), "VINYL": (0x02, 0x02),
                     "DISC EJECT": (0x02, 0x10),
                     "AUTO BEAT LOOP 1": (0x00, 0x01), "AUTO BEAT LOOP 2": (0x00, 0x02),
                     "AUTO BEAT LOOP 4": (0x00, 0x04), "AUTO BEAT LOOP 8": (0x00, 0x08)}


# -- console faces: a player with its decks and mixer in one unit ----------------

@pytest.mark.parametrize("model", FACE.consoles())
def test_a_console_face_prints_no_maker_name(model):
    path = os.path.join(FACE.units.folder(model), "face.json")
    with open(path, encoding="utf-8") as f:
        assert "pioneer" not in f.read().lower()


@pytest.mark.parametrize("model", FACE.consoles())
def test_every_console_control_is_inside_it_and_names_an_action_of_its_player(model):
    from launcher import model as profiles
    from midi import cdj_actions

    face = FACE.load(model)
    player = cdj_actions.player_actions(face.actions)
    assert profiles.load(model).app_face == model
    w, h = face.size
    for c in face.controls:
        x0, y0, x1, y1 = FACE.extent(c)
        assert 0 <= x0 and x1 <= w and 0 <= y0 and y1 <= h, c.name
        assert player.resolve(c.action), c.name
        # A lamp the player names but has no byte for yet reads dark.
        assert not c.lamp or c.lamp in player.LAMPS or c.lamp in getattr(player, "MIXER_LAMP_ROLES", ()), c.name
    assert len({c.name for c in face.controls}) == len(face.controls)


@pytest.mark.parametrize("model", FACE.consoles())
def test_every_well_is_centred_on_the_keys_it_holds(model):
    """A well names its keys rather than giving a box of its own, so it
    cannot drift off them: centred within half a pixel at a Retina scale."""
    raw = FACE._read(model).get("recesses", [])
    assert all(isinstance(r, dict) and r["around"] for r in raw)
    face = FACE.load(model)
    named = {c.name: c for c in face.controls}
    half_pixel = 0.5 / 2.0
    for r, (box, _) in zip(raw, face.recesses):
        keys = [FACE.extent(named[n]) for n in r["around"]]
        cx = (min(k[0] for k in keys) + max(k[2] for k in keys)) / 2
        cy = (min(k[1] for k in keys) + max(k[3] for k in keys)) / 2
        assert abs((box[0] + box[2]) / 2 - cx) <= half_pixel, r["around"]
        assert abs((box[1] + box[3]) / 2 - cy) <= half_pixel, r["around"]


def test_a_level_with_stops_rests_only_on_them():
    from app import controls as C
    sent = []
    action = type("Field", (), {"at": lambda self, pos: round(pos * 13)})()
    level = C.Level(action, sent.append, 0.0, stops=14)
    level.set(0.3)
    assert level.pos == 4 / 13 and sent == [4]
    level.nudge(-8 / 255)               # a wheel notch moves one stop, not a share
    assert level.pos == 3 / 13
    level.nudge(1)
    assert level.pos == 4 / 13


def test_a_slide_switch_takes_the_stop_under_the_click():
    switch = FACE.Control("cf_curve", 1, FACE.Shape.RECT, (0, 0, 30, 9), positions=3)
    assert [round(switch.share(x, 4) * 2) for x in (2, 15, 29)] == [0, 1, 2]
    upright = FACE.Control("input", 1, FACE.Shape.RECT, (0, 0, 9, 30), positions=2)
    assert round(upright.share(4, 28)) == 1


@pytest.fixture
def az_app(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "xdjaz", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    view = a.decks[0]
    view.sent = []
    view.link.send = lambda tag, dg: view.sent.append(f"{tag} {dg}")
    yield a
    a.close()


def test_the_cdj1500x_shows_its_playback_point_under_the_jogs_glass(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "cdj1500x", "--relay", "127.0.0.1:1", "--vnc-base", "1", "--hidden"]))
    try:
        view = a.decks[0]
        jog = next(c.name for c in view.face.controls if c.shape == FACE.Shape.JOG)
        shown = []
        for at in (0x2C, 0x2C, 0x35, 0x00):
            view.link._feed("x151 state pnl " + bytes([0, 0, 0, at, *bytes(28)]).hex())
            view.tick(time.monotonic())
            shown.append(view.layers.get(jog + " row 0"))
        assert shown[0] is shown[1] and shown[2] not in (None, shown[0]) and shown[3] is None
    finally:
        a.close()


def control(view, name):
    return next(c for c in view.face.controls if c.name == name)


def middle(view, c, share=0.5):
    """A point on a control in the view's points: a fader's at `share` of its line."""
    x0, y0, x1, y1 = c.at if c.shape in (FACE.Shape.RECT, FACE.Shape.FADER) else (c.at[0], c.at[1]) * 2
    if c.shape == FACE.Shape.RECT:
        share = 0.5
    return (x0 + (x1 - x0) * share) * view.scale, (y0 + (y1 - y0) * share) * view.scale


def test_a_console_key_holds_its_decks_frame_bit(az_app):
    view = az_app.decks[0]
    assert az_app.window.title == "XDJ-AZ Virtual Deck"
    view.down(middle(view, control(view, "play_pause 2")))
    view.up((0, 0))
    view.down(middle(view, control(view, "load_1 1")))
    view.up((0, 0))
    assert view.sent == ["az2 e2:0x02:hold", "az2 e2:0x02:rel", "az1 m0x21:0x08:hold", "az1 m0x21:0x08:rel"]


def test_load_2_sends_its_own_frame_bit(az_app):
    view = az_app.decks[0]
    view.down(middle(view, control(view, "load_2 1")))
    view.up((0, 0))
    assert view.sent == ["az1 m0x21:0x04:hold", "az1 m0x21:0x04:rel"]


def test_a_fader_drag_sends_its_reading_at_the_fields_resolution(az_app):
    view = az_app.decks[0]
    fader = control(view, "ch2_fader 1")
    view.down(middle(view, fader, 0.25))
    view.drag(middle(view, fader, 1.0))
    view.up((0, 0))
    tempo = control(view, "tempo 2")
    view.down(middle(view, tempo, 0.0))
    view.up((0, 0))
    assert view.sent == ["az1 m0x0b:64:w8", "az1 m0x0b:255:w8", "az2 d0x10:0:w10"]


def test_a_knob_turns_with_a_drag_up_and_the_wheel(az_app):
    view = az_app.decks[0]
    knob = control(view, "ch1_eq_hi 1")
    view.down(middle(view, knob))
    view.drag((middle(view, knob)[0], middle(view, knob)[1] - 45 * view.scale))
    view.up((0, 0))
    view.wheel(middle(view, knob), -1)
    assert view.sent == ["az1 m0x25:191:w8", "az1 m0x25:183:w8"]


def test_the_encoder_turns_under_its_push_and_the_push_is_a_key(az_app):
    view = az_app.decks[0]
    centre = middle(view, control(view, "select_turn 1"))
    view.wheel(centre, -1)
    view.down(centre)
    view.up((0, 0))
    assert view.sent == ["az1 m0x22:1:add16", "az1 m0x1f:0x01:hold", "az1 m0x1f:0x01:rel"]


def test_a_jog_drag_turns_its_own_decks_platter(az_app):
    view = az_app.decks[0]
    cx, cy, r = control(view, "jog 2").at
    s = view.scale
    view.down(((cx + r * 0.8) * s, cy * s))
    for i in range(1, 4):
        time.sleep(0.02)
        view.drag(((cx + r * 0.8 * math.cos(i / 10)) * s, (cy + r * 0.8 * math.sin(i / 10)) * s))
    view.up((0, 0))
    turned = [dg for dg in view.sent if dg.startswith("az2 d0x0a:")]
    assert turned and all(dg.endswith(":w16") for dg in turned)
    assert not any(dg.startswith("az1") for dg in view.sent)


def test_a_console_key_lights_from_its_decks_lamp_frame(az_app):
    view = az_app.decks[0]
    play = bytearray(0x38)
    play[0x03] = 0x02                   # PLAY lit, deck 2
    view.link._feed("az2 state pnl " + play.hex())
    view.tick(time.monotonic())
    assert view.lit == {"play_pause 2"}
    view.link._feed("az2 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    assert view.lit == set()


def test_a_sound_color_fx_key_stays_lit_until_pressed_again_or_another_takes_over(az_app):
    view = az_app.decks[0]

    def press(name):
        view.down(middle(view, control(view, name)))
        view.up((0, 0))

    press("color_fx_filter 1")
    assert view.sent == ["az1 m0x15:0x04:hold", "az1 m0x15:0x04:rel"]
    assert view.lit == {"color_fx_filter 1"}
    press("color_fx_space 1")
    assert view.lit == {"color_fx_space 1"}
    press("color_fx_space 1")
    assert view.lit == set()


def test_a_decks_meter_reading_comes_from_its_vu_state(az_app):
    view = az_app.decks[0]
    view.link._feed("az2 state vu 640 120")
    st = view.link.state("az2")
    assert st.meter("l") == pytest.approx(0.64) and st.meter("r") == pytest.approx(0.12)


def test_the_channel_and_master_meters_follow_the_decks_vu(az_app, monkeypatch):
    view = az_app.decks[0]
    monkeypatch.setattr(type(view.link.state("az1")), "VU_STALE_S", 60)   # the meter reads the wall clock
    view.link._feed("az1 state vu 800 800")     # channel 1 = deck 1
    view.link._feed("az2 state vu 300 300")     # channel 2 = deck 2
    view.link._feed("az3 state vu 900 100")     # master L/R = the summed mix
    view.tick(time.monotonic())
    # Channels 1 and 2 (meters 1, 2) and master L/R (meters 4, 5) light; the
    # external channels 3 and 4 (meters 0, 3) have no level and stay dark.
    assert {"meter 1", "meter 2", "meter 4", "meter 5"} <= set(view.layers)
    assert "meter 0" not in view.layers and "meter 3" not in view.layers
    assert view.meter_seg[1] > view.meter_seg[2]        # the louder channel lights more
    assert view.meter_seg[4] > view.meter_seg[5]        # master L above R


def test_a_meter_falls_back_to_nothing_when_the_audio_stops(az_app, monkeypatch):
    view = az_app.decks[0]
    monkeypatch.setattr(type(view.link.state("az1")), "VU_STALE_S", 60)   # the meter reads the wall clock
    view.link._feed("az1 state vu 900 900")
    view.tick(time.monotonic())
    assert "meter 1" in view.layers
    view.link.state("az1").vu_seen -= 120               # audio stopped long ago
    view.tick(time.monotonic())
    assert "meter 1" not in view.layers


# The XDJ-AZ's idle mixer frame: the channel faders full up, the beat FX level
# and the booth level at 0, every other knob (and the crossfader) centred.
AZ_AT_ZERO = {"beat_fx_level_depth", "booth_monitor", "beat_fx_select"}


def az_rest(action):
    if action.endswith("_fader") or action == "master_level":
        return 1.0
    return 0.0 if action in AZ_AT_ZERO else 0.5


def test_every_az_knob_and_fader_starts_at_the_idle_reading(az_app):
    view = az_app.decks[0]
    levels = [c for c in view.face.controls if c.shape in (FACE.Shape.KNOB, FACE.Shape.FADER)]
    assert {c.action for c in levels} >= {"ch1_fader", "crossfader", "master_level", "headphones_level", "tempo"}
    for c in levels:
        assert c.rest == az_rest(c.action), c.name
        assert view.levels[c.name].pos == c.rest, c.name


def test_a_centred_knob_is_drawn_pointing_straight_up(az_app):
    art = az_app.decks[0].art
    step = round(0.5 * (art.KNOB_STEPS - 1))
    assert math.degrees(art._knob_angle(step / (art.KNOB_STEPS - 1))) % 360 == pytest.approx(270)
    drawn = []
    knob = control(az_app.decks[0], "ch1_eq_mid 1")
    canvas = type("Canvas", (), {"__getattr__": lambda self, name: lambda *a, **k: None,
                                 "line": lambda self, pts, *a: drawn.append(pts)})()
    art._knob_cap(canvas, 10, art._knob_angle(0.5), knob.kind)
    (foot, _), (tip, _) = drawn[-1]
    assert foot == tip


def test_grabbing_a_fader_at_rest_sends_the_idle_reading_and_a_drag_moves_its_field(az_app):
    from players.xdjaz import actions as xdjaz_actions

    view = az_app.decks[0]
    fader = control(view, "ch1_fader 1")
    assert xdjaz_actions.resolve("ch1_fader").field == "m0x0a"
    view.down(middle(view, fader, 1.0))
    view.drag(middle(view, fader, 0.0))
    view.drag(middle(view, fader, 1.0))
    view.up((0, 0))
    knob = control(view, "ch3_eq_mid 1")
    view.down(middle(view, knob))
    view.drag(middle(view, knob))
    view.up((0, 0))
    # 255 and 128 are the top eight bits of 1020 and 512 on the 10-bit reading.
    assert view.sent == ["az1 m0x0a:255:w8", "az1 m0x0a:0:w8", "az1 m0x0a:255:w8", "az1 m0x30:128:w8"]


def test_a_console_part_without_an_action_is_drawn_and_not_driven():
    face = FACE.load("xdjaz")
    assert face.parts and all(not p.action for p in face.parts)
    assert all(c.action for c in face.controls)


def test_the_cdj3000x_jog_is_a_colour_on_jog_screen():
    import dataclasses

    from app import controls as C
    from app.console_art import ConsoleArt

    face = FACE.load("cdj3000x")
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    assert jog.display == "screen" and jog.ring == "white"
    # Its rubber rim carries its own dome count, so the platter repeats
    # with the domes.
    assert jog.dimples == 24
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    # The on-jog LCD glass sits in the platter, so the centre is dark glass
    # at rest where a bare platter leaves it a black well.
    screen, _ = art.platter_sprite(jog, 0)
    bare, _ = art.platter_sprite(dataclasses.replace(jog, ring="", display=False, dimples=0), 0)
    mid = (screen.width // 2, screen.height // 2)
    assert screen.getpixel(mid)[:3] != (0, 0, 0)
    assert bare.getpixel(mid)[:3] == (0, 0, 0)
    # Its pointer turns with the counter, and the ring light is its own
    # layer, lit while the deck is up.
    top, _ = art.jog_display_sprite(jog, 0.0)
    right, _ = art.jog_display_sprite(jog, 0.25)
    assert top.size == right.size and top.tobytes() != right.tobytes()
    assert art.ring_light_sprite(jog, 2)[0].getbbox()
    assert art.JOG_PHASES == 360 // jog.dimples


def test_a_screen_jogs_ring_light_sits_at_the_platter_edge_inside_its_rim():
    from app import controls as C
    from app.console_art import ConsoleArt

    face = FACE.load("xdjaz")
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    ring, _ = art.ring_light_sprite(jog, 2)
    mid = ring.width / 2
    r = jog.at[2] * 0.5
    edge = art.platter_edge(jog)[0]
    assert max(ring.getpixel((round(mid + r * edge) + dx, round(mid)))[3] for dx in (-1, 0, 1)) > 80
    assert ring.getpixel((min(ring.width - 1, round(mid + r * 0.95)), round(mid)))[3] == 0
    assert art.JOG_PHASES == 360 // jog.dimples


def test_a_jogs_lit_ring_light_is_three_times_as_bright_as_the_unlit_one():
    import math

    from app import controls as C
    from app.console_art import ConsoleArt

    for model in ("cdj3000", "cdj3000x", "xdjaz"):
        face = FACE.load(model)
        jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
        assert jog.ring
        art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
        platter, at = art.platter_sprite(jog, 0)
        ring, ring_at = art.ring_light_sprite(jog, 2)
        lit = platter.copy()
        lit.alpha_composite(ring, (ring_at[0] - at[0], ring_at[1] - at[1]))
        reach = jog.at[2] * 0.5 * sum(art._light_band(jog)) / 2
        band = [(round(platter.width / 2 + reach * math.cos(a)), round(platter.height / 2 + reach * math.sin(a)))
                for a in (math.radians(d) for d in range(0, 360, 2))]
        off, on = (sum(sum(image.getpixel(xy)[:3]) for xy in band) for image in (platter, lit))
        assert on > 3 * off, model


def test_a_tick_disc_jog_bakes_its_ring_and_centre_into_the_platter():
    import dataclasses

    from app import controls as C
    from app.console_art import ConsoleArt

    face = FACE.load("cdj3000x")
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    # A jog whose display is the NXS2 tick disc (display true) keeps its ring
    # light and centre inside the platter, unlike a screen jog's own layers.
    tick = dataclasses.replace(jog, display=True, dimples=0)
    lit, at = art.platter_sprite(tick, 0)
    bare, _ = art.platter_sprite(dataclasses.replace(jog, ring="", display=False, dimples=0), 0)
    cx, cy = at[0] + lit.width / 2, at[1] + lit.height / 2
    r = (jog.at[2] - 10) * 0.5
    ring_px = (round(cx + r - 2 - at[0]), round(cy - at[1]))
    assert sum(lit.getpixel(ring_px)[:3]) > 600
    assert lit.getpixel((round(cx - at[0]), round(cy - at[1])))[:3] != (0, 0, 0)
    assert lit.width > bare.width


def brightest(sprite):
    """A sprite's brightest pixel, its see-through edges left out."""
    return max((px[:3] for px in sprite.getdata() if px[3] == 255), key=sum)


def test_the_live_primitives_light_meters_leds_rgb_keys_and_the_jog_display():
    from app import controls as C
    from app.console_art import ConsoleArt

    face = FACE.load("xdjaz")
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    meter = FACE.Meter(face.meters[0].box, 11, "level")
    lit, _ = art.meter_sprite(meter, tuple(range(11)))
    assert lit.getbbox() and not art.meter_sprite(meter, ())[0].getbbox()
    # The peak's segment stands alone above the level.
    peak = art.meter_sprite(meter, (0, 1, 10))[0].getbbox()
    assert peak[1] == lit.getbbox()[1] and peak[3] == lit.getbbox()[3]
    led = FACE.Led((30.0, 30.0, 4.0), "red")
    levels = [art.led_sprite(led, n)[0] for n in range(3)]
    assert [img.getpixel((img.width // 2, img.height // 2))[0] for img in levels] == \
        sorted(img.getpixel((img.width // 2, img.height // 2))[0] for img in levels)
    pad = control_named(face, "pad_1 1")
    red, at = art.rgb_sprite(pad, (255, 0, 0), False)
    blue, _ = art.rgb_sprite(pad, (0, 0, 255), False)
    # The pad's LED lights its edge: the sprite's brightest pixel is its colour.
    r, _, b = brightest(red)
    assert r > b
    r, _, b = brightest(blue)
    assert b > r
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    top, _ = art.jog_display_sprite(jog, 0.0)
    right, _ = art.jog_display_sprite(jog, 0.25)
    assert top.size == right.size and top.tobytes() != right.tobytes()


def control_named(face, name):
    return next(c for c in face.controls if c.name == name)


def test_console_control_shapes_parse_into_the_shape_enum():
    shapes = {c.shape for c in FACE.load("xdjaz").controls}
    assert shapes <= set(FACE.Shape)
    assert {FACE.Shape.JOG, FACE.Shape.FADER, FACE.Shape.KNOB, FACE.Shape.ENCODER} <= shapes


def test_the_lamp_levels_run_off_dim_lit():
    assert [FACE.LampLevel.OFF, FACE.LampLevel.DIM, FACE.LampLevel.LIT] == [0, 1, 2]
    assert FACE.LampLevel.LIT > FACE.LampLevel.OFF


def test_pads_and_pad_mode_keys_light_in_the_rgb_the_frame_carries(az_app):
    from players.xdjaz import actions as xdjaz_actions

    view = az_app.decks[0]
    frame = bytearray(0x38)
    one = xdjaz_actions.PAD_LAMPS["pad_1"]
    frame[one:one + 3] = bytes((0, 200, 0))
    mode = xdjaz_actions.PAD_MODE_LAMPS["pad_mode_hot_cue"]
    frame[mode:mode + 3] = bytes((0, 255, 0))
    view.link._feed("az1 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())
    assert view.pad_rgb["pad_1 1"] == (0, 200, 0) and "pad_1 1" in view.layers
    assert view.pad_rgb["pad_mode_hot_cue 1"] == (0, 255, 0) and "pad_mode_hot_cue 1" in view.layers
    # A pad the frame leaves black is unlit: no layer over the body's dark pad.
    assert view.pad_rgb.get("pad_2 1", (0, 0, 0)) == (0, 0, 0) and "pad_2 1" not in view.layers


def test_a_pad_at_rest_is_dark_until_the_player_lights_it():
    from app.console_art import ConsoleArt
    from app import controls as C

    face = FACE.load("xdjaz")
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    pad = control_named(face, "pad_1 1")
    dark, _ = art.rgb_sprite(pad, (0, 0, 0), False)
    assert all(max(px[:3]) - min(px[:3]) < 12 for px in dark.getdata() if px[3] > 200)


def test_an_empty_pad_at_the_players_dim_duty_still_shows_its_border():
    from app.console_art import ConsoleArt
    from app import controls as C

    face = FACE.load("xdjaz")
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    pad = control_named(face, "pad_1 1")
    dim, _ = art.rgb_sprite(pad, (8, 11, 4), False)
    r, g, b = brightest(dim)
    assert g > 45 and g > r > b
    full, _ = art.rgb_sprite(pad, (0, 255, 0), False)
    assert brightest(full)[1] > 240


def test_the_jog_ring_goes_dark_while_the_deck_turns_its_display_off(az_app):
    view = az_app.decks[0]
    view.link._feed("az2 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    ring = next(c.name for c in view.jog_rings if c.deck == 2) + " ring"
    assert ring in view.layers
    view.link._feed("az2 joglit 0")
    view.tick(time.monotonic())
    assert ring not in view.layers
    view.link._feed("az2 joglit 1")
    view.tick(time.monotonic())
    assert ring in view.layers


def test_the_jog_ring_is_red_while_the_deck_is_on_air(az_app):
    view = az_app.decks[0]
    ring = next(c.name for c in view.jog_rings if c.deck == 2)
    view.link._feed("az2 state pnl " + bytes(0x38).hex())
    for sent, levels in (("1", (2, 0)), ("2", (0, 2)), ("0", (0, 0)), ("2", (0, 2))):
        view.link._feed("az2 joglit " + sent)
        view.tick(time.monotonic())
        assert view.jog_ring_lit[ring] == levels


def test_a_pad_goes_dark_again_when_the_frame_clears_its_colour(az_app):
    from players.xdjaz import actions as xdjaz_actions

    view = az_app.decks[0]
    three = xdjaz_actions.PAD_LAMPS["pad_3"]
    frame = bytearray(0x38)
    frame[three:three + 3] = bytes((0, 0, 255))
    view.link._feed("az1 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())
    assert "pad_3 1" in view.layers
    view.link._feed("az1 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    assert "pad_3 1" not in view.layers and view.pad_rgb["pad_3 1"] == (0, 0, 0)


def test_the_master_and_quantize_status_leds_light_from_the_lamp_frame(az_app):
    view = az_app.decks[0]
    frame = bytearray(0x38)
    frame[0x00] = 0x20          # master is (0x00, 0x20)
    frame[0x02] = 0x08          # quantize is (0x02, 0x08)
    view.link._feed("az1 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())
    assert {"master 1", "quantize 1"} <= view.lit


def test_the_centred_tempo_fader_snaps_to_its_middle_and_a_plain_fader_does_not(az_app):
    view = az_app.decks[0]
    tempo = control(view, "tempo 1")
    assert tempo.center
    view.down(middle(view, tempo, 0.505))
    view.up((0, 0))
    assert view.levels["tempo 1"].pos == 0.5
    view.down(middle(view, tempo, 0.8))
    view.up((0, 0))
    assert view.levels["tempo 1"].pos == pytest.approx(0.8, abs=0.01)
    fader = control(view, "ch1_fader 1")
    assert not fader.center
    view.down(middle(view, fader, 0.505))
    view.up((0, 0))
    assert view.levels["ch1_fader 1"].pos == pytest.approx(0.505, abs=0.01)


def test_a_level_a_controller_moves_is_drawn_there_and_not_sent_back(az_app):
    view = az_app.decks[0]
    fader, tempo = view.levels["ch1_fader 1"], view.levels["tempo 2"]
    sent = []
    fader.send = tempo.send = sent.append
    view.link._feed("az1 sent " + fader.action.at(0.9))
    view.link._feed("az1 sent " + fader.action.at(0.25))
    view.link._feed("az2 sent " + tempo.action.at(0.75))
    view.tick(time.monotonic())
    assert fader.pos == pytest.approx(0.25, abs=0.01) and tempo.pos == pytest.approx(0.75, abs=0.01)
    assert view.levels["tempo 1"].pos == 0.5
    assert sent == []


def test_the_on_jog_display_lights_slip_and_master_from_the_decks_lamps(az_app):
    from players.xdjaz import actions as xdjaz_actions

    view = az_app.decks[0]
    view.link._feed("az1 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    dark = pygame.image.tobytes(view.layers["jog 1 display"][0], "RGBA")
    frame = bytearray(0x38)
    for role in ("slip", "master"):
        byte, mask = xdjaz_actions.LAMPS[role]
        frame[byte] |= mask & 0xAA
    view.link._feed("az1 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())
    assert view.jog_step["jog 1"][1] == {"slip", "master"}
    assert pygame.image.tobytes(view.layers["jog 1 display"][0], "RGBA") != dark


def test_the_on_jog_pointer_follows_the_playback_position_the_deck_sends(az_app):
    from app import face_view

    view = az_app.decks[0]
    view.link._feed("az1 state pnl " + bytes(0x38).hex())
    steps = view.art.JOG_POINTER_STEPS
    view.link._feed("az1 jogpos %d" % round(face_view.POSITION_TURN_S * 1000 / 4))
    view.tick(time.monotonic())
    assert view.jog_step["jog 1"][0] == steps // 4
    view.link._feed("az1 jogpos %d" % round(face_view.POSITION_TURN_S * 1000 * 10.5))
    view.tick(time.monotonic())
    assert view.jog_step["jog 1"][0] == steps // 2


def test_eq_trim_and_color_knobs_have_a_centre_detent_unless_the_face_says_not():
    for name in FACE.consoles():
        for c in FACE.load(name).controls:
            if c.shape == FACE.Shape.KNOB and FACE.CENTRED_KNOB.search(c.action):
                assert c.center, (name, c.name)
    plain = FACE._control({"action": "ch1_eq_hi", "knob": [1, 1, 1], "center": False})
    assert not plain.center
    assert not FACE._control({"action": "master_level", "knob": [1, 1, 1]}).center


def test_a_centred_knob_snaps_to_its_middle_near_it_and_when_wheeled_across_it(az_app):
    view = az_app.decks[0]
    eq = control(view, "ch1_eq_mid 1")
    level = view.levels[eq.name]
    level.set(0.49)
    assert level.pos == 0.5
    level.set(0.61)
    while level.pos > 0.5:
        view.wheel(middle(view, eq), -1)
    assert level.pos == 0.5
    view.wheel(middle(view, eq), -1)
    assert level.pos < 0.5


def test_a_double_click_puts_a_knob_or_fader_back_at_rest_and_sends_it(az_app):
    view = az_app.decks[0]
    for name, moved in (("ch1_eq_low 1", 0.0), ("ch1_fader 1", 0.2), ("tempo 1", 0.9)):
        c = control(view, name)
        view.levels[name].set(moved)
        view.sent.clear()
        for _ in range(2):
            view.down(middle(view, c, moved))
            view.up((0, 0))
        assert view.levels[name].pos == c.rest, name
        assert view.sent[-1].endswith(" " + view.player.resolve(c.action).at(c.rest)), name


def test_a_second_click_elsewhere_or_late_is_no_double_click():
    from app import controls as C

    click = C.DoubleClick()
    assert not click.hit("knob", (10, 10), 1.0)
    assert not click.hit("knob", (30, 10), 1.1)
    assert not click.hit("knob", (30, 10), 2.0)
    assert click.hit("knob", (31, 11), 2.2)
    assert not click.hit("knob", (31, 11), 2.3)


def test_a_double_click_on_a_cdj_tempo_slider_centres_it(app):
    deck = app.decks[0]
    x, top, bottom = deck.face.slider[:3]
    at = (x * deck.scale, (top + (bottom - top) * 0.9) * deck.scale)
    for _ in range(2):
        deck.down(at)
        deck.up((0, 0))
    assert deck.slider.pos == 0.5 and deck.sent[-2:] == ["0x04:128:0:lvl", "0x05:0:0:lvl"]


def test_the_jog_centre_display_is_host_drawn_over_the_platter_when_the_deck_is_up(az_app):
    view = az_app.decks[0]
    assert "jog 1 display" not in view.layers       # nothing published yet
    view.link._feed("az1 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    order = list(view.layers)
    assert "jog 1 display" in order
    # Drawn after its platter layer, so it composites above it, not under.
    assert order.index("jog 1 display") > order.index("jog 1")


def test_a_deck_whose_mcu_draws_its_jog_display_shows_that_lcd_whole(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "xdjaz", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--jog-screen", "2=1", "--hidden"]))
    try:
        view = a.decks[0]
        lcd = view.jog_screens[2]
        lcd.down_since = time.monotonic() + 3600        # its MCU is starting
        view.link._feed("az2 state pnl " + bytes(0x38).hex())
        view.tick(time.monotonic())
        assert "jog 2 display" not in view.layers       # dark until the MCU has drawn
        with lcd.lock:
            lcd.frame = Image.new("RGB", (320, 240), (0, 0, 255))
            lcd.frame.paste((255, 128, 0), (0, 0, 90, 50))
            lcd._publish()
        view.tick(time.monotonic())
        assert "jog 2 display" in view.layers
        # Turned round, as the panel is mounted: the top left lands bottom right.
        picture = view.jog_pictures["jog 2"][1]
        assert picture.getpixel((300, 220)) == (255, 128, 0)
        assert picture.getpixel((20, 20)) == (0, 0, 255)
        lcd.down_since = time.monotonic() - 60          # it stopped: the face draws the display
        view.tick(time.monotonic())
        assert "jog 2 display" in view.layers
        assert view.jog_step["jog 2"][2] is None
    finally:
        a.close()


def test_the_opusquads_deck_displays_show_their_mcus_lcd_on_the_glass_beside_the_deck(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "opusquad", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--jog-screen", "1=1", "--jog-screen", "2=1", "--hidden"]))
    try:
        view = a.decks[0]
        lcd = view.jog_screens[2]
        lcd.down_since = time.monotonic() + 3600        # its MCU is starting

        def draw(size, colour):
            with lcd.lock:
                lcd.frame = Image.new("RGB", size, colour)
                lcd._publish()
            view.tick(time.monotonic())

        view.tick(time.monotonic())
        assert "deck screen 2" not in view.layers       # dark until the MCU has drawn
        draw((640, 480), (200, 200, 200))
        assert "deck screen 2" not in view.layers       # the note QEMU shows until the LCD is set up
        draw((480, 272), (255, 128, 0))
        sprite, pos = view.layers["deck screen 2"]
        x0, y0, x1, y1 = [v * view.px for v in view.face.deck_screens[1].box]
        assert pos == (round(x0), round(y0)) and sprite.get_size() == (round(x1) - round(x0), round(y1) - round(y0))
        assert sprite.get_at((5, 5))[:3] == (255, 128, 0)
        assert "deck screen 1" not in view.layers
        picture = Image.new("RGB", (480, 272))
        picture.paste((0, 200, 0), (0, 0, 480, 136))    # drawn in the LCD's top half: its panel is in head down
        with lcd.lock:
            lcd.frame = picture
            lcd._publish()
        view.tick(time.monotonic())
        sprite = view.layers["deck screen 2"][0]
        assert sprite.get_at((5, 5))[:3] == (0, 0, 0)
        assert sprite.get_at((5, sprite.get_height() - 5))[:3] == (0, 200, 0)
        view.tick(time.monotonic())
        assert view.layers["deck screen 2"][0] is sprite        # an unchanged picture is not drawn again
        lcd.down_since = time.monotonic() - 60          # it stopped: the glass goes dark
        view.tick(time.monotonic())
        assert "deck screen 2" not in view.layers
    finally:
        a.close()


def test_the_opusquads_deck_display_boxes_are_its_glass_windows_in_the_lcds_shape():
    face = FACE.load("opusquad")
    windows = [tuple(p[0]) for p in face.plates if p[1] == "window"]
    assert [s.box for s in face.deck_screens] == windows and [s.deck for s in face.deck_screens] == [1, 2]
    for s in face.deck_screens:
        x0, y0, x1, y1 = s.box
        assert (x1 - x0) / (y1 - y0) == pytest.approx(s.size[0] / s.size[1], rel=0.01)


@pytest.mark.parametrize("model, tag", [("xdjxz", "xz"), ("xdjrx3", "rx3")])
def test_an_imx6_players_jog_lcd_is_shown_the_way_up_its_cpu_draws_it(tmp_path, monkeypatch, model, tag):
    from PIL import Image

    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--jog-screen", "1=1", "--hidden"]))
    try:
        view = a.decks[0]
        lcd = view.jog_screens[1]
        lcd.down_since = time.monotonic() + 3600
        view.link._feed(tag + "1 state pnl " + bytes(0x38).hex())
        with lcd.lock:
            lcd.frame = Image.new("RGB", (320, 240), (0, 0, 255))
            lcd.frame.paste((255, 128, 0), (0, 0, 90, 50))
            lcd._publish()
        view.tick(time.monotonic())
        assert "jog 1 display" in view.layers
        assert view.jog_pictures["jog 1"][1].getpixel((20, 20)) == (255, 128, 0)
    finally:
        a.close()


@pytest.mark.parametrize("model, tag", [("xdjxz", "xz"), ("xdjrx3", "rx3")])
def test_an_imx6_players_jog_display_shows_the_artwork_the_player_sends(tmp_path, monkeypatch, model, tag):
    import base64
    import io

    from PIL import Image

    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    try:
        view = a.decks[0]
        view.link._feed(tag + "1 state pnl " + bytes(0x38).hex())
        view.tick(time.monotonic())
        assert view.jog_step["jog 1"][2] is None
        out = io.BytesIO()
        Image.new("RGB", (240, 240), (220, 20, 20)).save(out, "JPEG")
        view.link._feed(tag + "1 jog jpeg 1 0 1 " + base64.b64encode(out.getvalue()).decode())
        view.tick(time.monotonic())
        assert view.jog_step["jog 1"][2] is not None
    finally:
        a.close()


def test_the_az_jog_is_a_screen_with_a_ring_light():
    from app import controls as C
    from app.console_art import ConsoleArt

    face = FACE.load("xdjaz")
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    assert jog.display == "screen" and jog.ring == "white"
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})
    # The pointer turns with the counter.
    top, _ = art.jog_display_sprite(jog, 0.0)
    right, _ = art.jog_display_sprite(jog, 0.25)
    assert top.size == right.size and top.tobytes() != right.tobytes()
    lit, _ = art.ring_light_sprite(jog, 2)
    assert lit.getbbox()


def test_the_az_jog_ring_lights_white_and_stays_steady_through_the_deck_blink(az_app):
    view = az_app.decks[0]
    view.link._feed("az1 state pnl " + bytes(0x38).hex())
    view.tick(time.monotonic())
    assert view.jog_ring_lit["jog 1"] == (2, 0)
    order = list(view.layers)
    assert order.index("jog 1") < order.index("jog 1 ring") < order.index("jog 1 display")

    frame = bytearray(0x38)
    frame[0x03] = 0x2a                   # playing, with byte 3's ever-present blink on
    view.link._feed("az1 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())
    assert view.jog_ring_lit["jog 1"] == (2, 0)


def test_keyboard_shift_holds_the_face_shift_control(az_app):
    view = az_app.decks[0]
    view.shift(True)
    assert "shift 1" in view.layers and "shift 2" in view.layers
    assert view.sent == ["az1 e1:0x80:hold", "az2 e1:0x80:hold"]
    view.shift(False)
    assert "shift 1" not in view.layers and "shift 2" not in view.layers
    assert view.sent[-2:] == ["az1 e1:0x80:rel", "az2 e1:0x80:rel"]


def test_the_app_routes_the_keyboard_shift_key_to_the_focused_face(az_app):
    view = az_app.decks[0]
    az_app.focus = view
    az_app._event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LSHIFT, window=az_app.window))
    assert "shift 1" in view.layers
    az_app._event(pygame.event.Event(pygame.KEYUP, key=pygame.K_RSHIFT, window=az_app.window))
    assert "shift 1" not in view.layers


def tap(app, key):
    for down in (True, False):
        app._event(pygame.event.Event(pygame.KEYDOWN if down else pygame.KEYUP, key=key, window=app.window))


def test_the_app_routes_keyboard_shortcuts_to_the_focused_console(az_app):
    view = az_app.decks[0]
    az_app.focus = view
    tap(az_app, pygame.K_x)                 # play deck 1
    tap(az_app, pygame.K_COMMA)             # cue deck 2
    az_app._event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, window=az_app.window))  # browse up
    tap(az_app, pygame.K_F2)                # deck_select 2 (not swallowed as an app key)
    assert view.sent == ["az1 e2:0x02:hold", "az1 e2:0x02:rel",
                         "az2 e2:0x04:hold", "az2 e2:0x04:rel",
                         "az1 m0x22:-1:add16",
                         "az2 e0:0x01:hold", "az2 e0:0x01:rel"]


def test_a_shortcut_the_console_plays_is_not_also_sent_to_the_guest(az_app, monkeypatch):
    view = az_app.decks[0]
    az_app.focus = view
    forwarded = []
    monkeypatch.setattr(view.screen, "key", lambda sym, down: forwarded.append((sym, down)))
    az_app._event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, window=az_app.window))
    tap(az_app, pygame.K_x)
    assert view.sent == ["az1 m0x22:-1:add16", "az1 e2:0x02:hold", "az1 e2:0x02:rel"]
    assert forwarded == []
    tap(az_app, pygame.K_F12)
    assert [down for _, down in forwarded] == [True, False]


def test_a_pressed_shortcut_lights_its_control_down(az_app):
    view = az_app.decks[0]
    az_app.focus = view
    az_app._event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_x, window=az_app.window))
    assert "play_pause 1" in view.layers
    az_app._event(pygame.event.Event(pygame.KEYUP, key=pygame.K_x, window=az_app.window))
    assert "play_pause 1" not in view.layers


def make_console(model, tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--relay", "127.0.0.1:1",
                            "--vnc-base", "1", "--hidden"]))
    view = a.decks[0]
    view.sent = []
    view.link.send = lambda tag, dg: view.sent.append(f"{tag} {dg}")
    return a


def test_the_opusquads_mixer_knobs_are_controls_only_when_its_dsp_runs(monkeypatch):
    monkeypatch.delenv("CDJ_MIXER_DSP", raising=False)
    still = FACE.load("opusquad")
    monkeypatch.setenv("CDJ_MIXER_DSP", "1")
    live = FACE.load("opusquad")
    added = {c.action for c in live.controls} - {c.action for c in still.controls}
    assert len(added) == 30 and {"ch1_fader", "ch4_eq_low", "crossfader", "master_level", "headphones_mixing",
                                   "headphones_level"} <= added
    assert len(live.controls) + len(live.parts) == len(still.controls) + len(still.parts)
    assert "beat_fx_select" in {c.action for c in still.controls}


@pytest.mark.parametrize("model,key,action,deck", [
    ("xdjaz", pygame.K_x, "play_pause", 1), ("xdjaz", pygame.K_z, "cue", 1),
    ("xdjxz", pygame.K_x, "play_pause", 1), ("xdjxz", pygame.K_COMMA, "cue", 2),
    ("cdj3000x", pygame.K_SPACE, "play_pause", 1), ("cdj3000x", pygame.K_c, "cue", 1),
    ("cdj1500x", pygame.K_SPACE, "play_pause", 1), ("cdj1500x", pygame.K_c, "cue", 1),
    ("djs1000", pygame.K_SPACE, "play_pause", 1), ("djs1000", pygame.K_p, "project", 1),
    ("tsp16", pygame.K_SPACE, "play_pause", 1), ("tsp16", pygame.K_RETURN, "select_push", 1),
    ("opusquad", pygame.K_x, "play_pause", 1), ("opusquad", pygame.K_COMMA, "cue", 2),
])
def test_a_console_shortcut_matches_a_click_on_the_same_control(model, key, action, deck,
                                                                tmp_path, monkeypatch):
    a = make_console(model, tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        c = control(view, f"{action} {deck}")
        view.down(middle(view, c))
        view.up((0, 0))
        clicked = list(view.sent)
        view.sent.clear()
        view.key(key, True)
        view.key(key, False)
        assert view.sent == clicked and clicked
    finally:
        a.close()


@pytest.mark.parametrize("model", ["djs1000", "tsp16"])
def test_a_click_on_a_samplers_pad_writes_both_its_sensor_words(model, tmp_path, monkeypatch):
    a = make_console(model, tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        for n in (1, 16):
            pad = view.player.resolve(f"pad_{n}")
            tag = f"{view.tag}1 "
            view.sent.clear()
            view.down(middle(view, control(view, f"pad_{n} 1")))
            assert view.sent == [tag + pad.hold_datagram()]
            view.up((0, 0))
            assert view.sent == [tag + pad.hold_datagram(), tag + pad.release_datagram()]
    finally:
        a.close()


@pytest.mark.parametrize("deck", [1, 2])
def test_the_opusquads_beat_jump_keys_send_their_decks_bits(deck, tmp_path, monkeypatch):
    a = make_console("opusquad", tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        for name in ("beat_jump_rev", "beat_jump_fwd"):
            key = view.player.resolve(name)
            view.sent.clear()
            view.down(middle(view, control(view, f"{name} {deck}")))
            view.up((0, 0))
            assert view.sent == [f"op{deck} {key.hold_datagram()}", f"op{deck} {key.release_datagram()}"]
    finally:
        a.close()


def test_the_cdj3000x_jog_ring_follows_the_levels_its_player_sends():
    from app import controls as C
    from players.cdj3000x import actions as X
    from app import relay_link
    from app.console_art import ConsoleArt

    face = FACE.load("cdj3000x")
    jog = next(c for c in face.controls if c.shape == FACE.Shape.JOG)
    art = ConsoleArt(0.5, face, {c.name: C.look_for(c.action, face.actions) for c in face.controls})

    def brightest(white, red):
        image = art.ring_light_sprite(jog, white, red)[0]
        return max(image.getdata(), key=lambda px: px[3])[:3]

    assert min(brightest(3, 0)) > 200
    r, g, b = brightest(0, 3)
    assert r > 200 and max(g, b) < 80

    st = relay_link.DeckState()
    frame = bytearray(0x3e)
    frame[X.JOG_RING] = 0xdc             # QUANTIZE lit, SLIP dim, the ring white
    st.pnl, st.seen = bytes(frame), time.monotonic()
    assert st.ring(X.JOG_RING) == (3, 0)
    frame[X.JOG_RING] = 0xd3
    st.pnl = bytes(frame)
    assert st.ring(X.JOG_RING) == (0, 3)


def test_a_tinted_console_is_dyed_and_keeps_its_black_and_its_colours():
    import dataclasses

    from app.console_art import TintedConsoleArt, make_console_art

    face = dataclasses.replace(FACE.load("opusquad"), tint=(33, 60, 86))
    art = make_console_art(0.5, face, {})
    assert isinstance(art, TintedConsoleArt)
    strip = Image.new("RGBA", (4, 1))
    for x, px in enumerate([(0, 0, 0, 255), (30, 30, 30, 255), (255, 255, 255, 255), (255, 40, 0, 90)]):
        strip.putpixel((x, 0), px)
    assert [art._dye(strip).getpixel((x, 0)) for x in range(4)] == \
        [(0, 0, 0, 255), (33, 60, 86, 255), (255, 255, 255, 255), (255, 40, 0, 90)]
    knob = next(c for c in face.controls + face.parts if c.shape == FACE.Shape.KNOB)
    assert art.knob_sprite(knob, 0.5)[0] is art.knob_sprite(knob, 0.5)[0]
    assert type(make_console_art(0.5, FACE.load("opusquad"), {})).__name__ == "ConsoleArt"


def test_a_rule_can_be_a_circle_or_an_arc_in_degrees_from_the_top():
    points, width, _ = FACE._rule({"circle": [10, 20, 5], "width": 0.5})
    assert points[0] == pytest.approx((30, 45)) and points[-1] == pytest.approx(points[0])
    assert width == 0.5 * FACE.UNITS_PER_MM
    points, _, ink = FACE._rule({"arc": [10, 20, 5, 90, 180], "width": 0.5, "ink": [1, 2, 3]})
    assert ink == (1, 2, 3)
    assert points[0] == pytest.approx((45, 60)) and points[-1] == pytest.approx((30, 75))


@pytest.mark.parametrize("model", ["djs1000", "tsp16"])
def test_the_samplers_picture_fills_their_glass(model):
    face = FACE.load(model)
    assert face.lcd == face.screen
    x0, y0, x1, y1 = face.screen
    assert (x1 - x0) / (y1 - y0) == pytest.approx(1.82, abs=0.03)


@pytest.mark.parametrize("model, tag", [("djs1000", "djs1"), ("tsp16", "tsp1")])
def test_a_finger_on_the_touch_strip_goes_where_the_mouse_does_until_it_is_let_go(model, tag, tmp_path, monkeypatch):
    a = make_console(model, tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        strip = control(view, "touch_strip 1")
        x0, top, x1, foot = strip.at
        x = (x0 + x1) / 2 * view.scale
        for _ in range(2):          # a second tap at the same place is a touch as the first
            view.down((x, (foot - 10) * view.scale))
            view.drag((x, top * view.scale))
            view.drag((x, (top - 40) * view.scale))
            view.up((x, top * view.scale))
        low = "r0x00:5:w8"
        assert view.sent == [f"{tag} {d}" for d in (low, "r0x01:0x80:hold", "r0x00:127:w8", "r0x01:0x80:rel")] * 2
        view.wheel((x, (top + foot) / 2 * view.scale), 1)
        assert len(view.sent) == 8 and strip.name not in view.layers
    finally:
        a.close()


@pytest.mark.parametrize("name", ["deck_select 1", "deck_select_3_4 1", "deck_select 2", "deck_select_3_4 2"])
def test_a_deck_key_not_chosen_is_drawn_dim_in_its_own_colour(name):
    from app.console_art import ConsoleArt

    face = FACE.load("xdjaz")
    art = ConsoleArt(1.0, face, {c.name: "live" for c in face.controls})
    lit, dim = (max(art.key_sprite(art.keys[name], on, False, "live")[0].convert("RGB").getdata(), key=sum)
                for on in (True, False))
    assert sum(lit) > 1.3 * sum(dim) > 100


def test_a_finger_on_the_x_pad_goes_from_left_to_right(tmp_path, monkeypatch):
    a = make_console("xdjaz", tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        x0, y0, x1, y1 = control(view, "x_pad 1").at
        y = (y0 + y1) / 2 * view.scale
        view.down(((x0 + 1) * view.scale, y))
        view.drag(((x1 + 20) * view.scale, y))
        view.up((x1 * view.scale, y))
        first, *rest = view.sent
        assert int(first.split(":")[1]) < 4
        assert rest == ["az1 " + d for d in ("m0x1c:0x01:hold", "m0x1d:127:w8", "m0x1c:0x01:rel")]
    finally:
        a.close()


@pytest.mark.parametrize("model, tag", [("xdjaz", "az"), ("xdjxz", "xz")])
def test_a_meter_shows_the_mixer_mcus_segments(model, tag, tmp_path, monkeypatch):
    a = make_console(model, tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        bars = view.player.METER_LAMPS
        shown = [m.level for m in view.face.meters]
        assert sorted(shown) == sorted(bars)
        block = bytearray(0x38)
        for at, bit in bars["ch1"][:3] + bars["ch1"][-1:]:
            block[at] |= bit
        page = view.link.state(tag + "mix")
        page.pnl, page.seen = bytes(block), time.monotonic()
        view._meters()
        assert view.meter_seg[shown.index("ch1")] == (0, 1, 2, 10)
        assert not any(view.meter_seg.get(i) for i, role in enumerate(shown) if role != "ch1")
    finally:
        a.close()


def test_the_xdjazs_chosen_effect_blinks_as_its_mixer_mcu_blinks_it(tmp_path, monkeypatch):
    a = make_console("xdjaz", tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        fx = [c for c in view.face.controls if c.group == "color_fx"]
        chosen = control(view, "color_fx_filter 1")
        x0, y0, x1, y1 = chosen.at

        def lit():
            view._light()
            return {c.name for c in fx} & view.lit
        view.down(((x0 + x1) / 2 * view.scale, (y0 + y1) / 2 * view.scale))
        # Nobody sends the lamps under the simple mix: the key pressed is lit.
        assert lit() == {chosen.name}
        page = view.link.state("azmix")
        for on in (True, False, True):
            block = bytearray(0x38)
            for c in fx:
                at, mask = view.player.LAMPS[c.lamp]
                block[at] = mask if on or c is not chosen else 0
            page.pnl, page.seen = bytes(block), time.monotonic()
            assert lit() == {c.name for c in fx if on or c is not chosen}
    finally:
        a.close()


def test_the_xdjazs_meters_show_the_simple_mixs_levels_while_its_mixer_mcu_sends_none(tmp_path, monkeypatch):
    a = make_console("xdjaz", tmp_path, monkeypatch)
    try:
        view = a.decks[0]
        shown = [m.level for m in view.face.meters]
        for deck, levels in ((1, (1.0, 1.0)), (3, (0.0, 1.0))):
            state = view.link.state("az%d" % deck)
            state.vu, state.vu_seen = levels, time.monotonic()
        view._meters()
        lit = {role for i, role in enumerate(shown) if view.meter_seg.get(i)}
        assert lit == {"ch1", "master_r"}
    finally:
        a.close()


def test_a_backlit_legend_and_a_pads_whole_face_light():
    from app.console_art import ConsoleArt

    face = FACE.load("tsp16")
    art = ConsoleArt(1.0, face, {c.name: "live" for c in face.controls})
    led = next(e for e in face.leds if e.text == "PITCH")
    off, lit = (max(art.led_sprite(led, level)[0].convert("RGB").getdata(), key=sum)
                for level in (FACE.LampLevel.OFF, FACE.LampLevel.LIT))
    assert sum(lit) > 3 * sum(off)
    pad = next(c for c in face.controls if c.action == "pad_1")
    dark, red = (art.rgb_sprite(pad, rgb, False)[0] for rgb in ((0, 0, 0), (255, 0, 0)))
    middle = dark.width // 2, dark.height // 2
    assert max(dark.getpixel(middle)[:3]) < 90
    assert red.getpixel(middle)[0] > 240

# What is printed round each rotary selector, by its stops from the first.
_EFFECTS = "DELAY,ECHO,PING PONG,SPIRAL,REVERB,TRANS,FILTER,FLANGER,PHASER,PITCH,SLIP ROLL,ROLL,VINYL BRAKE,HELIX"
_RX_EFFECTS = "DELAY,ECHO,SPIRAL,REVERB,TRANS,FLANGER,PITCH,ROLL"
_V10_SELECTORS = [None] * 6 + ["MIC,1,2,3,4,5,6,MASTER",
                               "DELAY,ECHO,PING PONG,SPIRAL,HELIX,REVERB,SHIMMER,FLANGER,PHASER,FILTER,TRANS,ROLL,PITCH,VINYL BRAKE"]
SELECTOR_STOPS = {
    "xdjaz": ["DELAY,ECHO,PING PONG,SPIRAL,HELIX,REVERB,FLANGER,PHASER,FILTER,TRIPLET FILTER,TRANS,ROLL,TRIPLET ROLL,MOBIUS"],
    "xdjxz": [_EFFECTS, "A,B,MIC 1,MIC 2,MIC 1/2,AUX,3,1,2,4,MASTER"],
    "xdjrx": [_RX_EFFECTS, "1,2,MIC,CF.1,CF.2,MASTER"],
    "xdjrx2": [_RX_EFFECTS, "B,A,MIC,AUX,1,2,MASTER"],
    "xdjrx3": [_EFFECTS, "A,B,MIC,AUX,1,2,MASTER"],
    "djm750mk2": [f"{usb},LINE,PHONO,RETURN" for usb in ("3/C", "1/A", "2/B", "4/D")]
    + ["DELAY,ECHO,PING PONG,SPIRAL,REVERB,TRANS,FLANGER,PITCH,ROLL,VINYL BRAKE,HELIX", "B,A,MIC,1,2,3,4,MASTER"],
    "djm850": ["DELAY,ECHO,UP ECHO,SPIRAL,REVERB,TRANS,FILTER,FLANGER,PHASER,ROBOT,SLIP ROLL,ROLL,REV ROLL,SND/RTN",
               "1,2,3,4,MIC,CF.A,CF.B,MASTER"],
    "djm450": ["DELAY,ECHO,SPIRAL,REVERB,TRANS,FLANGER,PITCH,ROLL", "B,A,MIC,AUX,1,2,MASTER"],
    "djma9": ["bluetooth,A,B,DIGITAL,LINE,PHONO,RETURN,USB"] * 4 + [None,
              "DELAY,ECHO,PING PONG,SPIRAL,HELIX,REVERB,FLANGER,PHASER,FILTER,TRIPLET FILTER,TRANS,ROLL,TRIPLET ROLL,MOBIUS"],
    "djms11": [None] * 2,
    "djms9": [None] * 2,
    "djmv10": _V10_SELECTORS, "djmv10lf": _V10_SELECTORS, "djmv5": ["MIC,1,2,3,MASTER"],
    "djm900nxs": [None] * 4 + [
        "DELAY,ECHO,SPIRAL,REVERB,TRANS,FILTER,FLANGER,PHASER,ROBOT,MELODIC,SLIP  ROLL,ROLL,REV ROLL,MIDI LFO",
        "1,2,3,4,MIC,CF.A,CF.B,MASTER"],
    "djm900nxs2": ["A,B,DIGITAL,LINE,PHONO,RETURN"] * 4 + [_EFFECTS, "B,A,MIC,1,2,3,4,MASTER"],
}


def _bearing(x, y):
    return math.degrees(math.atan2(x, -y))


def test_a_selector_points_at_the_name_of_each_of_its_stops():
    found = {}
    for model in FACE.consoles():
        face = FACE.load(model)
        for c in (*face.controls, *face.parts):
            if c.kind == "ringed" or c.kind.endswith("selector"):
                found.setdefault(model, []).append((face, c))
    assert {model: len(knobs) for model, knobs in found.items()} == {m: len(s) for m, s in SELECTOR_STOPS.items()}
    for model, knobs in found.items():
        for (face, c), names in zip(knobs, SELECTOR_STOPS[model]):
            if names is None:           # its names are printed twice, in parts of two sizes, or beside a symbol or a line
                continue
            names = names.split(",")
            cx, cy, r = c.at
            assert c.positions == len(names), model
            # The bearing of the point of each name nearest to the knob.
            at = {}
            for x, y, text, size, _style in face.printed:
                w, h = len(text) * size * 0.3, size * 0.35
                near = [min(max(0, v - half), v + half) for v, half in ((x - cx, w), (y - cy, h))]
                if text in names and math.hypot(*near) < r * 2.6 and math.hypot(*near) < at.get(text, (r * 9,))[0]:
                    at[text] = math.hypot(*near), _bearing(*near)
            assert set(at) == set(names), model
            for k, name in enumerate(names):
                points = c.sweep[0] + (c.sweep[1] - c.sweep[0]) * k / (len(names) - 1)
                off = {n: abs((b - points + 180) % 360 - 180) for n, (_, b) in at.items()}
                assert min(off, key=off.get) == name and off[name] < 16, (model, name, off)


def test_a_jogs_rev_and_fwd_arcs_go_round_the_jog():
    for model in FACE.consoles():
        with open(os.path.join(FACE.units.folder(model), "face.json"), encoding="utf-8") as f:
            data = json.load(f)
        turned = [c.get("jog") or c.get("encoder") for c in data["controls"]]
        centres = {tuple(t[:2]) for t in turned if t}
        arcs = [r["arc"] for r in data.get("rules", ()) if isinstance(r, dict) and "arrow" in r]
        assert all(tuple(arc[:2]) in centres for arc in arcs), model


def test_a_console_meter_follows_the_bits_the_player_lights():
    from players.xdjrx2 import actions as rx2
    from app.relay_link import DeckState

    state = DeckState()
    state.seen, state.pnl = time.monotonic(), bytes(4) + bytes([0x7F, 0x00, 0xFF, 0x0F])
    assert state.meter("channel", rx2.METERS) == pytest.approx(7 / 12)
    assert state.meter("master", rx2.METERS) == 1.0
    state.seen = float("-inf")
    assert state.meter("master", rx2.METERS) == 0.0


def test_the_opus_quads_mixer_rests_where_its_idle_frame_puts_it():
    from linux import image

    frame = bytes.fromhex(image.frame_hex(image.family_dir("rk3399-pdj") + "/frames/opusmixer.hex"))
    face = FACE.load("opusquad")
    drawn = {tuple(round(v / FACE.UNITS_PER_MM, 1) for v in c.at[:2]): c.rest for c in (*face.controls, *face.parts)
             if c.shape == FACE.Shape.KNOB or c.shape == FACE.Shape.FADER}
    # Zone, booth, master, beat FX level, then the faders of channels 1 to 4.
    for at, byte in (((56.4, 111.0), 0x44), ((56.3, 146.2), 0x3D), ((562.2, 193.3), 0x3B), ((562.2, 417.3), 0x3F),
                     ((443.3, 410.3), 0x49), ((482.3, 410.3), 0x4A), ((404.3, 410.3), 0x4B), ((521.3, 410.3), 0x4D)):
        assert drawn[at] == pytest.approx(frame[byte] / 255, abs=0.01), at


def test_the_drawn_mixer_sends_its_controls_and_lights_what_the_mixer_says():
    """The DJM-900NXS2 lights nothing for a key that is pressed, only what its
    main's frame has on, and goes dark when that stops."""
    a = V.App(V.parse_args(["--model", "djm900nxs2", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    try:
        view, sent = a.decks[0], []
        view.link.send = lambda tag, line: sent.append((tag, line)) or True
        assert view.health() == ("DJM-900NXS2", "Waiting for the mixer", False)
        view.link.sock = types.SimpleNamespace(close=lambda: None)
        assert view.health()[2] and "fps" not in view.health()[1]
        by = {c.action: c for c in view.face.controls}
        x0, y0, x1, y1 = by["ch2_fader"].at
        points = lambda x, y: (x * view.scale, y * view.scale)
        view.down(points(x1, y1))
        view.drag(points(x0, y0))
        view.up(points(x0, y0))
        assert sent[-1] == ("mx1", "p0x62:0:w10")
        sent.clear()
        tap = points(*by["beat_fx_tap"].at[:2])
        view.down(tap)
        view.tick(time.monotonic())
        assert sent == [("mx1", "p0x0d:0x08:hold")] and view.lit == set() and view.meter_seg == dict.fromkeys(range(6), ())
        view.up(tap)
        assert sent[1:] == [("mx1", "p0x0d:0x08:rel")]
        sent.clear()
        view._turn(by["beat_fx_time"], -2)
        assert sent == [("mx1", "p0x4e:-2:add16")]

        frame = bytearray(96)
        frame[4] = 1                    # started
        frame[0x27], frame[0x26], frame[0x0C] = 0x01, 0x20, 0x15    # TAP, the mic lamp blinking, three segments
        state = view.link.state("mx1")
        state.pnl, state.seen = bytes(frame), time.monotonic()
        view.tick(time.monotonic())
        assert view.lit == {by["beat_fx_tap"].name} and view.meter_seg[0] == (0, 1, 2) and not view.meter_seg[1]
        assert [led.lamp for i, led in enumerate(view.face.leds) if view.led_level.get(i)] == ["mic"]
        assert view.screen.shown["effect"] == "DELAY" and view.lcd is not None
        state.seen = float("-inf")
        view.tick(time.monotonic())
        assert view.lit == set() and view.meter_seg[0] == () and view.screen.shown is None
        view.link.sock = None
    finally:
        a.close()


def test_a_clear_key_has_its_colour_only_while_it_is_lit():
    from app.console_art import make_console_art

    face = FACE.load("djm900nxs2")
    art = make_console_art(1, face, {c.name: "live" for c in face.controls})
    colourful = lambda img: any(a > 200 and max(rgb) - min(rgb) > 25 for *rgb, a in zip(*[iter(img.convert("RGBA").tobytes())] * 4))
    keys = [c for c in face.controls if c.clear and c.color != "white"]
    assert {c.action for c in keys} >= {"beat_fx_tap", "ch1_cue", "beat_fx_on", "fx_quantize"}
    for c in keys:
        assert colourful(art.key_sprite(c, True, False, "live")[0]), c.name
        assert not any(colourful(art.key_sprite(c, False, down, "live")[0]) for down in (False, True)), c.name


def test_a_lamp_in_a_ports_cover_is_drawn_over_it():
    from app.console_art import make_console_art

    face = FACE.load("djm900nxs2")
    body = make_console_art(1, face, {c.name: "live" for c in face.controls}).body()
    x0, y0, x1, y1 = next(led.at for led in face.leds if len(led.at) == 4 and not led.text)
    r, g, b = body.getpixel((int((x0 + x1) / 2), int((y0 + y1) / 2)))
    assert g > r + 10 and g > b + 30    # unlit green, not the cover's grey


def hand(degrees_at, moves_s, clock, secs, model="opusquad"):
    """A hand at degrees_at(t) on the drawn jog of `model`, its mouse reporting `moves_s`
    times a second to an app that looks every 17 ms, by a clock that steps by `clock`.
    The jog's pump runs every 10 ms. Yields (t, degrees of the hand, of the platter)."""
    from app import controls
    from midi import cdj_actions
    platter = cdj_actions.resolve("jog", model=model).platter()
    jog = controls.Jog(lambda datagram: None, platter)

    def seen(t):
        return 1 + (t // clock * clock if clock else t)
    moves, was, look = 0, 0.0, 0.0
    for i in range(1, int(secs / 0.01)):
        t = i * 0.01
        if t >= look:
            look += 0.017
            while (moves + 1) / moves_s <= t:
                moves += 1
                at = degrees_at(moves / moves_s)
                if at != was:
                    jog.turn(at - was, seen(t))
                was = at
        jog.pump(seen(t))
        yield t, degrees_at(t), platter.position / 3240 * 360, platter


RATES = pytest.mark.parametrize("moves_s", (60, 125, 500, 1000))
CLOCKS = pytest.mark.parametrize("clock", (0, 0.0156))


@RATES
@CLOCKS
@pytest.mark.parametrize("speed", (0.25, 1, 2, 5))
def test_the_drawn_platter_turns_with_the_hand(moves_s, clock, speed):
    for t, asked, turned, platter in hand(lambda t: 200 * speed * t, moves_s, clock, 2):
        if t > 0.3:                     # never further behind than the time a move is spread over, and a look
            assert -2 < asked - turned < 200 * speed * 0.12 + 2


@RATES
@CLOCKS
def test_the_drawn_platter_stands_when_the_hand_does(moves_s, clock):
    """Two turns a second for half a second, then a hand held still on it."""
    for t, asked, turned, platter in hand(lambda t: 720 * min(t, 0.5), moves_s, clock, 1):
        assert turned < 361
        if t > 0.65:
            assert turned == pytest.approx(360, abs=1.5)
    assert not platter.moving


@RATES
@CLOCKS
def test_a_fast_flick_of_the_drawn_platter_goes_as_far_as_the_hand(moves_s, clock):
    """A quarter turn in 50 ms, back and forth: a scratch."""
    def flicks(t):
        k, part = divmod(t, 0.2)
        share = min(part / 0.05, 1)
        return 90 * (share if k % 2 == 0 else 1 - share)
    for t, asked, turned, platter in hand(flicks, moves_s, clock, 1.2):
        if t % 0.2 > 0.18:
            assert turned == pytest.approx(asked, abs=1.5)


@pytest.mark.parametrize("model, at", [("cdj2000nxs", 6), ("cdj2000", 5)])
def test_the_older_jog_ring_takes_white_from_the_low_bits_and_red_from_the_next(model, at):
    a = make_app(model)
    try:
        deck = a.decks[0]
        deck.screen.take_frame = lambda: None
        now = time.monotonic()
        # At rest, on air, the dark half of the end-of-track flash; the high bits are other lamps.
        for byte, levels in ((0x73, (3, 0)), (0x7C, (0, 3)), (0x70, (0, 0)), (0x71, (1, 0))):
            frame = bytearray(24)
            frame[at] = byte
            deck.link.pages[1] = bytes(frame), now
            deck.tick(now)
            assert deck.ring == levels and bool(deck.ring_layer) == any(levels)
    finally:
        a.close()


def show(view, tests):
    """The view after a frame, on every page, in which each (byte, mask) test holds."""
    frame = bytearray(0x90)
    for test in tests:
        for byte, mask in test if isinstance(test, list) else [test[:2]]:
            if mask > 0:
                size = (mask.bit_length() + 7) // 8
                bits = int.from_bytes(frame[byte:byte + size], "little") | mask
                frame[byte:byte + size] = bits.to_bytes(size, "little")
    now = time.monotonic()
    if hasattr(view, "player"):
        for page in ("1", "2", getattr(view.player, "MIXER_LAMP_PAGE", "1")):
            view.link._feed(f"{view.tag}{page} state pnl {frame.hex()}")
    else:
        view.link.pages[1] = bytes(frame), now
    view.tick(now)
    return view


def light(img):
    """How bright it looks: a glow's nearly clear edge counts for as much as it shows."""
    return sum(sum(px[:3]) * px[3] for px in img.convert("RGBA").getdata())


TWO_LEVELS = {
    "cdj2000nxs": {"PC", "LINK", "USB", "SD", "DISC", "BROWSE", "TAG LIST", "INFO", "MENU", "SYNC", "MASTER"},
    "cdj2000": {"LINK", "USB", "SD", "DISC", "BROWSE", "TAG LIST", "INFO", "MENU"},
    "cdj900nxs": {"SYNC", "MASTER", *(f"BEAT DIVIDE {part}" for part in ("3/4", "1/3", "1/2", "1/4", "1/8"))},
}


@pytest.mark.parametrize("model", sorted(TWO_LEVELS))
def test_a_cdjs_two_level_lamp_is_dim_between_dark_and_lit(model):
    two_level_lamps(model, TWO_LEVELS[model])


def two_level_lamps(model, names):
    a = make_app(model)
    try:
        deck = a.decks[0]
        deck.screen.take_frame = lambda: None
        keys = [k for k in deck.face.keys if k.dim]
        assert {k.name for k in keys} == names
        show(deck, [(k.lamp[0], k.dim) for k in keys])
        assert (deck.lit, deck.dim) == (set(), names) and deck.dim <= set(deck.key_layers)
        # Lit is the upper bit, with the lower one or without.
        show(deck, [(k.lamp[0], k.dim | k.lamp[1]) for k in keys])
        assert (deck.lit, deck.dim) == (names, set())
        show(deck, [])
        assert not deck.lit | deck.dim | set(deck.key_layers)
    finally:
        a.close()


@pytest.mark.parametrize("model", ["cdj1500x", "cdj3000", "cdj3000x", "djs1000", "omnisduo", "opusquad", "tsp16",
                                   "xdjaz", "xdjrr"])
def test_a_lamp_the_player_sends_dim_is_drawn_dim(model, tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", model, "--relay", "127.0.0.1:1", "--vnc-base", "1", "--hidden"]))
    try:
        view = a.decks[0]
        dims = view.player.DIM_LAMPS
        assert set(dims) <= set(view.player.LAMPS)
        keys = {c.name for c in view.face.controls if c.lamp in dims}
        lights = {i: led for i, led in enumerate(view.face.leds) if led.lamp in dims}
        assert keys or lights
        show(view, dims.values())
        assert view.dim == keys and not view.lit & keys and keys <= set(view.layers)
        levels = {i: view.led_level.get(i, led.rest) for i, led in lights.items()}
        assert set(levels.values()) <= {FACE.LampLevel.DIM}
        for name in keys:
            c = view.by_name[name]
            off, dim, lit = (light(img) for img, _ in (view.art.key_sprite(c, False, False, "live"),
                                                       view.art.dim_sprite(c, "live"),
                                                       view.art.key_sprite(c, True, False, "live")))
            assert off < dim < lit, name
        show(view, [view.player.LAMPS[role] for role in dims])
        assert not view.dim and view.lit == keys
        show(view, [])
        assert not view.dim | view.lit
        # Dark, also for a light the face draws dim until the player is up.
        assert all(view.led_level.get(i, led.rest) == FACE.LampLevel.OFF for i, led in lights.items())
    finally:
        a.close()


@pytest.mark.parametrize("model, white, red", [("cdj2000nxs", 0x03, 0x0C), ("cdj2000", 0x03, 0x0C)])
def test_the_jog_ring_is_drawn_white_red_on_air_and_dark_in_its_flash(model, white, red):
    a = make_app(model)
    try:
        deck = a.decks[0]
        deck.screen.take_frame = lambda: None
        colours = []
        for bits in (white, red, 0):
            show(deck, [(deck.face.jog_ring, bits)] if bits else [])
            surf = deck.ring_layer[0] if deck.ring_layer else None
            raw = pygame.image.tobytes(surf, "RGBA") if surf else b""
            colours.append(max(zip(*[iter(raw)] * 4), key=lambda px: px[3] * sum(px[:3]))[:3] if surf else None)
        (r, g, b), (r2, g2, b2), dark = colours
        assert min(r, g, b) > 180 and r2 > 180 > 2 * max(g2, b2) and dark is None
    finally:
        a.close()


@pytest.mark.parametrize("model", ["cdj2000", "cdj2000nxs"])
def test_a_hot_cue_key_lights_in_the_colour_of_its_bit(model):
    app = make_app(model)
    try:
        deck, now = app.decks[0], time.monotonic()
        deck.screen.take_frame = lambda: None
        looks = {}
        for name, bits in (("HOT CUE A", (0x01, 0x04, 0x02)), ("HOT CUE B", (0x08, 0x20, 0x10)),
                           ("HOT CUE C", (0x40, 0x100, 0x80))):
            for look, bit in zip(("cue", "loop", "recording"), bits):
                deck.link.pages[1] = bit.to_bytes(2, "little") + bytes(22), now
                deck.tick(now)
                assert deck.lit == {name}
                looks.setdefault(look, set()).add(deck.key_rgb[name])
        green, amber, red = (next(iter(looks[look])) for look in ("cue", "loop", "recording"))
        assert all(len(colors) == 1 for colors in looks.values())       # the same on all three keys
        assert green[1] > green[0] > green[2] and red[0] > 2 * red[1] and amber[0] > amber[1] > amber[2]
        deck.link.pages[1] = bytes(24), now
        deck.tick(now)
        assert not deck.lit and not deck.key_rgb
    finally:
        app.close()


@pytest.mark.parametrize("model", ["cdj2000", "cdj2000nxs", "cdj900", "cdj900nxs"])
def test_the_usb_ports_lamp_is_a_page_of_its_own(model):
    """A pin of MAIN's own drives it, which the board publishes as page 3."""
    app = make_app(model)
    try:
        deck, now = app.decks[0], time.monotonic()
        deck.screen.take_frame = lambda: None
        deck.link.pages[1] = bytes(40), now
        deck.link.pages[3] = b"\x01", now
        deck.tick(now)
        assert len(deck.badge_layers) == 1
        deck.link.pages[3] = b"\x00", now
        deck.tick(now)
        assert not deck.badge_layers
    finally:
        app.close()


def test_the_cdj2000nxs2_draws_its_lamps_dark_dim_and_lit():
    app = V.App(V.parse_args(["--model", "cdj2000nxs2", "--decks", "1", "--relay", "127.0.0.1:1",
                              "--vnc-base", "1", "--hidden"]))
    try:
        deck, state = app.decks[0], app.decks[0].link.state
        deck.screen.take_frame = lambda: None

        def shown(bits):
            frame = bytearray(40)
            for off, mask in bits:
                frame[off] |= mask
            state.pnl, state.seen = bytes(frame), time.monotonic()
            deck.tick(time.monotonic())
            return deck.compose()

        deck.tick(time.monotonic())
        assert not deck.badge_layers            # before the first frame the body is as printed
        dark = shown([])
        assert not deck.lit and not deck.dim and set(deck.badge_layers) == {"VINYL", "CDJ", "REV"}
        assert dark
        two_level = {"sd", "usb", "link", "pc", "disc", "browse", "tag_list", "info", "menu", "sync", "master"}
        shown([(3, 0x55), (4, 0x45), (5, 0x55)])
        assert not deck.lit and deck.dim == two_level
        shown([(3, 0xFF), (4, 0xCF), (5, 0xFF)])
        assert deck.lit == two_level and not deck.dim
        shown([(0, 0x74), (1, 0xC2), (2, 0xA0)])
        assert deck.lit == {"loop_in", "loop_out", "reloop", "quantize", "eject", "bank_rev", "bank_fwd"}
        assert set(deck.badge_layers) == {"CDJ"}        # VINYL and REV are lit, as the body has them
    finally:
        app.close()

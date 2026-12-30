# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj400/: the CDJ-400's face -- keys and lamps by the 24-byte RX
packet and the 114-byte TX frame, its own art (faceplate.svg) with the jog's
LED ring and the indicators, and a VFD drawn from the panel frame -- drawn off
screen and driven through the view's own mouse handlers."""
import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (EMU, os.path.join(EMU, "app")):
    if path not in sys.path:
        sys.path.insert(0, path)

from players.cdj400 import art as cdj400_art  # noqa: E402
from players.cdj400 import vfd as cdj400_vfd  # noqa: E402
import face as FACE  # noqa: E402
import virtual_deck as V  # noqa: E402


@pytest.fixture(autouse=True)
def art_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))


def make_app(model):
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--panel-port", "1", "--vnc-base", "1", "--hidden"]))
    deck = a.decks[0]
    deck.sent = []
    deck.link.send = lambda tag, dg: deck.sent.append(dg)
    return a


CDJ400_KEYS = {
    "USB": (0x0F, 0x01), "DISC": (0x0F, 0x02), "TRACK -": (0x0F, 0x04), "TRACK +": (0x0F, 0x08),
    "SEARCH +": (0x0F, 0x10), "SEARCH -": (0x0F, 0x20),
    "LOOP DIVIDE LEFT": (0x0E, 0x01), "LOOP DIVIDE RIGHT": (0x0E, 0x02), "RELOOP / EXIT": (0x0E, 0x04),
    "LOOP OUT": (0x0E, 0x08), "LOOP IN": (0x0E, 0x10), "PLAY/PAUSE": (0x0E, 0x20), "CUE": (0x0E, 0x40),
    "DIRECTION REV": (0x0E, 0x80),
    "CALL": (0x11, 0x01), "MEMORY": (0x11, 0x02), "DISC EJECT": (0x11, 0x04), "BACK": (0x11, 0x08),
    "MASTER TEMPO": (0x10, 0x01), "TEMPO RANGE": (0x10, 0x02), "VINYL MODE": (0x10, 0x04),
    "HOLD": (0x12, 0x01), "WAH": (0x12, 0x02), "ROLL / TRANS": (0x12, 0x04), "JET / BUBBLE": (0x12, 0x08),
    "TEXT MODE / UTILITY": (0x12, 0x10), "TIME MODE / AUTO CUE": (0x12, 0x20), "ROTARY PUSH": (0x0C, 0x01),
}
CDJ400_LAMPS = {
    "USB": (105, 0x01), "DISC": (105, 0x02),
    "PLAY/PAUSE": (105, 0x10), "CUE": (105, 0x08), "DIRECTION REV": (105, 0x04), "VINYL MODE": (105, 0x40),
    "LOOP IN": (104, 0x10), "LOOP OUT": (104, 0x08), "RELOOP / EXIT": (104, 0x04), "MASTER TEMPO": (105, 0x80),
    "WAH": (104, 0x20), "ROLL / TRANS": (104, 0x40), "JET / BUBBLE": (104, 0x80),
}


def test_cdj400_face_loads_from_its_own_folder_and_names_its_screen():
    assert "cdj400" in FACE.available()
    face = FACE.load("cdj400")
    assert face.title == "CDJ-400" and face.display == "players.cdj400.vfd.Vfd400"
    assert face.frame == (800, 320) and not face.touch
    assert not FACE.load("cdj850").display


def test_cdj400_keys_send_the_bits_of_the_rx_packet():
    face = FACE.load("cdj400")
    wired = {k.name: (k.off, k.mask) for k in face.keys if k.wired}
    assert wired == CDJ400_KEYS                  # POWER has no RX bit
    assert not face.key_named("POWER").wired
    assert face.key_named("PLAY/PAUSE").datagram("hold") == "0x0e:32:0:hold"
    assert face.key_named("DISC EJECT").datagram("rel") == "0x11:4:0:rel"
    assert face.turn_datagram(-1) == "0x02:-1:0:rot"


def test_cdj400_lamps_follow_the_tx_frame():
    import panel_link
    face = FACE.load("cdj400")
    assert {k.name: k.lamp for k in face.keys if k.lamp} == CDJ400_LAMPS
    link = panel_link.PanelLink(1)
    for name, (off, mask) in CDJ400_LAMPS.items():
        frame = bytearray(114)
        frame[off] = mask
        link.pages[1] = bytes(frame), time.monotonic()
        # Keys that share the bit light together, but the named key does.
        assert name in {k.name for k in face.keys if k.lamp and link.lit(*k.lamp)}, name
        assert sum(1 for k in face.keys if k.lamp and link.lit(*k.lamp)) == 1, name
    frame, seen = link.pages[1]
    link.pages[1] = frame, seen - 4
    assert not any(link.lit(*k.lamp) for k in face.keys if k.lamp)
    link.close()


def test_cdj400_jog_slider_and_selector_report_where_the_board_reads_them():
    import controls as C
    face = FACE.load("cdj400")
    assert face.rotary_off == 2
    assert face.slider_off == 4 and face.slider_invert
    sent = []
    slider = C.WordSlider(sent.append, face.slider_off, invert=face.slider_invert)
    slider.set(1.0)                      # the '+' end: a small word
    assert sent == ["0x06:128:0:lvl", "0x07:0:0:lvl", "0x04:0:0:lvl", "0x05:0:0:lvl"]
    jog = C.Jog(sent.append, **face.jog_counter)
    assert (jog.platter.pos_off, jog.platter.period_off, jog.platter.bits_off) == (8, 10, 12)
    assert (jog.platter.touch_key.off, jog.platter.touch_key.mask) == (12, 0x20)
    turn = jog.platter.nominal_tps * 360 / jog.NOMINAL_DEG_S * jog.platter.pulses_per_tick
    assert turn == pytest.approx(3600)
    assert jog.platter.nominal_period == pytest.approx(370.37)
    sent.clear()
    t = time.monotonic()
    jog.turn(12.0, t)
    jog.release(t + 0.05)
    motion = [d for d in sent if d.startswith("0x0c:")]
    assert motion and set(motion) == {"0x0c:128:150:or"}      # moving, and no direction bit
    assert any(d.startswith("0x08:") for d in sent) and any(d.startswith("0x0a:") for d in sent)
    # 1x nominal speed (200 deg/s = 2000 counts/s) crosses the >= 42 counts / 60 ms pitch-bend gate.
    assert jog.platter.nominal_tps * 0.06 >= 42
    # Reverse is the counter going down: no bit tells it.
    sent.clear()
    jog.turn(-12.0, t + 1)
    jog.pump(t + 1.05)
    assert {d for d in sent if d.startswith("0x0c:")} == {"0x0c:128:150:or"}
    jog.stop()


def test_cdj850_jog_keeps_the_direction_bit():
    import controls as C
    for model in ("cdj850",):
        sent = []
        jog = C.Jog(sent.append, **FACE.load(model).jog_counter)
        t = time.monotonic()
        jog.turn(12.0, t)
        jog.pump(t + 0.05)
        assert any(d.endswith(":192:150:or") for d in sent), model
        jog.stop()


def test_cdj400_app_draws_its_display_from_the_panel_frame():
    """The window with the VFD in it, over the CDJ-400's own art (faceplate.svg)."""
    app = make_app("cdj400")
    try:
        deck = app.decks[0]
        assert isinstance(deck.screen, cdj400_vfd.Vfd400)
        assert type(deck.art) is cdj400_art.CDJ400Art
        assert deck.body.get_size() == deck.size
        frame = bytearray(114)
        frame[12] = 0x7F
        frame[105] = 0x10
        deck.link.pages[1] = bytes(frame), time.monotonic()
        deck.tick(time.monotonic())
        assert deck.lcd is not None and deck.lcd.get_size() == deck.lcd_size
        assert deck.lit == {"PLAY/PAUSE"}
        # The lit lamp is drawn: it differs from the key at rest, which is in the body.
        play = deck.face.key_named("PLAY/PAUSE")
        lit, _ = deck.art.key_sprite(play, True, False, "live")
        rest, _ = deck.art.key_sprite(play, False, False, "live")
        assert lit.tobytes() != rest.tobytes()
        assert "PLAY/PAUSE" in deck.key_layers
        # The whole face composes, and its sprites (jog, cap, selector) are on it.
        deck.compose()
        assert deck.surf.get_size() == deck.size
        # A key press goes out as the RX packet's byte.
        key = deck.face.key_named("PLAY/PAUSE")
        pos = (key.circle[0] * deck.scale, key.circle[1] * deck.scale)
        deck.down(pos)
        deck.up(pos)
        assert deck.sent == ["0x0e:32:0:hold", "0x0e:32:0:rel"]
    finally:
        app.close()


def test_cdj400_art_has_every_key_and_the_svg_reader_handles_its_paths():
    import face_art
    import svgart
    face = FACE.load("cdj400")
    art = face_art.make_face_art(0.5, face, "DECK 1")
    assert isinstance(art, cdj400_art.CDJ400Art)
    assert {k.name for k in face.keys} == set(art.controls)
    # curves and arcs are flattened to points, and a closed subpath says so
    subs = svgart.parse_path("M0 0H4q2 0 2 2a2 2 0 0 1-2 2Z")
    assert len(subs) == 1 and subs[0][1] and len(subs[0][0]) > 10
    for key in face.keys:
        if key.name != "ROTARY PUSH":
            for lit in (False, True):
                img, _ = art.key_sprite(key, lit, lit, "live")
                assert img.getbbox() is not None, key.name


def test_cdj400_jog_platter_rotates_with_the_ring():
    app = make_app("cdj400")
    try:
        deck = app.decks[0]
        img0, _ = deck.art.centre_sprite(False, 0)
        img90, _ = deck.art.centre_sprite(False, 90)
        assert img0.size == img90.size
        assert img0.tobytes() != img90.tobytes()
        deck.compose()
        before = deck.surf.copy()
        cx, cy = deck.face.jog[:2]
        deck.down(((cx + deck.face.platter_radius + 4) * deck.scale, cy * deck.scale))
        deck.drag((cx * deck.scale, (cy + deck.face.platter_radius + 4) * deck.scale))
        deck.up((cx * deck.scale, (cy + deck.face.platter_radius + 4) * deck.scale))
        assert deck.jog.angle == pytest.approx(90.0, abs=1.0)
        deck.compose()
        assert pygame.image.tobytes(deck.surf, "RGBA") != pygame.image.tobytes(before, "RGBA")
    finally:
        app.close()


def test_cdj400_jog_ring_and_indicators_follow_tx_frame():
    app = make_app("cdj400")
    try:
        deck = app.decks[0]
        now = time.monotonic()
        assert deck.led_ring_layer is None and not deck.indicator_layers
        # Pattern 6 single bright LED: index 0 (12 o'clock) vs index 6 (3 o'clock), LSB-first 2 bits/LED.
        f0 = bytearray(114)
        f0[108] = 0x03
        deck.link.pages[1] = bytes(f0), now
        deck.tick(now)
        assert deck.led_ring_layer is not None
        top_lit = deck.art.jog_ring_sprite(f0[108:114])[0].tobytes()
        f6 = bytearray(114)
        f6[109] = 0x30
        deck.link.pages[1] = bytes(f6), now
        deck.tick(now)
        assert deck.art.jog_ring_sprite(f6[108:114])[0].tobytes() != top_lit
        # Standalone TX indicators (jog touch 1/2, beat loop, disc-in, USB memory, PC).
        f_ind = bytearray(114)
        f_ind[104] = 0x01 | 0x02
        f_ind[105] = 0x20
        f_ind[106] = 0x01 | 0x02 | 0x04
        deck.link.pages[1] = bytes(f_ind), now
        deck.tick(now)
        assert deck.lit_indicators == set(deck.art.INDICATORS)
        assert set(deck.indicator_layers) == set(deck.art.INDICATORS)
        # Going stale clears both the jog ring and all indicators.
        frame, seen = deck.link.pages[1]
        deck.link.pages[1] = frame, seen - 4
        deck.tick(now)
        assert deck.led_ring_layer is None
        assert not deck.indicator_layers
    finally:
        app.close()

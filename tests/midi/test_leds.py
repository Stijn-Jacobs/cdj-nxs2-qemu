# SPDX-License-Identifier: GPL-2.0-or-later
"""midi/leds.py: deck state lines -> which controller LEDs are lit (dry run)."""
import time

import pytest

pytest.importorskip("mido")
import leds  # noqa: E402
import state_watch  # noqa: E402
from players.xdjxz import actions as xdjxz_actions  # noqa: E402


def note(number, led=True):
    return {"type": "note", "channel": 0, "number": number, "led": led}


CONTROLS = {
    "fx1": note(1), "fx2": note(2), "fx3": note(3), "tap": note(4),
    "play": note(10), "cue": note(11), "slip": note(12), "mt": note(13), "ring": note(14),
    "deck1/pad_1": note(20), "deck1/pad_2": note(21, led=False),
    "fader": {"type": "cc", "channel": 0, "number": 30},
}
ROLES = {"beat": ["fx1", "fx2", "fx3", "tap"], "play": "play", "cue": "cue",
         "slip": "slip", "master_tempo": "mt", "ring": "ring"}


def panel(b0=0, b1=0, b2=0, b3=0, b4=0, b5=0):
    return bytes([b0, b1, b2, b3, b4, b5]) + bytes(34)


def lit(surface, *names):
    return {n: surface.lit.get(surface.address(n)) == 127 for n in names}


@pytest.fixture
def deck():
    surface = leds.LedSurface(CONTROLS, "unused", dry_run=True)
    d = leds.DeckLeds("cdjA", "show1", ROLES, surface, pads=["deck1/pad_1"])
    return d, surface


# -- parse_state ---------------------------------------------------------------

def test_parse_frm_keeps_integer_fields_only():
    assert leds.parse_state("frm beat=3 bars=13 bpm=1280 junk=x flag") == \
        ("frm", {"beat": 3, "bars": 13, "bpm": 1280})


def test_parse_pnl_hex():
    kind, value = leds.parse_state("pnl " + "0102" + "00" * 38)
    assert kind == "pnl" and value[:2] == b"\x01\x02" and len(value) == 40


def test_parse_vu_reads_two_per_thousand_levels():
    assert leds.parse_state("vu 1000 500") == ("vu", (1.0, 0.5))
    assert leds.parse_state("vu 0 0") == ("vu", (0.0, 0.0))


@pytest.mark.parametrize("payload", ["pnl zz", "hello world", "", "vu one two", "vu 500"])
def test_parse_rejects_what_it_does_not_know(payload):
    assert leds.parse_state(payload) == (None, None)


# -- the surface -----------------------------------------------------------------

def test_surface_addresses_only_note_controls():
    s = leds.LedSurface(CONTROLS, "unused", dry_run=True)
    assert s.address("play") == (0, 10)
    assert s.address("fader") is None and s.address("missing") is None
    s.set("fader", True)
    assert s.lit == {}


def test_surface_forget_drops_the_cache_entry():
    s = leds.LedSurface(CONTROLS, "unused", dry_run=True)
    s.set("play", True)
    s.forget(0, 10)
    assert s.lit == {}
    s.set("play", True)
    s.all_off()
    assert s.lit == {}


# -- lamps -------------------------------------------------------------------------

@pytest.mark.parametrize("frame, on", [
    (panel(0x01), {"play"}),
    (panel(0x02), {"cue"}),
    (panel(0x80), {"slip"}),
    (panel(0, 0x04), {"mt"}),
    (panel(0, 0, 0x0C), {"ring"}),
    (panel(0, 0, 0x01), {"ring"}),
    (panel(0x83, 0x04, 0x0F), {"play", "cue", "slip", "mt", "ring"}),
    (panel(0x7C, 0xFB, 0xF0), set()),
])
def test_panel_bits_drive_their_lamps(deck, frame, on):
    d, surface = deck
    d.update("pnl", frame)
    d.render(time.time())
    names = ["play", "cue", "slip", "mt", "ring"]
    assert lit(surface, *names) == {n: n in on for n in names}


# -- the source lamps: SD/LINK/DISC/PC each measured to their own bit -------
# USB has no LAMPS entry: its real signal has not been measured, so it is not
# wired (not even as "none of the other four" -- that was an inference).

@pytest.mark.parametrize("frame, on", [
    (panel(), set()),
    (panel(b3=0x02), {"source_sd"}),
    (panel(b3=0x20), {"source_link"}),
    (panel(b3=0x80), {"source_pc"}),
    (panel(b4=0x80), {"source_disc"}),
])
def test_source_lamps_read_their_own_bit(frame, on):
    names = ["source_sd", "source_link", "source_pc", "source_disc"]
    assert {n for n in names if leds.lamp_lit(frame, n)} == on


def test_usb_has_no_lamps_entry():
    assert "source_usb" not in leds.LAMPS
    assert "source_usb" not in leds.ROLE_NAMES


def test_tempo_reset_lamp():
    assert leds.lamp_lit(panel(), "tempo_reset") is False
    assert leds.lamp_lit(panel(b2=0x10), "tempo_reset") is True


@pytest.mark.parametrize("b5, on", [(0x08, set()), (0x80, {"browse"}), (0x20, {"tag_list"}),
                                    (0xA0, {"browse", "tag_list"})])
def test_browse_and_tag_list_lamps(b5, on):
    frame = panel(b5=b5)
    assert {n for n in ("browse", "tag_list", "usb_indicator") if leds.lamp_lit(frame, n)} == on


@pytest.mark.parametrize("colour, on", [((0, 0, 0), False), ((2, 2, 2), False), ((0x28, 0x28, 0x28), True),
                                        ((0x28, 0, 0), True), ((0, 0x28, 0), True), ((0, 0, 0x28), True)])
def test_usb_indicator_lamp(colour, on):
    frame = panel()[:0x16] + bytes(colour) + panel()[0x19:]
    assert leds.lamp_lit(frame, "usb_indicator") is on


def test_no_panel_frame_yet_keeps_lamps_dark(deck):
    d, surface = deck
    d.update("frm", {"beat": 1})
    d.render(time.time())
    assert not any(lit(surface, "play", "cue").values())


def test_stale_deck_goes_dark_but_pads_stay_lit(deck):
    d, surface = deck
    d.update("pnl", panel(0x01))
    d.update("frm", {"beat": 2, "bars": 10})
    d.render(d.seen + leds.STALE_S + 1)
    assert lit(surface, "play", "fx2", "deck1/pad_1") == \
        {"play": False, "fx2": False, "deck1/pad_1": True}


# -- the beat ----------------------------------------------------------------------

@pytest.mark.parametrize("beat, bars, on", [
    (1, 10, {"fx1"}),
    (3, 10, {"fx3"}),
    (4, 5, {"tap"}),
    (2, 4, {"fx1", "fx2"}),              # last bar of the phrase: fill
    (4, 1, {"fx1", "fx2", "fx3", "tap"}),
    (3, 0, {"fx3"}),                     # bars 0 is no countdown, not a fill
    (0, 3, set()),
    (5, 3, set()),
])
def test_beat_leds(deck, beat, bars, on):
    d, surface = deck
    d.update("frm", {"beat": beat, "bars": bars})
    d.render(time.time())
    names = ROLES["beat"]
    assert lit(surface, *names) == {n: n in on for n in names}


# -- the whole mapping ---------------------------------------------------------------

def test_leds_routes_state_by_tag_and_lights_bound_pads():
    mapping = {
        "decks": {"_note": "x", "cdjA": "show1"},
        "bindings": {"_n": {}, "deck1/pad_1": {"action": "browse", "deck": "cdjA"},
                     "deck1/pad_2": {"action": "back", "deck": "cdjA"}},
        "leds": {"cdjA": ROLES},
    }
    all_leds = leds.Leds(CONTROLS, mapping, "unused", dry_run=True)
    deck = all_leds.by_tag["show1"]
    assert deck.pads == ["deck1/pad_1"]          # pad_2's control has no LED
    all_leds.feed("show9", "pnl " + "01" * 40)   # nobody by that tag
    all_leds.feed("show1", "pnl " + "01" + "00" * 39)
    all_leds.feed("show1", "bogus")
    all_leds.render()
    assert lit(all_leds.surface, "play", "deck1/pad_1", "deck1/pad_2") == \
        {"play": True, "deck1/pad_1": True, "deck1/pad_2": False}
    all_leds.close()
    assert all_leds.surface.lit == {}


def test_a_pad_that_shows_a_lamp_is_not_kept_lit():
    controls = {n: {"type": "note", "channel": 7, "number": i, "led": True}
                for i, n in enumerate(("deck1/pad_1", "deck1/pad_2"))}
    mapping = {"decks": {"cdjA": "show1"},
               "bindings": {"deck1/pad_1": {"action": "slip_mode", "deck": "cdjA"},
                            "deck1/pad_2": {"action": "cue", "deck": "cdjA"}},
               "leds": {"cdjA": {"slip": "deck1/pad_1"}}}
    all_leds = leds.Leds(controls, mapping, "", dry_run=True)
    assert all_leds.by_tag["show1"].pads == ["deck1/pad_2"]


def test_state_watch_lamp_word():
    word = state_watch.lamp_word(panel(0x01, 0x04))
    assert word == ("play=# cue=. slip=. master_tempo=# ring=. "
                    "source_sd=. source_link=. source_pc=. source_disc=. "
                    "tempo_reset=. eject=. browse=. tag_list=. usb_indicator=.")



CDJ850 = leds.face_lamps("cdj850")


def _cdj850_page2(byte_vals):
    frame = bytearray(16)
    frame[0] = 0x02
    for idx, val in byte_vals.items():
        frame[idx] = val
    return bytes(frame)


class _StubLedSurface:
    def __init__(self):
        self.state = {}

    def set(self, name, lit):
        self.state[name] = bool(lit)


def test_parse_state_reads_a_numbered_panel_page():
    raw = _cdj850_page2({5: 0x90, 6: 0x32, 7: 0x15, 8: 0x01})
    kind, parsed = leds.parse_state(f"pnl2 {raw.hex()}")
    assert (kind, parsed) == ("pnl2", raw)
    assert leds.panel_page(kind) == 2 and leds.panel_page("pnl") == 1
    assert leds.parse_state("pnl2 zzzz") == (None, None)
    assert leds.parse_state("pnlx 00") == (None, None)


def test_face_lamps_are_the_lamps_the_face_measured():
    expected_on = {
        "play": (5, 0x10),
        "cue": (5, 0x08),
        "master_tempo": (6, 0x10),
        "source_usb": (5, 0x80),
        "source_pc": (5, 0x04),
        "source_disc": (6, 0x02),
        "usb_indicator": (5, 0x02),
        "vinyl": (6, 0x20),
        "browse": (7, 0x10),
        "standby": (8, 0x01),
    }
    assert all(leds.lamp_page(CDJ850, role) == 2 for role in CDJ850)
    for role, (byte_idx, mask) in expected_on.items():
        frame = _cdj850_page2({byte_idx: mask})
        assert leds.lamp_lit(frame, role, CDJ850) is True
        other = [r for r in CDJ850 if r != role]
        assert all(not leds.lamp_lit(frame, r, CDJ850) for r in other)

    assert leds.lamp_lit(b"\x02\x00\xff", "play", CDJ850) is False
    assert leds.lamp_lit(b"\x02\x00\xff", "standby", CDJ850) is False
    assert "source_usb" not in leds.LAMPS
    assert leds.face_lamps("xdj1000mk2")["play"] == (0x00, 0x01, 1)


def test_deck_leds_read_each_lamp_from_its_own_page_and_go_dark_when_stale():
    surface = _StubLedSurface()
    roles = {
        "play": "L/play",
        "cue": "L/cue",
        "master_tempo": "L/mt",
        "source_usb": "L/usb",
        "vinyl": "L/vinyl",
        "slip": "L/slip",
        "ring": "L/ring",
    }
    deck = leds.DeckLeds("left", "A", roles, surface, [], CDJ850)
    # Page 1 starts with its type byte 0x01, the bit that is the NXS2's PLAY;
    # the lamps are in page 2, with PLAY off.
    deck.update("pnl", bytes([0x01]) + bytes(15))
    deck.update("pnl2", _cdj850_page2({5: 0x80, 6: 0x10}))
    deck.render(deck.seen)
    assert surface.state == {"L/play": False, "L/cue": False, "L/mt": True,
                             "L/usb": True, "L/vinyl": False}

    deck.render(deck.seen + leds.STALE_S + 0.5)
    assert all(not lit for lit in surface.state.values())


def test_leds_feed_routes_a_numbered_page():
    mapping = {
        "decks": {"left": "A"},
        "bindings": {},
        "leds": {"left": {"play": "A/play", "source_usb": "A/usb"}},
    }
    controls = {"A/play": {"led": True}, "A/usb": {"led": True}}
    obj = leds.Leds(controls, mapping, "", dry_run=True, lamps=CDJ850)
    surface = _StubLedSurface()
    obj.by_tag["A"].surface = surface
    pnl2 = _cdj850_page2({5: 0x10 | 0x80})
    obj.feed("A", f"pnl2 {pnl2.hex()}")
    obj.render()
    assert surface.state == {"A/play": True, "A/usb": True}


def test_state_watch_lamp_word_for_a_face_page():
    frame = _cdj850_page2({5: 0x10 | 0x80, 8: 0x01})
    tokens = state_watch.lamp_word(frame, 2, CDJ850).split()
    assert len(tokens) == len(CDJ850)
    assert "play=#" in tokens
    assert "source_usb=#" in tokens
    assert "standby=#" in tokens
    assert "cue=." in tokens
    assert "master_tempo=." in tokens
    assert state_watch.lamp_word(frame, 1, CDJ850) == ""


def test_a_negative_mask_reads_a_lamp_lit_while_its_bits_are_clear():
    lamps = {"lit_by_set": (1, 0x01), "lit_by_clear": (1, -0x01)}
    assert leds.lamp_lit(b"\x00\x01", "lit_by_set", lamps) is True
    assert leds.lamp_lit(b"\x00\x01", "lit_by_clear", lamps) is False
    assert leds.lamp_lit(b"\x00\x00", "lit_by_clear", lamps) is True
    assert leds.lamp_lit(b"\x00", "lit_by_clear", lamps) is False


def test_the_xz_pad_mode_leds_read_lit_by_their_clear_dark_flag():
    # The block's first 16 bytes at power-on on the VM: HOT CUE lit, the
    # other three pad-mode LEDs dark but dim.
    block = bytes.fromhex("00100f0a010003050112000001000006")
    lit = {r for r in xdjxz_actions.LAMPS
           if r.startswith("pad_mode_") and leds.lamp_lit(block, r, xdjxz_actions.LAMPS)}
    assert lit == {"pad_mode_hot_cue"}


def test_a_lamp_with_several_tests_is_lit_while_all_of_them_hold():
    lamps = {"play": [(0, 0x01), (1, -0x01)]}
    assert [leds.lamp_lit(bytes(f), "play", lamps) for f in ((0, 0), (1, 0), (1, 1), (0, 1))] == [False, True, False, False]
    assert leds.lamp_page(lamps, "play") == 1

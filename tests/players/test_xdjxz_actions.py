# SPDX-License-Identifier: GPL-2.0-or-later
"""players/xdjxz/actions.py: the XDJ-XZ's frame fields as the app and the keyboard send them."""
from midi import cdj_actions as ca
from players.xdjxz import actions as xz

from linux import image


def test_the_load_keys_and_browse_section_are_mixer_frame_bits():
    assert xz.resolve("load_1").hold_datagram() == "m0x12:0x10:hold"
    assert xz.resolve("load_2").hold_datagram() == "m0x12:0x20:hold"
    assert xz.resolve("usb1").hold_datagram() == "m0x13:0x40:hold"
    assert xz.resolve("browse").hold_datagram() == "m0x13:0x01:hold"
    assert xz.resolve("rotary_push").hold_datagram() == "m0x10:0x01:hold"
    assert xz.resolve("select_turn").datagram(-2) == "m0x16:-2:add16"


def test_play_and_cue_are_on_each_decks_jog_link():
    assert xz.resolve("play_pause").hold_datagram() == "j0x07:0x01:hold"
    assert xz.resolve("cue").hold_datagram() == "j0x06:0x01:hold"


def test_the_deck_keys_are_bits_of_the_eup_deck_block():
    assert xz.resolve("sync").hold_datagram() == "e0x0a:0x20:hold"
    assert xz.resolve("pad_8").hold_datagram() == "e0x04:0x80:hold"
    assert xz.resolve("loop_in").hold_datagram() == "e0x0b:0x01:hold"


def test_no_two_actions_share_a_bit():
    keys = [(a.field, a.mask) for a in xz.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))


def test_the_tempo_slider_rests_on_the_idle_frames_centre_word():
    tempo = xz.resolve("tempo")
    assert tempo.at(0.5) == "e0x00:8192:w16"
    assert tempo.at(0.0) == "e0x00:16368:w16" and tempo.at(1.0) == "e0x00:16:w16"


def test_the_panel_row_names_every_field_letter_the_actions_use():
    row = next(r for r in image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjxz"]).splitlines())
    letters = {w.split("=")[0] for w in row.split()[3:]}
    used = {a.field[0] for a in xz.ACTIONS.values() if hasattr(a, "field")}
    assert used <= letters


def test_each_side_of_the_xz_plays_from_its_own_hand():
    table = ca.key_table("xdjxz").splitlines()
    assert "45 down kb1 j0x07:0x01:hold" in table and "52 down kb2 j0x07:0x01:hold" in table
    assert "2 down kb1 m0x12:0x10:hold" in table and "3 down kb1 m0x12:0x20:hold" in table


def test_the_platters_direction_byte_is_set_for_a_backward_turn():
    forward, stop = xz.resolve("jog").nudge(1, 100)
    back, _ = xz.resolve("jog").nudge(-1, 100)
    assert (forward[-1], back[-1], stop[-1]) == ("j0x05:0x01:rel", "j0x05:0x01:hold", "j0x05:0x01:rel")


def test_a_platter_at_33_rpm_reads_the_guessers_nominal_period():
    # One turn in 1.8 s: 3240 counts, each 1.8 s / 3240 = 289 ticks of 1.92 us.
    held, _ = xz.resolve("jog").nudge(1, 1800)
    assert held[:2] == ["j0x0a:3240:add16", "j0x08:289:w16"]


def test_a_hand_on_the_apps_platter_touches_the_top_plate():
    touch = xz.resolve("jog").platter().touch_key
    assert (touch.hold_datagram(), touch.release_datagram()) == ("j0x04:0x01:hold", "j0x04:0x01:rel")


# The mixer controls: named in mixer_fields.json, placed in the controls frame by its layout.

def _face_actions(face):
    return {c.action for c in face.controls}


def test_every_mixer_control_of_the_face_is_a_named_action():
    from app import face as face_module
    face = face_module.load("xdjxz")
    mixer = set(xz.MIXER["controls"])
    # The BROWSE counter is the mixer MCU's encoder input; the face's turn of
    # that knob is the player's own select_turn.
    assert mixer - {"browse_turn"} <= _face_actions(face) <= set(xz.ACTIONS) and mixer <= set(xz.ACTIONS)
    assert {"ch3_trim", "ch4_fader", "crossfader", "master_level", "headphones_level", "beat_fx_on",
            "color_fx_filter", "ch1_cue", "booth_monitor"} <= mixer


def test_a_control_the_layout_does_not_place_sends_nothing():
    # The MIC LEVEL knobs are not digitised by any firmware: the face draws
    # them as art, so no action carries their name.
    assert "mic1_level" not in xz.ACTIONS and "mic2_level" not in xz.ACTIONS
    unplaced = xz.Unplaced("future_knob")
    assert (unplaced.slot, unplaced.status) == ("x.future_knob", ca.UNBOUND)
    assert unplaced.at(0.5) == unplaced.datagram(64) == unplaced.hold_datagram() == ""


def test_a_placed_control_sends_its_field_as_the_deck_keys_do():
    spec = {"frame": "x",
            "controls": {"a_level": "level", "a_key": "key", "a_turn": "encoder", "a_slide": "switch3"},
            "layout": {"a_level": {"off": 0x10}, "a_key": {"off": 0x20, "mask": 4},
                       "a_turn": {"off": 0x30}, "a_slide": {"off": 0x40, "bits": [5, 4]}}}
    placed = xz.mixer_actions(spec)
    assert placed["a_level"].at(1.0) == "x0x10:255:w8"
    assert placed["a_key"].hold_datagram() == "x0x20:0x04:hold"
    assert placed["a_turn"].datagram(-1) == "x0x30:-1:add16"
    assert placed["a_slide"].at(1.0) == "x0x40:2:f0x30"


def test_the_face_lights_only_lamps_the_player_names():
    from app import face as face_module
    face = face_module.load("xdjxz")
    roles = {c.lamp for c in face.controls if c.lamp}
    assert roles and roles <= set(xz.MIXER_LAMP_ROLES) | set(xz.LAMPS)
    # A placed lamp is one of the roles the mixer names, in the lamp bytes the
    # mixer MCU sends; a role the layout does not place reads dark.
    placed = set(xz.MIXER["lamp_layout"])
    assert placed <= set(xz.MIXER_LAMP_ROLES)
    assert all(at < 24 and 0 < mask < 256 for at, mask in map(tuple, xz.MIXER["lamp_layout"].values()))
    assert not (roles & set(xz.MIXER_LAMP_ROLES)) - placed & set(xz.LAMPS)


def test_the_mixers_lamps_are_read_from_the_page_the_stand_in_publishes():
    table = image.standin_table(image.family_dir("imx6-pdj"), ["panel_xdjxz", "mixpanel_xdjxz"]).splitlines()
    args = {r.split()[0]: dict(w.split("=", 1) for w in r.split()[3:]) for r in table}
    panel, mix = args["panel_xdjxz"], args["mixpanel_xdjxz"]
    assert panel["x"] == mix["unit"]
    assert mix["lamps"].split(":")[0] == "xz" + xz.MIXER_LAMP_PAGE
    placed_bytes = {at for at, _ in xz.MIXER["lamp_layout"].values()}
    assert max(placed_bytes) < int(mix["lamps"].split(":")[2])
    assert max(p["off"] for p in xz.MIXER["layout"].values()) < int(mix["size"])


def test_the_meters_are_six_big_endian_words_at_the_start_of_the_lamp_block():
    seen = [bit for bars in xz.METER_LAMPS.values() for bit in bars]
    assert len(seen) == len(set(seen)) == 66 and {at for at, _mask in seen} == set(range(12))
    # Channel 2's lowest and top segment, bits 0 and 10 of the second word.
    assert xz.METER_LAMPS["ch2"][0] == (3, 0x01) and xz.METER_LAMPS["ch2"][-1] == (2, 0x04)
    assert not set(seen) & {tuple(at) for at in xz.MIXER["lamp_layout"].values()}


def test_each_row_of_the_x_pad_sends_its_finger_and_place():
    upper, lower = xz.resolve("x_pad_upper"), xz.resolve("x_pad_lower")
    assert (upper.at(1), upper.hold_datagram()) == ("x0x55:255:w8", "x0x54:0x01:hold")
    assert (lower.at(0), lower.release_datagram()) == ("x0x57:0:w8", "x0x56:0x01:rel")


def test_a_switch_stop_sends_the_reading_the_mixer_firmware_gives_it():
    # MIXER.bin reads the input selectors USB / LINE / PHONO as 1 / 0 / 2 and
    # MIC 1 OFF / ON as 1 / 0, so a stop is not its position on the face.
    assert list(xz.resolve("ch3_input_select").values) == [1, 0, 2]
    assert list(xz.resolve("mic1_on").values) == [1, 0]


def test_a_selector_the_mixer_is_sent_as_a_code_writes_the_code_of_each_stop():
    # BEAT FX SELECT and CH SELECT put a 4-bit code in the low nibble of
    # bytes 0x4A / 0x4B; the codes are the ones MIXER.bin's tables
    # (0x1C091F64 / 0x1C091F54) map to a position, 14 and 11 of the 16.
    select, ch = xz.resolve("beat_fx_select"), xz.resolve("beat_fx_ch_select")
    assert [select.datagram(k) for k in (0, 6, 13)] == ["x0x4a:1:f0x0f", "x0x4a:4:f0x0f", "x0x4a:9:f0x0f"]
    assert [ch.datagram(k) for k in (0, 10)] == ["x0x4b:2:f0x0f", "x0x4b:11:f0x0f"]
    assert select.at(1.0) == select.datagram(13) and ch.at(0.0) == ch.datagram(0)
    select_codes, ch_codes = list(select.values), list(ch.values)
    assert (len(select_codes), len(ch_codes)) == (14, 11)
    # The mixer reads 0x00 and 0x08 of BEAT FX SELECT and 0, 1, 3, 8, 9 of
    # CH SELECT as no position.
    assert not {0, 8} & set(select_codes) and not {0, 1, 3, 8, 9} & set(ch_codes)
    # The switches step through a Gray code, in the order printed round them:
    # DELAY, ECHO, PING PONG ... HELIX, and CROSS FADER A ... MASTER.
    assert select_codes == [n ^ n >> 1 for n in range(1, 15)]
    assert ch_codes == [n ^ n >> 1 for n in range(3, 14)]


def test_beat_fx_time_counts_big_endian():
    assert xz.resolve("beat_fx_time").datagram(2) == "x0x48:2:add16be"


def test_tap_and_auto_tap_are_the_keys_the_players_key_test_names():
    # The table KeyTestMode (0x2dd248) fills: mixer key 0x11 "Tap", 0x0B "Auto/Tap".
    assert xz.resolve("beat_fx_tap").hold_datagram() == "x0x51:0x10:hold"
    assert xz.resolve("beat_fx_tap").release_datagram() == "x0x51:0x10:rel"
    assert xz.resolve("beat_fx_auto_tap").hold_datagram() == "x0x50:0x04:hold"
    assert xz.resolve("vinyl_speed_adjust").at(1.0) == "e0x02:1023:w10"


def test_a_big_endian_encoder_differs_from_a_little_endian_one_only_in_its_op():
    spec = {"frame": "x", "controls": {"a": "encoder", "b": "encoder_be"}, "layout": {"a": {"off": 4}, "b": {"off": 6}}}
    placed = xz.mixer_actions(spec)
    assert placed["a"].datagram(-1) == "x0x04:-1:add16" and placed["b"].datagram(-1) == "x0x06:-1:add16be"


def test_the_faders_and_the_browse_counter_sit_where_the_mixer_panel_reads_its_own_inputs():
    from launcher import mixer_panel
    lay = mixer_panel.layout("xdjxz")
    # The key ladders on AN5-AN7 carry panel keys, not a control of the face.
    inputs = [spec for spec in lay["inputs"] if spec["kind"] != "ladder"]
    placed = {"x0x%02x" % xz.MIXER["layout"][spec["name"]]["off"]: spec["name"] for spec in inputs}
    assert len(placed) == len(inputs) == 6
    for spec in inputs:
        assert xz.resolve(spec["name"]).field == "x0x%02x" % spec["from"]
        assert xz.MIXER["layout"][spec["name"]]["off"] == spec["from"] < lay["controls"]
    # The converter channels, in the order MIXER.bin's scan stores them:
    # channel 0 the crossfader, 1-4 the channel faders.
    assert [(s["name"], s["pin"]) for s in inputs[:5]] == [
        ("crossfader", "adc.0"), ("ch1_fader", "adc.1"), ("ch2_fader", "adc.2"), ("ch3_fader", "adc.3"),
        ("ch4_fader", "adc.4")]
    assert xz.resolve("ch2_fader").at(1.0) == "x0x26:255:w8"


def test_nothing_on_the_face_is_a_guess():
    assert xz.resolve("tempo_reset").hold_datagram() == "e0x0a:0x80:hold"
    assert xz.resolve("master_rec").hold_datagram() == "e0x1b:0x01:hold"
    assert not [a.name for a in xz.ACTIONS.values() if a.status == ca.GUESS]

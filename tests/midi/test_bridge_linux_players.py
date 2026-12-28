# SPDX-License-Identifier: GPL-2.0-or-later
"""midi/bridge.py on the Linux players: a controller's MIDI messages in, the
player's panel port lines out, through the shipped profiles and mappings."""
import socket
import sys
import threading
import time

import pytest

mido = pytest.importorskip("mido")
import bridge  # noqa: E402
import cdj_actions as ca  # noqa: E402
import leds  # noqa: E402
import profiles  # noqa: E402

FLX4, DDJ400, DJ202 = "pioneer-ddj-flx4", "pioneer-ddj-400", "roland-dj-202"
RX = ("xdjrx3", "xdjrx2", "xdjrx", "xdjrr")


class FakeRelay:
    def __init__(self):
        self.sent = []

    def send(self, tag, datagram):
        self.sent += [f"{tag} {part}" for part in datagram.split("\n")]


class Unit:
    """A controller on a player, its controls worked by name."""

    def __init__(self, controller, model):
        self.controls = profiles.load_json(profiles.controller_path(controller), "profile")["controls"]
        mapping = profiles.load_json(profiles.mapping_for(controller, model), "mapping")
        if "models" in mapping:
            mapping = profiles.for_model(mapping, model, ca.player_face(model)["tag"], ca.player_actions(model).ACTIONS)
        self.mapping = mapping
        self.relay = FakeRelay()
        self.bridge = bridge.Bridge(profiles.load_json(profiles.controller_path(controller), "profile"),
                                    mapping, self.relay, 150, False)

    def message(self, name, value):
        c = self.controls[name]
        if c["type"] == "note":
            return mido.Message("note_on", channel=c["channel"], note=c["number"], velocity=value)
        return mido.Message("control_change", channel=c["channel"], control=c["number"], value=value)

    def __call__(self, name, *values):
        """The lines the player gets for these values of the control."""
        self.relay.sent = []
        for value in values:
            self.bridge.handle(self.controls[name].get("port", "DDJ 0"), self.message(name, value))
        return self.relay.sent


def test_keys_go_down_and_up_on_their_own_deck():
    unit = Unit(FLX4, "xdjrx3")
    assert unit("deck1/play", 127, 0) == ["rx31 s0x07:0x40:hold", "rx31 s0x07:0x40:rel"]
    assert unit("deck2/cue", 127, 0) == ["rx32 s0x07:0x80:hold", "rx32 s0x07:0x80:rel"]
    assert unit("deck1/load", 127, 0) == ["rx31 m0x5d:0x40:hold", "rx31 m0x5d:0x40:rel"]
    assert unit("deck2/load", 127, 0) == ["rx31 m0x5d:0x20:hold", "rx31 m0x5d:0x20:rel"]
    assert unit("mixer/ch1_cue", 127) == ["rx31 m0x5b:0x02:hold"]
    assert unit("mixer/ch2_cue", 127) == ["rx31 m0x5b:0x01:hold"]


def test_the_browse_knob_turns_and_presses():
    unit = Unit(DDJ400, "xdjrx3")
    assert unit("browse/encoder", 1, 127) == ["rx31 m0x54:1:add16", "rx31 m0x54:-1:add16"]
    assert unit("browse/encoder_push", 127) == ["rx31 m0x5d:0x10:hold"]
    # The stick's key is SOURCE on the XDJ-RX3 and USB 1 on the others.
    assert unit("mixer/ch1_shift_cue", 127) == ["rx31 m0x5c:0x80:hold"]
    assert Unit(DDJ400, "xdjrr")("mixer/ch1_shift_cue", 127) == ["rr1 m0x5b:0x20:hold"]


def test_a_pad_mode_key_and_its_page_reach_the_players_mode_and_pads():
    unit = Unit(FLX4, "xdjrx3")
    assert unit("deck2/pad_mode_beat_jump", 127, 0) == ["rx32 s0x07:0x01:hold", "rx32 s0x07:0x01:rel"]
    assert unit("deck2/pad_jump_3", 127) == ["rx32 s0x06:0x04:hold"]
    assert unit("deck1/pad_mode_sampler", 127) == ["rx31 s0x07:0x02:hold"]
    assert unit("deck1/pad_sampler_8", 127) == ["rx31 s0x06:0x80:hold"]


def test_pads_of_a_mode_the_player_lacks_do_nothing():
    """The XDJ-RX has no BEAT JUMP: its pads would work in the mode it is in."""
    unit = Unit(FLX4, "xdjrx")
    assert unit("deck1/pad_mode_beat_jump", 127) == unit("deck1/pad_jump_1", 127) == []
    assert unit("deck1/pad_loop_1", 127) == ["rx1 e0x0c:0x80:hold"]
    assert unit("deck1/pad_5", 127) == []


def test_the_dj202s_pad_mode_note_presses_the_mode_its_velocity_names():
    unit = Unit(DJ202, "xdjrx3")
    assert unit("deck1/pad_mode", 19) == ["rx31 s0x07:0x04:hold", "rx31 s0x07:0x04:rel"]
    assert unit("deck1/pad_mode", 3, 0) == ["rx31 s0x07:0x08:hold", "rx31 s0x07:0x08:rel"]
    assert unit("deck1/pad_mode", 51) == ["rx31 s0x07:0x01:hold", "rx31 s0x07:0x01:rel"]
    assert unit("deck1/pad_3_mode3", 127) == ["rx31 s0x06:0x04:hold"]
    assert unit("deck1/pad_mode", 32) == []
    # The XDJ-RX has no BEAT JUMP.
    assert Unit(DJ202, "xdjrx")("deck1/pad_mode", 51) == []
    assert len(Unit(DJ202, "xdjrx")("deck1/pad_mode", 19)) == 2


def test_the_dj202s_sampler_pads_are_beat_jumps_and_with_shift_the_browse_keys():
    unit = Unit(DJ202, "xdjrx3")
    assert feed(unit, unit.message("shift", 127), shifted(unit, "deck1/pad_3_mode3", 127)) == ["rx31 m0x5c:0x40:hold"]
    # The XDJ-RX has no BEAT JUMP, so its pads are those keys without SHIFT too.
    assert Unit(DJ202, "xdjrx")("deck1/pad_3_mode3", 127) == Unit(DJ202, "xdjrx")("deck1/pad_3_mode3", 127) != []


def test_the_dj202s_param_keys_jump():
    unit = Unit(DJ202, "xdjrx3")
    assert unit("deck1/param_minus", 127) == unit("deck1/pad_btn_69", 127) != []
    assert unit("deck1/param_plus", 127) == unit("deck1/pad_btn_70", 127) != []


def test_a_fader_takes_the_players_over_where_it_stands(capsys):
    """The XDJ-RX3 starts with its channel faders up."""
    unit = Unit(FLX4, "xdjrx3")
    capsys.readouterr()
    assert unit("mixer/ch1_fader", 40, 60, 100, 124) == []
    out = capsys.readouterr().out
    assert out.count("mixer/ch1_fader") == 1 and "at 40 of 127, the player's ch1_fader is at 127" in out
    assert unit("mixer/ch1_fader", 126, 100, 0) == [
        "rx31 f0x0e:1015:w10", "rx31 f0x0e:806:w10", "rx31 f0x0e:0:w10"]


def test_a_level_passed_between_two_messages_is_taken_over():
    unit = Unit(FLX4, "xdjrx3")
    assert unit("mixer/crossfader", 20) == []
    assert unit("mixer/crossfader", 90) == ["rx31 f0x16:725:w10"]
    # From below again: it is held now, wherever it goes.
    assert unit("mixer/crossfader", 3, 0) == ["rx31 f0x16:24:w10", "rx31 f0x16:0:w10"]


def test_the_app_moving_a_level_takes_it_from_the_controller():
    unit = Unit(FLX4, "xdjrx3")
    assert len(unit("mixer/crossfader", 64, 127)) == 2
    unit.bridge.moved("rx31", "f0x16:0:w10")
    assert unit("mixer/crossfader", 126, 60, 10) == []
    assert unit("mixer/crossfader", 1) == ["rx31 f0x16:8:w10"]
    # Another deck's, or another field's, is not this one.
    unit.bridge.moved("rx32", "f0x16:1023:w10")
    unit.bridge.moved("rx31", "f0x0e:1023:w10")
    assert unit("mixer/crossfader", 5) == ["rx31 f0x16:40:w10"]


def test_two_knobs_of_one_level_hand_it_over():
    unit = Unit(DJ202, "xdjrx3")
    assert unit("deck1/fx_knob", 0, 50) == ["rx31 m0x4c:0:w10", "rx31 m0x4c:403:w10"]
    assert unit("deck2/fx_knob", 0) == []
    assert unit("deck2/fx_knob", 60) == ["rx31 m0x4c:483:w10"]
    assert unit("deck1/fx_knob", 40) == []


@pytest.mark.parametrize("controller, minus", [(FLX4, 0), (DDJ400, 0), (DJ202, 127)])
def test_the_tempo_sliders_minus_end_is_the_players(controller, minus):
    unit = Unit(controller, "xdjrx3")
    unit("deck2/tempo", 64)
    assert unit("deck2/tempo", minus, 127 - minus) == ["rx32 e0x04:16368:w16", "rx32 e0x04:16:w16"]


def test_every_level_rests_where_the_player_starts():
    """The takeover's starting places are the face's; they are the idle frames'."""
    from launcher.layout import Layout
    frames = Layout().emu + "/linux/families/imx6-pdj/frames/"

    def frame(name):
        with open(frames + name, encoding="utf-8") as fh:
            return bytes.fromhex("".join(line for line in fh if not line.startswith("#"))).ljust(0x64, b"\0")

    eup = {"xdjrx3": "rx3-eup.hex", "xdjrx2": "rx-eup.hex", "xdjrx": "xdjrx-eup.hex", "xdjrr": "rr-eup.hex"}
    decks = {"xdjrx3": (0, 0x10), "xdjrx2": (4, 0x14), "xdjrx": (4, 0x14), "xdjrr": (4, 0x14)}
    for model in RX:
        bytes_of = {"m": frame(eup[model]), "f": frame("rx-sub.hex"), "e": frame(eup[model])}
        unit = Unit(FLX4, model)
        assert len(unit.bridge.levels) == 17
        for (tag, name), level in unit.bridge.levels.items():
            field = level.action.field
            at = int(field[1:], 16) + (decks[model][tag[-1] == "2"] if field[0] == "e" else 0)
            word = int.from_bytes(bytes_of[field[0]][at:at + 2], "little")
            op = level.action.at(0.5).split(":")[2]
            share = ca.share_of(level.action, f"{field}:{word}:{op}")
            assert abs(share * 127 - level.at) <= bridge.Level.NEAR, (model, name)


def test_the_headphones_controls_reach_every_player_that_has_the_output():
    from launcher import model
    for name in RX + ("omnisduo",):
        assert model.load(name).supports("headphones") and model.load(name).supports("midi")
        actions = ca.player_actions(name).ACTIONS
        for controller in (FLX4, DDJ400, DJ202):
            unit = Unit(controller, name)
            for channel in ("ch1_cue", "ch2_cue"):
                line = unit("mixer/" + channel, 127, 0)
                assert len(line) == 2 and all(actions[channel].field in part for part in line), (controller, name)
        for controller, knob in ((FLX4, "headphones_mixing"), (DDJ400, "headphones_level")):
            # From the middle, where both rest, so the knob has it at once.
            line = Unit(controller, name)("mixer/" + knob, 64, 127)[-1]
            assert line.split()[1] == actions[knob].at(1.0), (controller, name)


def test_the_effect_selectors_step_round_and_go_to_a_stop():
    unit = Unit(DDJ400, "xdjrx3")
    assert unit("fx/select", 127, 0, 127) == ["rx31 m0x58:1:f0x0f", "rx31 m0x58:3:f0x0f"]
    assert unit("fx/shift_select", 127, 127, 127) == [
        "rx31 m0x58:1:f0x0f", "rx31 m0x58:0:f0x0f", "rx31 m0x58:11:f0x0f"]
    # On each player's own readings: channel 1, channel 2, MASTER.
    want = {"xdjrx3": (2, 1, 0), "xdjrx2": (2, 1, 0), "xdjrx": (5, 4, 0), "xdjrr": (1, 0, 2)}
    for model, values in want.items():
        unit = Unit(DDJ400, model)
        got = [unit(f"fx/{ch}", 127)[0].split(":")[1] for ch in ("ch1", "ch2", "master")]
        assert got == [str(v) for v in values], model


def test_a_platters_fields_go_out_together():
    unit = Unit(FLX4, "xdjrx3")
    writes = []
    unit.relay.send = lambda tag, datagram: writes.append((tag, datagram))
    now = time.time()
    unit("deck1/jog_turn", 66, 66)
    unit.bridge.refresh_platters(now)
    (tag, datagram), = writes
    fields = [part.split(":")[0] for part in datagram.split("\n")]
    assert tag == "rx31" and fields == ["e0x0e", "e0x0c", "e0x10"]


def test_the_relay_gives_every_line_its_tag():
    server = socket.create_server(("127.0.0.1", 0))
    line = bridge.Relay(*server.getsockname())
    line.send("rx31", "a0x0:1:w8\na0x1:2:w8")
    player, _ = server.accept()
    assert player.recv(100) == b"rx31 a0x0:1:w8\nrx31 a0x1:2:w8\n"
    player.close()
    server.close()


class Surface:
    def __init__(self):
        self.on = {}

    def set(self, name, on):
        self.on[name] = on


def test_the_players_lamps_and_pad_leds_light_the_controllers():
    unit = Unit(FLX4, "xdjrx3")
    player = ca.player_actions("xdjrx3")
    lights = leds.Leds(unit.controls, unit.mapping, "", True, lamps=player.LAMPS, player=player)
    surface = Surface()
    for deck in lights.by_tag.values():
        deck.surface = surface
    # SYNC lit; every LED of the pads dark but pad 2's, whose dark flag is clear and colour red.
    frame = bytearray(0x05 + 48)
    frame[0x01] = 0x40
    for led in range(0x05, len(frame), 4):
        frame[led] = 1
    pad_2 = 0x05 + 4 * 5
    frame[pad_2:pad_2 + 4] = bytes((0, 0, 0, 0xff))
    lights.feed("rx31", "pnl " + frame.hex())
    lights.render()
    assert surface.on["deck1/sync"] and not surface.on["deck2/sync"]
    assert surface.on["deck1/pad_2"] and surface.on["deck1/pad_loop_2"]
    assert not surface.on["deck1/pad_1"] and not surface.on["deck2/pad_2"]


def lit(controller, model, *states):
    """The controller's lights that are on after the player's state lines."""
    unit = Unit(controller, model)
    player = ca.player_actions(model)
    lights = leds.Leds(unit.controls, unit.mapping, "", True, lamps=player.LAMPS, player=player)
    surface = Surface()
    for deck in lights.by_tag.values():
        deck.surface = surface
    for tag, frame in states:
        lights.feed(tag, "pnl " + bytes(frame).hex())
    lights.render()
    return {name for name, on in surface.on.items() if on}


def lamps_of(model, size, *roles):
    """A lamp frame of `size` bytes with only these roles on."""
    frame = bytearray(size)
    for role in roles:
        byte, mask = ca.player_actions(model).LAMPS[role]
        frame[byte] |= mask
    return frame


def test_play_cue_loop_and_channel_cue_light_from_the_players_lamps():
    roles = ("play", "loop_in", "ch2_cue")
    for model, tag in (("xdjrx", "rx1"), ("xdjrr", "rr1")):
        assert lit(FLX4, model, (tag, lamps_of(model, 0x20, *roles))) \
            == {"deck1/play", "deck1/loop_in", "mixer/ch2_cue"}, model


def test_pads_with_a_lamp_of_one_colour_light_with_it():
    on = lit(FLX4, "xdjrr", ("rr2", lamps_of("xdjrr", 0x20, "pad_3")))
    assert on == {"deck2/pad_3", "deck2/pad_loop_3", "deck2/pad_sampler_3"}


def test_a_dim_pad_is_dark_on_a_controller():
    pad_1 = 4 * 4                       # after the four pad-mode keys
    frame = bytearray(0x50)
    frame[pad_1:pad_1 + 4] = 1, 9, 9, 9
    assert not lit(FLX4, "xdjxz", ("xz1", frame)) & {"deck1/pad_1"}
    frame[pad_1] = 0
    assert "deck1/pad_1" in lit(FLX4, "xdjxz", ("xz1", frame))


def test_the_xdj_xzs_mixer_lights_come_from_its_mixers_page():
    byte, mask = ca.player_actions("xdjxz").LAMPS["ch1_cue"]
    frame = bytearray(24)
    frame[byte] = mask
    assert "mixer/ch1_cue" in lit(FLX4, "xdjxz", ("xzmix", frame))
    assert "mixer/ch1_cue" not in lit(FLX4, "xdjxz", ("xz1", frame))


def test_a_pad_bound_to_another_key_shows_that_keys_lamp():
    assert lit(DJ202, "xdjrx", ("rx1", lamps_of("xdjrx", 0x20, "browse"))) >= {"deck1/pad_3_mode3"}
    assert "deck1/pad_3_mode3" not in lit(DJ202, "xdjrx", ("rx1", bytes(0x20)))


def shifted(unit, name, value):
    """What the unit sends for the control with SHIFT held."""
    message = unit.message(name, value)
    number = unit.controls[name]["shifted"]
    return message.copy(**{"note" if message.type == "note_on" else "control": number})


def layered(unit, name, value):
    """What it sends for the control on its second deck layer."""
    channels = {0: 2, 1: 3, 4: 6, 5: 7}
    message = unit.message(name, value)
    return message.copy(channel=channels[message.channel])


def feed(unit, *messages):
    unit.relay.sent = []
    for message in messages:
        unit.bridge.handle("DJ-202 0", message)
    return unit.relay.sent


def test_shift_changes_a_key_by_its_own_note_or_by_the_keys_other_number():
    unit = Unit(DJ202, "xdjaz")
    want = ["az1 e3:0x08:hold", "az1 e3:0x08:rel"]
    unit("shift", 127)
    assert unit("deck1/cue", 127, 0) == want
    # Nothing but the other key: SHIFT let go is no BACK.
    assert unit("shift", 0) == []
    assert feed(unit, shifted(unit, "deck1/cue", 127), shifted(unit, "deck1/cue", 0)) == want
    assert unit("deck1/cue", 127) == ["az1 e2:0x04:hold"]


@pytest.mark.parametrize("model, key", [("xdjrx3", "source"), ("xdjrx2", "usb1")])
def test_shift_and_the_browse_knob_open_the_stick(model, key):
    unit = Unit(DJ202, model)
    want = ca.player_actions(model).ACTIONS[key].hold_datagram()
    unit("shift", 127)
    assert [line.split(" ")[1] for line in feed(unit, shifted(unit, "browse/encoder_push", 127))] == [want]
    assert unit("shift", 0) == []


def test_a_message_of_no_control_is_said_once(capsys):
    unit = Unit(DJ202, "xdjrx3")
    capsys.readouterr()
    lost = mido.Message("note_on", channel=0, note=99, velocity=127)
    assert feed(unit, lost, lost) == []
    # The low half of a fader is no message of its own.
    low = unit.controls["mixer/ch1_gain"]["also_seen"][0].split(":")
    feed(unit, mido.Message("control_change", channel=int(low[1]), control=int(low[2]), value=1))
    assert capsys.readouterr().out == "nothing is on note channel 0 number 99\n"


def test_what_the_dj_202_lacks_is_on_shift():
    """MASTER REC and MASTER CUE where the player has no TEMPO RESET, and the
    headphones' MIX and LEVEL, which are met like any level."""
    unit = Unit(DJ202, "xdjrx3")
    unit("shift", 127)
    assert unit("deck2/fx_tap", 127, 0) == ["rx32 m0x5e:0x04:hold", "rx32 m0x5e:0x04:rel"]
    assert unit("deck1/fx_tap", 127) == ["rx31 m0x58:0x80:hold"]
    assert unit("mixer/ch1_gain", 10) == [] and unit("mixer/ch1_gain", 0) == []
    assert [line.split(":")[0] for line in unit("mixer/ch1_gain", 64, 0)] == ["rx31 m0x52"] * 2
    assert [line.split(":")[0] for line in unit("mixer/ch2_gain", 64, 127)] == ["rx31 m0x50"] * 2
    unit("shift", 0)
    # The channel's own trim is met again.
    assert unit("mixer/ch1_gain", 10) == [] and len(unit("mixer/ch1_gain", 64)) == 1
    unit = Unit(DJ202, "xdjaz")
    unit("shift", 127)
    assert unit("deck2/fx_tap", 127) == ["az2 e1:0x04:hold"]


def test_a_key_goes_up_as_what_it_went_down_as():
    unit = Unit(DJ202, "xdjaz")
    unit("shift", 127)
    unit("deck1/sync", 127)
    unit("shift", 0)
    assert unit("deck1/sync", 0) == ["az1 e0:0x10:rel"]


def test_shift_pressed_alone_is_back(monkeypatch):
    unit = Unit(DJ202, "xdjrx3")
    assert unit("shift", 127) == []
    assert [line.split(":")[-1] for line in unit("shift", 0)] == ["hold", "rel"]
    unit("shift", 127)
    unit.bridge.shift_since -= 1
    assert unit("shift", 0) == []


def test_shift_and_a_pad_hold_the_players_own_shift_first():
    unit = Unit(DJ202, "xdjaz")
    unit("shift", 127)
    assert unit("deck1/pad_2", 127) == ["az1 e1:0x80:hold"]
    unit.bridge.flush_later(time.time() + 1)
    assert unit.relay.sent == ["az1 e1:0x80:hold", "az1 e6:0x02:hold"]
    assert unit("deck1/pad_2", 0) == ["az1 e6:0x02:rel", "az1 e1:0x80:rel"]
    # Let go at once, the pad is still pressed before it is released.
    assert unit("deck1/pad_2", 127, 0) == [
        "az1 e1:0x80:hold", "az1 e6:0x02:hold", "az1 e6:0x02:rel", "az1 e1:0x80:rel"]


def test_the_deck_switch_takes_its_side_to_decks_and_channels_3_and_4():
    unit = Unit(DJ202, "xdjaz")
    assert unit("deck1/deck_switch", 127, 0) == ["az1 e1:0x01:hold", "az1 e1:0x01:rel"]
    assert unit("deck1/load", 127) == ["az1 m0x21:0x02:hold"]
    assert unit("mixer/ch1_cue", 127) == ["az1 m0x14:0x02:hold"]
    assert unit("mixer/ch1_fader", 127) == ["az1 m0x0c:255:w8"]
    # The other side stays, and the deck's own keys are the same section's.
    assert unit("deck2/load", 127) == ["az1 m0x21:0x04:hold"]
    assert unit("deck1/play", 127) == ["az1 e2:0x02:hold"]
    assert unit("deck1/deck_switch", 127) == ["az1 e0:0x01:hold", "az1 e0:0x01:rel"]
    assert unit("deck1/load", 127) == ["az1 m0x21:0x08:hold"]


def test_the_second_layers_own_channels_work_too():
    unit = Unit(DJ202, "xdjaz")
    unit("deck2/deck_switch", 127, 0)
    assert feed(unit, layered(unit, "deck2/play", 127)) == ["az2 e2:0x02:hold"]
    assert feed(unit, layered(unit, "mixer/ch2_cue", 127)) == ["az1 m0x14:0x01:hold"]
    # A unit left on its second layer from before: the player is taken there.
    assert feed(unit, layered(unit, "deck1/play", 127)) == [
        "az1 e1:0x01:hold", "az1 e1:0x01:rel", "az1 e2:0x02:hold"]
    # A key let go after the switch went back does not.
    unit("deck1/deck_switch", 127, 0)
    assert feed(unit, layered(unit, "deck1/play", 0)) == ["az1 e2:0x02:rel"]
    assert not unit.bridge.layers["deck1/deck_switch"].on


def test_a_fader_that_was_on_the_other_channel_meets_the_first_again():
    unit = Unit(DJ202, "xdjaz")
    assert len(unit("mixer/ch1_fader", 127, 100)) == 2
    unit("deck1/deck_switch", 127, 0)
    assert unit("mixer/ch1_fader", 60) == []
    unit("deck1/deck_switch", 127, 0)
    assert unit("mixer/ch1_fader", 50) == []
    assert len(unit("mixer/ch1_fader", 101)) == 1


def test_the_xdj_xzs_layer_is_its_mixers_only():
    unit = Unit(DJ202, "xdjxz")
    assert unit("deck1/deck_switch", 127, 0) == []
    assert unit("mixer/ch1_cue", 127) != Unit(DJ202, "xdjxz")("mixer/ch1_cue", 127)
    assert unit("deck1/load", 127) == Unit(DJ202, "xdjxz")("deck1/load", 127)


def test_a_two_channel_players_deck_switch_is_tempo_range():
    range_key = ca.player_actions("xdjrx3").ACTIONS["tempo_range"]
    assert Unit(DJ202, "xdjrx3")("deck1/deck_switch", 127) == ["rx31 " + range_key.hold_datagram()]


def with_lamps(model):
    unit = Unit(DJ202, model)
    player = ca.player_actions(model)
    unit.bridge.lamps = leds.Leds(unit.controls, unit.mapping, "", True, lamps=player.LAMPS, player=player,
                                  layer_channels={"0": 2})
    return unit


def test_deck_select_on_the_player_takes_the_controllers_side_along():
    unit = with_lamps("xdjaz")
    byte, mask = ca.player_actions("xdjaz").LAMPS["deck_select_3_4"]
    first, second = bytearray(0x38), bytearray(0x38)
    second[byte] = mask

    def say(frame):
        unit.relay.sent = []
        unit.bridge.lamps.feed("az1", "pnl " + frame.hex())
        unit.bridge.follow_layers()
        return unit.bridge.layers["deck1/deck_switch"].on

    assert not say(first)
    assert say(second) and unit.relay.sent == []
    assert not say(first)
    # The controller's own press, while the player's lamp is still the old one.
    unit("deck1/deck_switch", 127)
    assert say(first) and say(second)


def color_key(model):
    key = ca.player_actions(model).ACTIONS["color_fx_filter"]
    return key.hold_datagram(), key.release_datagram()


def test_a_filter_knob_puts_the_filter_on_when_no_color_fx_is(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    unit = with_lamps("xdjrr")
    press = ["rr1 " + line for line in color_key("xdjrr")]
    unit("mixer/ch1_filter", 64)

    def lamps(*roles):
        for _ in range(3):
            now[0] += 1
            unit.bridge.lamps.feed("rr1", "pnl " + lamps_of("xdjrr", 0x20, *roles).hex())

    lamps()
    sent = unit("mixer/ch1_filter", 70, 75)
    assert sent[:2] == press and len(sent) == 4 and unit("mixer/ch1_filter", 80) != press
    # Another one is on: it is left alone, also in the dark half of a blink.
    lamps("color_fx_noise")
    unit.bridge.lamps.feed("rr1", "pnl " + bytes(0x20).hex())
    now[0] += 0.6
    assert len(unit("mixer/ch1_filter", 90)) == 1


@pytest.mark.parametrize("model", ["xdjaz", "omnisduo"])
def test_a_filter_knob_presses_nothing_where_the_lamps_are_not_known(model):
    unit = with_lamps(model)
    for _ in range(3):
        unit.bridge.lamps.feed(unit.mapping["decks"]["left"], "pnl " + bytes(0x38).hex())
    assert len(unit("mixer/ch1_filter", 64, 80)) == 2


def test_the_omnis_duos_loop_encoder_turns_from_two_keys():
    unit = Unit(DJ202, "omnisduo")
    assert unit("deck1/fx_1", 127) == ["om1 e0x0a:0x80:hold"]
    assert unit("deck1/fx_2", 127, 0) == ["om1 e0x08:-1:add16be"]
    assert unit("deck2/fx_3", 127, 0) == ["om2 e0x08:1:add16be"]
    assert unit("deck1/pad_1", 127, 0) == ["om1 e0x12:0x80:hold", "om1 e0x12:0x80:rel"]
    # It has no BACK, but SHIFT works all the same.
    assert unit("shift", 127) == []
    assert unit("deck1/pad_1", 127) == ["om1 e0x11:0x01:hold"]


def test_a_knob_turns_a_selector_a_stop_at_a_time_from_where_it_is():
    unit = Unit(DJ202, "xdjrx3")
    unit("deck1/fx_knob", 0, 60)
    unit("shift", 127)
    stop = unit.bridge.selectors["rx31", "beat_fx_select"].stop
    assert len(unit("deck1/fx_knob", 64, 67, 68, 76)) == 2
    assert unit.bridge.selectors["rx31", "beat_fx_select"].stop == stop + 2
    assert len(unit("deck1/fx_knob", 68)) == 1
    unit("shift", 0)
    # LEVEL/DEPTH is where it was left, so the knob has to go there again.
    assert unit("deck1/fx_knob", 80) == []
    assert len(unit("deck1/fx_knob", 60)) == 1


def test_leds_go_to_both_deck_layers(monkeypatch):
    sent = []
    port = type("Port", (), {"send": lambda self, m: sent.append((m.channel, m.note, m.velocity))})()
    monkeypatch.setattr(leds.mido, "open_output", lambda name: port)
    unit = Unit(DJ202, "xdjaz")
    surface = leds.LedSurface(unit.controls, "x", layer_channels={"0": 2, "1": 3})
    surface.set("deck1/play", True)
    assert sorted(sent) == [(0, 0, 127), (2, 0, 127)]
    surface.forget(2, 0)
    surface.set("deck1/play", True)
    assert len(sent) == 4


def test_a_file_of_messages_plays_a_player(tmp_path, monkeypatch, capsys):
    """bridge.py --midi-file from the command line to the panel port."""
    script = tmp_path / "play.txt"
    script.write_text("# deck 1\n"
                      "note_on channel=0 note=11 velocity=127 time=0\n"
                      "note_off channel=0 note=11 time=0.02   # up\n"
                      "control_change channel=0 control=34 value=70 time=0\n", encoding="utf-8")
    server = socket.create_server(("127.0.0.1", 0))
    got = bytearray()

    def player():
        conn, _ = server.accept()
        conn.sendall(b"rx31 state pnl 00400000\n")
        while data := conn.recv(4096):
            got.extend(data)

    thread = threading.Thread(target=player, daemon=True)
    thread.start()
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", FLX4, "--model", "xdjrx3", "--midi-file",
                                      str(script), "--relay", "127.0.0.1:%d" % server.getsockname()[1]])
    relays = []
    real = bridge.Relay
    monkeypatch.setattr(bridge, "Relay", lambda *a: relays.append(real(*a)) or relays[-1])
    bridge.main()
    relays[0].sock.close()
    thread.join(5)
    server.close()
    lines = got.decode().splitlines()
    assert lines[:2] == ["rx31 s0x07:0x40:hold", "rx31 s0x07:0x40:rel"]
    assert any(line.startswith("rx31 e0x0e:") for line in lines)
    assert "rx31 e0x0c:65535:w16" in lines
    assert "light deck1/sync on" in capsys.readouterr().out


def test_a_mapping_for_several_players_asks_which(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", FLX4, "--mapping", FLX4 + "-allinone",
                                      "--midi-file", "none", "--dry-run"])
    with pytest.raises(SystemExit, match="--model: xdjrx3"):
        bridge.main()


def test_the_dj_202_plays_on_a_mac_and_its_port_is_closed_at_the_end(monkeypatch, capsys):
    """A port left open holds Python's end when the unit sends just then."""
    class Port:
        closed = False
        messages = [mido.Message("note_on", channel=0, note=0, velocity=127)]

        def iter_pending(self):
            while self.messages:
                yield self.messages.pop()

        def close(self):
            self.closed = True

    port = Port()
    monkeypatch.setattr(mido, "get_input_names", lambda: ["DJ-202"])
    monkeypatch.setattr(mido, "get_output_names", lambda: ["DJ-202"])
    monkeypatch.setattr(mido, "open_input", lambda name: port)
    monkeypatch.setattr(sys, "argv", ["bridge.py", "--controller", DJ202, "--model", "xdjrx3", "--dry-run",
                                      "--seconds", "0.05"])
    bridge.main()
    assert "deck1/play           -> left/play_pause" in capsys.readouterr().out
    assert port.closed

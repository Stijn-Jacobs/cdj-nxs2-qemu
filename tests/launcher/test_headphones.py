# SPDX-License-Identifier: GPL-2.0-or-later
"""The headphones output on a second sound device (launcher/headphones.py):
the device list per host, what QEMU and the guest are told, that a device that
is not there leaves the start as it is without the option, and that the
players that support it are those whose alsa row names the output."""

import os
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import headphones, mixer_dsp, model, setup  # noqa: E402
from linux import image  # noqa: E402

SDL = b"2\tSpeakers (Realtek(R) Audio)\r\n2\tHeadset, black\r\n4\tDDJ-400\r\n"
PACTL = b"""Sink #51
\tState: RUNNING
\tName: alsa_output.pci-0000_00_1f.3.analog-stereo
\tDescription: Built-in Audio Analog Stereo
\tSample Specification: s32le 2ch 48000Hz
\tProperties:
\t\tdevice.description = "Built-in Audio"
Sink #64
\tState: SUSPENDED
\tName: alsa_output.usb-Headset
\tDescription: USB Headset
\tSample Specification: s16le 2ch 48000Hz
"""


@pytest.fixture
def host_is(monkeypatch):
    def use(backend, output, code=0):
        ran = []

        def run(argv, env):
            ran.append(argv)
            return type("R", (), {"returncode": code, "stdout": output})()
        monkeypatch.setattr(headphones, "host_audiodev", lambda: backend)
        monkeypatch.setattr(headphones, "_run", run)
        return ran
    return use


def test_off_asks_nothing_and_changes_nothing(host_is):
    ran = host_is("sdl", SDL)
    for env in ({}, {"CDJ_HEADPHONES": ""}, {"CDJ_HEADPHONES": "off"}):
        assert headphones.plan("qemu", env, "sdl") == ("sdl", [], [])
    assert headphones.plan("qemu", {"CDJ_HEADPHONES": "DDJ-400"}, "none") == ("none", [], [])
    assert ran == []


def test_a_named_device_gets_a_second_card(host_is):
    host_is("sdl", SDL)
    audio, args, knobs = headphones.plan("qemu", {"CDJ_HEADPHONES": "Headset, black"}, "sdl")
    assert audio == "sdl"
    assert args == ["-audiodev", "sdl,id=headphones,out.name=Headset,, black",
                    "-device", "virtio-sound-pci,audiodev=headphones,streams=1"]
    assert knobs == ["CDJ_OUTPUTS=headphones"]


def test_a_4_channel_controller_carries_both(host_is):
    host_is("sdl", SDL)
    assert headphones.choices(headphones.devices("qemu", {})) == [
        "Speakers (Realtek(R) Audio)", "Headset, black", "DDJ-400", "DDJ-400 [3-4]"]
    audio, args, _knobs = headphones.plan("qemu", {"CDJ_HEADPHONES": "DDJ-400 [3-4]"}, "sdl")
    assert audio == "sdl,out.name=DDJ-400,out.device-channels=4"
    assert args[1] == "sdl,id=headphones,out.name=DDJ-400,out.device-channels=4,out.first-channel=2"


MAC = b"2\tMacBook Air Speakers\n4\tDJ-202\n"


@pytest.mark.parametrize("backend", headphones.PAIR_BACKENDS)
@pytest.mark.parametrize("master, on", [("", "DJ-202,out.device-channels=4"),
                                        ("DJ-202", "DJ-202,out.device-channels=4"),
                                        ("MacBook Air Speakers", "MacBook Air Speakers")])
def test_the_master_beside_the_headphones_of_a_4_channel_controller(host_is, backend, master, on):
    """On its channels 1-2, or on the device CDJ_MASTER names."""
    host_is(backend, MAC)
    env = {"CDJ_HEADPHONES": "DJ-202 [3-4]", "CDJ_MASTER": master}
    audio, args, _knobs = headphones.plan("qemu", env, backend)
    assert audio == backend + ",out.name=" + on
    assert args[1] == backend + ",id=headphones,out.name=DJ-202,out.device-channels=4,out.first-channel=2"


def test_core_audio_gets_all_channels_of_a_device_with_more_than_two(host_is):
    host_is("coreaudio", MAC)
    env = {"CDJ_HEADPHONES": "MacBook Air Speakers", "CDJ_MASTER": "DJ-202"}
    audio, args, _knobs = headphones.plan("qemu", env, "coreaudio")
    assert audio == "coreaudio,out.name=DJ-202,out.device-channels=4"
    assert args[1] == "coreaudio,id=headphones,out.name=MacBook Air Speakers"


def test_a_controller_with_two_stereo_devices_takes_both(host_is, monkeypatch):
    said = []
    monkeypatch.setattr(headphones, "say", said.append)
    host_is("sdl", b"2\tSpeakers\n2\tMASTER OUTPUT (DJ-202)\n2\tCUE OUTPUT (DJ-202)\n")
    env = {"CDJ_HEADPHONES": "CUE OUTPUT (DJ-202)", "CDJ_MASTER": "MASTER OUTPUT (DJ-202)"}
    audio, args, _knobs = headphones.plan("qemu", env, "sdl")
    assert audio == "sdl,out.name=MASTER OUTPUT (DJ-202)"
    assert args[1] == "sdl,id=headphones,out.name=CUE OUTPUT (DJ-202)"
    assert headphones.plan("qemu", dict(env, CDJ_MASTER="Gone"), "sdl")[0] == "sdl"
    assert "'Gone' is not there" in " ".join(said)


def test_the_master_stays_where_audiodev_puts_it(host_is):
    host_is("sdl", SDL)
    env = {"CDJ_HEADPHONES": "DDJ-400 [3-4]", "AUDIODEV": "wav,path=m.wav"}
    assert headphones.plan("qemu", env, "wav,path=m.wav")[0] == "wav,path=m.wav"


@pytest.mark.parametrize("choice", ["Gone", "Headset, black [3-4]"])
def test_a_device_that_is_not_there_is_said_and_left_out(host_is, monkeypatch, choice):
    said = []
    monkeypatch.setattr(headphones, "say", said.append)
    host_is("sdl", SDL)
    assert headphones.plan("qemu", {"CDJ_HEADPHONES": choice}, "sdl") == ("sdl", [], [])
    assert choice in said[0] and "DDJ-400" in said[0]


def test_a_qemu_without_the_option_starts_without_headphones(host_is, monkeypatch):
    said = []
    monkeypatch.setattr(headphones, "say", said.append)
    host_is("sdl", b"", code=1)
    assert headphones.plan("qemu", {"CDJ_HEADPHONES": "DDJ-400"}, "sdl") == ("sdl", [], [])
    assert len(said) == 1


def test_pulseaudio_devices_are_named_by_their_description(host_is):
    ran = host_is("pa,server=unix:/x", PACTL)
    assert headphones.choices(headphones.devices("qemu", {})) == ["Built-in Audio Analog Stereo", "USB Headset"]
    _audio, args, _knobs = headphones.plan("qemu", {"CDJ_HEADPHONES": "USB Headset"}, "pa,server=unix:/x")
    assert args[1] == "pa,id=headphones,server=unix:/x,out.name=alsa_output.usb-Headset"
    assert ran[0][0] == "pactl"


def test_the_output_can_be_recorded(host_is):
    ran = host_is("sdl", SDL)
    _audio, args, knobs = headphones.plan("qemu", {"HEADPHONES_AUDIODEV": "wav,path=p.wav"}, "wav,path=m.wav")
    assert args[1] == "wav,id=headphones,path=p.wav" and knobs == ["CDJ_OUTPUTS=headphones"]
    assert ran == []


def _alsa(m):
    """The args of the player's alsa row."""
    rows = [line.split() for line in open(os.path.join(image.family_dir(m.linux_family), "standins.tbl"),
                                          encoding="utf-8") if not line.startswith("#")]
    return [a for w in rows if len(w) > 2 and w[2] == "alsa" and w[0] in m.standins for a in w]


def _lanes(m):
    """The outputs the player's mixer DSP has lanes for in its profile."""
    return {role for row in m.mcus for role in mixer_dsp.OUTPUTS if mixer_dsp.mark(row, role)}


LINUX = [m for m in model.list_models() if model.load(m).is_linux]


@pytest.mark.parametrize("mid", LINUX)
def test_the_players_that_support_it_are_those_whose_row_has_the_output(mid):
    m = model.load(mid)
    # The XDJ-AZ's row is the CDJ-3000's too, which has no mixer.
    assert m.supports("headphones") == any(a.startswith("headphones=") and (a != "headphones=dsp" or "headphones" in _lanes(m))
                                           for a in _alsa(m))


@pytest.mark.parametrize("mid", LINUX)
def test_the_stand_in_takes_each_output_the_profile_has_lanes_for_from_the_dsp(mid):
    m = model.load(mid)
    assert {role + "=dsp" for role in _lanes(m)} <= set(_alsa(m))


def _asked(monkeypatch, answers, found, kept="", key="CDJ_HEADPHONES"):
    lines = []
    con = type("C", (), {"info": lambda self, s: lines.append(s), "warn": lambda self, s: lines.append(s),
                         "ask": lambda self, q, default="": (answers.pop(0) if answers else "") or default})()
    s = setup.Setup.__new__(setup.Setup)
    s.con, s.o, s.lay = con, setup.Options(), type("L", (), {"packaged": True})()
    s.c = {"CDJ_AUDIO": "1", "CDJ_HEADPHONES": kept, "CDJ_MASTER": ""}
    s.model = type("M", (), {"guest_arch": "arm"})()
    monkeypatch.setattr(setup.vm, "qemu_binary", lambda lay, arch, env: "/x/qemu-system-arm")
    monkeypatch.setattr(headphones, "devices", lambda qemu, env: found)
    monkeypatch.setattr(headphones, "host_audiodev", lambda: "sdl")
    s._ask_headphones()
    return s.c[key], lines


FOUND = [("Speakers", 2, "Speakers"), ("DDJ-400", 4, "DDJ-400")]


def test_setup_offers_the_devices_and_off_is_the_default(monkeypatch):
    assert _asked(monkeypatch, [""], FOUND)[0] == "off"
    assert _asked(monkeypatch, ["3"], FOUND)[0] == "DDJ-400 [3-4]"
    assert _asked(monkeypatch, ["9", "ddj-400"], FOUND)[0] == "DDJ-400"


def test_setup_asks_for_the_masters_device_only_beside_headphones_of_their_own(monkeypatch):
    assert _asked(monkeypatch, ["2", ""], FOUND, key="CDJ_MASTER")[0] == "default"
    assert _asked(monkeypatch, ["2", "1"], FOUND, key="CDJ_MASTER")[0] == "Speakers"
    assert _asked(monkeypatch, ["3", "1"], FOUND, key="CDJ_MASTER")[0] == ""
    assert _asked(monkeypatch, ["off", "1"], FOUND, key="CDJ_MASTER")[0] == ""
    # The only output there is.
    assert _asked(monkeypatch, ["1", "1"], FOUND[:1], key="CDJ_MASTER")[0] == ""


def test_setup_keeps_a_device_that_is_not_connected_now(monkeypatch):
    choice, lines = _asked(monkeypatch, [""], FOUND, kept="Headset")
    assert choice == "Headset"
    assert any("Headset  (not connected now)" in line for line in lines)


def test_setup_without_a_device_list_leaves_the_answer(monkeypatch):
    assert _asked(monkeypatch, [], None)[0] == "off"

# SPDX-License-Identifier: GPL-2.0-or-later
"""The line between the drawn mixer and its panel stand-in: what the app sends
becomes the controls frame, and only the main's own lamp frames come back."""

import contextlib
import socket
import threading
import time

import pytest

from launcher import mixer_panel, mixer_relay
from scripts.run import client_line

PLAYER = "djm900nxs2"
LAY = mixer_panel.layout(PLAYER)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def link():
    ports = free_port(), free_port()
    relay = mixer_relay.Relay(PLAYER, "mx1", *ports)
    app, panel = (socket.create_connection(("127.0.0.1", p), timeout=5) for p in ports)
    while not (relay.apps and relay.panels):
        relay.step(1)
    yield relay, app, panel
    for s in (app, panel, *relay.apps, *relay.panels):
        s.close()
    for key in list(relay.sel.get_map().values()):
        key.fileobj.close()
    relay.sel.close()


def frame(s, size):
    data = b""
    while len(data) < size:
        data += s.recv(size - len(data))
    return data


def test_a_word_a_switch_and_a_key_move_only_their_own_bits():
    start = mixer_relay.initial(LAY)
    assert len(start) == LAY["controls"] and start[96:98] == b"\xff\x03"
    after = mixer_relay.moved(start, "p0x60:0x123:w10")
    assert after[96:98] == b"\x23\x01" and after[:96] + after[98:] == start[:96] + start[98:]
    assert mixer_relay.moved(start, "p0x05:64:f0xc0")[5] == start[5] | 64
    held = mixer_relay.moved(start, "p0x03:0x08:hold")
    assert held[3] == 8 and mixer_relay.moved(held, "p0x03:0x08:rel") == start
    turned = mixer_relay.moved(start, "p0x4e:-3:add16")
    assert turned[78:80] == b"\xfd\xff" and mixer_relay.moved(turned, "p0x4e:3:add16") == start


def test_a_turn_of_an_encoder_reaches_the_main_once():
    """TIME is a running count here, and in the frame the steps since the last one."""
    panel = LAY["frames"][0]
    steps = lambda now, before: int.from_bytes(mixer_panel.build(panel, now, before)[78:80], "little", signed=True)
    start = mixer_relay.initial(LAY)
    on = mixer_relay.moved(start, "p0x4e:2:add16")
    back = mixer_relay.moved(on, "p0x4e:-5:add16")
    assert [steps(start, start), steps(on, start), steps(on, on), steps(back, on), steps(back, back)] == [0, 2, 0, -5, 0]
    assert int.from_bytes(mixer_panel.build(panel, on)[78:80], "little") == 0


@pytest.mark.parametrize("line", ["", "p0x60", "e0x60:1:w8", "p0x69:1:w10", "p0x99:1:w8", "p0x05:0x400:w10", "p0x05:300:w8", "p0x05:-1:w8", "p0x69:1:add16",
                                  "p0x05:1:boom"])
def test_a_line_it_does_not_know_changes_nothing(line):
    start = mixer_relay.initial(LAY)
    assert mixer_relay.moved(start, line) == start


def test_the_panel_gets_the_whole_frame_at_once_and_on_every_change(link):
    relay, app, panel = link
    assert frame(panel, LAY["controls"]) == mixer_relay.initial(LAY)
    app.sendall(b"mx1 p0x68:0x000:w10\nmx2 p0x60:0:w10\nmx1 p0x60:0x")
    relay.step(1)
    got = frame(panel, LAY["controls"])
    assert got[104:106] == b"\0\0" and got[96:98] == b"\xff\x03"
    app.sendall(b"200:w10\n")
    relay.step(1)
    assert frame(panel, LAY["controls"])[96:98] == b"\x00\x02"


def test_the_app_hears_the_mains_lamp_frames_and_nothing_before_one(link):
    relay, app, panel = link
    app.sendall(b"mx1 p0x60:0:w10\n")
    relay.step(1)
    app.settimeout(0.05)
    with pytest.raises(TimeoutError):
        app.recv(1)
    app.settimeout(5)
    lamps = bytes(range(LAY["lamps"]["size"]))
    panel.sendall(lamps[:50])
    relay.step(1)
    assert relay.lamps is None
    panel.sendall(lamps[50:])
    relay.step(1)
    assert app.makefile("rb").readline() == b"mx1 state pnl " + lamps.hex().encode() + b"\n"
    panel.close()
    relay.step(1)
    assert relay.lamps is None          # a mixer that stopped is not repeated


def test_a_stand_in_gone_silent_is_no_longer_repeated(link, monkeypatch):
    relay, app, panel = link
    clock = [100.0]
    monkeypatch.setattr(mixer_relay.time, "monotonic", lambda: clock[0])
    panel.sendall(bytes(LAY["lamps"]["size"]))
    relay.step(1)
    lines = app.makefile("rb")
    assert lines.readline().startswith(b"mx1 state pnl ")
    clock[0] += mixer_relay.STALE_S - 1
    relay.step(0)
    assert lines.readline().startswith(b"mx1 state pnl ")
    clock[0] += 1
    relay.step(0)
    assert relay.lamps is None
    app.settimeout(0.05)
    with pytest.raises(TimeoutError):
        app.recv(1)


def test_a_player_without_a_known_lamp_frame_takes_the_controls_and_shows_no_lamps(monkeypatch):
    lay = {k: v for k, v in mixer_relay.layout("djm450").items() if k != "lamps"}
    monkeypatch.setattr(mixer_relay, "layout", lambda _player: lay)
    ports = free_port(), free_port()
    relay = mixer_relay.Relay("djm450", "mx1", *ports)
    app, panel = (socket.create_connection(("127.0.0.1", p), timeout=5) for p in ports)
    while not (relay.apps and relay.panels):
        relay.step(1)
    start = frame(panel, len(relay.controls))
    panel.sendall(bytes(200))
    app.sendall(b"mx1 p0x1c:0x3ff:w10\n")
    while relay.controls == start:
        relay.step(1)
    assert frame(panel, len(start))[28:30] == b"\xff\x03" and relay.lamps is None
    for s in (app, panel, *relay.apps, *relay.panels, *(k.fileobj for k in list(relay.sel.get_map().values()))):
        s.close()
    relay.sel.close()


def test_an_app_that_never_reads_holds_up_nobody(link, monkeypatch, capsys):
    """Lamp frames without a break while one app sleeps: a key of the other's
    still goes down and up at the panel, and the sleeper's own is let go."""
    relay, app, panel = link
    monkeypatch.setattr(client_line, "GIVE_UP_S", 1.0)
    size, running = LAY["controls"], threading.Event()
    running.set()

    def turn():
        while running.is_set():
            relay.step(0.05)

    def lamps():
        with contextlib.suppress(OSError):
            while running.is_set():
                panel.sendall(bytes(relay.lamp_size) * 20)
                time.sleep(0.002)

    def read():
        with contextlib.suppress(OSError):
            while running.is_set() and app.recv(65536):
                pass

    def at_panel(bit, down):
        """Seconds until the panel has the key like this."""
        began = time.monotonic()
        while bool(frame(panel, size)[3] & bit) != down:
            pass
        return time.monotonic() - began
    assert frame(panel, size) == mixer_relay.initial(LAY)
    asleep = socket.socket()
    asleep.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)    # or the system reads megabytes for it
    asleep.connect(app.getpeername())
    threads = [threading.Thread(target=f, daemon=True) for f in (turn, lamps, read)]
    threads[0].start()
    try:
        asleep.sendall(b"mx1 p0x03:0x10:hold\n")
        at_panel(0x10, True)
        for thread in threads[1:]:
            thread.start()
        slowest, end = 0.0, time.monotonic() + 30
        while len(relay.apps) == 2 and time.monotonic() < end:
            for op, down in (("hold", True), ("rel", False)):
                app.sendall(b"mx1 p0x03:0x08:%s\n" % op.encode())
                slowest = max(slowest, at_panel(0x08, down))
        app.sendall(b"mx1 p0x03:0x08:hold\n")
        at_panel(0x08, True)
        assert slowest < 0.05, slowest
        assert len(relay.apps) == 1 and not relay.controls[3] & 0x10
        assert capsys.readouterr().out.count("hung up on a client") == 1
    finally:
        running.clear()
        threads[0].join(5)
        asleep.close()

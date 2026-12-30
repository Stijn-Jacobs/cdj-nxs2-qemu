# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/panel_share.py: the app and a controller bridge on one panel port."""
import socket
import time

import pytest

from launcher.panel_share import PanelShare
from scripts.run import client_line


class Line:
    """One end of a connection, read a line at a time."""

    def __init__(self, sock):
        sock.settimeout(5)
        self.sock = sock
        self.file = sock.makefile("rb")

    def send(self, text):
        self.sock.sendall(text.encode())

    def read(self, n=1):
        return [self.file.readline().decode().rstrip("\n") for _ in range(n)]

    def close(self):
        self.file.close()
        self.sock.close()


def wait_for(happened):
    deadline = time.monotonic() + 5
    while not happened() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert happened()


def answer(server, share):
    """The player's end of the share's connection, once the share has its own."""
    line = Line(server.accept()[0])
    wait_for(lambda: share.player is not None)
    return line


@pytest.fixture
def panel():
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(5)
    share = PanelShare(server.getsockname()[1])
    share.start()
    player = answer(server, share)
    yield share, player, server
    share.close()
    server.close()


def client(share):
    before = len(share.clients)
    line = Line(socket.create_connection(("127.0.0.1", share.port), timeout=5))
    wait_for(lambda: len(share.clients) > before)
    return line


def test_both_play_the_player_and_both_get_its_lamps(panel):
    share, player, _ = panel
    app, midi = client(share), client(share)
    app.send("rx31 m0x5d:0x40:hold\n")
    assert player.read() == ["rx31 m0x5d:0x40:hold"]
    midi.send("rx32 e0x0e:5:w16\nrx32 e0x0c:400:w16\n")
    assert player.read(2) == ["rx32 e0x0e:5:w16", "rx32 e0x0c:400:w16"]
    player.send("rx31 state pnl 0040\n")
    # The levels come from the other client's thread, so in either order with the lamps.
    assert sorted(app.read(3)) == ["rx31 state pnl 0040", "rx32 sent e0x0c:400:w16", "rx32 sent e0x0e:5:w16"]
    assert midi.read() == ["rx31 state pnl 0040"]


def test_a_level_one_sets_is_told_to_the_other_and_a_key_is_not(panel):
    share, player, _ = panel
    app, midi = client(share), client(share)
    midi.send("rx31 s0x07:0x40:hold\nrx31 s0x07:0x40:rel\nrx31 m0x54:1:add16\nrx31 f0x16:0:w10\nrx31 m0x58:3:f0x0f\n")
    assert player.read(5)[-1] == "rx31 m0x58:3:f0x0f"
    assert app.read(2) == ["rx31 sent f0x16:0:w10", "rx31 sent m0x58:3:f0x0f"]
    player.send("rx31 state pnl 00\n")
    assert midi.read() == ["rx31 state pnl 00"]


def test_a_client_that_leaves_lets_go_of_its_keys(panel):
    share, player, _ = panel
    app, midi = client(share), client(share)
    app.send("rx31 s0x07:0x40:hold\n")
    midi.send("rx31 s0x06:0x01:hold\nrx31 s0x06:0x02:hold\nrx31 s0x06:0x02:rel\n")
    player.read(4)
    midi.close()
    assert player.read() == ["rx31 s0x06:0x01:rel"]
    app.send("rx31 s0x07:0x40:rel\n")
    assert player.read() == ["rx31 s0x07:0x40:rel"]


def test_the_clients_lose_the_line_with_the_player(panel):
    share, player, server = panel
    app = client(share)
    player.close()
    assert app.read() == [""]
    player = answer(server, share)
    again = client(share)
    again.send("rx31 m0x5e:0x01:hold\n")
    assert player.read() == ["rx31 m0x5e:0x01:hold"]


def test_a_client_that_never_reads_holds_up_nobody(panel, monkeypatch, capsys):
    share, player, _ = panel
    monkeypatch.setattr(client_line, "GIVE_UP_S", 1.0)
    asleep, midi = client(share), client(share)
    asleep.send("rx31 s0x07:0x40:hold\n")
    assert player.read() == ["rx31 s0x07:0x40:hold"]
    picture = "rx31 jog tga 1 0 1 " + "A" * 60000 + "\n"
    slowest, let_go, end = 0.0, False, time.monotonic() + 15
    while not let_go and time.monotonic() < end:
        player.send(picture)
        assert midi.read() == [picture.rstrip("\n")]
        for op in ("hold", "rel"):
            began = time.monotonic()
            midi.send("rx31 s0x06:0x01:%s\n" % op)
            while (line := player.read()[0]) != "rx31 s0x06:0x01:" + op:
                assert line == "rx31 s0x07:0x40:rel"
                let_go = True
            slowest = max(slowest, time.monotonic() - began)
    assert let_go and slowest < 0.05, slowest
    assert capsys.readouterr().out.count("hung up on a client") == 1
    assert len(share.clients) == 1

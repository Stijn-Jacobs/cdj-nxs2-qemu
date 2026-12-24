# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/drawn_screen.py and app/panel_screen.py: the display of a deck
without a framebuffer as the probe's picture files."""
import re
import socket
import time

import pytest

pytest.importorskip("PIL")
from launcher import drawn_screen, model, probe, screen  # noqa: E402
from launcher.layout import Layout  # noqa: E402

FRAME_LEN = 114
BARS_AT = 84


def bars(first):
    """A CDJ-400 panel frame with the playing address from bar `first` on lit."""
    frame = bytearray(FRAME_LEN)
    frame[BARS_AT:BARS_AT + 4] = (0xFFFFFFFF >> first).to_bytes(4, "little")
    return b"pnl " + bytes(frame).hex().encode()


@pytest.fixture
def app():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(10)
    yield sock
    sock.close()


def dump(drawn, path):
    """A picture, once the drawing has the frame that was just sent."""
    for _ in range(50):
        try:
            return drawn.dump(path)
        except OSError:
            time.sleep(0.1)
    raise AssertionError("no picture")


def test_the_panel_frames_become_pictures_the_probe_finds_the_playhead_in(tmp_path, app):
    m, view = model.load("cdj400"), screen.load("cdj400")
    drawn = drawn_screen.DrawnScreen(Layout(), m, str(tmp_path))
    env = {"CDJ_PANEL_STATESOCK": str(app.getsockname()[1])}
    deck = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        drawn.prepare(env)
        port = int(env["CDJ_PANEL_STATESOCK"])
        assert port != app.getsockname()[1]
        with pytest.raises(OSError):
            drawn.dump(str(tmp_path / "none.ppm"))          # it has started, and has no frame yet
        seen = []
        for first in (0, 8):
            deck.sendto(bars(first), ("127.0.0.1", port))
            assert app.recv(999) == bars(first)             # passed on to the app
            path = str(tmp_path / ("%d.ppm" % first))
            dump(drawn, path)
            assert probe.player_view(path, "cdj400")
            seen.append(probe.playhead(probe.read_ppm(path), view["head"], view["marker"], rgb=view["marker_rgb"]))
        assert seen[1] - seen[0] == pytest.approx(8 * 11.83, abs=1)
        # An empty playing address: no track is loaded.
        deck.sendto(b"pnl " + bytes(FRAME_LEN).hex().encode(), ("127.0.0.1", port))
        app.recv(999)
        dump(drawn, str(tmp_path / "off.ppm"))
        assert not probe.player_view(str(tmp_path / "off.ppm"), "cdj400")
    finally:
        deck.close()
        drawn.stop()
    log = (tmp_path / "panel.log").read_text().splitlines()
    assert len(log) == 3 and all(re.match(r"^\d+\.\d\d [0-9a-f]{%d}$" % (2 * FRAME_LEN), line) for line in log)

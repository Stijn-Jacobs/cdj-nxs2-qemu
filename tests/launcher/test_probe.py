# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/probe.py without firmware: the player-view test the deck capture
waits on, which players it can drive, the scorer's two row formats, and the
summary's agreement rules."""
import os

from launcher import deck, model, probe, screen
from launcher.layout import Layout

W, H = 480, 255
OVERVIEW_BLUE = (90, 123, 164)   # the CDJ-2000NXS overview waveform, from a screendump
WHITE = (255, 255, 255)


def ppm(path, paint):
    """A 480x255 binary PPM, black but for paint(x, y) -> (r, g, b) or None."""
    px = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            c = paint(x, y)
            if c:
                i = (y * W + x) * 3
                px[i:i + 3] = bytes(c)
    with open(path, "wb") as f:
        f.write(b"P6\n%d %d\n255\n" % (W, H) + bytes(px))
    return str(path)


def strip(x, y, marker=True, wave=True):
    x0, y0, x1, y1 = screen.load("cdj2000nxs")["wave"]
    if not (x0 <= x < x1 and y0 <= y < y1):
        return None
    if marker and x == 80:
        return WHITE
    if wave and y >= y0 + 8:
        return OVERVIEW_BLUE
    return None


def test_player_view_is_told_by_the_playhead_marker(tmp_path):
    assert probe.player_view(ppm(tmp_path / "a.ppm", strip), "cdj2000nxs")
    # a track without analysis: the marker over a strip not drawn yet
    assert probe.player_view(ppm(tmp_path / "c.ppm", lambda x, y: strip(x, y, wave=False)), "cdj2000nxs")
    # the browser's track preview: a waveform, no playhead marker
    assert not probe.player_view(ppm(tmp_path / "b.ppm", lambda x, y: strip(x, y, marker=False)), "cdj2000nxs")
    assert not probe.player_view(ppm(tmp_path / "d.ppm", lambda x, y: None), "cdj2000nxs")


def test_player_view_rejects_a_file_that_is_not_a_screendump(tmp_path):
    p = tmp_path / "x.ppm"
    p.write_bytes(b"P5\n1 1\n255\n\0")
    assert not probe.player_view(str(p), "cdj2000nxs")


def test_which_players_the_probe_drives():
    assert probe.can_probe(model.load("cdj2000nxs2")) == (True, "")
    assert probe.can_probe(model.load("cdj2000nxs")) == (True, "")
    ok, why = probe.can_probe(model.load("cdj900nxs"))     # a deck without a load test yet
    assert not ok and "CDJ-900NXS" in why
    assert probe.can_probe(model.load("cdj3000x")) == (True, "")     # a Linux VM with a saved start
    ok, why = probe.can_probe(model.load("xdjrx"))         # a Linux VM with none to load a track by
    assert not ok and "saved start" in why


def test_both_scorer_row_formats():
    nxs2 = "  3    78040     668     5e7ac614  1e58f188    0"
    marker = "  2    40000     2100    120       abcdef12  f0002.ppm"
    before = "  0    40000     0       -1        abcdef12  (before the load)  f0000.ppm"
    assert probe.ROW.match(nxs2).groups() == ("3", "78040", "668", "5e7ac614", "1e58f188", "0")
    assert not probe.ROW.match(marker)
    assert probe.ROW_MARKER.match(marker).groups() == ("2", "40000", "2100", "120", "abcdef12")
    assert probe.ROW_MARKER.match(before).groups()[3] == "-1"


def run(**kw):
    base = {"loaded": True, "played": True, "wave_present": True, "time_counted_down": True,
            "fields": {"regions": "cdj2000nxs", "wave_detail": "blue", "wave_overview": "blue",
                       "bpm": {"shown": True, "lit": 300, "sig": "s1", "right_x": 470, "first_frame": 0}}}
    base.update(kw)
    return base


def test_summary_agrees_or_says_disagree():
    s = probe.summarise([run(), run()])
    assert s["agree"] and s["played"] is True and s["wave_overview"] == "blue"
    assert s["bpm"]["shown"] is True and s["bpm"]["first_frame"] == [0, 0]
    s = probe.summarise([run(), run(played=False)])
    assert not s["agree"] and s["played"] == "disagree"


def test_deck_boots_the_stick_it_is_given(tmp_path):
    lay = Layout()
    assert deck.stick_image(lay, {}) == lay.usb_image
    assert deck.stick_image(lay, {"MEDIA_IMG_SRC": ""}) == lay.usb_image
    other = os.path.join(str(tmp_path), "other.img")
    assert deck.stick_image(lay, {"MEDIA_IMG_SRC": other}) == other


def test_walks_load_the_row_asked_for():
    assert probe.rig_walk(1) == "rot+1,rot+1,push,push"
    assert probe.rig_walk(3) == "rot+1,rot+1,push,rot+1,rot+1,push"
    steps = "sendkey u 400; wait 12; sendkey ret 400; wait 12; sendkey ret 400; wait 45"
    assert probe.deck_steps(1, steps) == "sendkey u 400; wait 12; sendkey ret 400; wait 12; sendkey ret 400"
    assert probe.deck_steps(2, steps) == ("sendkey u 400; wait 12; sendkey ret 400; wait 12; "
                                          "sendkey down 400; wait 2; sendkey ret 400")


def test_track_lists():
    assert probe.parse_tracks("1") == [1]
    assert probe.parse_tracks("1-3,5,2") == [1, 2, 3, 5]
    for bad in ("0", "x", "2-a", ""):
        try:
            probe.parse_tracks(bad)
        except Exception as e:
            assert "track" in str(e)
        else:
            raise AssertionError(bad)

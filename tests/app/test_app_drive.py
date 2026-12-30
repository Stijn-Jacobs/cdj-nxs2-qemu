# SPDX-License-Identifier: GPL-2.0-or-later
"""app/drive.py: a script of clicks, drags and looks worked through the
window's own event path, off screen."""
import json
import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(EMU, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import virtual_deck as V  # noqa: E402
from controls import A as cdj_actions  # noqa: E402


def make_app(model, monkeypatch, tmp_path, drive=True):
    # The face's scale follows the screen, so a drag lands on whole pixels that
    # differ from one desktop to the next: pin one.
    monkeypatch.setattr(V, "work_area", lambda: (0, 0, 1920, 1080))
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    if drive:
        monkeypatch.setenv("CDJ_APP_DRIVE", str(tmp_path / "drive.jsonl"))
        (tmp_path / "drive.jsonl").write_text("")
    else:
        monkeypatch.delenv("CDJ_APP_DRIVE", raising=False)
    a = V.App(V.parse_args(["--model", model, "--decks", "1", "--panel-port", "1", "--vnc-base", "1", "--hidden"]))
    deck = a.decks[0]
    deck.sent = []
    deck.link.send = lambda tag, dg: deck.sent.append(dg)
    return a


def work(app, tmp_path, *cmds, bound=10):
    """Append the commands and run the app's loop until each has its reply."""
    with open(tmp_path / "drive.jsonl", "a") as f:
        for c in cmds:
            f.write(json.dumps(c) + "\n")
    want = {c["id"] for c in cmds}
    t = time.monotonic()
    while time.monotonic() - t < bound:
        for e in pygame.event.get():
            app._event(e)
        now = time.monotonic()
        for d in app.decks:
            d.tick(now)
        app._present()
        app.driver.tick(now)
        out = tmp_path / "drive.jsonl.out"
        replies = [json.loads(line) for line in out.read_text().splitlines()] if out.exists() else []
        got = {r["id"]: r for r in replies if r.get("id") in want}
        if len(got) == len(want):
            return got, replies
        time.sleep(0.005)
    raise AssertionError("no reply")


def test_the_app_is_not_driven_without_the_env(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path, drive=False)
    try:
        assert a.driver is None
    finally:
        a.close()


def test_a_scripted_click_and_slide_send_the_faces_datagrams(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path)
    try:
        got, replies = work(a, tmp_path, {"id": 1, "click": "PLAY/PAUSE", "hold_s": 0.05},
                            {"id": 2, "slide": 0.1})
        assert replies[0]["ready"] is True
        assert got[1]["done"] and got[2]["done"]
        sent = a.decks[0].sent
        assert sent[:2] == ["0x10:1:0:hold", "0x10:1:0:rel"]
        # The slider's centre reference first, then the word falling toward the top.
        assert sent[2:4] == ["0x06:128:0:lvl", "0x07:0:0:lvl"]
        # A tenth of the way down is 0x1999 of the word; the drag lands on a
        # whole pixel of the window, within a 200th of the slider's travel.
        high, low = (int(s.split(":")[1]) for s in sent[-2:])
        assert abs(high * 256 + low - 0x1999) < 0x10000 / 200
    finally:
        a.close()


def test_a_pressed_key_stays_down_until_it_is_released(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path)
    try:
        work(a, tmp_path, {"id": 1, "press": "PLAY/PAUSE", "hold_s": 0.05})
        assert a.decks[0].sent == ["0x10:1:0:hold"]
        work(a, tmp_path, {"id": 2, "release": "PLAY/PAUSE"})
        assert a.decks[0].sent == ["0x10:1:0:hold", "0x10:1:0:rel"]
    finally:
        a.close()


def test_the_nxs2s_controls_send_the_bits_of_their_actions(monkeypatch, tmp_path):
    a = make_app("cdj2000nxs2", monkeypatch, tmp_path)
    try:
        got, _ = work(a, tmp_path, {"id": 1, "click": "play", "hold_s": 0.05}, {"id": 2, "slide": 0.0},
                      {"id": 3, "look": ["play"]})
        assert got[1]["done"] and got[2]["done"]
        sent = a.decks[0].sent
        assert sent[:2] == [f"0x{bit.off:02x}:{bit.mask}:0:{op}" for op in ("hold", "rel")
                            for bit in [cdj_actions.ACTIONS["play_pause"]]]
        assert sent[2:] and all(s.startswith("0x04:") for s in sent[2:]) and sent[-1].startswith("0x04:0:")
        assert not got[3]["lamps"]["play"]["lit"]
    finally:
        a.close()


def test_an_unknown_control_is_an_error_not_a_hang(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path)
    try:
        got, _ = work(a, tmp_path, {"id": 1, "click": "NO SUCH KEY"})
        assert "error" in got[1] and a.decks[0].sent == []
    finally:
        a.close()


def test_a_scripted_key_and_picture_reach_the_decks_screen_window(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path)
    try:
        monkeypatch.setattr(type(a.decks[0].screen), "connected", True)
        full = []
        work(a, tmp_path, {"id": 1, "key": "f3", "hold_s": 0.02})
        monkeypatch.setattr(a.windows[1], "fullscreen", lambda: full.append(1))
        png = tmp_path / "screen.png"
        got, _ = work(a, tmp_path, {"id": 2, "key": "f11", "window": True, "hold_s": 0.02},
                      {"id": 3, "shot": str(png), "window": True}, {"id": 4, "key": "f3", "mod": True, "hold_s": 0.02},
                      {"id": 5, "key": "f11", "window": True})
        assert full == [1] and png.stat().st_size and got[3]["size"][0] >= 200
        assert not a.windows and "error" in got[5]
    finally:
        a.close()


def test_a_look_tells_a_lamp_lit_by_the_panel_frame_from_one_dark(monkeypatch, tmp_path):
    a = make_app("xdj700", monkeypatch, tmp_path)
    try:
        got, _ = work(a, tmp_path, {"id": 1, "look": ["PLAY/PAUSE"]})
        assert got[1]["lamps"]["PLAY/PAUSE"]["changed"] == 0.0
        # PLAY/PAUSE's lamp is byte 2, bit 0x40 of MAIN's frame.
        a.relay.pages[1] = bytes([0, 0, 0x40, 0, 0, 0]), time.monotonic() + 60
        got, _ = work(a, tmp_path, {"id": 2, "look": ["PLAY/PAUSE"]})
        lamp = got[2]["lamps"]["PLAY/PAUSE"]
        assert lamp["lit"] and lamp["changed"] > 0.02
    finally:
        a.close()


def test_the_cdj400s_dot_lamps_clear_its_own_lit_share(monkeypatch, tmp_path):
    with open(os.path.join(EMU, "players", "cdj400", "check.json"), encoding="utf-8") as f:
        share = json.load(f)["lit_share"]
    keys = ["PLAY/PAUSE", "MASTER TEMPO"]
    a = make_app("cdj400", monkeypatch, tmp_path)
    try:
        got, _ = work(a, tmp_path, {"id": 1, "look": keys})
        assert all(got[1]["lamps"][k]["changed"] == 0.0 for k in keys)
        frame = bytearray(114)
        frame[0x69] = 0x10 | 0x80
        a.relay.pages[1] = bytes(frame), time.monotonic() + 60
        got, _ = work(a, tmp_path, {"id": 2, "look": keys})
        assert all(got[2]["lamps"][k]["changed"] >= share for k in keys)
    finally:
        a.close()

# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ-400 secondary controls, end to end on a live board.

One boot plays the tone stick (440 Hz / 660 Hz MP3, autoplays from USB) and
drives the panel over CDJ_PANEL_KEYSOCK. Each control is checked three ways
where the firmware allows: its RAM state (QEMU monitor `xp`), the 114-byte
panel TX frame (lamps, VFD text and time digits), and, for the jog effects,
the command word the MAIN CPU sends the DSP56371 over SHI (CDJ400_SHI_LOG).

Media: extract/cdj400/tonestick.img, or CDJ400_TONE_STICK.
"""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path(os.environ.get("QEMU_M68K_BUILD", os.path.expanduser("~/qemu-build-m68k")))
QEMU = BUILD / ("qemu-system-m68k.exe" if os.name == "nt" else "qemu-system-m68k")
FLASH = ROOT / "extract/cdj400/flash_cdj400.bin"
MAIN = ROOT / "extract/cdj400/main_unpacked.bin"
STICK = Path(os.environ.get("CDJ400_TONE_STICK", ROOT / "extract/cdj400/tonestick.img"))

# RX packet byte, mask (players/cdj400/face.json)
REV = (0x0E, 0x80)
LOOP_DIV_L, LOOP_DIV_R, RELOOP = (0x0E, 0x01), (0x0E, 0x02), (0x0E, 0x04)
TIME, TEXT = (0x12, 0x20), (0x12, 0x10)
JET, ROLL, WAH, HOLD = (0x12, 0x08), (0x12, 0x04), (0x12, 0x02), (0x12, 0x01)
VINYL = (0x10, 0x04)
PUSH = (0x0C, 0x01)
PLAY, TRACK_PREV = (0x0E, 0x20), (0x0F, 0x04)
LOOP_OUT = (0x0E, 0x08)
MEMORY, CALL = (0x11, 0x02), (0x11, 0x01)

# Firmware RAM (main_unpacked.bin, see scripts/ghidra/cdj400-annotations.json)
DIRECTION_REV = 0x311155E6
UTILITY_MODE = 0x311155F0
AUTO_CUE = 0x31115642
TIME_REMAIN = 0x31115660
LOOP_ACTIVE = 0x311155E9
EFFECT_SELECT = 0x311155F6
EFFECT_ACTIVE = 0x311155FA
EFFECT_HOLD = 0x311155FF
EFFECT_SET_VINYL = 0x311155EE
BPM_X10 = 0x3111889A
MEMORY_PENDING = 0x31115635
OUT_ADJUST = 0x311155F9
ADJUST_FRAME = 0x31EDCB5C


def _beat_loop_s(bpm_x10):
    """FUN_3103c030: 4 beats = 0x4650 (18000) / BPM CD frames at 75/s,
    BPM rounded from the x10 word, 130 when there is none."""
    bpm = (bpm_x10 + 5) // 10 if bpm_x10 else 130
    return (18000 // bpm) / 75

_SEG = {"a": 0x01, "b": 0x02, "f": 0x04, "g": 0x08, "c": 0x10, "e": 0x20, "d": 0x40}
_DIGITS = {sum(_SEG[s] for s in segs): ch for ch, segs in {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd",
    "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g", " ": ""}.items()}


def _port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _font():
    """Glyph -> character, from the firmware's 5x7 font (6 bytes a char)."""
    fw, base, m35 = MAIN.read_bytes(), 0x3106580C - 0x31000000, (1 << 35) - 1
    font = {}
    for c in range(0x20, 0x7F):
        g = int.from_bytes(fw[base + 6 * c:base + 6 * c + 6], "little") & m35
        font.setdefault(g, chr(c))
    font[0] = " "
    return font


class Deck:
    def __init__(self, tmp):
        self.kp, sp, mp = _port(), _port(), _port()
        self.state = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.state.bind(("127.0.0.1", sp))
        self.state.settimeout(0.05)
        self.keys = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.log = tmp / "qemu.log"
        env = dict(os.environ, CDJ_PANEL_KEYSOCK=str(self.kp), CDJ_PANEL_STATESOCK=str(sp),
                   CDJ400_SHI_LOG="1")
        env.pop("CDJ_DSP_AUDIO", None)
        args = [str(QEMU), "-M", "cdj400", "-display", "none", "-serial", "none",
                "-monitor", f"tcp:127.0.0.1:{mp},server,nowait",
                "-drive", f"if=pflash,format=raw,file={FLASH},snapshot=on",
                "-drive", f"if=none,id=usbstk,file={STICK},format=raw,snapshot=on",
                "-device", "usb-storage,drive=usbstk,port=1"]
        self.proc = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL,
                                     stderr=open(self.log, "w"))
        self.frames = []
        self.running = True
        threading.Thread(target=self._rx, daemon=True).start()
        for _ in range(50):
            try:
                self.mon = socket.create_connection(("127.0.0.1", mp))
                break
            except OSError:
                time.sleep(0.1)
        self.mon.settimeout(3)
        self._prompt()
        self.font = _font()

    def _rx(self):
        while self.running:
            try:
                msg = self.state.recv(1024).decode()
            except (socket.timeout, OSError):
                continue
            if msg.startswith("pnl "):
                self.frames.append((time.monotonic(), bytes.fromhex(msg[4:])))

    def _prompt(self):
        buf, end = b"", time.monotonic() + 3
        while not buf.endswith(b"(qemu) ") and time.monotonic() < end:
            try:
                buf += self.mon.recv(65536)
            except socket.timeout:
                break
        return buf.decode(errors="replace")

    def rd(self, addr, size="b"):
        self.mon.sendall(f"xp /1{size}x {addr:#x}\n".encode())
        out = self._prompt()
        m = re.search(r"%x:\s+(0x[0-9a-f]+)" % addr, out)
        return int(m.group(1), 16) if m else None

    def press(self, key, ms=200, settle=1.0):
        self.keys.sendto(f"{key[0]:#04x}:{key[1]}:{ms}:or".encode(), ("127.0.0.1", self.kp))
        time.sleep(ms / 1000 + settle)

    def send(self, datagram):
        self.keys.sendto(datagram.encode(), ("127.0.0.1", self.kp))

    def last(self):
        return self.frames[-1][1]

    def text(self, f=None):
        f = f or self.last()
        out = ""
        for cell in range(12):
            g, odd = divmod(cell, 2)
            base = 18 * g + 6 * odd
            out += self.font.get(int.from_bytes(f[base:base + 5], "little") & ((1 << 35) - 1), "?")
        return out

    @staticmethod
    def seconds(f):
        """The time display (mm:ss.ff, ff in 1/75 s), or None while blank."""
        try:
            ch = [_DIGITS[f[i] & 0x7F] for i in (31, 30, 51, 50, 49, 48)]
            return int(ch[0] + ch[1]) * 60 + int(ch[2] + ch[3]) + int(ch[4] + ch[5]) / 75
        except (KeyError, ValueError):
            return None

    def times(self, secs):
        t0 = time.monotonic()
        time.sleep(secs)
        return [s for s in (self.seconds(f) for t, f in self.frames if t >= t0) if s is not None]

    def mid_track(self, elapsed=4.0, left=12.0, timeout=60.0):
        """Wait for a play position the firmware's loop and reverse guards
        accept: some seconds into a track (LOOP IN and the beat loop need
        ring history behind the playhead) and well before its end. The tone
        stick's tracks are short, so near an end, or once the last one has
        stopped, TRACK - restarts the track and PLAY resumes it."""
        track, since = None, time.monotonic()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            f = self.last()
            remain = self.seconds(f)
            if not f[105] & 0x10 or (remain is not None and remain < left):
                self.press(TRACK_PREV, settle=1.5)
                if not self.last()[105] & 0x10:
                    self.press(PLAY, settle=1.0)
                track = None
                continue
            if f[12:15] != track:
                track, since = f[12:15], time.monotonic()
            remain = self.seconds(f)
            if remain is not None and remain > left and time.monotonic() - since >= elapsed:
                return
            time.sleep(0.2)
        raise AssertionError("no mid-track position within %.0f s" % timeout)

    def shi_cmds(self):
        return re.findall(r"cdj400\.dsp_shi: cmd ([0-9a-f]{6}) ", self.log.read_text())

    def close(self):
        self.running = False
        try:
            self.mon.sendall(b"quit\n")
            self.proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def _wraps(ts):
    return [round(b - a, 2) for a, b in zip(ts, ts[1:]) if b - a > 0.3]


@pytest.fixture(scope="module")
def deck(tmp_path_factory):
    if not (QEMU.is_file() and FLASH.is_file() and MAIN.is_file() and STICK.is_file()):
        pytest.skip("qemu-system-m68k, the CDJ-400 firmware or the tone stick is missing")
    d = Deck(tmp_path_factory.mktemp("cdj400ctl"))
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:          # boot, mount, autoplay
        if d.frames and d.last()[105] & 0x10 and d.seconds(d.last()):
            break
        time.sleep(0.5)
    else:
        d.close()
        pytest.fail("the tone stick did not autoplay")
    time.sleep(1)
    yield d
    d.close()


def test_direction_rev(deck):
    """REV plays backwards: the REMAIN time counts up, lamp tx[105] 0x04."""
    assert deck.rd(TIME_REMAIN) == 1
    deck.mid_track()
    deck.press(REV)
    ts = deck.times(2.5)
    assert deck.rd(DIRECTION_REV) == 1 and deck.last()[105] & 0x04
    assert ts[-1] - ts[0] > 1.5, ts
    deck.press(REV)
    ts = deck.times(2.5)
    assert deck.rd(DIRECTION_REV) == 0 and not deck.last()[105] & 0x04
    assert ts[0] - ts[-1] > 1.5, ts


def test_time_mode_and_auto_cue(deck):
    deck.press(TIME)                              # short: elapsed / remain
    assert deck.rd(TIME_REMAIN) == 0 and not deck.last()[34] & 0x40
    deck.press(TIME)
    assert deck.rd(TIME_REMAIN) == 1 and deck.last()[34] & 0x40
    deck.press(TIME, ms=1600)                     # >= 1 s: AUTO CUE
    assert deck.rd(AUTO_CUE) == 1 and deck.last()[88] & 0x40
    deck.press(TIME, ms=1600)
    assert deck.rd(AUTO_CUE) == 0 and not deck.last()[88] & 0x40


def test_utility_mode(deck):
    deck.press(TEXT, ms=1600)                     # >= 1 s: UTILITY
    assert deck.rd(UTILITY_MODE) == 2
    assert "JOG ILLUMI" in deck.text()
    seen = []
    for _ in range(2):
        deck.send("0x02:1:0:rot")
        time.sleep(0.8)
        seen.append(deck.text())
    assert any("MIDI CH" in s for s in seen) and any("A.CUE LEVEL" in s for s in seen), seen
    deck.press(PUSH)                              # edit the auto-cue level
    assert deck.rd(UTILITY_MODE) == 3 and "dB" in deck.text()
    deck.press(PUSH)                              # commit, back to play mode
    assert deck.rd(UTILITY_MODE) == 1


@pytest.mark.parametrize("key", [LOOP_DIV_L, LOOP_DIV_R], ids=["divide-", "divide+"])
def test_loop_divide_beat_loop_and_reloop(deck, key):
    """With no loop, LOOP DIVIDE -/+ both start a 4-beat loop of 18000/BPM
    CD frames (FUN_3103c030; 130 BPM with no grid -> 138 frames, 1.84 s).
    RELOOP/EXIT leaves it, and a second RELOOP returns to it (hot loop)."""
    assert deck.rd(LOOP_ACTIVE) == 0
    deck.mid_track(left=16.0)
    deck.press(key, settle=0.3)
    wraps = _wraps(deck.times(4.5))
    want = _beat_loop_s(deck.rd(BPM_X10, "h"))
    assert deck.rd(LOOP_ACTIVE) == 1
    assert len(wraps) >= 2 and all(abs(w - want) < 0.05 for w in wraps), (want, wraps)
    deck.press(RELOOP)
    assert deck.rd(LOOP_ACTIVE) == 0 and not _wraps(deck.times(2.5))
    deck.press(RELOOP, settle=0.3)
    wraps = _wraps(deck.times(4.5))
    assert deck.rd(LOOP_ACTIVE) == 1 and wraps and all(abs(w - want) < 0.05 for w in wraps), wraps
    deck.press(RELOOP)
    assert deck.rd(LOOP_ACTIVE) == 0


def test_memory_and_call(deck):
    """MEMORY stores the playing loop, CALL brings it back. With a USB
    source the store ends in a WRITE(10) of the cue file to the stick, and
    the deck froze there until the TD242LP model stopped raising OUT buffer
    requests the firmware has no data left to answer (td242lp_out_withdraw)."""
    deck.mid_track(left=18.0)
    deck.press(LOOP_DIV_L, settle=0.5)
    want = _beat_loop_s(deck.rd(BPM_X10, "h"))
    assert deck.rd(LOOP_ACTIVE) == 1
    deck.press(MEMORY, ms=300, settle=0.3)
    assert "MEMORY" in deck.text()
    n = len(deck.frames)
    time.sleep(3.5)
    assert len(deck.frames) - n > 50, "panel frames stopped after MEMORY"
    assert deck.rd(MEMORY_PENDING) == 0 and "MEMORY" not in deck.text()
    deck.press(RELOOP)
    assert deck.rd(LOOP_ACTIVE) == 0
    deck.press(CALL, ms=300, settle=0.3)
    assert "CALL" in deck.text() and deck.rd(LOOP_ACTIVE) == 1
    ts = deck.times(1.5)                          # cued, paused at loop in
    assert ts and max(ts) - min(ts) < 0.05, ts
    deck.press(PLAY, settle=0.3)
    wraps = _wraps(deck.times(4.5))
    assert len(wraps) >= 2 and all(abs(w - want) < 0.05 for w in wraps), (want, wraps)
    deck.press(RELOOP)
    assert deck.rd(LOOP_ACTIVE) == 0


def test_out_adjust(deck):
    """LOOP OUT inside a loop enters OUT ADJUST (FUN_31043af8); the platter
    moves the loop-out frame (FUN_3103f468 -> FUN_310714b4) and a second LOOP
    OUT leaves the mode with the loop that much longer."""
    deck.mid_track(left=16.0)
    deck.press(LOOP_DIV_L, settle=0.5)
    want = _beat_loop_s(deck.rd(BPM_X10, "h"))
    deck.press(LOOP_OUT, settle=0.5)
    assert deck.rd(LOOP_ACTIVE) == 1 and deck.rd(OUT_ADJUST) == 1
    f0 = deck.rd(ADJUST_FRAME, "w")
    _jog(deck, 60, 1.0, touch=False)
    time.sleep(0.4)
    f1 = deck.rd(ADJUST_FRAME, "w")
    assert 10 < f1 - f0 < 75, (f0, f1)
    deck.press(LOOP_OUT, settle=0.3)
    assert deck.rd(OUT_ADJUST) == 0 and deck.rd(LOOP_ACTIVE) == 1
    longer = want + (f1 - f0) / 75
    wraps = _wraps(deck.times(4.5))
    assert wraps and all(abs(w - longer) < 0.06 for w in wraps), (longer, wraps)
    deck.press(RELOOP)
    assert deck.rd(LOOP_ACTIVE) == 0


def _jog(deck, degrees_s, secs, touch):
    sys.path.insert(0, str(ROOT / "app"))
    from controls import Jog  # noqa: E402
    face = json.loads((ROOT / "players/cdj400/face.json").read_text())
    jog = Jog(deck.send, **face["jog"]["counter"])
    jog.start()
    try:
        if touch:
            jog.touch(True)
        end = time.monotonic() + secs
        while time.monotonic() < end:
            jog.turn(degrees_s * 0.03, time.monotonic())
            time.sleep(0.03)
        jog.touch(False)
        jog.release(time.monotonic())
        time.sleep(2 * jog.SPREAD_S)    # its last move is done
    finally:
        jog.stop()


@pytest.mark.parametrize("vinyl, key, select, name, lamp, fx_bit", [
    (True, JET, 0, "BUBBLE", 0x80, None),
    (True, WAH, 1, "WAH", 0x20, 0x200),
    (True, ROLL, 2, "TRANS", 0x40, None),
    (False, JET, 0, "JET", 0x80, 0x100),
    (False, WAH, 1, "WAH", 0x20, 0x200),
    (False, ROLL, 2, "ROLL", 0x40, None),
], ids=["bubble", "wah-vinyl", "trans", "jet", "wah", "roll"])
def test_jog_effects(deck, vinyl, key, select, name, lamp, fx_bit):
    """JET/BUBBLE, WAH, ROLL/TRANS (FUN_31022fc4): VINYL mode picks
    BUBBLE/TRANS, CDJ mode JET/ROLL. The lamp blinks; touching the platter
    and turning it raises the effect depth in the DSP command word."""
    if bool(deck.rd(EFFECT_SET_VINYL)) != vinyl:
        deck.press(VINYL)
    assert bool(deck.rd(EFFECT_SET_VINYL)) == vinyl
    n0 = len(deck.shi_cmds())
    deck.press(key, settle=0.3)
    assert deck.rd(EFFECT_ACTIVE) == 1 and deck.rd(EFFECT_SELECT) == select
    assert name in deck.text()
    t0 = time.monotonic()
    _jog(deck, 300, 2.0, touch=True)
    assert any(f[104] & lamp for t, f in deck.frames if t >= t0)
    if fx_bit:
        words = [int(c, 16) & 0xFFFF for c in deck.shi_cmds()[n0:]]
        # bits 0x300 the effect, 0x1000 the sign, low byte the depth
        mine = [w & 0xFF for w in words if w & 0x0300 == fx_bit]
        assert mine and max(mine) > 0x40, [hex(w) for w in words]
    deck.press(key)
    assert deck.rd(EFFECT_ACTIVE) == 0


def test_hold_latches_effect(deck):
    deck.press(HOLD, settle=0.5)
    assert deck.rd(EFFECT_HOLD) == 1 and "HOLD" in deck.text()
    deck.press(JET, settle=0.5)
    assert "-HOLD" in deck.text()
    deck.press(JET, settle=0.5)
    assert deck.rd(EFFECT_ACTIVE) == 0
    deck.press(HOLD, settle=0.5)
    assert deck.rd(EFFECT_HOLD) == 0

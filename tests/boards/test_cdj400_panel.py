# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ-400 panel bridge: key datagrams in, 114-byte `pnl` frames out."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path(os.environ.get("QEMU_M68K_BUILD", os.path.expanduser("~/qemu-build-m68k")))
QEMU = BUILD / ("qemu-system-m68k.exe" if os.name == "nt" else "qemu-system-m68k")
FLASH = ROOT / "extract/cdj400/flash_cdj400.bin"


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _frames(sock, seconds):
    """Collect every pnl frame that arrives in <seconds>."""
    out, end = [], time.time() + seconds
    while time.time() < end:
        sock.settimeout(max(end - time.time(), 0.01))
        try:
            msg = sock.recv(1024).decode()
        except socket.timeout:
            break
        if msg.startswith("pnl "):
            out.append(bytes.fromhex(msg[4:]))
    return out


def test_panel_keys_and_state(tmp_path):
    if not QEMU.is_file() or not FLASH.is_file():
        pytest.skip("qemu-system-m68k or the CDJ-400 firmware is not installed")
    keyport, stateport = _free_port(), _free_port()
    state = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    state.bind(("127.0.0.1", stateport))
    keys = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    env = dict(os.environ, CDJ_PANEL_KEYSOCK=str(keyport),
               CDJ_PANEL_STATESOCK=str(stateport))
    args = [str(QEMU), "-M", "cdj400", "-display", "none", "-serial", "none",
            "-monitor", "stdio", "-drive",
            f"if=pflash,format=raw,file={FLASH},snapshot=on"]
    with subprocess.Popen(args, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            time.sleep(15)          # firmware boot
            before = _frames(state, 5)
            assert before and all(len(f) == 114 for f in before)
            mt = before[-1][103] & 0x08
            keys.sendto(b"0x10:0x01:300:or", ("127.0.0.1", keyport))
            time.sleep(2)
            after = _frames(state, 5)
            assert after and after[-1][103] & 0x08 != mt, "MASTER TEMPO did not toggle"
            # PLAY with no media must not crash the board.
            keys.sendto(b"0x0e:0x20:300:or", ("127.0.0.1", keyport))
            time.sleep(2)
            assert proc.poll() is None
        finally:
            if proc.poll() is None:
                proc.kill()


def test_cdj400_jog_calibration():
    face = json.loads((ROOT / "players/cdj400/face.json").read_text())
    counter = face["jog"]["counter"]
    assert counter["counts_per_rev"] == 3600
    assert counter["nominal_period"] == pytest.approx(370.37)

    sys.path.insert(0, str(ROOT / "app"))
    from controls import Jog  # noqa: E402

    emitted = []
    jog = Jog(lambda d: emitted.append(d), **counter)
    t = 100.0
    jog.touch(True)
    for _ in range(10):
        t += 0.016
        jog.turn(3.2, t)  # 200 deg/s == 1.0x nominal platter speed
    w5_hi = [int(s.split(":")[1]) for s in emitted if s.startswith("0x0a:") and s.endswith(":lvl")]
    w5_lo = [int(s.split(":")[1]) for s in emitted if s.startswith("0x0b:") and s.endswith(":lvl")]
    assert w5_hi and w5_lo
    period = (w5_hi[-1] << 8) | w5_lo[-1]
    assert 350 <= period <= 400
    jog.touch(False)
    jog.release(t + 0.02)
    jog.pump(t + 0.1)                   # its last move is done
    assert any(s == "0x0c:32:0:hold" for s in emitted)
    assert any(s == "0x0c:32:0:rel" for s in emitted)
    assert any(s == "0x0c:128:150:or" for s in emitted)

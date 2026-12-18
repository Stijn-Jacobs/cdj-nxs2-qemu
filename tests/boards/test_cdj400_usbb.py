# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end tests for CDJ-400 rear USB-B (PC / HID + MIDI + USB-Audio) device mode."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import struct
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path(os.environ.get("QEMU_M68K_BUILD", os.path.expanduser("~/qemu-build-m68k")))
QEMU = BUILD / ("qemu-system-m68k.exe" if os.name == "nt" else "qemu-system-m68k")
FLASH = ROOT / "extract/cdj400/flash_cdj400.bin"

EXPECTED_STATUS = (
    "configured vid=08e4 pid=0143 midi_in=83 midi_out=00 "
    "hid_in=85 hid_out=04"
)
EXPECTED_HID_DESC = bytes.fromhex(
    "06a0ff0901a1010902a10006a1ff090309041580257f350045ff750895148102"
    "090509061580257f350045ff750895249102c0c0"
)


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _UsbBHarness:
    def __init__(self, proc, usbf_sock, key_sock, key_port, state_sock):
        self.proc = proc
        self.usbf_sock = usbf_sock
        self.key_sock = key_sock
        self.key_port = key_port
        self.state_sock = state_sock
        self.peer = None
        self.status = None
        self.hid_desc = None
        self.hid_in = []
        self.midi_in = []
        self.ctrl_replies = []
        self.pnl_frames = []

    def drain(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            while True:
                try:
                    pkt, addr = self.usbf_sock.recvfrom(2048)
                except socket.timeout:
                    break
                self.peer = addr
                if pkt[0] == 0:
                    msg = pkt[1:].decode("ascii", "replace")
                    if msg.startswith("configured "):
                        self.status = msg
                    elif msg.startswith("hid_desc="):
                        self.hid_desc = bytes.fromhex(msg.split("=", 1)[1])
                elif pkt[0] == 0x80:
                    self.ctrl_replies.append(pkt[9:])
                elif pkt[0] == 0x85:
                    self.hid_in.append(pkt[9:])
                elif pkt[0] == 0x83:
                    self.midi_in.append(pkt[9:])
            while True:
                try:
                    msg = self.state_sock.recv(1024).decode()
                except socket.timeout:
                    break
                if msg.startswith("pnl "):
                    self.pnl_frames.append(bytes.fromhex(msg[4:]))
            time.sleep(0.05)

    def send_key(self, spec):
        self.key_sock.sendto(spec.encode("ascii"), ("127.0.0.1", self.key_port))

    def send_hid_out(self, report):
        assert self.peer is not None
        assert len(report) == 36
        self.usbf_sock.sendto(bytes([0x04]) + report, self.peer)

    def send_control(self, setup, data=b""):
        assert self.peer is not None
        self.ctrl_replies.clear()
        self.usbf_sock.sendto(bytes([0x80]) + setup + data, self.peer)
        deadline = time.time() + 3.0
        while time.time() < deadline and not self.ctrl_replies:
            self.drain(0.05)
        assert self.ctrl_replies, "control transfer timed out"
        return self.ctrl_replies.pop(0)

    def send_iso_audio(self, pcm):
        assert self.peer is not None
        self.usbf_sock.sendto(bytes([0x01]) + pcm, self.peer)


@contextmanager
def _usbb_deck(tmp_path):
    if not QEMU.is_file() or not FLASH.is_file():
        pytest.skip("qemu-system-m68k or the CDJ-400 firmware is not installed")

    usbf_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    usbf_sock.bind(("127.0.0.1", 0))
    usbf_sock.settimeout(0.02)
    usbf_port = usbf_sock.getsockname()[1]

    state_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    state_sock.bind(("127.0.0.1", 0))
    state_sock.settimeout(0.02)
    state_port = state_sock.getsockname()[1]

    key_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    key_port = _free_port()

    env = dict(
        os.environ,
        CDJ_USBF_HOST=str(usbf_port),
        CDJ_PANEL_STATESOCK=str(state_port),
        CDJ_PANEL_KEYSOCK=str(key_port),
    )
    args = [
        str(QEMU), "-M", "cdj400", "-display", "none",
        "-serial", "none", "-monitor", "none",
        "-drive", f"if=pflash,format=raw,file={FLASH},snapshot=on",
    ]
    log_path = tmp_path / "cdj400_usbb.log"
    with open(log_path, "wb") as logf:
        proc = subprocess.Popen(
            args, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=logf,
        )
        harness = _UsbBHarness(proc, usbf_sock, key_sock, key_port, state_sock)
        try:
            yield harness, log_path
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            usbf_sock.close()
            state_sock.close()
            key_sock.close()


def test_cdj400_usbb_pc_mode_hid_midi_audio(tmp_path):
    """CDJ-400 rear USB-B enumerates and relays PC Mode HID IN/OUT, MIDI IN, and USB-Audio."""
    with _usbb_deck(tmp_path) as (deck, _):
        deadline = time.time() + 20.0
        while time.time() < deadline and (deck.status is None or deck.hid_desc is None):
            deck.drain(0.1)

        assert deck.status == EXPECTED_STATUS
        assert deck.hid_desc == EXPECTED_HID_DESC

        # Wait until panel frames settle before pressing USB.
        boot_deadline = time.time() + 15.0
        while time.time() < boot_deadline and len(deck.pnl_frames) < 40:
            deck.drain(0.2)
        assert deck.pnl_frames and (deck.pnl_frames[-1][106] & 0x02) == 0

        # Enter PC Mode via USB key (`w7 0x0001`).
        deck.send_key("0x0f:0x01:300:or")
        pc_deadline = time.time() + 6.0
        while time.time() < pc_deadline and (deck.pnl_frames[-1][106] & 0x02) == 0:
            deck.drain(0.1)
        assert (deck.pnl_frames[-1][106] & 0x02) == 0x02, "PC indicator LED did not turn on"

        # Wait briefly for initial HID IN / MIDI IN traffic, then press PLAY & CUE.
        deck.drain(0.5)
        n_hid0 = len(deck.hid_in)
        n_midi0 = len(deck.midi_in)
        deck.send_key("0x0e:0x20:300:or")  # PLAY
        deck.drain(0.8)
        deck.send_key("0x0e:0x40:300:or")  # CUE
        deck.drain(1.0)

        hid_reports = deck.hid_in[n_hid0:]
        midi_pkts = b"".join(deck.midi_in[n_midi0:])
        assert any(len(r) == 20 and (r[0] & 0x80) for r in hid_reports), "PLAY missing from HID IN"
        assert any(len(r) == 20 and (r[0] & 0x40) for r in hid_reports), "CUE missing from HID IN"
        assert bytes.fromhex("0990007f") in midi_pkts, "PLAY Note On missing from MIDI IN"
        assert bytes.fromhex("0990017f") in midi_pkts, "CUE Note On missing from MIDI IN"

        # HID OUT (`EP 0x04`, 36 bytes): set VFD/LED bytes via FUN_310be89c.
        before_hid_out = deck.pnl_frames[-1]
        hid_out = bytearray(36)
        hid_out[4] = 0xFF
        hid_out[5] = 0xFF
        hid_out[8] = 0x0F
        hid_out[11] = 0x08
        hid_out[24:36] = b"HELLO CDJ400"
        deck.send_hid_out(bytes(hid_out))
        deck.drain(0.6)
        after_hid_out = deck.pnl_frames[-1]
        assert after_hid_out[:96] != before_hid_out[:96], "HID OUT did not update VFD glyphs"

        # USB-Audio streaming interface alt setting 1 + ISO OUT PCM frames on EP 0x01.
        reply = deck.send_control(bytes([0x01, 0x0B, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00]))
        assert reply == b"\x00"
        pcm = struct.pack("<hh", 1000, -1000) * 44
        for _ in range(10):
            deck.send_iso_audio(pcm)
            time.sleep(0.005)
        deck.drain(0.3)

        # Toggle USB key again to leave PC Mode cleanly.
        deck.send_key("0x0f:0x01:300:or")
        exit_deadline = time.time() + 5.0
        while time.time() < exit_deadline and (deck.pnl_frames[-1][106] & 0x02) != 0:
            deck.drain(0.1)
        assert (deck.pnl_frames[-1][106] & 0x02) == 0, "PC indicator LED did not turn off"
        assert deck.proc.poll() is None

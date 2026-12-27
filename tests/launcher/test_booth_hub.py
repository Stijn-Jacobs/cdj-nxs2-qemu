# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/booth_hub.py: the deck wire, and the frames the DSP is given.
The wire is the one hw/dj/common/cdj_booth_tap.c sends."""
import os
import socket
import struct
import sys
import threading
import wave

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(EMU, "launcher"))
import booth_hub  # noqa: E402


def hello(channel, rate=44100):
    return b"CBTH" + struct.pack("<BBH", 1, channel, rate)


def block(first, frames):
    return struct.pack("<IHH", first, len(frames), 0) + b"".join(struct.pack("<hh", *f) for f in frames)


def deck(channel, first=0, n=512, base=0):
    d = booth_hub.DeckStream()
    d.feed(hello(channel) + block(first, [(base + k, -base - k) for k in range(n)]))
    return d


def test_stream_in_pieces_equals_in_one():
    data = hello(2) + block(0, [(k, -k) for k in range(300)]) + block(300, [(k, k) for k in range(5)])
    whole = booth_hub.DeckStream()
    whole.feed(data)
    cut = booth_hub.DeckStream()
    for i in range(0, len(data), 7):
        cut.feed(data[i:i + 7])
    assert (whole.channel, whole.have(), whole.lost) == (2, 305, 0)
    assert (cut.channel, cut.have(), cut.frames) == (2, 305, whole.frames)
    assert cut.rate == 44100


def test_a_gap_in_the_decks_count_is_counted():
    d = booth_hub.DeckStream()
    d.feed(hello(0) + block(1000, [(1, 1)] * 4) + block(1010, [(1, 1)] * 4))
    assert (d.first, d.lost, d.have()) == (1000, 6, 8)


def test_bad_hello_is_refused():
    with pytest.raises(ValueError):
        booth_hub.DeckStream().feed(b"XXXX" + bytes(4))
    with pytest.raises(ValueError):
        booth_hub.DeckStream().feed(hello(4))


def test_pairs_land_on_their_channel_at_full_scale():
    bus = booth_hub.Lockstep(2)
    bus.add(deck(0, base=1))
    bus.add(deck(3, base=100))
    group = bus.pull(4, timeout=1)
    words = struct.unpack("<%di" % (4 * 8), group)
    for k in range(4):
        frame = words[k * 8:k * 8 + 8]
        assert frame[0:2] == ((1 + k) << 16, -(1 + k) << 16)
        assert frame[2:6] == (0, 0, 0, 0)
        assert frame[6:8] == ((100 + k) << 16, -(100 + k) << 16)


def test_a_dsp_with_two_lanes_pairs_takes_a_shorter_frame():
    bus = booth_hub.Lockstep(2, pairs=2)
    bus.add(deck(1, base=7))
    bus.add(deck(3, base=9))
    out = bus.pull(4, timeout=1)
    assert len(out) == 4 * 4 * 4
    assert struct.unpack_from("<4i", out, 0) == (0, 0, 7 << 16, -7 << 16)


def test_waits_for_every_deck_and_runs_at_the_slowest():
    bus = booth_hub.Lockstep(2)
    fast, slow = deck(0, n=512), deck(1, n=100)
    bus.add(fast)
    assert bus.pull(64, timeout=0.05) == b""        # the second deck is not there yet
    bus.add(slow)
    assert len(bus.pull(64, timeout=1)) == 64 * 32
    assert bus.pull(64, timeout=0.05) == b""        # slow has 36 left
    slow.feed(block(100, [(0, 0)] * 100))
    assert len(bus.pull(64, timeout=1)) == 64 * 32
    assert fast.have() == 512 - 128


def test_a_deck_that_hangs_up_is_used_up_then_dropped():
    bus = booth_hub.Lockstep(2)
    a, b = deck(0, n=130), deck(1, n=64)
    bus.add(a)
    bus.add(b)
    bus.pull(64, timeout=1)
    bus.drop(b)
    out = bus.pull(64, timeout=1)                   # b has nothing left: a goes on alone
    assert struct.unpack_from("<i", out, 8)[0] == 0 and struct.unpack_from("<i", out, 0)[0] == 64 << 16
    bus.drop(a)
    assert bus.pull(64, timeout=1) is None          # 2 frames of a are less than a group


def test_a_late_deck_joins_where_the_booth_is():
    bus = booth_hub.Lockstep(1)
    bus.add(deck(0, n=256))
    bus.pull(64, timeout=1)
    bus.add(deck(1, n=64, base=5000))
    out = bus.pull(64, timeout=1)
    assert struct.unpack_from("<i", out, 0)[0] == 64 << 16          # deck 0 went on
    assert struct.unpack_from("<i", out, 8)[0] == 5000 << 16        # deck 1 from its own first frame


def test_what_each_deck_sent_can_be_recorded():
    got = {}
    bus = booth_hub.Lockstep(1, record=lambda ch, pcm: got.setdefault(ch, bytearray()).extend(pcm))
    bus.add(deck(2, n=64, base=3))
    bus.pull(64, timeout=1)
    assert bytes(got[2]) == b"".join(struct.pack("<hh", 3 + k, -3 - k) for k in range(64))


def test_one_channel_cannot_have_two_decks():
    bus = booth_hub.Lockstep(1)
    bus.add(deck(1))
    with pytest.raises(ValueError):
        bus.add(deck(1))


def test_tone_is_a_sine_at_its_level():
    t = booth_hub.Tone(0, 1000, -6)
    left = struct.unpack("<%dh" % 88200, t.take(44100))[0::2]
    assert max(left) == pytest.approx(32767 * 10 ** (-6 / 20), abs=2)
    assert left[0] == 0 and abs(left[44100 - 1]) < 3000


def test_end_to_end_through_sockets(tmp_path):
    """Two decks send over TCP, a fake DSP echoes input lanes 0 and 3 (the
    first sample of the pairs on channels 0 and 1) as its two output lanes."""
    dsp_srv = socket.socket()
    dsp_srv.bind(("127.0.0.1", 0))
    dsp_srv.listen(1)
    hub_port = socket.socket()
    hub_port.bind(("127.0.0.1", 0))
    listen = hub_port.getsockname()[1]
    hub_port.close()
    wav = tmp_path / "out.wav"
    N = 1024
    done = threading.Thread(target=booth_hub.main, args=([
        "--listen", str(listen), "--dsp", str(dsp_srv.getsockname()[1]), "--decks", "2",
        "--wav", str(wav), "--frames", str(N), "--drain", "0.3"],))
    done.start()
    conn, _ = dsp_srv.accept()

    def echo():
        buf = b""
        while len(buf) < N * 32:
            try:
                data = conn.recv(65536)
            except OSError:
                break
            if not data:
                break
            buf += data
            while len(buf) >= 32:
                w = struct.unpack("<8i", buf[:32])
                conn.sendall(struct.pack("<2i", w[0], w[2]))
                buf = buf[32:]
    threading.Thread(target=echo, daemon=True).start()
    for ch in (0, 1):
        for _ in range(100):
            try:
                s = socket.create_connection(("127.0.0.1", listen))
                break
            except OSError:
                threading.Event().wait(0.05)
        s.sendall(hello(ch) + b"".join(block(f, [(1000 * (ch + 1) + k, 0) for k in range(f, f + 256)])
                                        for f in range(0, N, 256)))
        s.close()
    done.join(20)
    assert not done.is_alive()
    with wave.open(str(wav)) as w:
        assert w.getnchannels() == 2 and w.getnframes() == N
        pcm = struct.unpack("<%dh" % (2 * N), w.readframes(N))
    assert pcm[0::2] == tuple(1000 + k for k in range(N))
    assert pcm[1::2] == tuple(2000 + k for k in range(N))


def test_the_window_holds_the_hub_to_what_the_dsp_has_answered(tmp_path):
    """A DSP that answers a frame only every 20 ms is never given more than
    the window ahead of its answers."""
    import time
    dsp_srv = socket.socket()
    dsp_srv.bind(("127.0.0.1", 0))
    dsp_srv.listen(1)
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    listen = probe.getsockname()[1]
    probe.close()
    N, WINDOW = 4096, 512
    done = threading.Thread(target=booth_hub.main, args=([
        "--listen", str(listen), "--dsp", str(dsp_srv.getsockname()[1]), "--tone", "0:1000:-20",
        "--pairs", "1", "--frames", str(N), "--window", str(WINDOW), "--drain", "0.2"],))
    done.start()
    conn, _ = dsp_srv.accept()
    seen = {"taken": 0, "answered": 0, "worst": 0}

    def take():
        while seen["taken"] < N:
            data = conn.recv(65536)
            if not data:
                break
            seen["taken"] += len(data) // 8
            seen["worst"] = max(seen["worst"], seen["taken"] - seen["answered"])
    taker = threading.Thread(target=take, daemon=True)
    taker.start()
    while seen["taken"] < N and taker.is_alive():
        if seen["answered"] < seen["taken"]:
            time.sleep(0.0003)
            seen["answered"] += 1   # before the hub can act on it
            conn.sendall(b"\0" * 8)
        else:
            time.sleep(0.001)
    conn.close()
    done.join(30)
    assert seen["taken"] == N
    assert seen["worst"] <= WINDOW + booth_hub.STEP

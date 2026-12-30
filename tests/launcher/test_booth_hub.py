# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/booth_hub.py: the deck wire, and the frames the DSP is given.
The wire is the one hw/dj/common/cdj_booth_tap.c sends."""
import os
import socket
import struct
import threading
import time
import wave

import pytest

from launcher import booth_hub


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


class Clock:
    """Time that passes only while the bus waits."""

    def __init__(self, bus, monkeypatch):
        self.now = 100.0
        monkeypatch.setattr(booth_hub.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(bus.lock, "wait", self.wait, raising=False)

    def wait(self, left=None):
        assert left is not None, "it waits for a deck"
        self.now += left


def test_with_no_deck_the_silence_goes_out_at_real_time(monkeypatch):
    bus = booth_hub.Lockstep(1, silence=96000)
    clock = Clock(bus, monkeypatch)
    assert all(bus.pull(256, timeout=0.5) == bytes(256 * 32) for _ in range(3751))
    assert clock.now - 100 == pytest.approx(10)             # 3750 groups of 256 frames at 96 kHz
    clock.now += 60                                         # held up for a minute: no minute's worth at once
    start = clock.now
    for _ in range(376):
        bus.pull(256, timeout=0.5)
    assert clock.now - start == pytest.approx(1 - booth_hub.CATCH_UP, abs=0.005)


def test_a_deck_takes_over_from_the_silence_and_gives_way_to_it(monkeypatch):
    bus = booth_hub.Lockstep(1, silence=96000)
    clock = Clock(bus, monkeypatch)
    bus.pull(64, timeout=0.5)
    a = deck(0, n=128, base=5)
    bus.add(a)
    start = clock.now
    assert struct.unpack_from("<i", bus.pull(64, timeout=0.5))[0] == 5 << 16
    assert struct.unpack_from("<i", bus.pull(64, timeout=0.5))[0] == 69 << 16
    assert clock.now == start                               # the deck's pace, not the clock's
    assert bus.pull(64, timeout=0.5) == b""                 # it is late: waited for, not talked over
    bus.drop(a)
    assert bus.pull(64, timeout=0.5) == bytes(64 * 32) and bus.decks == {}


def hub(dsp, *more):
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    thread = threading.Thread(target=booth_hub.main, args=([
        "--listen", str(port), "--dsp", str(dsp.getsockname()[1]), "--drain", "0.2", *more],))
    thread.start()
    return port, thread


def test_a_mixer_without_players_runs_in_real_time_into_a_96_khz_wav(tmp_path):
    """A DSP whose output starts before it has taken anything, as a program
    does that sets up its sending side first, with nobody on any channel."""
    dsp, wav, rate = socket.create_server(("127.0.0.1", 0)), tmp_path / "out.wav", 96000
    n = rate // 2 // 256 * 256
    start = time.monotonic()
    _port, thread = hub(dsp, "--silence", "--rate", str(rate), "--frames", str(n), "--wav", str(wav))
    conn, _ = dsp.accept()
    conn.sendall(bytes(8 * 1000))
    got = bytearray()
    while len(got) < n * 32:
        data = conn.recv(65536)
        if not data:
            break
        got += data
        conn.sendall(bytes(len(got) // 32 * 8 - (len(got) - len(data)) // 32 * 8))
    took = time.monotonic() - start
    thread.join(20)
    conn.close()
    dsp.close()
    assert not thread.is_alive() and got == bytes(n * 32)
    assert took > n / rate - 2 * booth_hub.CATCH_UP
    with wave.open(str(wav)) as w:
        assert (w.getframerate(), w.getnframes()) == (rate, n + 1000)


def test_a_deck_of_another_rate_is_refused_and_not_played_at_the_wrong_pitch(capfd):
    dsp = socket.create_server(("127.0.0.1", 0))
    port, thread = hub(dsp, "--silence", "--rate", "96000", "--frames", "9600")
    conn, _ = dsp.accept()
    with socket.create_connection(("127.0.0.1", port)) as d:
        d.sendall(hello(1) + block(0, [(9, 9)] * 256))
        d.settimeout(10)
        try:
            assert d.recv(1) == b""         # hung up
        except ConnectionError:
            pass
    got = 0
    while got < 9600 * 32:
        data = conn.recv(65536)
        assert not any(data)
        if not data:
            break
        conn.sendall(bytes((got + len(data)) // 32 * 8 - got // 32 * 8))
        got += len(data)
    thread.join(20)
    conn.close()
    dsp.close()
    assert "channel 1 sends 44100 frames a second, the mixer takes 96000" in capfd.readouterr().err


def test_what_a_dsp_puts_out_unasked_does_not_widen_the_window():
    dsp = socket.create_server(("127.0.0.1", 0))
    _port, thread = hub(dsp, "--silence", "--rate", "96000", "--frames", "38400")
    conn, _ = dsp.accept()
    conn.sendall(bytes(8 * 20000))
    conn.settimeout(0.4)
    got = 0
    try:
        while True:
            data = conn.recv(65536)
            if not data:
                break
            got += len(data) // 32
    except socket.timeout:
        pass
    conn.close()
    dsp.close()
    thread.join(5)          # and it ends with the DSP, not when its patience does
    assert not thread.is_alive() and 0 < got <= 20 * booth_hub.STEP


def test_a_deck_at_96_khz_is_taken_though_its_hello_has_16_bits_for_the_rate():
    dsp = socket.create_server(("127.0.0.1", 0))
    port, thread = hub(dsp, "--silence", "--rate", "96000", "--frames", "4800")
    conn, _ = dsp.accept()      # the hub listens before it connects
    with socket.create_connection(("127.0.0.1", port)) as d:
        d.sendall(hello(1, 96000 & 0xFFFF) + block(0, [(9, 9)] * 256))
        got = bytearray()
        while len(got) < 4800 * 32 and 9 << 16 not in struct.unpack("<%di" % (len(got) // 4), got[:len(got) // 4 * 4]):
            data = conn.recv(65536)
            if not data:
                break
            conn.sendall(bytes((len(got) + len(data)) // 32 * 8 - len(got) // 32 * 8))
            got += data
    conn.close()
    dsp.close()
    thread.join(20)
    assert struct.pack("<8i", 0, 0, 9 << 16, 9 << 16, 0, 0, 0, 0) in got


def test_behind_a_rate_converter_the_window_counts_in_the_same_time():
    """The DSP answers 320 frames for every 147 the hub sends: the hub goes on
    to the end, never further ahead than its window and a group of its own
    frames, and its WAV has the DSP's rate."""
    dsp = socket.create_server(("127.0.0.1", 0))
    dsp.settimeout(5)
    n, window = 256 * 60, 512
    _port, thread = hub(dsp, "--silence", "--dsp-rate", "96000", "--frames", str(n), "--window", str(window))
    conn, _ = dsp.accept()
    taken = back = worst = 0
    conn.settimeout(3)
    while taken < n:
        try:
            data = conn.recv(256 * 8 * 4)
        except socket.timeout:
            break
        if not data:
            break
        taken += len(data) // 32
        worst = max(worst, taken - back * 147 / 320)
        time.sleep(0.002)
        due = taken * 320 // 147
        conn.sendall(bytes(8 * (due - back)))
        back = due
    conn.close()
    thread.join(5)
    assert taken == n and worst <= window + 256


def test_behind_a_rate_converter_a_slow_dsp_still_holds_the_hub():
    """A DSP that answers as many frames as it was sent, not 320 for 147, is at half its speed and gets no more than the window."""
    dsp = socket.create_server(("127.0.0.1", 0))
    dsp.settimeout(5)
    _port, thread = hub(dsp, "--silence", "--dsp-rate", "96000", "--frames", "25600", "--window", "512")
    conn, _ = dsp.accept()
    taken, end = 0, time.monotonic() + 1.5
    conn.settimeout(0.1)
    while time.monotonic() < end:
        try:
            data = conn.recv(65536)
        except socket.timeout:
            continue
        taken += len(data) // 32
        conn.sendall(bytes(8 * (len(data) // 32)))
    conn.close()
    thread.join(5)
    assert taken <= (512 + 256) * 320 / (320 - 147) + 256


def test_the_wav_behind_a_rate_converter_has_the_dsps_rate(tmp_path):
    dsp = socket.create_server(("127.0.0.1", 0))
    dsp.settimeout(5)
    _port, thread = hub(dsp, "--silence", "--dsp-rate", "96000", "--frames", "256", "--wav", str(tmp_path / "o.wav"))
    conn, _ = dsp.accept()
    conn.sendall(bytes(8 * 557))
    thread.join(5)
    with wave.open(str(tmp_path / "o.wav")) as w:
        assert (w.getframerate(), w.getnframes()) == (96000, 557)


def test_the_speakers_get_the_master_and_never_half_a_frame():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    stop = threading.Event()
    speakers = booth_hub.Speakers(listener.getsockname()[1], 5, stop)
    board, _ = listener.accept()
    end = time.monotonic() + 5
    while not speakers.sock and time.monotonic() < end:
        time.sleep(0.01)
    dsp, far = socket.socketpair()
    frames = [(k << 16, -k << 16, 7 << 16, 9 << 16) for k in range(500)]   # a master and another output
    far.sendall(b"".join(struct.pack("<4i", *f) for f in frames))
    far.close()
    stats = {"out": 0}
    class Kept:
        lane, pcm = 2, b""

        def play(self, pcm):
            self.pcm += pcm

    phones = Kept()
    booth_hub.read_out(dsp, None, 4, stats, speakers, phones)
    assert phones.pcm == struct.pack("<hh", 7, 9) * 500
    board.settimeout(5)
    got = b""
    while len(got) < 2000:
        got += board.recv(4096)
    assert stats["out"] == 500
    assert got == b"".join(struct.pack("<hh", k, -k) for k in range(500))

    # A board that takes only part of what comes: the rest of a cut frame
    # goes first, whole frames that found no room are gone and counted.
    class Slow:
        def __init__(self):
            self.got, self.room = b"", 0

        def send(self, data):
            if not self.room:
                raise BlockingIOError
            n = min(self.room, len(data))
            self.got += data[:n]
            return n

    speakers.sock = slow = Slow()
    for slow.room, base in ((6, 0), (1, 10), (0, 20), (400, 30)):
        speakers.play(b"".join(struct.pack("<hh", base + k, base + k) for k in range(10)))
    values = struct.unpack("<%dh" % (len(slow.got) // 2), slow.got)
    assert values == tuple(v for k in [0, 1, *range(30, 40)] for v in (k, k))
    assert speakers.missed == 8 + 10 + 10
    stop.set()
    board.close()
    listener.close()


def test_a_deck_the_hub_does_not_read_is_held_up_within_half_a_second_of_sound():
    """Else it runs on beside a slower mixer, and its sound comes that much later."""
    listener = booth_hub.listen("127.0.0.1", 0)
    # The deck's end as cdj_booth_tap.c sets it.
    deck_end = socket.create_connection(listener.getsockname())
    deck_end.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, booth_hub.SOCKET_BYTES)
    conn, _ = listener.accept()
    deck_end.settimeout(0.3)
    held = 0
    try:
        while held < 4_000_000:
            held += deck_end.send(bytes(1032))
    except socket.timeout:
        pass
    for s in (deck_end, conn, listener):
        s.close()
    assert held < 44100 * booth_hub.FRAME_BYTES / 2


def test_both_ends_of_a_decks_socket_agree_on_its_size():
    source = os.path.join(os.path.dirname(booth_hub.__file__), "..", "hw", "dj", "common", "cdj_booth_tap.c")
    with open(source, encoding="utf-8") as f:
        text = f.read()
    assert "#define SOCKET_BYTES %d\n" % booth_hub.SOCKET_BYTES in text.replace("\r\n", "\n")
    assert "SO_SNDBUF, &bytes" in text

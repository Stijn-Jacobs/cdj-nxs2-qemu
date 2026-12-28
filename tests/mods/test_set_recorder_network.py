# SPDX-License-Identifier: GPL-2.0-or-later
"""Recording CDJ-2000NXS2 decks from their network (mods/set_recorder/recorder/network.py): the
packets as set.jsonl, the decks' clocks on one, and the keys that start it."""
import json
import os
import random
import statistics
import struct
import wave

import pytest

from launcher import model
from launcher.beside import Start
from recorder import network, players, setfolder

NXS2 = model.load("cdj2000nxs2")
NAME = players.load(NXS2.id)["tcnet_name"]
HELD = [(k.off, k.mask) for k in (players.key(NXS2.id, name) for name in players.load(NXS2.id)["keys"]["held"])]

QUANTUM = 0.016         # the DSP and MAIN run in turns, two decks at once


class Deck:
    """Sends what the tcnet mod does. `slow` is its speed against the host's clock."""

    def __init__(self, log, number, boot=0.0, slow=1.0, seed=1):
        self.log, self.number, self.boot, self.slow = log, number, boot, slow
        self.noise = random.Random(seed)
        self.position, self.length, self.state, self.id = 0.0, 0, 0, 0
        self.own, self.host, self.sent = boot, 0.0, 0

    def header(self, kind, size):
        p = bytearray(size)
        p[2:8] = b"\3\5TCN" + bytes([kind])
        p[8:14] = b"NXS2-%d" % self.number
        struct.pack_into("<I", p, 20, round(self.own % 1 * 1e6) % 1000000)
        return p

    def send(self, port, p):
        self.log.packet(port, bytes(p), self.host + self.noise.uniform(0, 0.01))

    def run(self, seconds, speed=0.0, state=None):
        """Plays (or stands) for so long on its own clock."""
        if state is not None:
            self.state = state
        k = self.number - 1
        for _ in range(round(seconds / 0.02)):
            self.own += 0.02
            self.host += 0.02 / self.slow
            self.position += 0.02 * speed
            p = self.header(network.TIME, 162)
            old = self.noise.uniform(0, QUANTUM) * speed
            struct.pack_into("<I", p, 24 + 4 * k, max(round((self.position - old) * 1000), 0))
            struct.pack_into("<I", p, 56 + 4 * k, self.length * 1000)
            p[96 + k] = self.state
            self.send(60001, p)
            self.sent += 1
            if self.sent % 50 == 7:
                p = self.header(network.OPT_IN, 68)
                struct.pack_into("<H", p, 28, int(self.own + 1e-9) % 43200)
                self.send(60000, p)
                p = self.header(network.STATUS, 300)
                struct.pack_into("<I", p, 50 + 4 * k, self.id)
                self.send(60000, p)

    def load(self, number, length):
        self.run(0.3, state=0)
        self.length, self.position = length, 0.0
        self.run(0.5)
        self.id = number
        self.run(0.5, state=6)

    def link_status(self, source, number=None, pitch=1.0):
        p = bytearray(0x124)
        p[:11] = b"Qspt1WmJOL\x0a"
        p[0x24], p[0x28] = self.number, source
        struct.pack_into(">I", p, 0x2C, self.id if number is None else number)
        struct.pack_into(">I", p, 0x8C, round(pitch * 0x100000))
        self.log.packet(50002, bytes(p), self.host)


@pytest.fixture
def log():
    lines = []
    log = network.LinkLog("CDJ-2000NXS2", lines.append,
                          lambda number, seconds: {"file": "%d.mp3" % number, "duration": seconds}, NAME)
    log.said = lines
    return log


def told(log, *events, deck=1):
    return [(e["t"], e["event"], e["value"]) for e in log.said if e["event"] in events and e["deck"] == deck]


def test_a_track_loaded_played_and_paused(log):
    deck = Deck(log, 1, boot=71.3)
    deck.run(1)
    deck.load(45, 200)
    deck.run(2)
    began = deck.own - deck.boot
    deck.run(10, speed=1.0, state=3)
    ended = deck.own - deck.boot
    deck.run(4, state=5)
    log.close()
    (t, _, value), = told(log, "load")
    assert value == {"file": "45.mp3", "duration": 200} and t == pytest.approx(1.3, abs=0.03)
    (t0, _, p0), (t1, _, p1) = told(log, "play", "stop")
    assert t0 == pytest.approx(began, abs=0.03) and p0 == pytest.approx(t0 - began, abs=0.012)
    assert t1 == pytest.approx(ended, abs=0.04) and p1 == pytest.approx(10, abs=0.002)
    assert not told(log, "jump")
    times = [e["t"] for e in log.said]
    assert times == sorted(times)


def test_the_positions_are_smoother_than_what_the_deck_sends(log):
    deck = Deck(log, 1)
    deck.load(1, 200)
    start = deck.own
    deck.run(20, speed=1.03, state=3)
    log.close()
    off = [p - 1.03 * (t - start) for t, event, p in told(log, "pos") if t > start + 1]
    assert len(off) > 19 * 15
    assert max(off) - min(off) < 0.010


def test_a_loop_and_a_cue_are_jumps_with_their_reason(log):
    deck = Deck(log, 1)
    deck.load(1, 200)
    deck.position = 30.0
    deck.run(4, speed=1.0, state=3)
    for _ in range(3):
        deck.position -= 0.5
        deck.run(0.5, speed=1.0, state=4)
    deck.run(3, speed=1.0, state=3)
    deck.position = 30.0
    deck.run(1, state=6)
    deck.run(3, speed=1.0, state=3)
    deck.position = 90.0
    deck.run(3, speed=1.0, state=3)
    log.close()
    jumps = [value for _, _, value in told(log, "jump")]
    assert [j["why"] for j in jumps] == ["loop"] * 3 + ["cue", "?"]
    for jump in jumps[:3]:
        assert jump["from"] - jump["to"] == pytest.approx(0.5, abs=0.02)
    assert jumps[3]["to"] == 30.0 and jumps[4]["to"] == pytest.approx(90, abs=0.03)
    assert [event for _, event, _ in told(log, "play", "stop")] == ["play", "stop", "play", "stop"]


def test_a_nudge_of_a_standing_deck_is_no_play(log):
    deck = Deck(log, 1)
    deck.load(1, 200)
    for _ in range(4):
        deck.position += 0.01
        deck.run(0.5)
    deck.position = 50.0
    deck.run(1)
    log.close()
    assert not told(log, "play", "stop", "jump")
    assert told(log, "pos")[-1][2] == 50.0


def test_the_second_track_is_told_from_the_moment_it_came(log):
    deck = Deck(log, 1)
    deck.load(1, 200)
    deck.run(5, speed=1.0, state=3)
    before = deck.own
    deck.load(2, 180)
    deck.run(0.02, state=6)
    deck.run(5, speed=1.0, state=3)
    log.close()
    loads = told(log, "load")
    assert [v["file"] for _, _, v in loads] == ["1.mp3", "2.mp3"]
    assert loads[1][0] == pytest.approx(before + 0.3, abs=0.04)
    order = [event for _, event, _ in told(log, "load", "play", "stop")]
    assert order == ["load", "play", "stop", "load", "play", "stop"]


def in_step(a, b, seconds, **kw):
    """Both run at once, by the host's clock."""
    for _ in range(round(seconds / 0.02)):
        a.run(0.02, **kw)
        while b.host < a.host:
            b.run(0.02, **kw)


def test_two_decks_stay_on_one_clock(log):
    log.clock.deck = 2
    a, b = Deck(log, 1, boot=100.4), Deck(log, 2, boot=3.9, seed=2)
    in_step(a, b, 1)
    a.length = b.length = 200
    in_step(a, b, 1)
    in_step(a, b, 20, speed=1.0, state=3)
    log.close()
    starts = [told(log, "play", deck=n)[0][0] for n in (1, 2)]
    assert starts[0] == pytest.approx(starts[1], abs=0.03)
    # Both play from the same moment at the same speed: each is as far into its track all along.
    ahead = [[p - t for t, _, p in told(log, "pos", deck=n) if t > 3] for n in (1, 2)]
    assert all(len(a) > 200 and max(a) - min(a) < 0.02 for a in ahead)
    assert statistics.median(ahead[0]) == pytest.approx(statistics.median(ahead[1]), abs=0.012)


def test_decks_below_real_time_keep_their_speed(log):
    a, b = Deck(log, 1, boot=100.4, slow=0.6), Deck(log, 2, boot=3.9, slow=0.6, seed=2)
    a.length = b.length = 200
    in_step(a, b, 1)
    in_step(a, b, 20, speed=1.0, state=3)
    log.close()
    for n in (1, 2):
        lines = told(log, "pos", deck=n)
        (t0, _, p0), (t1, _, p1) = lines[30], lines[-1]
        assert (p1 - p0) / (t1 - t0) == pytest.approx(1.0, abs=0.004)
        assert not told(log, "jump", deck=n)


def test_a_deck_that_falls_behind_plays_on_straight_with_a_jump_for_what_it_lost(log):
    """Each deck at its own speed, now faster and now slower than the other."""
    a, b = Deck(log, 1, slow=0.6), Deck(log, 2, boot=3.9, slow=0.6, seed=2)
    a.length = b.length = 200
    in_step(a, b, 3)
    speeds = random.Random(5)
    for _ in range(100):
        a.slow = speeds.uniform(0.5, 0.66)
        in_step(a, b, 0.3, speed=1.0, state=3)
    log.close()
    pieces = [[]]
    lines = told(log, "play", "pos", "jump", "stop", deck=2)
    for t, event, value in lines[[event for _, event, _ in lines].index("play"):]:
        if event == "jump":
            pieces[-1].append((t, value["from"]))
            pieces.append([])
            value = value["to"]
        pieces[-1].append((t, value))
    assert 1 < len(pieces) < 40
    for piece in pieces:
        (t0, p0), (t1, p1) = piece[0], piece[-1]
        assert p1 - p0 == pytest.approx(t1 - t0, abs=0.02)
    # What it lost is lost: both end where the host's clock had them.
    ends = {n: told(log, "stop", deck=n)[-1] for n in (1, 2)}
    assert ends[1][0] == pytest.approx(ends[2][0], abs=0.15)


def test_a_recording_begun_while_a_deck_plays_has_its_place_from_before(log):
    a, b = Deck(log, 1, boot=5), Deck(log, 2, boot=3.9, seed=2)
    a.length = b.length = 200
    whole = log.packet
    log.packet = lambda port, data, now: log.own.setdefault(
        network.tcnet_deck(data, NAME.encode()), network.DeckClock()).packet(data, now)
    in_step(a, b, 3, speed=1.0, state=3)
    log.packet = whole
    in_step(a, b, 5, speed=1.0, state=3)
    log.close()
    ahead = [statistics.median(p - t for t, _, p in told(log, "pos", deck=n)) for n in (1, 2)]
    assert ahead[0] == pytest.approx(ahead[1], abs=0.006)


def test_a_gap_is_measured_on_the_decks_own_clock():
    clock = network.DeckClock()
    clock.time(300000, 10.0)
    clock.uptime(7)
    assert clock.time(320000, 10.02) == pytest.approx(0.32)
    # Four seconds of the host's were two of the deck's; the Opt-IN says so.
    clock.time(320000, 14.02)
    clock.uptime(9)
    assert clock.at == pytest.approx(2.32)
    assert clock.time(340000, 14.04) == pytest.approx(2.34)


def test_the_clock_goes_on_when_its_deck_is_gone():
    decks = {1: network.DeckClock(), 2: network.DeckClock()}
    clock = network.SetClock(decks, 1)

    def time(deck, now):
        decks[deck].time(round((now + 0.3 * deck) % 1 * 1e6), now)
        return clock.time(deck, now)
    assert time(2, 0.0) is None
    for k in range(100):
        now = k * 0.02
        one, other = time(1, now), time(2, now)
    assert one == pytest.approx(now) and other == pytest.approx(now, abs=0.006)
    for k in range(100, 400):
        now = k * 0.02
        other = time(2, now)
    assert clock.deck == 2 and other == pytest.approx(now, abs=0.006)


def test_the_track_is_the_one_of_the_player_it_was_loaded_from(log, capsys):
    a, b = Deck(log, 1), Deck(log, 2, seed=2)
    in_step(a, b, 1)
    a.length = b.length = 100
    a.id, b.id = 5, 6
    for deck, source in ((a, 2), (b, 4)):
        deck.link_status(source, pitch=1.02)
    in_step(a, b, 1.5)
    log.close()
    assert told(log, "load")[0][2]["file"] == "5.mp3"
    assert told(log, "load", deck=2)[0][2]["file"] == "track 6 of player 4"
    assert told(log, "rate")[0][2] == pytest.approx(1.02, abs=1e-5)


def test_key_lock_is_told_when_it_changes(log):
    deck = Deck(log, 1)
    deck.run(1)
    log.tell(1, "keylock", False)
    deck.run(1)
    log.tell(1, "keylock", False)
    log.tell(1, "keylock", True)
    log.close()
    (t0, _, first), (t1, _, second) = told(log, "keylock")
    assert (t0, first, second) == (0, False, True) and t1 == pytest.approx(2, abs=0.05)


def key(off, mask, op, at, dur=0):
    return b"qemu-system-sh4: info: panel: live key '0x%02x:%d:%d:%s' at %d ms" % (off, mask, dur, op, at)


def test_the_keys_held_for_a_second_count_once():
    keys = network.HeldKeys(HELD)
    keys.lines([key(0x14, 2, b"hold", 5)], 0.0)
    assert not keys.poll(5.0)
    keys.lines([key(0x14, 4, b"hold", 9), key(0x10, 1, b"or", 9, 150)], 5.0)
    assert [keys.poll(t) for t in (5.0, 5.9, 6.0, 6.1, 9.0)] == [False, False, True, False, False]
    keys.lines([key(0x14, 4, b"rel", 9)], 9.0)
    assert not keys.poll(9.1)
    keys.lines([key(0x14, 4, b"hold", 9)], 9.2)
    assert [keys.poll(t) for t in (9.2, 10.3)] == [False, True]


def test_a_tap_of_one_key_or_both_is_no_hold():
    keys = network.HeldKeys(HELD)
    keys.lines([key(0x14, 2, b"or", 5, 150), key(0x14, 4, b"or", 5, 150)], 0.0)
    assert not any(keys.poll(t / 10) for t in range(30))


def test_a_log_is_followed_by_whole_lines_and_from_its_start_when_it_is_new(tmp_path):
    path = tmp_path / "main.log"
    tail = network.Tail(str(path))
    assert tail.lines() == []
    path.write_bytes(b"one\ntw")
    assert tail.lines() == [b"one"]
    with open(path, "ab") as f:
        f.write(b"o\n")
    assert tail.lines() == [b"two"]
    path.write_bytes(b"new\n")
    assert tail.lines() == [b"new"]


@pytest.fixture
def decks(tmp_path, monkeypatch):
    """A LinkRecorder of two decks whose packets are handed to it."""
    exported = []
    monkeypatch.setattr(setfolder, "export", exported.append)
    monkeypatch.setattr(setfolder.Tracks, "by_id", lambda self, number, seconds: {"file": "x", "duration": seconds})
    r = network.LinkRecorder(NXS2, "239.77.77.1:45000", ["show1", "show2"], "", [], 0, "", "",
                                 base=str(tmp_path / "sets"))
    r.exported = exported
    return r


def test_one_press_records_every_deck_and_the_next_ends_it(decks, tmp_path):
    a, b = Deck(decks, 1), Deck(decks, 2, seed=2)
    in_step(a, b, 1)
    decks.key_lock[1] = True
    decks.press(1)
    in_step(a, b, 2)
    assert decks.log.clock.deck == 2
    decks.press(0)
    decks.close()
    folder, = decks.exported
    with open(folder + "/set.jsonl", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f]
    assert lines[0]["value"] == {"version": 1, "clock": "deck", "player": "CDJ-2000NXS2"}
    assert {line["deck"] for line in lines if line["event"] == "pos"} == {1, 2}
    assert [line["deck"] for line in lines if line["event"] == "keylock"] == [2]
    assert not decks.log


def test_the_decks_are_started_so_that_they_can_be_heard():
    def ready(link):
        start = Start(None, NXS2, {"CDJ_DJLINK": link}, {})
        problem = network.Network.problem(start)
        if not problem:
            network.Network(start)
        return problem, start.conf, start.env
    assert ready("0") == ("", {"CDJ_DJLINK": "1"}, {"CDJ_MAIN_TCNET": "1", "CDJ_MAIN_TCNETTIME": "1"})
    problem, conf, env = ready("tap:x")
    assert "tap:x" in problem and (conf, env) == ({"CDJ_DJLINK": "tap:x"}, {})


def test_the_recording_becomes_a_project(decks, tmp_path, monkeypatch):
    """Two tracks of 120 and 126 BPM, the second played in step with the first."""
    import set2flp

    def track(self, number, seconds):
        # The deck gives whole seconds; the file is what counts.
        name = "tracks/%d.wav" % number
        os.makedirs(os.path.join(self.folder, "tracks"), exist_ok=True)
        with wave.open(os.path.join(self.folder, name), "wb") as w:
            w.setparams((1, 1, 1000, 0, "NONE", ""))
            w.writeframes(bytes(1000 * int(seconds) + 400))
        return {"file": name, "duration": seconds, "bpm": {5: 120, 6: 126}[number], "beats": [[1, 0.0]]}
    monkeypatch.setattr(setfolder.Tracks, "by_id", track)
    a, b = Deck(decks, 1, boot=40), Deck(decks, 2, seed=2)
    in_step(a, b, 1)
    a.length = b.length = 100
    a.id, b.id = 5, 6
    decks.press(0)
    in_step(a, b, 1.5)
    for _ in range(1000):
        a.run(0.02, speed=1.0, state=3)
        while b.host < a.host:
            b.run(0.02, speed=120 / 126, state=3)
    in_step(a, b, 1, state=5)
    decks.press(0)
    decks.close()
    export = set2flp.Export(decks.exported[0], str(tmp_path / "set.flp"), False)
    assert export.run() == []
    assert [bpm for _, bpm in export.tempo.steps] == [pytest.approx(120, abs=0.1)]
    first, second = export.clips       # a clip each, both in the tempo of the set
    for clip, bpm in ((first, 120), (second, 126)):
        assert clip.speed.per_beat == pytest.approx(60 / bpm, rel=0.001)
        assert clip.beat1 - clip.beat0 == pytest.approx(40, abs=0.1)
    assert first.beat0 == pytest.approx(second.beat0, abs=0.06)
    assert export.file_times(first.load)[0] == 100.4

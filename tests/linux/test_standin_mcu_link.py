# SPDX-License-Identifier: GPL-2.0-or-later
"""The link of linux/standin/kinds/framelink.c to an MCU that runs its own
firmware (mcu=), against an MCU played here on a pseudo terminal: the player's
newest frame is answered whole whether the MCU is slow, stops, cuts an answer
short or still owes one from before, and the player never waits for it. Built
on the host from tests/linux/standin_panel.c."""
import os
import select
import shutil
import subprocess
import threading
import time

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CC = shutil.which("gcc") or shutil.which("cc")
SIZE = 0x80
TX_N, ANSWER_N = 2, 4


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX sockets and threads")
    out = str(tmp_path_factory.mktemp("standin") / "standin_panel")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "linux", "standin_panel.c"), "-lpthread"],
                   check=True)
    return out


def port():
    """Both ends of a byte channel, the far one by its path."""
    import pty
    import tty

    near, far = pty.openpty()
    tty.setraw(near)
    tty.setraw(far)
    return near, os.ttyname(far)


class Mcu(threading.Thread):
    """Answers each whole frame with one that carries its number, after
    `delay` seconds; `cut` answers only that much of the next one."""

    def __init__(self, fd):
        super().__init__(daemon=True)
        self.fd, self.delay, self.cut = fd, 0, None
        self.running = threading.Event()
        self.running.set()
        self.frames = []

    def run(self):
        held = b""
        while True:
            self.running.wait()
            if not select.select([self.fd], [], [], 0.05)[0]:
                continue
            held += os.read(self.fd, SIZE - len(held))
            if len(held) < SIZE:
                continue
            frame, held = held, b""
            time.sleep(self.delay)
            self.running.wait()
            self.frames.append(frame)
            answer = bytearray([0xA5, 0x5A]) + bytes(SIZE - 4) + bytearray([0x5A, 0xA5])
            answer[ANSWER_N] = frame[TX_N]
            cut, self.cut = self.cut, None
            os.write(self.fd, answer[:cut])


class Player:
    def __init__(self, runner, row):
        self.p = subprocess.Popen([runner], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True)
        self.sent = 0
        self.say("row %s" % row)
        self.say("open 0")

    def say(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def ask(self, line):
        self.say(line)
        return self.p.stdout.readline().strip()

    def close(self):
        """Closes the link; the threads left. The kernel may list a joined
        thread a moment longer."""
        self.say("close 0")
        for _ in range(20):
            left = self.ask("threads")
            if left == "1":
                break
            time.sleep(0.05)
        return left

    def tx(self):
        self.sent = self.sent % 255 + 1
        self.say("tx 0 " + bytes([0, 0, self.sent] + [0] * (SIZE - 3)).hex())

    def read(self):
        return bytes.fromhex(self.ask("read 0"))

    def answered(self):
        """The number of the frame the last whole answer was for; None for a
        frame that is not one answer from start to end."""
        f = self.read()
        return f[ANSWER_N] if f[:2] == b"\xA5\x5A" and f[-2:] == b"\x5A\xA5" else None

    def play(self, seconds):
        """A frame every 10 ms, as the player sends them; the lag of each
        answer read, in frames."""
        lags, end = [], time.time() + seconds
        while time.time() < end:
            self.tx()
            time.sleep(0.010)
            n = self.answered()
            lags.append(None if n is None else (self.sent - n) % 255)
        return lags


@pytest.fixture
def link(runner):
    near, path = port()
    mcu = Mcu(near)
    mcu.start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=" + path)
    yield player, mcu
    player.p.kill()


def test_an_mcu_slower_than_the_player_answers_its_newest_frames(link):
    player, mcu = link
    mcu.delay = 0.040
    lags = player.play(1.5)
    assert None not in lags[20:]
    assert max(lags[20:]) <= 15


def test_a_stopped_mcu_holds_neither_the_player_nor_a_queue_of_frames(link):
    player, mcu = link
    player.play(0.3)
    mcu.running.clear()
    time.sleep(0.05)
    before = len(mcu.frames)
    start = time.time()
    for _ in range(50):
        player.tx()
    player.read()
    assert time.time() - start < 0.5
    time.sleep(1)
    mcu.running.set()
    lags = player.play(0.5)
    assert None not in lags[25:] and max(lags[25:]) <= 3
    assert mcu.frames[before + 3][TX_N] >= player.sent - 60


@pytest.mark.parametrize("closed", [False, True])
def test_a_link_whose_mcu_is_gone_answers_with_the_controls_until_it_is_back(link, closed):
    player, mcu = link
    player.say("row panel_xdjaz /dev/panel panel m=3")
    player.play(0.3)
    mcu.running.clear()
    time.sleep(0.1)
    if closed:
        os.close(mcu.fd)
    player.say("line az1 m0x21:0x08:hold")
    time.sleep(4)
    player.tx()
    assert player.read()[0x21] == 0x08
    player.tx()
    assert player.ask("ready 0") == "1"
    if not closed:
        mcu.running.set()
        player.play(0.5)
        assert player.answered() is not None


def test_an_answer_cut_short_costs_no_later_one(link):
    player, mcu = link
    player.play(0.2)
    mcu.cut = 50
    player.play(1.2)
    lags = player.play(0.3)
    assert None not in lags and max(lags) <= 3


def test_an_answer_owed_to_the_player_before_a_restart_is_not_taken(runner):
    near, path = port()
    os.write(near, bytes(50))
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=" + path)
    Mcu(near).start()
    player.play(0.3)
    lags = player.play(0.3)
    player.p.kill()
    assert None not in lags and max(lags) <= 3


def test_the_link_turns_readable_for_the_mcus_answers_not_for_the_players_frames(link):
    player, mcu = link
    player.play(0.2)
    mcu.running.clear()
    time.sleep(0.05)
    player.read()
    player.tx()
    assert player.ask("ready 0") == "0"
    mcu.running.set()
    assert player.ask("ready 0") == "1"


def test_the_same_answer_again_does_not_turn_the_link_readable(link):
    player, mcu = link
    player.play(0.2)
    time.sleep(0.2)
    player.read()
    before = len(mcu.frames)
    assert player.ask("ready 0") == "0"
    assert len(mcu.frames) > before
    player.tx()
    assert player.ask("ready 0") == "1"


def test_only_a_link_with_an_mcu_has_a_thread_and_closing_it_ends_that(runner):
    near, path = port()
    Mcu(near).start()
    for args, threads in ("", "1"), (" mcu=" + path, "2"):
        player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60" + args)
        player.play(0.1)
        assert player.ask("threads") == threads
        assert player.close() == "1"
        player.p.kill()


def test_an_mcu_that_never_reads_holds_up_neither_the_player_nor_its_close(runner):
    near, path = port()
    far = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        while True:
            os.write(far, bytes(SIZE))
    except BlockingIOError:
        pass
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=" + path)
    start = time.time()
    for _ in range(50):
        player.tx()
    player.read()
    assert player.close() == "1"
    assert time.time() - start < 1
    player.p.kill()


def test_a_tap_the_player_reads_over_still_reaches_the_mcus_panel(runner):
    near, path = port()
    panel, panel_path = port()
    Mcu(near).start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=%s controls=%s"
                    % (path, panel_path))
    player.say("row panel_xdjaz /dev/panel panel m=3")
    player.say("line az1 m0x21:0x08:hold")
    player.read()
    player.say("line az1 m0x21:0x08:rel")
    player.tx()
    player.tx()
    player.read()
    frames = b""
    while len(frames) < 2 * SIZE:
        frames += os.read(panel, 4096)
    player.p.kill()
    assert [frames[0x21], frames[SIZE + 0x21]] == [0x08, 0]


def test_the_controls_go_out_when_they_change_and_once_a_second(runner):
    near, path = port()
    panel, panel_path = port()
    Mcu(near).start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=%s controls=%s"
                    % (path, panel_path))
    player.say("row panel_xdjaz /dev/panel panel m=3")
    player.play(2.5)
    player.say("line az1 m0x21:0x08:hold")
    player.tx()
    player.read()
    time.sleep(0.1)
    frames = b""
    while select.select([panel], [], [], 0)[0]:
        frames += os.read(panel, 4096)
    player.p.kill()
    assert 3 <= len(frames) / SIZE <= 5
    assert [frames[n + 0x21] for n in range(0, len(frames), SIZE)][-1] == 0x08


HOLD = "subucom /dev/link framelink unit=0 size=0x80 crc=0x60 hold=0x70:0x08:0x19+8,0x24+4 mcu="


def crc_x25(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


def deck_frame(deck, n, at19=bytes(8), at24=bytes(4), sealed=True):
    """The player's frame n of a deck, with these two fields."""
    frame = bytearray(SIZE)
    frame[TX_N], frame[0x08] = n, deck << 4 | 1
    frame[0x19:0x21], frame[0x24:0x28] = at19, at24
    if sealed:
        frame[0x70:0x72] = crc_x25(frame[:0x70]).to_bytes(2, "little")
    return bytes(frame)


@pytest.fixture
def send(runner):
    """Sends a frame of the player's and returns it as the MCU gets it."""
    near, path = port()
    mcu = Mcu(near)
    mcu.start()
    player = Player(runner, HOLD + path)

    def send(frame):
        player.say("tx 0 " + frame.hex())
        end = time.time() + 5
        while not (mcu.frames and mcu.frames[-1][TX_N] == frame[TX_N]):
            assert time.time() < end
            time.sleep(0.005)
        return mcu.frames[-1]

    yield send
    player.p.kill()


POSITION, OTHER = bytes([0, 34, 0xCB, 1, 2, 48, 0xA8, 2]), bytes([1, 2, 3, 0])


def test_a_frame_without_a_position_gets_the_one_last_sent_for_its_deck(send):
    first = deck_frame(2, 1, POSITION, OTHER)
    assert send(first) == first
    assert send(deck_frame(2, 2)) == deck_frame(2, 2, POSITION, OTHER)
    moved = bytes([0, 34, 0xD7, 1]) + POSITION[4:]
    assert send(deck_frame(2, 3, moved)) == deck_frame(2, 3, moved, OTHER)
    assert send(deck_frame(2, 4)) == deck_frame(2, 4, moved, OTHER)


def test_a_deck_that_sends_no_position_keeps_its_empty_frames(send):
    send(deck_frame(2, 1, POSITION))
    assert send(deck_frame(4, 2)) == deck_frame(4, 2)


def test_a_position_is_not_held_once_the_deck_sends_none(send):
    send(deck_frame(2, 1, POSITION))
    time.sleep(0.6)
    assert send(deck_frame(2, 2)) == deck_frame(2, 2)


def test_a_frame_whose_crc_is_wrong_goes_out_as_it_is(send):
    send(deck_frame(2, 1, POSITION))
    assert send(deck_frame(2, 2, sealed=False)) == deck_frame(2, 2, sealed=False)

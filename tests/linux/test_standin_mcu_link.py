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
import sys
import threading
import time

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CC = shutil.which("gcc") or shutil.which("cc")
SIZE = 0x80
TX_N, ANSWER_N = 2, 4


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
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
    def __init__(self, runner, row, log=subprocess.DEVNULL):
        self.p = subprocess.Popen([runner], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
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


def test_a_link_with_a_frame_clock_is_quiet_while_its_mcu_answers_and_ticks_again_without_it(runner):
    near, path = port()
    mcu = Mcu(near)
    mcu.start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 period=4000 mcu=" + path)
    player.play(0.3)
    player.ask("ticks 0 200")
    assert int(player.ask("ticks 0 400")) <= 2      # no more than what the last frames owe
    mcu.running.clear()
    time.sleep(4)
    assert int(player.ask("ticks 0 400")) >= 30
    player.p.kill()


@pytest.mark.parametrize("args, longer", [("", False), (" mcu=%s", False), (" period=4000", False), (" period=4000 mcu=%s", True)])
def test_the_thread_of_a_clocked_mcu_link_waits_no_less_than_one_exchange(runner, args, longer):
    near, path = port()
    Mcu(near).start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60" + (args % path if "%s" in args else args))
    waits = sorted(float(player.ask("epoll 2")) for _ in range(9))
    assert (waits[4] >= 3.9) == longer
    assert float(player.ask("epoll 0")) < 1.5       # a look without a wait stays one
    assert float(player.ask("epoll 20")) >= 19
    player.p.kill()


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


def test_the_lamp_frames_the_host_sends_back_are_published(runner):
    near, path = port()
    panel, panel_path = port()
    Mcu(near).start()
    player = Player(runner, "subucom /dev/link framelink unit=3 size=0x80 crc=0x60 mcu=%s controls=%s mculamps=opmix:0x80:0x28"
                    % (path, panel_path))
    player.tx()
    frames = [bytes([n]) + bytes(range(1, SIZE)) for n in (1, 2)]
    os.write(panel, frames[0] + frames[1] + b"\x07")
    lines = []
    for _ in range(50):
        time.sleep(0.01)
        player.tx()
        lines.append(player.ask("read 0"))
        if "state" in lines[-1]:
            break
    player.p.kill()
    # The newest whole frame, its first bytes.
    assert lines[-1] == "opmix state pnl " + frames[1][:0x28].hex()


HOLD = "subucom /dev/link framelink unit=0 size=0x80 crc=0x60 hold=0x70:0x08:0x11&0x10,0x19+8,0x31+4/0x24+4 mcu="


def crc_x25(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


def deck_frame(deck, n, at19=bytes(8), at31=bytes(4), at11=0x0E, at24=bytes(4), sealed=True):
    """The player's frame n of a deck, with these fields; bit 4 of 0x11 comes
    and goes with 0x19 and 0x31, the byte's other bits are always there. 0x24
    is the other deck's and comes and goes on its own."""
    frame = bytearray(SIZE)
    frame[TX_N], frame[0x08], frame[0x11] = n, deck << 4 | 1, at11
    frame[0x19:0x21], frame[0x31:0x35], frame[0x24:0x28] = at19, at31, at24
    if sealed:
        frame[0x70:0x72] = crc_x25(frame[:0x70]).to_bytes(2, "little")
    return bytes(frame)


@pytest.fixture
def send(runner):
    """Sends a frame of the player's, after so many audio blocks, and returns it as the MCU gets it."""
    near, path = port()
    mcu = Mcu(near)
    mcu.start()
    player = Player(runner, HOLD + path)

    def send(frame, blocks=0):
        for _ in range(blocks):
            player.say("block")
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
    first = deck_frame(2, 1, POSITION, OTHER, at11=0x1E)
    assert send(first) == first
    assert send(deck_frame(2, 2), blocks=1) == deck_frame(2, 2, POSITION, OTHER, at11=0x1E)
    moved = bytes([0, 34, 0xD7, 1]) + POSITION[4:]
    assert send(deck_frame(2, 3, moved, OTHER)) == deck_frame(2, 3, moved, OTHER)
    assert send(deck_frame(2, 4)) == deck_frame(2, 4, moved, OTHER)


def test_what_a_filled_frame_says_is_0_goes_out_as_0(send):
    send(deck_frame(2, 1, POSITION, OTHER, at11=0x1E))
    assert send(deck_frame(2, 2, POSITION)) == deck_frame(2, 2, POSITION)
    assert send(deck_frame(2, 3)) == deck_frame(2, 3, POSITION)


def test_a_held_bit_leaves_the_rest_of_its_byte_to_the_frame(send):
    send(deck_frame(2, 1, at11=0x1E))
    assert send(deck_frame(2, 2, at11=0x01)) == deck_frame(2, 2, at11=0x11)


def test_the_other_decks_position_is_held_on_its_own(send):
    none = bytes.fromhex("ffbfffff")
    send(deck_frame(2, 1, POSITION, at11=0x1E, at24=none))
    assert send(deck_frame(2, 2, at24=none)) == deck_frame(2, 2, POSITION, at11=0x1E, at24=none)
    assert send(deck_frame(2, 3, POSITION)) == deck_frame(2, 3, POSITION, at24=none)


def test_a_deck_that_sends_no_position_keeps_its_empty_frames(send):
    send(deck_frame(2, 1, POSITION))
    assert send(deck_frame(4, 2)) == deck_frame(4, 2)


def test_a_position_goes_after_32_blocks_without_one(send):
    send(deck_frame(2, 1, POSITION, at11=0x1E))
    assert send(deck_frame(2, 2), blocks=32) == deck_frame(2, 2, POSITION, at11=0x1E)
    assert send(deck_frame(2, 3), blocks=1) == deck_frame(2, 3)


def test_a_position_goes_after_half_a_second_without_audio(send):
    send(deck_frame(2, 1, POSITION))
    time.sleep(0.6)
    assert send(deck_frame(2, 2)) == deck_frame(2, 2)


def test_a_frame_whose_crc_is_wrong_goes_out_as_it_is(send):
    send(deck_frame(2, 1, POSITION))
    assert send(deck_frame(2, 2, sealed=False)) == deck_frame(2, 2, sealed=False)


def link_to(runner, args, log=subprocess.DEVNULL):
    near, path = port()
    mcu = Mcu(near)
    mcu.start()
    return Player(runner, "subucom /dev/link framelink unit=0 size=0x80 crc=0x60 %s mcu=%s" % (args, path), log), mcu


def seal_at(frame, at):
    frame[at:at + 2] = crc_x25(frame[:at]).to_bytes(2, "little")
    return "tx 0 " + frame.hex()


def swapped(body):
    return b"".join(body[i:i + 4][::-1] for i in range(0, len(body), 4))


def wait_for(mcu, n):
    """Until the MCU has the player's frame n."""
    end = time.time() + 5
    while not (mcu.frames and mcu.frames[-1][TX_N] == n):
        assert time.time() < end
        time.sleep(0.005)


def piece_frame(n, count):
    """The player's frame n with the piece of this count, none for 0."""
    frame = bytearray(SIZE)
    frame[TX_N] = n
    if count:
        frame[0x4C], frame[0x4E:0x50], frame[0x6F] = 1, count.to_bytes(2, "little"), count & 0xFF
    return seal_at(frame, 0x70)


def test_every_piece_reaches_a_slow_mcu_once_and_in_order(runner):
    player, mcu = link_to(runner, "queue=0x70:0x4c+0x24")
    mcu.delay = 0.010
    start = time.time()
    for n in range(1, 101):
        player.say(piece_frame(n, 300 + n))
    player.say(piece_frame(101, 0))
    player.read()
    assert time.time() - start < 0.5
    time.sleep(3)
    frames = list(mcu.frames)
    player.p.kill()
    pieces = [f for f in frames if f[0x4C]]
    assert [int.from_bytes(f[0x4E:0x50], "little") for f in pieces] == list(range(301, 401))
    assert all(f[0x6F] == f[0x4E] for f in pieces)
    assert all(f[0x70:0x72] == crc_x25(f[:0x70]).to_bytes(2, "little") for f in frames)
    assert frames[-1][TX_N] == 101 and not any(frames[-1][0x4C:0x70])


def test_a_piece_the_player_repeats_is_queued_once_and_repeated(runner):
    """As the XDJ-RX3 sends them: the last piece in every frame until the next,
    the CRC over the frame's 32-bit words swapped."""
    player, mcu = link_to(runner, "crc_swap32=1 queue=0x72:0x4c+0x24:0x4e")
    mcu.delay = 0.010
    for n in range(1, 101):
        frame = bytearray(SIZE)
        frame[TX_N] = n
        frame[0x4C], frame[0x4E:0x50] = 1, ((n + 1) // 2).to_bytes(2, "little")
        frame[0x72:0x74] = crc_x25(swapped(frame[:0x70])).to_bytes(2, "little")
        player.say("tx 0 " + frame.hex())
    time.sleep(3)
    frames = list(mcu.frames)
    player.p.kill()
    counts = [int.from_bytes(f[0x4E:0x50], "little") for f in frames]
    assert list(dict.fromkeys(counts)) == list(range(1, 51))
    assert counts[-3:] == [50] * 3
    assert all(f[0x72:0x74] == crc_x25(swapped(f[:0x70])).to_bytes(2, "little") for f in frames)


def test_two_loads_sent_while_the_mcu_stands_still_reach_it_whole(runner):
    """A track is about 370 pieces on the XDJ-AZ, each sent once."""
    player, mcu = link_to(runner, "queue=0x70:0x4c+0x24")
    mcu.running.clear()
    for n in range(1, 741):
        player.say(piece_frame(n % 250, n))
    player.read()
    mcu.running.set()
    end = time.time() + 20
    while sum(bool(f[0x4C]) for f in list(mcu.frames)) < 740 and time.time() < end:
        time.sleep(0.05)
    player.p.kill()
    assert [int.from_bytes(f[0x4E:0x50], "little") for f in mcu.frames if f[0x4C]] == list(range(1, 741))


def test_the_log_says_once_that_pieces_are_lost(runner, tmp_path):
    with open(tmp_path / "log", "w") as log:
        player, mcu = link_to(runner, "queue=0x70:0x4c+0x24", log)
        mcu.running.clear()
        for n in range(1, 1001):
            player.say(piece_frame(n % 250, n))
        player.read()
        assert "lost" not in (tmp_path / "log").read_text()
        for n in range(1001, 1101):
            player.say(piece_frame(n % 250, n))
        player.read()
        player.p.kill()
    assert (tmp_path / "log").read_text().count("the oldest are lost") == 1


def test_pieces_for_a_stopped_mcu_do_not_hold_the_player(runner):
    player, mcu = link_to(runner, "queue=0x70:0x4c+0x24")
    mcu.running.clear()
    start = time.time()
    for n in range(1500):
        player.say(piece_frame(n % 250, 300 + n))
    player.read()
    assert time.time() - start < 4
    player.p.kill()


EVENTS = "events=0x68:0x27:0x58+4,0x5c+4,0x28+12,0x34+12"


def event_frame(n, **fields):
    """The player's frame n; e0 and e1 are four bytes, e2 and e3 twelve."""
    frame = bytearray(SIZE)
    frame[TX_N] = n
    for name, value in fields.items():
        bit = int(name[1])
        at, size = ((0x58, 4), (0x5C, 4), (0x28, 12), (0x34, 12))[bit]
        frame[0x27] |= 1 << bit
        frame[at:at + size] = bytes([value]) * size
    return seal_at(frame, 0x68)


def test_what_a_replaced_frame_says_once_goes_out_with_the_next(runner):
    player, mcu = link_to(runner, EVENTS)
    player.say(event_frame(1))
    wait_for(mcu, 1)
    mcu.delay = 0.3
    time.sleep(0.05)
    before = len(mcu.frames)
    player.say(event_frame(2, e0=1, e2=7))
    player.say(event_frame(3, e0=2, e3=8))
    player.say(event_frame(4))
    time.sleep(1.5)
    told = [f for f in mcu.frames[before:] if f[0x27]]
    player.p.kill()
    assert len(told) == 1
    frame = told[0]
    assert (frame[TX_N], frame[0x27]) == (4, 0b1101)
    assert (frame[0x58], frame[0x28], frame[0x33], frame[0x34], frame[0x3F]) == (2, 7, 7, 8, 8)
    assert frame[0x68:0x6A] == crc_x25(frame[:0x68]).to_bytes(2, "little")


def test_a_frame_sent_again_does_not_say_it_again(runner):
    player, mcu = link_to(runner, EVENTS)
    player.say(event_frame(1, e2=7))
    time.sleep(0.3)
    frames = list(mcu.frames)
    player.p.kill()
    assert len(frames) > 5
    assert [f[0x27] for f in frames] == [4] + [0] * (len(frames) - 1)

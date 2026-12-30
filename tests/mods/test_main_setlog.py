# SPDX-License-Identifier: GPL-2.0-or-later
"""The set recorder in the CDJ-2000NXS2: its hook beside tcnet's on the DJcont
loop and its task, run in the SH-4 interpreter against a stand-in for the
player's file layer that keeps what is written in a dict."""
import functools
import random
import struct

import pytest

import patch_image
import routines
import sigpatch
from players.cdj2000nxs2 import firmware as nxs2
from test_main_abletonlink import CEP, POOL, TCNT4
from test_main_tcnet import DEVICE, DJCONT_OFF, LENGTH, MASK, PLAYER, RECORDS, TICK, TcnetCpu, build_image
from helpers import mod_row, run_script, stock_mods

MAIN_MODS = patch_image.PATCH_SETS["main"]["cdj2000nxs2"].mods
SETLOG = routines.mod_patch("set_recorder", "cdj2000nxs2")
CALLS = {value[0]: name for name, value in vars(SETLOG).items()
         if name in ("ACRE_TSK", "DLY_TSK", "FOPEN", "FWRITE", "FFLUSH", "FCLOSE", "MKDIR", "MALLOC", "UDP_VCRE_CEP",
                     "UDP_RCV_DAT", "UDP_SND_DAT", "UDP_WRAP", "READ_SECTORS")}
ADDRESSES, ENTRY, PORT = SETLOG.ADDRESSES[0], 0x414, 50077
KEYS, EJECT, DRIVES, DJCONT = SETLOG.KEYS[0], SETLOG.EJECT_LAMP[0], SETLOG.DRIVES[0], SETLOG.DJCONT[0]
KEY_WHATS = SETLOG.KEY_WHATS[0]
PATH_KEYS, PATHS, BEATS, TITLE = SETLOG.PATH_KEYS[0], SETLOG.PATHS[0], SETLOG.BEATS[0], nxs2.TITLE[0]
VOLUMES, VOLUME = SETLOG.VOLUMES[0], 0x09A00000   # where the player's record of a drive is, is its own choice
CAVE = (0x100000, 0x120000)                 # above all the rest: room for every MAIN mod together
HEAP, LINK_HEAP, ENTRIES = 0x20000, 0xC0000, 0x300
TRACK, SOURCE = 0x1234, 0x00010302          # player 2's USB, a rekordbox track


@functools.lru_cache(maxsize=None)
def image(names):
    profile, data = build_image(CAVE)
    return sigpatch.patch(profile, functools.partial(routines.blob, "main"), data, stock_mods(MAIN_MODS), list(names))


class Slept(Exception):
    pass


class Deck(TcnetCpu):
    WINDOWS = ((TICK, 0x6000, 4), (TCNT4, 0x6010, 8), (CEP, 0x6030, 4), (POOL, 0x6040, 4),
               (DEVICE, 0x6020, 1), (LENGTH, 0x6070, 4), (KEYS, 0x6080, 8), (EJECT, 0x6088, 4), (KEY_WHATS, 0x60B0, 20),
               (DRIVES - 12, 0x6090, 24), (RECORDS, 0x6100, 5 * 0x124), (DJCONT, 0x7000, 0x1700),
               (TITLE, 0x8800, 0x400), (BEATS, 0x8F00, 8),
               (ADDRESSES, 0x46000, 5 * ENTRY), (SETLOG.STATUS_WORD[0], 0x48000, 4),
               (VOLUMES, 0x48020, 4), (VOLUME, 0x48040, 2 * 0x80),
               (PATH_KEYS, 0x40000, ENTRIES * 0x1C), (PATHS, 0x50000, ENTRIES * 0x208))

    def __init__(self, names=("setlog",), player=PLAYER):
        super().__init__(names)
        self.player = player
        code = image(tuple(names))
        self.mem = bytearray(CAVE[1])
        self.mem[:len(code)] = code
        self.files, self.folders, self.calls, self.fail = {}, set(), [], None
        self.now, self.tasks, self.mallocs = 5000, [], 0
        self.fat, self.looked, self.slow, self.bad_read = (lambda cluster: 0), [], 0, 0
        self.link_task, self.waits_at, self.waited = None, None, False
        self.calls_out, self.answers, self.inbox = [], [], []
        self.drive("C", 3)
        self.poke(DEVICE, 1, player)
        self.poke(LENGTH, 4, 146)
        for player in range(1, 5):
            self.poke(RECORDS + player * 0x124 + 0xA0, 4, 0xFFFFFFFF)

    def drive(self, letter, kind, flags=0):
        at = DRIVES + 12 * (ord(letter) - ord("C"))
        self.poke(at, 4, flags)
        self.poke(at + 4, 2, kind)
        self.volume(letter)

    def volume(self, letter, bits=16, sectors=256, free=0, size=512, following=2):
        """The FAT layer's own record of the drive, behind another drive's."""
        self.poke(VOLUMES, 4, VOLUME)
        clusters = sectors * size // 4 - 30                     # the last sector of the FAT is not all in use
        for at, after, name in ((VOLUME, VOLUME + 0x80, "Z"), (VOLUME + 0x80, 0, letter)):
            for offset, width, value in ((0, 4, after), (4, 2, 64), (6, 2, 32), (8, 2, 2), (12, 4, sectors), (16, 1, bits),
                                         (17, 1, ord(name)), (20, 4, 32 + 2 * sectors + 64 * clusters), (40, 4, following),
                                         (56, 4, free), (104, 4, size)):
                self.poke(at + offset, width, value)

    def text(self, real, value):
        at = self.loc(real)
        raw = value.encode("utf-16-le") + b"\0\0"
        self.mem[at:at + len(raw)] = raw

    def wide(self, a):
        raw = bytes(self.mem[a:a + 80])
        return raw.decode("utf-16-le").split("\0")[0]

    def state(self, code=3, position=0, speed=0x100000, mt=0, reverse=0, loop=(0, 0)):
        at = RECORDS + self.player * 0x124
        for offset, value in ((0x28, SOURCE), (0x2C, TRACK), (0x8C, 0x100000), (0x90, 0x80000000 | 12800)):
            self.poke(at + offset, 4, value)
        self.poke(at + 0x78, 1, code)
        self.poke(DJCONT + 0x3BC, 4, position & 0xFFFFFFFF)
        self.poke(DJCONT + 0x1624, 4, speed)
        self.poke(DJCONT + 0x1620, 1, reverse)
        self.poke(DJCONT + 0x1621, 1, mt)
        self.poke(DJCONT + 0x568, 4, loop[0])
        self.poke(DJCONT + 0xA30, 4, loop[1])

    def step(self, op, pc):
        r = self.r
        n, m = op >> 8 & 15, op >> 4 & 15
        if op & 0xF00F == 0x6001:                               # mov.w @Rm,Rn
            v = struct.unpack_from("<h", self.mem, self.loc(r[m]))[0]
            r[n] = v & 0xFFFFFFFF
        elif op & 0xF00F == 0x200B:                             # or
            r[n] |= r[m]
        elif op & 0xF00F == 0x200A:                             # xor
            r[n] ^= r[m]
        elif op & 0xF00F == 0x600B:                             # neg
            r[n] = -r[m] & 0xFFFFFFFF
        elif op & 0xF0FF == 0x4018:                             # shll8
            r[n] = r[n] << 8 & 0xFFFFFFFF
        elif op & 0xF0FF == 0x4028:                             # shll16
            r[n] = r[n] << 16 & 0xFFFFFFFF
        elif op & 0xF0FF == 0x4029:                             # shlr16
            r[n] >>= 16
        elif op & 0xFF00 == 0xC800:                             # tst #imm,r0
            self.t = int(r[0] & op & 0xFF == 0)
        elif op & 0xF00F == 0x400D:                             # shld, to the left
            assert r[m] < 32
            r[n] = r[n] << r[m] & 0xFFFFFFFF
        elif op & 0xF00F == 0x300D:                             # dmuls.l
            a, b = (v - (1 << 32) if v >> 31 else v for v in (r[n], r[m]))
            self.mach, self.macl = a * b >> 32 & 0xFFFFFFFF, a * b & 0xFFFFFFFF
        elif op & 0xF0FF == 0x4010:                             # dt
            r[n] = r[n] - 1 & 0xFFFFFFFF
            self.t = int(r[n] == 0)
        elif op & 0xF00F == 0x0007:                             # mul.l
            self.macl = r[n] * r[m] & 0xFFFFFFFF
        elif op & 0xF0FF == 0x000A:
            r[n] = self.mach
        elif op & 0xF0FF == 0x001A:
            r[n] = self.macl
        else:
            return super().step(op, pc)
        return pc + 2

    def call(self, target, resume):
        if target not in CALLS or CALLS[target] == "UDP_WRAP" and self.u32(self.r[5] + 16) != PORT:
            return super().call(target, resume)
        r, name, result = self.r, CALLS[target], 0
        self.calls.append(name)
        assert self.fpscr & ~MASK == 0
        if name == "DLY_TSK":
            if r[4] == 1:                                       # between two looks at the FAT
                self.now += 1
                self.tick_reads = [self.now]
                return resume
            raise Slept
        if name == "READ_SECTORS":
            assert r[4] == VOLUME + 0x80 and r[6] % 32 == 0 and r[7] == 1
            self.now += self.slow
            self.tick_reads = [self.now]
            at = (r[5] - 32) * 128
            self.looked.append(r[5] - 32)
            struct.pack_into("<128I", self.mem, r[6], *(self.fat(c) for c in range(at, at + 128)))
            result = self.bad_read
        elif name == "MALLOC":
            self.mallocs += 1
            result = (LINK_HEAP if r[4] < 0x2000 else HEAP) + 8 if self.fail != name else 0
        elif name == "ACRE_TSK":
            task = struct.unpack_from("<7I", self.mem, r[5])
            if task[5] > LINK_HEAP:
                self.link_task = task
            else:
                self.tasks.append(task)
            result = 77
        elif name == "MKDIR":
            assert r[5] == 0 and self.u32(r[6]) == 9 and self.u32(r[6] + 4) == 7000
            self.folders.add(self.wide(r[4]))
        elif name == "FOPEN":
            path, mode = self.wide(r[4]), chr(self.mem[r[5]])
            if mode == "a" and self.fail != name:
                self.files.setdefault(path, bytearray())
            result = 0x900 + list(self.files).index(path) if path in self.files else 0
        elif name == "FWRITE":
            assert r[5] == 1 and self.u32(self.u32(r[15])) == 9
            result = 0 if self.fail == name else r[6]
            list(self.files.values())[r[7] - 0x900].extend(self.mem[r[4]:r[4] + result])
        elif name == "UDP_VCRE_CEP":
            assert struct.unpack_from("<4I", self.mem, r[4]) == (0, 0, PORT, 0)
            result = 5
        elif name == "UDP_RCV_DAT":
            assert r[4] == 5 and self.u32(r[15]) == 50
            if self.inbox:
                packet, address = self.inbox.pop(0)
                assert len(packet) <= r[7]
                self.mem[r[6]:r[6] + len(packet)] = packet
                struct.pack_into("<II", self.mem, r[5], address, PORT)
                result = len(packet)
            elif self.waited:
                self.waits_at = target, resume, list(r)
                raise Slept
            else:
                self.waited, self.now = True, self.now + 50
                self.tick_reads = [self.now]
                result = 0xFFFFFFCE
        elif name == "UDP_SND_DAT":
            assert r[4] == 5 and self.u32(r[5] + 4) == PORT
            self.answers.append((self.u32(r[5]), bytes(self.mem[r[6]:r[6] + r[7]])))
            result = r[7]
        elif name == "UDP_WRAP":
            assert struct.unpack_from("<5I", self.mem, r[5])[1:] == (1, 0, 0x60, PORT)
            self.calls_out.append(bytes(self.mem[r[4]:r[4] + self.u32(r[5])]))
        elif name == "FFLUSH" and self.fail == name:
            result = 0xFFFFFFFF
        for k in range(8):
            r[k] = 0xDEAD0000 + k
        r[0] = result
        return resume

    def hook(self, ms=3):
        self.now += ms
        self.tick_reads = [self.now]
        start, end = (DJCONT_OFF + 2 * nxs2.DJCONT_PASS[k] for k in ("start", "end"))
        self.fpscr = 0x00180001
        return self.site(start, end, {13: DJCONT, 14: MASK})

    def hold(self, tag=1, info=1, ms=1002):
        self.poke(KEYS, 4, tag)
        self.poke(KEYS + 4, 4, info)
        for _ in range(ms // 3 + 1):
            self.hook()
        self.poke(KEYS, 8, 0)
        self.hook()

    def task(self, times=1):
        """The task, `times` sleeps on."""
        kept = list(self.r), self.pr, self.fpscr
        for _ in range(times):
            self.r = [0] * 15 + [0xE0000]
            self.fpscr = 0
            with pytest.raises(Slept):
                self.run(self.tasks[0][2])
            # past the sleep: the loop's own top, once it was entered
            self.run_from_sleep()
        self.r, self.pr, self.fpscr = kept

    def run_from_sleep(self):
        """The rest of the loop up to the next sleep."""
        with pytest.raises(Slept):
            self.run(self.pr)

    def words(self, name):
        return [bytes(self.files[name][at:at + 32]) for at in range(0, len(self.files[name]), 32)]

    def words_waiting(self):
        """How many records were made since the start."""
        return self.u32(self.variables() + 16)

    def variables(self):
        blob = open(routines.blob("main", "setlog", "cdj2000nxs2"), "rb").read()
        code = blob[:16]
        return bytes(self.mem).index(code, CAVE[0]) + len(blob) - 256 - 496


    def on_link(self, *others):
        for player in (0,) + others:
            self.poke(ADDRESSES + player * ENTRY, 4, address(player or self.player))
        self.hook()

    def net(self, *packets):
        """The task of the link: what came in, then 50 ms with nothing. The calls it sent."""
        kept = list(self.r), self.pr, self.fpscr
        self.inbox += [(packet, address(packet[10])) for packet in packets]
        self.waited, self.fpscr = False, 0
        self.tick_reads = [self.now]
        del self.calls_out[:]
        with pytest.raises(Slept):
            if self.waits_at:
                target, resume, self.r[:] = self.waits_at
                self.run(self.call(target, resume))
            else:
                self.r[:] = [0] * 15 + [0xE8000]
                self.run(self.link_task[2])
        self.r[:], self.pr, self.fpscr = kept
        return list(self.calls_out)

    def status(self):
        at = self.variables() + 496
        return bytes(self.mem[at:at + 256])


def address(player):
    return 0x0A000000 + player


def call(player, state=1, reason=0, want=-1, log=0, now=9000, start=8000, number=1, version=1, of=PLAYER):
    """The packet in which another player says it is there."""
    out = bytearray(struct.pack("<8sBBBBBBHIIII", b"CDJSETL", version, 1, player, state, reason, 0, 160, now, start,
                                now - start, number).ljust(160, b"\0"))
    struct.pack_into("<IiII", out, 32 + 16 * (of - 1), log, want, 0, 0)
    return bytes(out)


def answer(player, called, rows, first=0, log=55, oldest=0, head=None, now=7000):
    """Another player's records, to the last call of the deck."""
    count = len(rows) // 32
    return struct.pack("<8sBBBBBBHIIIIIIIHH", b"CDJSETL", 1, 2, player, 0, 0, 0, 48 + len(rows), now,
                       *struct.unpack_from("<I", called, 16), *struct.unpack_from("<I", called, 28), log, first, oldest,
                       first + count if head is None else head, count, 0) + rows


def asks(packet, player):
    """(log, want, saved, lost) of a call for one player."""
    return struct.unpack_from("<IiII", packet, 32 + 16 * (player - 1))


def rows_of(numbers):
    return b"".join(struct.pack("<BBBBI", 1, 3, 0, 0, n).ljust(32, b"\0") for n in numbers)


def recording(names=("setlog",)):
    deck = Deck(names)
    deck.state()
    deck.hold()
    return deck


def test_a_move_of_5_ms_is_told_within_10_ms_and_a_steady_deck_ten_times_a_second():
    def made(steps):
        deck = recording()
        deck.task()
        began, before = deck.now, deck.words_waiting()
        while deck.now - began < 1000:
            at = deck.now - began + 3
            deck.state(position=5000 + at // steps * steps)
            deck.hook()
        return deck.words_waiting() - before
    assert made(1) <= 11 and made(5) <= 11
    deck = recording()
    deck.task()
    assert bytes(*deck.files.values())[24:28] == bytes((deck.player, 5, 0, 0))
    before = deck.words_waiting()
    for _ in range(100):                                        # held still while it plays
        deck.hook()
    assert 25 <= deck.words_waiting() - before <= 31


def test_the_keys_start_it_and_a_file_with_a_head_is_there_at_once():
    deck = recording()
    assert deck.tasks and deck.tasks[0][3:5] == (7, 0x1000)
    deck.task()
    assert deck.folders == {"C:/CDJ-SET"} and list(deck.files) == ["C:/CDJ-SET/0001.SET"]
    head = deck.words("C:/CDJ-SET/0001.SET")[0]
    assert head[:20] == b"\0CDJSET1CDJ-2000NXS2" and head[24] == PLAYER


NAME = "C:/CDJ-SET/0001.SET"


def test_the_two_keys_held_together_are_kept_from_the_player():
    deck = Deck()
    deck.state()
    for tag, info in ((1, 0), (0, 1), (1, 1)):
        deck.poke(KEYS, 4, tag)
        deck.poke(KEYS + 4, 4, info)
        deck.poke(KEY_WHATS, 4, 1)
        deck.poke(KEY_WHATS + 16, 4, 1)
        deck.hook()
        left = [deck.u32(deck.loc(KEY_WHATS + at)) for at in (0, 16)]
        assert left == ([0, 0] if tag and info else [1, 1])


def states(rows):
    """(tick, position, speed, play state, flags) of the state records."""
    out = []
    for row in rows:
        if row[0] == 1:
            tick, position, speed = struct.unpack_from("<IiI", row, 4)
            out.append((tick, position, speed, row[1], row[2]))
    return out


def texts(rows):
    out = {}
    for row in rows:
        if row[0] == 3:
            assert row[2] == len(out.get(row[1], "")) // 14
            out[row[1]] = out.get(row[1], "") + row[4:4 + 2 * row[3]].decode("utf-16-le")
    return out


def test_nothing_is_made_or_called_before_the_keys():
    deck = Deck()
    deck.state()
    for keys in ((0, 0), (1, 0), (0, 1)):
        deck.hold(*keys)
    deck.hold(ms=900)
    assert not deck.calls


def test_the_second_hold_ends_the_file_and_keys_left_down_do_nothing_more():
    deck = Deck()
    deck.state()
    deck.hold(ms=4000)
    deck.task()
    assert deck.calls.count("ACRE_TSK") == 1 and not deck.calls.count("FCLOSE")
    deck.hold()
    deck.task()
    assert deck.words(NAME)[-1][0] == 4 and deck.calls.count("FCLOSE") == 1
    size = len(deck.files[NAME])
    for _ in range(100):
        deck.hook()
    deck.task(12)
    assert len(deck.files[NAME]) == size
    deck.hold()
    deck.task()
    assert deck.words("C:/CDJ-SET/0002.SET")[0][1:8] == b"CDJSET1"
    assert len(deck.tasks) == 1 and deck.mallocs == 1


def test_a_playing_deck_is_logged_ten_times_a_second_and_at_every_change():
    deck = recording()
    position = 0
    for _ in range(1000 // 5):
        position += 5
        deck.state(position=position)
        deck.hook(5)
    deck.state(position=position, speed=0, code=5)
    deck.hook(1)
    deck.state(position=60000, speed=0, code=5)
    deck.hook(12)
    deck.state(position=60000, code=3, mt=1)
    deck.hook(1)
    deck.state(position=60000, code=4, mt=1, loop=(60000, 61875))
    deck.hook(1)
    deck.hold()
    deck.task()
    rows = deck.words(NAME)
    got = states(rows)
    steady = [s for s in got if s[3] == 3 and not s[4]]
    assert 10 <= len(steady) <= 13
    assert all(0 < b[0] - a[0] <= 105 for a, b in zip(steady, steady[1:]))
    assert (position, 0, 5) in [s[1:4] for s in got] and (60000, 0, 5) in [s[1:4] for s in got]
    assert (60000, 0x100000, 3, 1) in [s[1:] for s in got]
    looped = next(row for row in rows if row[0] == 1 and row[1] == 4)
    assert struct.unpack_from("<IIII", looped, 16) == (0x80000000 | 12800, 0x100000, 60000, 61875)


def test_reverse_goes_back_without_being_taken_for_jumps():
    deck = recording()
    position = 90000
    deck.state(position=position, reverse=1)
    deck.hook()
    before = deck.words_waiting()
    for _ in range(60):
        position -= 3
        deck.state(position=position, reverse=1)
        deck.hook()
    assert deck.words_waiting() - before <= 2


def test_a_time_the_loop_did_not_run_is_marked():
    deck = recording()
    deck.hook(700)
    deck.hold()
    deck.task()
    assert sum(1 for s in states(deck.words(NAME)) if s[4] & 0x40) == 1


def test_a_load_has_the_path_that_belongs_to_its_id():
    deck = Deck()
    path = "C:/Contents/Some Artist/An album with a long name/01 \u30c6\u30b9\u30c8.mp3"
    for entry, number, name in ((3, 0x99, "C:/other.mp3"), (700, TRACK, path)):
        deck.poke(PATH_KEYS + entry * 0x1C + 4, 4, number)
        deck.text(PATHS + entry * 0x208, name)
    deck.text(TITLE, "Title")
    deck.text(TITLE + 0x200, "Artist")
    deck.state(code=2)
    deck.hold()
    deck.state(code=5, speed=0)
    deck.hook()
    deck.state(code=0, speed=0)
    deck.hook()
    deck.hold()
    deck.task()
    rows = deck.words(NAME)
    loads = [row for row in rows if row[0] == 2]
    assert [struct.unpack_from("<II", row, 8) for row in loads] == [(TRACK, 146), (0, 0)]
    assert loads[0][1:4] == b"\x02\x03\x01"
    assert texts(rows) == {0: path, 1: "Title", 2: "Artist"}


@pytest.mark.parametrize("kind, flags", [(0, 0), (4, 0), (3, 1)])
def test_without_a_stick_it_can_write_to_nothing_starts(kind, flags):
    deck = Deck()
    deck.drive("C", kind, flags)
    deck.state()
    deck.hold()
    assert not deck.calls


def test_the_sd_card_when_there_is_no_stick():
    deck = Deck()
    deck.drive("C", 0)
    deck.drive("B", 3)
    deck.state()
    deck.hold()
    deck.task()
    assert list(deck.files) == ["B:/CDJ-SET/0001.SET"]


def test_a_stick_that_goes_is_never_written_to_again():
    deck = recording()
    deck.task()
    deck.drive("C", 0)
    deck.hook()
    deck.drive("C", 3)
    del deck.calls[:]
    deck.task(12)
    assert not {"FWRITE", "FFLUSH", "FCLOSE", "FOPEN"} & set(deck.calls)
    deck.hold()
    deck.task()
    assert list(deck.files) == [NAME, "C:/CDJ-SET/0002.SET"]


@pytest.mark.parametrize("call", ["FWRITE", "FFLUSH", "FOPEN"])
def test_a_full_stick_ends_it_and_the_next_start_works(call):
    deck = recording()
    if call != "FOPEN":
        deck.task()
    deck.fail = call
    for _ in range(60):
        deck.hook()
    deck.task(11)
    assert deck.calls.count("FCLOSE") == (call != "FOPEN")
    deck.fail = None
    del deck.calls[:]
    deck.task(3)
    assert set(deck.calls) == {"DLY_TSK"}
    deck.hold()
    deck.task()
    assert deck.words(list(deck.files)[-1])[0][1:8] == b"CDJSET1"


def stick(sectors, free, bits=32, size=512):
    deck = Deck()
    deck.volume("C", bits, sectors, free & 0xFFFFFFFF, size)
    deck.state()
    deck.hold()
    deck.task()
    return deck


@pytest.mark.parametrize("sectors, free, starts", [
    (7630, 488147, True), (7630, 7630, True), (7630, 7629, False), (7630, 8, False), (7630, 0, False),
    (7630, -1, False), (7630, 7630 * 128, True), (7630, 7630 * 128 + 1, False)])
def test_a_nearly_full_stick_is_not_recorded_on(sectors, free, starts):
    deck = stick(sectors, free)
    assert bool(deck.files) == starts and ("MKDIR" in deck.calls) == starts
    if not starts:
        assert not {"FOPEN", "FWRITE", "FCLOSE"} & set(deck.calls)
        deck.hook(400)
        assert deck.status()[9] == 2                            # why: USB/SD full
        deck.volume("C", 32, 7630, 488147)
        deck.hold()
        deck.task()
        assert deck.files                                       # with room again, the next start works


CLUSTERS = 7630 * 128 - 30


def look(fat, following, slow=0, bad_read=0):
    """A start on a stick whose count says that half is free."""
    deck = Deck()
    deck.fat, deck.slow, deck.bad_read = fat, slow, bad_read
    deck.volume("C", 32, 7630, 488147, following=following)
    deck.state()
    deck.hold()
    deck.task()
    assert len(deck.looked) <= 256
    return deck


@pytest.mark.parametrize("fat, following, sectors", [
    (lambda c: 0, 5000, [39]),                                              # free all the way
    (lambda c: 0xF0000000, 5000, [39]),                                     # the top 4 bits say nothing
    (lambda c: int(c % 128 != 0), 5000, list(range(40, 104))),              # one a sector
    (lambda c: int(c < 5000 + 200 * 128), 5000, list(range(39, 240))),
    (lambda c: int(c >= 100), CLUSTERS, [7629, 0]),                         # behind the end it is the front
    (lambda c: 0, 0, [0]), (lambda c: 0, 0xFFFFFFFF, [0])])
def test_a_look_at_the_fat_finds_room_where_the_player_goes_on(fat, following, sectors):
    deck = look(fat, following)
    assert deck.files and deck.looked == ([39] if sectors[0] == 40 else []) + sectors


@pytest.mark.parametrize("fat, following", [
    (lambda c: 1, 5000), (lambda c: int(c < 400000), 5000),
    (lambda c: int(c < CLUSTERS + 1), CLUSTERS + 1),                        # full, and nothing but padding behind it
    (lambda c: int(c % 1000 != 0), 5000)])
def test_a_wrong_count_is_seen_in_the_fat(fat, following):
    deck = look(fat, following)
    assert not deck.files and "MKDIR" not in deck.calls and len(deck.looked) == 256


def test_a_stick_that_reads_slowly_or_not_at_all_is_not_waited_for():
    assert len(look(lambda c: 1, 5000, slow=100).looked) in (30, 31)
    assert not look(lambda c: 0, 5000, bad_read=0xFFFFFFFF).files


def test_going_on_looks_again_only_when_the_player_took_a_cluster():
    deck = look(lambda c: 0, 5000)
    del deck.looked[:]
    deck.task(25)
    assert not deck.looked
    deck.volume("C", 32, 7630, 488146, following=5001)
    deck.task(25)
    assert deck.looked == [39] and "FCLOSE" not in deck.calls
    deck.fat = lambda c: 1
    deck.volume("C", 32, 7630, 488145, following=5002)
    deck.task(12)
    assert deck.calls.count("FCLOSE") == 1


def test_a_stick_with_large_sectors_has_the_same_limit():
    deck = stick(1000, 8000, size=4096)
    assert deck.files and not deck.looked and not stick(1000, 7999, size=4096).files


def test_a_fat16_has_no_count_and_is_recorded_on():
    assert stick(256, 0, bits=16).files


def test_a_drive_the_player_has_no_record_of_is_not_recorded_on():
    deck = Deck()
    deck.volume("B", 32, 7630, 488147)
    deck.state()
    deck.hold()
    deck.task()
    assert not deck.files


def test_a_recording_ends_with_its_file_whole_when_the_room_goes():
    deck = stick(7630, 7630)
    deck.volume("C", 32, 7630, 7630 // 2)
    deck.task(11)
    assert "FCLOSE" not in deck.calls                           # half of what a start takes is enough to go on
    deck.volume("C", 32, 7630, 7630 // 2 - 1)
    for _ in range(60):
        deck.hook()
    before = len(deck.files[NAME])
    deck.task(11)
    assert deck.calls.count("FCLOSE") == 1 and len(deck.files[NAME]) > before
    deck.hook(400)
    assert deck.status()[9] == 2                                # USB/SD full
    size = len(deck.files[NAME])
    deck.task(12)
    assert len(deck.files[NAME]) == size


def test_no_memory_no_recording():
    deck = Deck()
    deck.fail = "MALLOC"
    deck.state()
    deck.hold()
    assert deck.calls == ["MALLOC"]


def test_a_task_held_up_loses_records_and_says_so():
    deck = recording()
    deck.task()
    for n in range(2100):
        deck.state(position=n * 1000)
        deck.hook(12)
    deck.task(11)
    deck.hook(12)
    deck.hold()
    deck.task()
    got = states(deck.words(NAME))
    assert len(got) > 2000 and sum(1 for s in got if s[4] & 0x80) == 1
    assert [s[0] for s in got] == sorted(s[0] for s in got)


def test_the_others_beats_and_status_are_noted_with_their_time():
    deck = recording()
    other = RECORDS + 3 * 0x124
    deck.poke(BEATS + 3, 1, 2)
    deck.poke(BEATS + PLAYER, 1, 4)
    deck.hook()
    beat = deck.now
    deck.hook()
    for offset, size, value in ((0x78, 1, 3), (0xA0, 4, 417), (0x28, 4, 0x00010303), (0x2C, 4, 99)):
        deck.poke(other + offset, size, value)
    deck.hook()
    status = deck.now
    deck.hook()
    deck.hold()
    deck.task()
    heard = [row for row in deck.words(NAME) if row[0] == 5]
    assert [row[1:4] for row in heard] == [b"\x03\x01\x02", b"\x03\x02\x03"]
    assert [struct.unpack_from("<I", row, 4)[0] for row in heard] == [beat, status]
    assert struct.unpack_from("<III", heard[1], 8) == (417, 0x00010303, 99)


@pytest.mark.parametrize("disc", [0, 1])
def test_the_eject_lamp_blinks_while_a_file_is_written_and_is_the_players_again_after(disc):
    deck = recording()
    lamp = deck.loc(EJECT)
    deck.poke(EJECT, 4, disc)
    deck.task()                                 # the file is made
    assert deck.u32(lamp) == disc
    deck.task()
    assert deck.u32(lamp) == 2
    deck.poke(EJECT, 4, 3)                      # as the refresh does
    deck.task()
    assert deck.u32(lamp) == 3
    deck.hold()
    deck.task(2)
    assert deck.u32(lamp) == disc and deck.words(NAME)[-1][0] == 4
    deck.poke(EJECT, 4, 2)                      # a disc goes in: the player's own blinking
    deck.task(3)
    assert deck.u32(lamp) == 2


def test_the_eject_lamp_is_left_as_the_player_set_it_during_a_recording():
    deck = recording()
    deck.task(2)
    deck.poke(EJECT, 4, 1)                      # the disc is in
    deck.task()
    assert deck.u32(deck.loc(EJECT)) == 2
    deck.drive("C", 0)                          # and the stick goes
    deck.hook()
    deck.task(3)
    assert deck.u32(deck.loc(EJECT)) == 1


def test_a_deck_that_stands_with_its_tempo_up_is_no_jump():
    deck = recording()
    deck.state(code=5, position=5020)
    deck.hook()
    before = deck.words_waiting()
    for _ in range(90):
        deck.hook()
    assert deck.words_waiting() - before == 2          # one each 100 ms


def test_every_player_on_a_link_says_that_it_is_there():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    assert deck.link_task[3:5] == (7, 0x1000) and not deck.tasks
    said = [packet for _ in range(100) for packet in deck.net()]
    assert len(said) in (2, 3, 4) and all(len(packet) == 160 for packet in said)
    assert said[0][:12] == b"CDJSETL\0\1\1" + bytes([PLAYER, 0]) and struct.unpack_from("<H", said[0], 14) == (160,)
    assert "FOPEN" not in deck.calls and deck.mallocs == 1


def test_a_player_that_is_asked_sends_its_records_without_a_stick():
    deck = Deck()
    deck.drive("C", 0)
    deck.state(position=1000)
    deck.on_link(3)
    deck.net()
    for _ in range(4):
        deck.net(call(3))
        deck.hook()
    to, packet = deck.answers[-1]
    log, first, oldest, head, count = struct.unpack_from("<4IH", packet, 28)
    assert to == address(3) and packet[9:11] == bytes([2, PLAYER]) and len(packet) == 48 + 32 * count and count
    assert packet[48] == 0 and packet[49:56] == b"CDJSET1" and first + count == head
    assert struct.unpack_from("<II", packet, 20) == (9000, 1)
    kinds = {packet[at] for at in range(48, len(packet), 32)}
    assert {0, 1, 2} <= kinds and not deck.files
    for _ in range(200):                                    # more than two packets of news
        deck.state(position=deck.now * 7)
        deck.hook(12)
    del deck.answers[:]
    deck.net(call(3, want=head, log=log))
    firsts = [struct.unpack_from("<I", p, 32)[0] for _to, p in deck.answers]
    assert firsts == [head, head + 40, head + 80, head + 120]
    del deck.answers[:]
    deck.net(call(3, want=head, log=log))                   # it got lost: the same again
    assert struct.unpack_from("<I", deck.answers[0][1], 32) == (head,)


def test_a_player_that_is_not_asked_any_more_stops_looking():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()                                  # opens its port and waits
    deck.net(call(3))
    deck.hook()
    assert deck.words_waiting() > 1
    deck.now += 10000
    deck.hook()
    before = deck.words_waiting()
    for _ in range(100):
        deck.hook()
    assert deck.words_waiting() == before


@pytest.mark.parametrize("bad", ["short", "long", "magic", "own", "number", "address", "count"])
def test_a_packet_that_is_not_right_does_nothing(bad):
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()
    packet = bytearray(call(3))
    if bad == "short":
        packet = packet[:100]
    elif bad == "long":
        packet += bytes(4)
    elif bad == "magic":
        packet[3] ^= 1
    elif bad == "own":
        packet[10] = PLAYER
    elif bad == "number":
        packet[10] = 200
    elif bad == "address":
        deck.poke(ADDRESSES + 3 * ENTRY, 4, 0x0A000099)
    elif bad == "count":
        packet = bytearray(answer(3, bytes(160), bytes(64)))
        packet[44] = 41
    deck.net(bytes(packet))
    for _ in range(50):
        deck.hook()
    assert not deck.answers and not deck.words_waiting() and deck.status()[128 + 2 * 20] == 0


def test_the_writer_puts_the_others_records_in_its_file_and_asks_again_for_what_is_missing():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()
    deck.hold()
    asked = deck.net()[-1]
    assert asked[11] == 1 and asks(asked, 3)[1] == -1
    deck.net(answer(3, asked, rows_of(range(5)), 100, head=145))
    deck.now += 250
    asked = deck.net()[-1]
    assert asks(asked, 3) == (55, 105, 0, 0)
    deck.net(answer(3, asked, rows_of(range(9)), 140))          # one before it was lost: not taken
    deck.now += 250
    asked = deck.net()[-1]
    assert asks(asked, 3)[1] == 105
    deck.net(answer(3, asked, rows_of(range(40)), 105), answer(3, asked, rows_of(range(40)), 105))
    deck.now += 250
    asked = deck.net()[-1]
    assert asks(asked, 3)[1] == 145
    deck.net(answer(3, asked, rows_of(range(2)), 300, oldest=300))  # the cable was out for too long
    deck.hook()
    assert deck.status()[24 + 2 * 12:][:2] == bytes([2, 1])
    deck.task(11)
    deck.now += 250
    asked = deck.net()[-1]
    assert asks(asked, 3) == (55, 302, 302, 155)
    others = [row for row in deck.words(NAME) if row[0] == 7]
    assert [(row[1], row[2], row[3], *struct.unpack_from("<I", row, 16), *struct.unpack_from("<I", row, 24))
            for row in others] == [(3, 5, 0, 100, 0), (3, 40, 0, 105, 0), (3, 2, 1, 300, 155)]


def test_the_file_is_closed_when_the_others_have_sent_the_rest():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()
    deck.hold()
    asked = deck.net()[-1]
    deck.net(answer(3, asked, rows_of(range(5))))
    deck.task()
    deck.hold()
    asked = deck.net()[-1]
    assert asked[11] == 2
    deck.task()
    assert "FCLOSE" not in deck.calls
    deck.net(answer(3, asked, rows_of(range(3)), 5))
    deck.net()
    deck.task(2)
    assert deck.calls.count("FCLOSE") == 1 and deck.words(NAME)[-1] == rows_of([2])
    asked = deck.net()[-1]
    assert asked[11:13] == bytes([3, 1])


def test_a_player_that_falls_silent_does_not_keep_the_file_open():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()
    deck.hold()
    deck.net(answer(3, deck.net()[-1], rows_of(range(5))))
    deck.task()
    deck.hold()
    deck.now += 2600
    deck.hook()
    deck.task(2)
    assert deck.calls.count("FCLOSE") == 1


class Cable:
    """Players on one link. A packet can get lost, come twice, or come after the one sent behind it."""

    def __init__(self, seed, *decks):
        self.chance, self.decks, self.bad = random.Random(seed), decks, 0
        self.on_the_way = {deck.player: [] for deck in decks}
        self.sent, self.did = [], {"lost": 0, "twice": 0, "late": 0}

    def put(self, sender, to, packet):
        self.sent.append((sender.player, to, packet))
        for deck in self.decks:
            if deck is sender or to not in (None, address(deck.player)):
                continue
            luck = self.chance.random()
            kind = "lost" if luck < self.bad else "twice" if luck < 2 * self.bad else "late" if luck < 3 * self.bad else ""
            if kind:
                self.did[kind] += 1
            if kind != "lost":                              # rounds of about 50 ms
                self.on_the_way[deck.player].append([self.chance.randrange(1, 9) if kind == "late" else 0, packet])
            if kind == "twice":
                self.on_the_way[deck.player].append([self.chance.randrange(9), packet])

    def run(self, times, each=lambda n: None):
        for n in range(times):
            each(n)
            for deck in self.decks:
                deck.hook()
                packets = [packet for rounds, packet in self.on_the_way[deck.player] if not rounds]
                self.on_the_way[deck.player] = [[rounds - 1, packet] for rounds, packet in self.on_the_way[deck.player]
                                                if rounds]
                del deck.answers[:]
                for packet in deck.net(*packets):
                    self.put(deck, None, packet)
                for to, packet in deck.answers:
                    self.put(deck, to, packet)
                if deck.tasks and "FCLOSE" not in deck.calls:
                    deck.task()


def of_player(deck, player):
    """The records of another player in the deck's file, by number, and how many it says were lost."""
    rows, found, lost = deck.words(NAME), [], 0
    at = 0
    while at < len(rows):
        row, at = rows[at], at + 1
        if row[0] == 7:
            if row[1] == player:
                first = struct.unpack_from("<I", row, 16)[0]
                lost += struct.unpack_from("<I", row, 24)[0]
                found += [(first + n, rows[at + n]) for n in range(row[2])]
            at += row[2]
    return found, lost


@pytest.mark.parametrize("seed", range(4))
def test_one_deck_writes_every_record_of_the_other_over_a_bad_cable(seed):
    one, other = Deck(), Deck(player=3)
    other.drive("C", 0)                                     # nothing to write to
    one.state()
    other.state(position=1000)
    one.on_link(3)
    other.on_link(2)
    made, cable = {}, Cable(seed, one, other)

    def note(_n=0):
        ring = other.u32(other.variables() + 12)
        for number in range(max(made, default=-1) + 1, other.words_waiting()):
            made[number] = bytes(other.mem[ring + number % 2048 * 32:][:32])

    def move(n):
        other.state(position=other.now * (1 + n % 3), code=3 + 2 * (n // 7 % 2))
        for _ in range(3):
            other.hook(12)
        note()

    cable.run(3)
    one.hold()
    cable.bad = 0.2
    cable.run(150, move)
    one.hold()
    cable.run(12, move)
    cable.bad = 0
    cable.run(8, note)
    note()
    assert min(cable.did.values()) > 2, cable.did
    assert one.calls.count("FCLOSE") == 1 and not other.files
    found, lost = of_player(one, 3)
    numbers = [number for number, _row in found]
    assert not lost and len(numbers) > 150
    assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))      # each once, in order, none missing
    assert [row for _number, row in found] == [made[number] for number in numbers]


def test_a_player_without_the_mod_gets_nothing_it_could_take_for_its_own():
    """Every packet has a head of the mod's own and goes to its own port (Deck.call checks the port of each); the
    maker's all begin with Qspt1WmJOL. Only a player that called is ever sent one by itself."""
    one, other = Deck(), Deck(player=3)
    for deck in (one, other):
        deck.state()
        deck.on_link(2 if deck is other else 3, 4)          # player 4 has no mod: it never calls
    cable = Cable(1, one, other)
    cable.run(3)
    one.hold()
    cable.run(20)
    one.hold()
    cable.run(8)
    called = {address(sender) for sender, to, _packet in cable.sent if to is None}
    assert called == {address(2), address(3)}
    assert {to for _sender, to, _packet in cable.sent} == {None, address(2)}  # the one that writes, no other
    for _sender, to, packet in cable.sent:
        assert packet[:10] == b"CDJSETL\0\1" + (b"\1" if to is None else b"\2")
        assert len(packet) == struct.unpack_from("<H", packet, 14)[0] == (160 if to is None else 48 + 32 * packet[44])
    assert PORT not in (50000, 50001, 50002, 50010) and "FCLOSE" in one.calls
    status = one.status()
    assert status[24 + 3 * 12] == 1 and not other.files     # there, without the mod


def test_calls_cost_a_quiet_link_one_small_packet_in_two_seconds():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    start, said = deck.now, []
    while deck.now - start < 20000:
        said += deck.net()
    assert 9 <= len(said) <= 11


def test_a_call_that_comes_twice_starts_nothing_twice():
    deck = Deck()
    deck.state()
    deck.on_link(3)
    deck.net()
    deck.net(call(3), call(3))
    deck.hook()
    mallocs = deck.mallocs
    deck.net(call(3, number=2), call(3, number=2), call(3, number=1))
    deck.hook()
    assert deck.mallocs == mallocs and not deck.files and not deck.tasks


def test_no_from_the_display_marks_the_log():
    deck = recording()
    deck.task()
    at = deck.variables() + 496 + 248
    struct.pack_into("<I", deck.mem, at, 1)
    deck.hook()
    assert deck.u32(at) == 0
    deck.task()
    assert deck.words(NAME)[-1][:2] == b"\4\6" and deck.calls.count("FCLOSE") == 1
    deck.hook(101)
    assert deck.status()[8:12] == bytes([3, 6, PLAYER, 3])


def test_the_press_that_says_no_does_not_start_the_next_log():
    deck = recording()
    deck.task()
    deck.poke(KEYS, 4, 1)
    deck.poke(KEYS + 4, 4, 1)
    deck.hook(30)
    struct.pack_into("<I", deck.mem, deck.variables() + 496 + 248, 1)
    deck.hook()
    deck.task(2)
    assert deck.calls.count("FCLOSE") == 1
    deck.hook(1000)
    assert deck.status()[8:10] == bytes([3, 6])
    deck.poke(KEYS, 8, 0)
    deck.hook()
    deck.hold()
    deck.hook(101)
    assert deck.status()[8] == 1


def test_the_block_says_who_is_there_and_who_writes_this_player_s_log():
    deck = Deck()
    deck.state()
    deck.on_link(1, 3, 4)
    deck.net()
    deck.net(call(3, start=7000), call(4, version=2))
    deck.hook(101)
    block = deck.status()
    at = deck.u32(deck.loc(SETLOG.STATUS_WORD[0]))
    assert bytes(deck.mem[at:at + 256]) == block
    assert block[:4] == b"RECS" and not block[4] & 1 and block[8:12] == bytes([0, 0, PLAYER, 3])
    assert [block[24 + 12 * n] for n in range(6)] == [1, 4, 2, 5, 0, 0]
    writer = block[128 + 2 * 20:]
    assert writer[0] == 1 and abs(deck.now - struct.unpack_from("<I", writer, 4)[0] - 2000) < 200
    deck.net(call(3, state=3, reason=2))
    deck.hook(101)
    assert deck.status()[128 + 2 * 20:][:2] == bytes([3, 2])
    deck.net(call(3))
    deck.now += 10000
    deck.hook(101)
    assert deck.status()[128 + 2 * 20] == 4 and deck.status()[24 + 2 * 12] == 3


def test_beside_tcnet_on_the_same_loop():
    deck = recording(("setlog", "tcnettime"))
    deck.task()
    assert deck.words(NAME)[0][1:8] == b"CDJSET1"


def test_the_row_switches_the_routine_on():
    row = mod_row("set_recorder")
    assert "CDJ_MAIN_SETLOG" in row.env.split("+") and row.default == "off"


def test_a_player_s_update_can_get_it():
    listed = run_script("modtools/patch_update.py", "--list")
    assert "tcnet" in listed.stdout and "setlog" in listed.stdout and "setkeys" in listed.stdout

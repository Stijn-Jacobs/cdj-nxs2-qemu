# SPDX-License-Identifier: GPL-2.0-or-later
"""The set recorder in the CDJ-2000NXS2: its hook beside tcnet's on the DJcont
loop and its task, run in the SH-4 interpreter against a stand-in for the
player's file layer that keeps what is written in a dict."""
import functools
import struct

import pytest

import patch_main
import routines
import sigpatch
from players.cdj2000nxs2 import firmware as nxs2
from test_main_abletonlink import CEP, POOL, TCNT4
from test_main_tcnet import CAVE, DEVICE, DJCONT_OFF, LENGTH, MASK, PLAYER, RECORDS, TICK, TcnetCpu, build_image
from helpers import mod_row, run_script, stock_mods

SETLOG = routines.mod_patch("set_recorder", "cdj2000nxs2")
CALLS = {value[0]: name for name, value in vars(SETLOG).items()
         if name in ("ACRE_TSK", "DLY_TSK", "FOPEN", "FWRITE", "FFLUSH", "FCLOSE", "MKDIR", "MALLOC")}
KEYS, EJECT, DRIVES, DJCONT = SETLOG.KEYS[0], SETLOG.EJECT_LAMP[0], SETLOG.DRIVES[0], SETLOG.DJCONT[0]
PATH_KEYS, PATHS, BEATS, TITLE = SETLOG.PATH_KEYS[0], SETLOG.PATHS[0], SETLOG.BEATS[0], nxs2.TITLE[0]
HEAP, ENTRIES = 0x20000, 0x300
TRACK, SOURCE = 0x1234, 0x00010302          # player 2's USB, a rekordbox track


@functools.lru_cache(maxsize=None)
def image(names):
    profile, data = build_image()
    return sigpatch.patch(profile, patch_main.blob_path, data, stock_mods(patch_main.MODS), list(names))


class Slept(Exception):
    pass


class Deck(TcnetCpu):
    WINDOWS = ((TICK, 0x6000, 4), (TCNT4, 0x6010, 8), (CEP, 0x6030, 4), (POOL, 0x6040, 4),
               (DEVICE, 0x6020, 1), (LENGTH, 0x6070, 4), (KEYS, 0x6080, 8), (EJECT, 0x6088, 4),
               (DRIVES - 12, 0x6090, 24), (RECORDS, 0x6100, 5 * 0x124), (DJCONT, 0x7000, 0x1700),
               (TITLE, 0x8800, 0x400), (BEATS, 0x8F00, 8),
               (PATH_KEYS, 0x40000, ENTRIES * 0x1C), (PATHS, 0x50000, ENTRIES * 0x208))

    def __init__(self, names=("setlog",)):
        super().__init__(names)
        code = image(tuple(names))
        self.mem = bytearray(0x100000)
        self.mem[:len(code)] = code
        self.files, self.folders, self.calls, self.fail = {}, set(), [], None
        self.now, self.tasks, self.mallocs = 5000, [], 0
        self.drive("C", 3)
        self.poke(DEVICE, 1, PLAYER)
        self.poke(LENGTH, 4, 146)
        for player in range(1, 5):
            self.poke(RECORDS + player * 0x124 + 0xA0, 4, 0xFFFFFFFF)

    def drive(self, letter, kind, flags=0):
        at = DRIVES + 12 * (ord(letter) - ord("C"))
        self.poke(at, 4, flags)
        self.poke(at + 4, 2, kind)

    def text(self, real, value):
        at = self.loc(real)
        raw = value.encode("utf-16-le") + b"\0\0"
        self.mem[at:at + len(raw)] = raw

    def wide(self, a):
        raw = bytes(self.mem[a:a + 80])
        return raw.decode("utf-16-le").split("\0")[0]

    def state(self, code=3, position=0, speed=0x100000, mt=0, reverse=0, loop=(0, 0)):
        at = RECORDS + PLAYER * 0x124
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
        if target not in CALLS:
            return super().call(target, resume)
        r, name, result = self.r, CALLS[target], 0
        self.calls.append(name)
        assert self.fpscr & ~MASK == 0
        if name == "DLY_TSK":
            raise Slept
        if name == "MALLOC":
            self.mallocs += 1
            result = HEAP + 8 if self.fail != name else 0
        elif name == "ACRE_TSK":
            self.tasks.append(struct.unpack_from("<7I", self.mem, r[5]))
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
        return bytes(self.mem).index(code, CAVE[0]) + len(blob) - 140


def recording(names=("setlog",)):
    deck = Deck(names)
    deck.state()
    deck.hold()
    return deck


def test_the_keys_start_it_and_a_file_with_a_head_is_there_at_once():
    deck = recording()
    assert deck.tasks and deck.tasks[0][3:5] == (7, 0x1000)
    deck.task()
    assert deck.folders == {"C:/CDJ-SET"} and list(deck.files) == ["C:/CDJ-SET/0001.SET"]
    head = deck.words("C:/CDJ-SET/0001.SET")[0]
    assert head[:20] == b"\0CDJSET1CDJ-2000NXS2" and head[24] == PLAYER


NAME = "C:/CDJ-SET/0001.SET"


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


def test_beside_tcnet_on_the_same_loop():
    deck = recording(("setlog", "tcnettime"))
    deck.task()
    assert deck.words(NAME)[0][1:8] == b"CDJSET1"


def test_the_row_switches_the_routine_on():
    row = mod_row("set_recorder")
    assert "CDJ_MAIN_SETLOG" in row.env.split("+") and row.default == "off"


def test_a_player_s_update_does_not_get_it(tmp_path):
    listed = run_script("modtools/patch_update.py", "--list")
    assert "tcnet" in listed.stdout and "set_recorder" not in listed.stdout and "setlog" not in listed.stdout
    for name in ("set_recorder", "setlog"):
        refused = run_script("modtools/patch_update.py", tmp_path / "in.UPD", tmp_path / "out.UPD", name)
        assert refused.returncode and name in refused.stderr

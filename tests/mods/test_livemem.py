# SPDX-License-Identifier: GPL-2.0-or-later
"""Mods in the memory of a running player (modtools/install_mod.py, livemem.py,
deckshell.py, memory/main_livepatch.s): what may be sent and written at all, and a mod put
in and taken out over a pretend player whose shell works on a memory and runs
the real main_livepatch.bin on the interpreter of test_main_phrase. Where the
CDJ-2000NXS2's MAIN is extracted, the two mods are planned from it too."""
import os
import re
import struct

import pytest

import deckshell
import install_mod
import livemem
import modelfw
import patch_image
from launcher import layout, mods
from test_main_phrase import RET, STACK, Sh4

MODEL = 'cdj2000nxs2'
REAL_MAIN = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'extract', 'main_unpacked.bin')
needs_main = pytest.mark.skipif(not os.path.exists(REAL_MAIN), reason='extract/main_unpacked.bin not present')

LIVE = livemem.supported(MODEL)
SITE = 0x08300002               # a hook: its span is not on a word boundary
ROUTINE = 0x08120000
ROOM = (0x08120000, 0x08140000)
HELPER = 0x0813E000
ENTRY, HANDLER = 0x080912B0, 0x082008BE
TASKS = 0x0AB87268
TCB, MADE, TASK_STACK = 0x0A000000, 0x0A001000, 0x0A010000
OLD = [0x2F866BF6, 0x2FA62F96, 0x2FC62FB6]
NEW = [0xD1016BF6, 0x0009412B, ROUTINE]


class Cpu(Sh4):
    """With the instructions of main_livepatch.s, one memory behind the cached and
    the uncached addresses, and a note of the lines it purged."""

    def __init__(self):
        super().__init__()
        self.sr = 0x40000000
        self.masked, self.back, self.gone = [], set(), set()
        self.done = False

    def read(self, a, n):
        return super().read(a & 0x1FFFFFFF, n)

    def write(self, a, data):
        self.masked.append(self.sr & 0xF0 == 0xF0)
        super().write(a & 0x1FFFFFFF, data)

    def step_op(self, op, pc):
        n = op >> 8 & 15
        if op & 0xF0FF == 0x0002:
            self.r[n] = self.sr
        elif op & 0xF0FF == 0x400E:
            self.sr = self.r[n]
        elif op & 0xF0FF == 0x00A3:
            self.back.add(self.r[n] & ~31)
        elif op & 0xF0FF == 0x00E3:
            self.gone.add(self.r[n] & ~31)
        elif op == 0x00AB:
            self.done = True
        elif op & 0xF0FF == 0x402B:
            target = self.r[n]
            self.delay(pc)
            assert target == HANDLER
            return RET
        else:
            return super().step_op(op, pc)
        return pc + 2


class Deck:
    """The other end of the cable: the shell's five lines on a memory."""
    patience = 0.05

    def __init__(self, version='1.87', parked=()):
        self.cpu, self.version, self.lines, self.out = Cpu(), version, [], b''
        self.opened, self.parked, self.deaf, self.runs = False, list(parked), (), []
        cpu = self.cpu
        cpu.write(ROOM[0], b'\xFF' * (ROOM[1] - ROOM[0]))
        cpu.write(SITE & ~3, struct.pack('<3I', *OLD))
        cpu.put32(ENTRY, HANDLER)
        cpu.put32(TASKS + 4, TCB)
        for k, word in enumerate((TASK_STACK + 0x100, 0x1003, 0, 0, 0, TASK_STACK, MADE)):
            cpu.put32(TCB + 4 * k, word)
        cpu.put32(MADE + 16, 0x200)

    def write(self, report):
        assert len(report) == deckshell.REPORT
        line = report.rstrip(b'\0').decode()
        assert line.endswith('\r')
        self.lines.append(line[:-1])
        self.out += self.answer(line[:-1]).encode() + b'\0' * 7

    def read(self, _timeout):
        now, self.out = self.out[:20], self.out[20:]
        return now

    def answer(self, line):
        if line == '$CDJ':
            self.opened, was = True, self.opened
            return 'E04\r\n' if was else 'Welcome\r\n'
        if line == '?V':
            return self.version + ' \r\n'
        a, b = (int(x, 16) for x in line[:-2].split(','))
        if line.endswith('LR'):
            return ''.join('%08x ' % self.cpu.u32(a + 4 * k) for k in range(b + 1)) + '\r\n'
        if line.endswith('LW'):
            if a not in self.deaf:
                self.cpu.put32(a, b)
            return 'R\r\n'
        at = self.cpu.u32(ENTRY)
        if at != HANDLER:
            # what the task that is stopped comes back to: a new place at every run
            self.cpu.put32(TASK_STACK + 0x120, self.parked.pop(0) if self.parked else 0x08200000)
            self.cpu.r = [0x1000 + k for k in range(15)] + [STACK]
            self.cpu.masked = []
            self.cpu.run(at)
            self.runs.append(list(self.cpu.masked))
            assert self.cpu.r[8:15] == [0x1000 + k for k in range(8, 15)] and self.cpu.r[15] == STACK
            assert self.cpu.sr == 0x40000000
        return 'R\r\n'


def plan():
    p = object.__new__(livemem.Plan)
    p.live, p.model, p.version, p.names = LIVE, MODEL, '1.87', ['test']
    p.routines = {ROUTINE + 4 * k: 0x000B0009 + k for k in range(9)}
    p.sites = {(SITE & ~3) + 4 * k: pair for k, pair in enumerate(zip(OLD, NEW))}
    p.spans = [(SITE + 2, SITE + 10)]
    p.helper, p.room, p.tasks, p.entry, p.handler = HELPER, ROOM, TASKS, ENTRY, HANDLER
    return p


def player(deck):
    return livemem.Player(deck, plan(), say=lambda _text: None)


def site(deck):
    return [deck.cpu.u32((SITE & ~3) + 4 * k) for k in range(3)]


def room_is_empty(deck, lo=ROOM[0], hi=ROOM[1]):
    return deck.cpu.read(lo, hi - lo) == b'\xFF' * (hi - lo)


# -- what can be sent at all ---------------------------------------------------

@pytest.mark.parametrize('line', ['YE', '0,0YE', 'ER', '0,0ER', '1,2BW', '1,2WW', '0,0FW', '8000000,0,0LW', '1,2lw',
                                  '1,2LW\r0,0YE', '?X', ''])
def test_no_other_command_can_be_sent(line):
    deck = Deck()
    with pytest.raises(deckshell.Refused):
        deckshell.Shell(deck, LIVE.ram, LIVE.readable).ask(line, lambda t: True)
    assert deck.lines == []


@pytest.mark.parametrize('addr', [
    0x00000000, 0xA0000000, 0xA0050000,     # the flash
    0x07FFFFFC, 0x08573E38, 0xA8573E38,     # beside MAIN in RAM
    0x88100000, 0xC8100000, 0xE8100000,     # other segments
    0xFF00001C, 0xA4D90000, 0x08100002])    # registers, and no word
def test_nothing_outside_main_in_ram_can_be_opened_for_writing(addr):
    shell = deckshell.Shell(Deck(), LIVE.ram, LIVE.readable)
    with pytest.raises(deckshell.Refused):
        shell.allow(addr, addr + 4)
    with pytest.raises(deckshell.Refused):
        shell.write(addr, 0)
    assert shell.port.lines == []


def test_a_write_goes_only_where_the_caller_opened():
    shell = deckshell.Shell(Deck(), LIVE.ram, LIVE.readable)
    with pytest.raises(deckshell.Refused):
        shell.write(ROUTINE, 0)
    shell.allow(ROUTINE, ROUTINE + 8)
    shell.write(ROUTINE + 4, 1)
    shell.write(livemem.uncached(ROUTINE), 1)
    for at in (ROUTINE - 4, ROUTINE + 8, livemem.uncached(ROUTINE + 8)):
        with pytest.raises(deckshell.Refused):
            shell.write(at, 0)
    assert len(shell.port.lines) == 2


@pytest.mark.parametrize('addr', [0, 0xA0000000, 0xFF000000, 0x0C000000, 0x0BFFFFFC])
def test_reads_stay_in_ram(addr):
    with pytest.raises(deckshell.Refused):
        deckshell.Shell(Deck(), LIVE.ram, LIVE.readable).read(addr, 2)


def test_the_ram_a_player_may_be_written_in_is_its_main_image():
    base = modelfw.main_base(MODEL)
    assert LIVE.ram[0] == base and LIVE.ram[1] <= LIVE.readable[1]
    if os.path.exists(REAL_MAIN):
        assert LIVE.ram[1] - base <= os.path.getsize(REAL_MAIN)


# -- refusals, before anything is written --------------------------------------

def writes(deck):
    return [line for line in deck.lines if line.endswith(('LW', '0,0DJ'))]


def test_another_version_is_refused():
    deck = Deck(version='1.86')
    with pytest.raises(livemem.LiveError, match='1.86'):
        player(deck).install()
    assert writes(deck) == []


@pytest.mark.parametrize('at', [SITE & ~3, SITE + 6, ROUTINE + 8, ENTRY, HELPER])
def test_other_bytes_at_a_site_in_the_room_or_in_the_table_are_refused(at):
    deck = Deck()
    deck.cpu.put32(at, 0x12345678)
    with pytest.raises(livemem.LiveError):
        player(deck).install()
    assert writes(deck) == []


def test_a_task_block_of_another_shape_is_refused():
    deck = Deck()
    deck.cpu.put32(TCB + 20, TASK_STACK + 0x180)
    with pytest.raises(livemem.LiveError, match='laid out'):
        player(deck).install()
    assert writes(deck) == []


def test_a_task_that_is_not_started_has_no_stack_to_look_at():
    deck = Deck(parked=[SITE + 4] * 10)
    deck.cpu.put32(TCB, 0)
    deck.cpu.put32(TCB + 4, 0x00000003)
    player(deck).install()
    assert site(deck) == NEW


def test_check_writes_nothing():
    deck = Deck()
    assert player(deck).check() == {'version': '1.87', 'sites': 'stock', 'room': True, 'tasks': 1}
    assert writes(deck) == []


# -- in and out ----------------------------------------------------------------

def test_a_mod_goes_in_with_its_routines_first_and_all_sites_at_once():
    deck = Deck()
    player(deck).install()
    assert site(deck) == NEW
    assert [deck.cpu.u32(ROUTINE + 4 * k) for k in range(9)] == [0x000B0009 + k for k in range(9)]
    assert deck.cpu.u32(ENTRY) == HANDLER
    assert room_is_empty(deck, ROUTINE + 36)
    # no line of the shell writes a site: only the helper does, with interrupts off
    sites = {'%x' % (alias + (SITE & ~3) + 4 * k) for alias in (0, 0xA0000000) for k in range(3)}
    assert not sites & {line.split(',')[0] for line in writes(deck)}
    assert len(deck.runs) == 2 and len(deck.runs[1]) == 7 + 3 + 1 and all(deck.runs[1][7:])
    for lines in (deck.cpu.back, deck.cpu.gone):
        assert {SITE & ~31, ROUTINE, ROUTINE + 32, HELPER} <= lines
    assert deck.cpu.done
    assert player(deck).check()['sites'] == 'installed'


def test_installing_twice_writes_nothing_more():
    deck = Deck()
    player(deck).install()
    before = len(writes(deck))
    player(deck).install()
    assert len(writes(deck)) == before


def test_removing_leaves_the_memory_as_it_was():
    deck = Deck()
    player(deck).install()
    player(deck).remove()
    assert site(deck) == OLD and room_is_empty(deck) and deck.cpu.u32(ENTRY) == HANDLER
    player(deck).remove()
    player(deck).install()
    assert site(deck) == NEW


def test_the_self_test_changes_nothing():
    deck = Deck()
    p = player(deck)
    p.check()
    p.self_test()
    p.finish()
    assert site(deck) == OLD and room_is_empty(deck) and deck.cpu.u32(ENTRY) == HANDLER


@pytest.mark.parametrize('back', [SITE + 2, SITE + 8, SITE + 4 | 0xA0000000])
def test_it_waits_for_a_task_that_is_stopped_inside_a_site(back):
    # the first run is the helper's test, which looks at no task
    deck = Deck(parked=[back, back, back])
    player(deck).install()
    assert deck.parked == [] and site(deck) == NEW


@pytest.mark.parametrize('back', [SITE, SITE + 10])
def test_a_task_at_the_start_or_behind_a_site_is_no_reason_to_wait(back):
    deck = Deck(parked=[0, back, back])
    player(deck).install()
    assert deck.parked == [back]


def test_a_task_that_never_leaves_the_site_leaves_it_unchanged(monkeypatch):
    monkeypatch.setattr(livemem, 'RETRIES', 3)
    deck = Deck(parked=[SITE + 4] * 10)
    with pytest.raises(livemem.LiveError, match='pause'):
        player(deck).install()
    assert site(deck) == OLD and deck.cpu.u32(ENTRY) == HANDLER


def test_removing_waits_for_a_task_inside_a_routine():
    deck = Deck()
    player(deck).install()
    deck.parked = [0, ROUTINE + 6, ROUTINE + 6]
    player(deck).remove()
    assert deck.parked == [] and site(deck) == OLD


def test_a_site_that_changed_in_between_is_not_written():
    deck = Deck()
    p = player(deck)
    p.check()
    p.self_test()
    deck.cpu.put32(SITE + 6, 0x12345678)
    with pytest.raises(livemem.LiveError, match='nothing was written'):
        p.commit(p.plan.spans, [(at, old, new) for at, (old, new) in sorted(p.plan.sites.items())], p.plan.fresh())
    assert site(deck) == OLD[:2] + [0x12345678]


def test_a_routine_that_does_not_read_back_is_never_called():
    deck = Deck()
    deck.deaf = (livemem.uncached(ROUTINE + 12),)
    with pytest.raises(livemem.LiveError, match='read back'):
        player(deck).install()
    assert site(deck) == OLD and deck.cpu.u32(ENTRY) == HANDLER


# -- the command ---------------------------------------------------------------

def row(key):
    return next(m for m in mods.load(layout.Layout()) if m.key == key)


def test_a_mod_says_in_its_own_conf_which_way_it_can_go():
    assert install_mod.ways_for([row('gate_cue')], MODEL) == ['memory', 'update']
    assert install_mod.ways_for([row('beat_jump_long'), row('gate_cue')], MODEL)[0] == 'memory'
    assert install_mod.ways_for([row('gate_cue'), row('three_band')], MODEL) == ['update']


def test_a_mod_for_the_memory_way_is_all_in_main():
    for mod in mods.load(layout.Layout()):
        for model in filter(None, mod.memory.split(',')):
            assert mods.supports(mod, model) and livemem.supported(model), mod.key
            assert all(re.match('CDJ_MAIN_', knob) for knob in mods.env_names(mod.env)), mod.key
            names = [knob[len('CDJ_MAIN_'):].lower() for knob in mods.env_names(mod.env)]
            patches = patch_image.IMAGES['main'].mods_for(model)
            assert all(patches[name].target == 'main' for name in names), mod.key


def test_the_question_takes_a_number_a_name_or_the_default():
    said = []
    for answer, way in (('', 'memory'), ('2', 'update'), ('update', 'update'), ('memory', 'memory')):
        assert install_mod.choose(['memory', 'update'], ask=lambda _q: answer, say=said.append) == way
    assert all(install_mod.WAYS[w] in ' '.join(said) for w in ('memory', 'update'))


def test_the_memory_way_is_refused_for_a_mod_that_needs_an_update():
    with pytest.raises(SystemExit, match='three_band can only go in by update'):
        install_mod.main(['three_band', '--install', 'memory'])


@needs_main
@pytest.mark.parametrize('names, sites', [(['beatjumplong'], 4), (['gatecue', 'gatecuepress'], 8)])
def test_the_real_main_gives_a_plan(names, sites):
    with open(REAL_MAIN, 'rb') as f:
        image = f.read()
    p = livemem.Plan(image, names, MODEL, '1.87')
    assert len(p.sites) == sites
    assert (p.entry, p.handler, p.tasks) == (ENTRY, HANDLER, TASKS)
    assert all(p.room[0] <= at < p.helper for at in p.routines)
    assert p.helper + livemem.HELPER_ROOM < p.room[1]
    with pytest.raises(livemem.LiveError, match='1.87'):
        livemem.Plan(image, names, MODEL, '1.85')

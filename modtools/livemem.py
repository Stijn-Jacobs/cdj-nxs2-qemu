# SPDX-License-Identifier: GPL-2.0-or-later
"""A mod in the memory of a running player instead of in its flash: what to
write (Plan), and writing and removing it over the player's debug shell
(Player). install_mod.py is the command.

The patches are the ones patch_image.py makes. MAIN runs from its copy in RAM,
at the addresses the image is patched for, so a mod's routines go into the
same erased room and its sites get the same words, in the player's RAM. The
order:

  1. The version the player reports is the one the image is of, every site
     holds the bytes the image has, and the room is empty.
  2. main_livepatch.s goes to the end of the room, is read back and run once with
     nothing to write.
  3. The routines go in and are read back. Nothing calls them yet.
  4. main_livepatch.s writes all sites in one go, with interrupts off, when no task
     is stopped inside one; the sites are read back.
  5. The helper is erased again.

Removing is the same with the words the other way round, and also waits until
no task is inside the routines, which are erased after it. Switching the
player off does it too.

A mod can be written this way when all of it is in MAIN and nothing in it
counts on running at start-up. Its mod.conf says for which players
(MOD_MEMORY); without it a mod goes in by update only.
"""
import os
import struct
import time

import deckshell
import modelfw
import patch_image
import sigfind

HERE = os.path.dirname(os.path.abspath(__file__))

ERASED = 0xFFFFFFFF
MARK = 0x4556494C
HELPER_ROOM = 0x1000
HELPER_FROM_END = 0x2000    # clear of the words mods keep at the very end
HEADER = 11                 # words of the helper's block before its lists
NOT_RUN, OK, BUSY, CHANGED, STACK = range(5)
DORMANT = 0                 # byte 5 of a task control block: not started, or ended
RETRIES = 100


class LiveError(Exception):
    pass


def supported(model):
    try:
        return getattr(modelfw.player(model), 'LIVE_MEMORY', None)
    except ModuleNotFoundError:
        return None


def uncached(addr):
    return addr | deckshell.UNCACHED


def words(data):
    return list(struct.unpack('<%dI' % (len(data) // 4), data))


class Plan:
    """What the patches `names` change in the MAIN `image` of `model`."""

    def __init__(self, image, names, model, version):
        self.live = supported(model)
        if self.live is None:
            raise LiveError('no mod can go into the memory of the %s' % modelfw.cdj_model.load(model).title)
        self.model, self.version, self.names = model, version, names
        main = patch_image.IMAGES['main']
        for name in names:
            wanted = main.mods_for(model)[name].fw_versions
            if version not in wanted:
                raise LiveError('%s is made for MAIN %s, not %s' % (name, '/'.join(wanted), version))
        report, spans = {}, {}
        patched = main.patch(image, names, model, report, spans)
        left_out = ['%s: %s' % (n, report.get(n, ('', 'not applied'))[1] or 'already in this firmware')
                    for n in names if report.get(n, ('',))[0] != 'applied']
        if left_out:
            raise LiveError('; '.join(left_out))

        img = sigfind.Image(modelfw.main_profile(model), image)
        run = sigfind.largest_erased_run(img)
        base = modelfw.main_base(model)
        self.helper = base + run.end() - HELPER_FROM_END & ~31
        tables = main.sets[model].tables
        self.routines, self.sites, self.spans = {}, {}, []
        for name in names:
            for off, size, kind in spans[name]:
                lo, hi = off & ~3, off + size + 3 & ~3
                part = zip(range(base + lo, base + hi, 4), words(image[lo:hi]), words(patched[lo:hi]))
                if kind == 'free':
                    self.routines.update({at: new for at, _, new in part})
                else:
                    self.sites.update({at: (old, new) for at, old, new in part if old != new})
                    if name not in tables:
                        # where a task may not be: at the start it runs the site from its first instruction
                        self.spans.append((base + off + 2, base + off + size))
        if self.routines and max(self.routines) >= self.helper:
            raise LiveError('the routines leave no room for the helper')
        self.room = (base + run.start(), base + run.end())
        self.tasks = sigfind.anchor_value(img, self.live.tasks)
        self.entry, self.handler = shell_entry(img, deckshell.HARMLESS)

    def fresh(self):
        """The cache lines the routines are in."""
        if not self.routines:
            return 0, 0
        return min(self.routines) & ~31, max(self.routines) + 4 + 31 & ~31


def shell_entry(img, command):
    """(address of the handler word, handler) of a two-letter shell command
    that takes two hex arguments, found in the table that has the memory writes."""
    def record(name):
        return struct.pack('<HBB', name.encode()[0] << 8 | name.encode()[1], 2, 16)

    tables = [m for m in sigfind.all_finds(bytes(img.d), record('BW'))
              if img.d[m + 8:m + 12] == record('WW') and img.d[m + 16:m + 20] == record('LW')]
    if len(tables) != 1:
        raise LiveError('the shell\'s command table is in this firmware %d times' % len(tables))
    at = next((off for off in range(tables[0], tables[0] + 8 * 100, 8) if img.d[off:off + 4] == record(command)), None)
    if at is None:
        raise LiveError('the shell of this firmware has no %s' % command)
    return img.addr_of(at + 4), img.u32(at + 4)


class Player:
    """A player on the other end of a deckshell port, and one Plan for it."""

    def __init__(self, port, plan, say=print):
        self.plan, self.say = plan, say
        self.shell = deckshell.Shell(port, plan.live.ram, plan.live.readable)
        self.loaded = False

    def check(self):
        """Read-only: {'version', 'sites' ('stock', 'installed' or 'other'),
        'room' (True: empty), 'tasks'}. LiveError when this is not the player
        the plan is for."""
        self.shell.open()
        version = self.shell.version()
        plan = self.plan
        if version != plan.version:
            raise LiveError('the player runs MAIN %s, the firmware file is %s' % (version, plan.version))
        if self.shell.read(uncached(plan.entry), 1) != [plan.handler]:
            raise LiveError('the shell\'s command table is not the one in the firmware file')
        now = self.look(plan.sites)
        state = 'other'
        for name, k in (('stock', 0), ('installed', 1)):
            if all(now[at] == pair[k] for at, pair in plan.sites.items()):
                state = name
        room = self.look(plan.routines)
        helper = self.shell.read(uncached(plan.helper), len(self.block([], [], (0, 0), 0)) + 16)
        return {'version': version, 'sites': state, 'tasks': self.task_stacks(),
                'room': set(room.values()) | set(helper) <= {ERASED}}

    def task_stacks(self):
        """How many tasks are started; LiveError when a control block does not
        look like the ones main_livepatch.s reads."""
        table = self.shell.read(self.plan.tasks, self.plan.live.ntasks)
        started = 0
        for number, at in enumerate(table):
            if not at:
                continue
            saved, state, _, _, _, low, made = self.shell.read(at, 7)
            if state >> 8 & 0xFF == DORMANT:
                continue
            size = self.shell.read(made + 16, 1)[0]
            if not low <= saved <= low + size:
                raise LiveError('task %d is not laid out as expected (block %#x, state %#x, stack %#x-%#x, at %#x)'
                                % (number, at, state, low, low + size, saved))
            started += 1
        return started

    def look(self, addresses):
        """{address: word} for the given ones, as the player's code sees them."""
        found, todo = {}, sorted(addresses)
        while todo:
            n = 1
            while n < len(todo) and n < 16 and todo[n] == todo[0] + 4 * n:
                n += 1
            found.update(zip(todo[:n], self.shell.read(todo[0], n)))
            del todo[:n]
        return found

    def store(self, at, values):
        """Words into the erased room, past the cache, and read back."""
        for k, word in enumerate(values):
            self.shell.write(uncached(at + 4 * k), word)
        if self.shell.read(uncached(at), len(values)) != list(values):
            raise LiveError('%#x does not read back what was written' % at)

    def block(self, spans, writes, fresh, handler):
        lowest = min((lo for lo, _ in spans), default=0)
        highest = max((hi for _, hi in spans), default=0)
        with open(os.path.join(HERE, 'memory', 'main_livepatch.bin'), 'rb') as f:
            code = words(f.read())
        block = [MARK, NOT_RUN, handler, self.plan.tasks, self.plan.live.ntasks,
                 lowest, highest - lowest, len(spans), len(writes), *fresh]
        for item in spans + writes:
            block += item
        return code + block

    def run(self, spans, writes, fresh=(0, 0)):
        """Run main_livepatch.s once with this work; its result."""
        plan = self.plan
        full = self.block(spans, writes, fresh, plan.handler)
        code = len(full) - HEADER - 2 * len(spans) - 3 * len(writes)
        if 4 * len(full) > HELPER_ROOM:
            raise LiveError('too many places to write at once')
        self.shell.allow(plan.helper, plan.helper + HELPER_ROOM)
        self.shell.allow(plan.entry, plan.entry + 4)
        first = not self.loaded
        self.loaded = max(self.loaded, len(full))
        self.store(plan.helper + (0 if first else 4 * code), full if first else full[code:])
        # the first run is from the uncached address, and drops the helper's own lines from the caches
        self.shell.write(uncached(plan.entry), uncached(plan.helper) if first else plan.helper)
        try:
            self.shell.harmless()
        finally:
            self.shell.write(uncached(plan.entry), plan.handler)
        if self.shell.read(uncached(plan.entry), 1) != [plan.handler]:
            raise LiveError('the shell\'s command table is not restored: switch the player off')
        return self.shell.read(uncached(plan.helper) + 4 * (code + 1), 1)[0]

    def self_test(self):
        """Put the helper in and run it with nothing to write."""
        lines = plan_lines(self.plan.helper, HELPER_ROOM)
        result = self.run([], [], lines)
        if result != OK:
            raise LiveError('the helper did not run (result %d)' % result)

    def commit(self, spans, writes, fresh):
        for _ in range(RETRIES):
            result = self.run(spans, writes, fresh)
            if result != BUSY:
                break
            time.sleep(0.05)
        if result != OK:
            raise LiveError({BUSY: 'the player keeps being inside the code to change; pause it and try again',
                             CHANGED: 'the code to change is not what it was; nothing was written',
                             STACK: 'a task is not laid out as expected; nothing was written'}.get(
                                 result, 'the helper did not run (result %d)' % result))
        now = self.look([at for at, _, _ in writes])
        if any(now[at] != new or self.shell.read(uncached(at), 1) != [new] for at, _, new in writes):
            raise LiveError('a site does not read back what was written: switch the player off')

    def erase(self, at, count):
        self.store(at, [ERASED] * count)

    def finish(self):
        """Take the helper out of the room again."""
        if self.loaded:
            self.erase(self.plan.helper, self.loaded)
            self.loaded = False

    def install(self):
        state = self.check()
        if state['sites'] == 'installed':
            self.say('already in the player\'s memory')
            return
        if state['sites'] != 'stock':
            raise LiveError('the code to change is not the firmware file\'s: another mod is in the way, or the '
                            'player runs a modified firmware (give that file)')
        if not state['room']:
            raise LiveError('the room for the mod is taken; switch the player off and on')
        try:
            self.self_test()
            for start, values in stretches(self.plan.routines):
                self.shell.allow(start, start + 4 * len(values))
                self.store(start, values)
            self.commit(self.plan.spans, [(at, old, new) for at, (old, new) in sorted(self.plan.sites.items())],
                        self.plan.fresh())
        finally:
            self.finish()
        self.say('in the player\'s memory until it is switched off')

    def remove(self):
        state = self.check()
        if state['sites'] == 'stock':
            self.say('not in the player\'s memory')
            return
        if state['sites'] != 'installed':
            raise LiveError('the code is neither the firmware file\'s nor this mod\'s; switch the player off instead')
        placed = [(start, start + 4 * len(values)) for start, values in stretches(self.plan.routines)]
        try:
            self.self_test()
            self.commit(self.plan.spans + placed,
                        [(at, new, old) for at, (old, new) in sorted(self.plan.sites.items())], self.plan.fresh())
            for start, end in placed:
                self.shell.allow(start, end)
                self.erase(start, (end - start) // 4)
        finally:
            self.finish()
        self.say('taken out of the player\'s memory')


def plan_lines(at, size):
    return at & ~31, at + size + 31 & ~31


def stretches(placed):
    """[(address, [words])] of the consecutive runs in {address: word}."""
    runs = []
    for at in sorted(placed):
        if runs and at == runs[-1][0] + 4 * len(runs[-1][1]):
            runs[-1][1].append(placed[at])
        else:
            runs.append((at, [placed[at]]))
    return runs

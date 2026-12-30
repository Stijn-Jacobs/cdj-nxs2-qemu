# SPDX-License-Identifier: GPL-2.0-or-later
"""The patch engine for the DSP program a player's MAIN image carries as data
(dspfind.py), next to sigpatch.py, which patches MAIN's own code. The program
is patched in place, so MAIN stays the same length and the section is
re-encoded the way patch_image.py does it.

A mod is a list of word edits and some code. Each edit names a 32-bit word of
the program by the program's own words around it (DspEdit), or by its address
in the DSP's memory, and the stock word it holds; the code is placed at fixed
addresses inside the program's own erased run.
The image is taken as it comes:

  an edit whose word is neither the stock word nor the new one means the
  program was changed by someone else, and the mod is left out; a mod whose
  edits and code are all in is present and left alone, so patching a patched
  image changes nothing; a mod found half applied is left out.

Code goes only where the stock bytes are erased, nothing in the program points
at (dspfind.references()), and 512 bytes from either end of the run, out of reach
of the short branches of the code around it. The words are written as given,
built by a mod's patch.py or assembled from its dsp_<name>.s
(assemble.py), and the tests decode them with the emulator's own decoder.
"""
import collections
import struct

import dspfind
import sigfind
import sigpatch


# A word edit at a place of the program found by its code.
# sig   the words around the word (sigfind.word_signature), the edited words
#       of the mod left out (*1) so that a patched program still holds it;
#       found exactly once in the program
# off   bytes from the start of sig to the word
# old   the stock word
# new   the word written, or a DspBranch
DspEdit = collections.namedtuple('DspEdit', 'sig off old new')

# A b or callp into the mod's code, written where the edit's word is found:
# `base` holds the opcode, unit and p-bit, and the 21-bit displacement, in
# words from the edited word's fetch packet, goes to `target`.
DspBranch = collections.namedtuple('DspBranch', 'base target')
CALLP = 0x10000012                      # callp .S2, on its own
B_S1, B_S2 = 0x00000010, 0x00000012     # b .S1, b .S2; | 1 when more run beside it


def branch_word(branch, pc):
    return branch.base | ((branch.target - (pc & ~(dspfind.FETCH_PACKET - 1))) >> 2 & 0x1FFFFF) << 7


# what          human name, printed by --list
# target        'dsp'
# fw_versions   the MAIN version strings the mod was made on
# edits         (DspEdit, ...) or ((address, stock word, new word), ...)
# code          ((address, (word, ...) or the name of an assembled dsp_<name>.s), ...)
#               placed in the profile's free run or cave
DspMod = collections.namedtuple('DspMod', 'what target fw_versions edits code')


def edit_words(profile, blob, mod):
    """(address, stock word, new word) of each edit of `mod` in the program
    `blob`; NotApplied when the place of one is not found exactly once."""
    words = []
    for edit in mod.edits:
        if isinstance(edit, DspEdit):
            addr = dspfind.code_address(blob, profile.spans(blob), edit.sig, 'the place of an edit') + edit.off
            new = branch_word(edit.new, addr) if isinstance(edit.new, DspBranch) else edit.new
            words.append((addr, edit.old, new))
        elif len(edit) == 3:
            words.append(tuple(edit))
        else:
            words.append(((edit[0], edit[1]),) + tuple(edit[2:]))
    return words


def patch(profile, data, mods, names, tag='dsppatch', report=None, spans=None, blob_path=None):
    """Apply mods[name] for each name in names to data (a MAIN image). A mod
    that cannot go in is left out and the others still go in; `report`, when
    given, is filled with {name: ('applied' | 'present' | 'skipped', reason)}.
    Code given by name is read from blob_path(name).

    `spans`, when given, is filled with {name: [(offset, size, kind)]} for
    every byte range written: 'dsp' for a word edit, 'dspfree' for code placed
    in the erased run, 'dspcave' for code placed in a boot table's cave."""
    unknown = [n for n in names if n not in mods]
    if unknown:
        raise SystemExit('%s: unknown mod(s) %s' % (tag, ', '.join(unknown)))
    report = {} if report is None else report
    spans = {} if spans is None else spans
    out = bytearray(data)

    def skip(name, reason):
        sigpatch.leave_out(report, tag, name, mods[name].what, reason)

    try:
        start = dspfind.find_blob(data, profile)
    except sigfind.NotApplied as e:
        for name in names:
            skip(name, str(e))
        return bytes(out)
    blob = bytes(data[start:start + profile.length])
    taken = []

    def offset(addr):
        return start + dspfind.program_offset(profile, blob, addr, profile.WORD)

    def word(addr):
        return profile.get(out, offset(addr))

    def plan(mod):
        """(edits to write, pieces of code to write, whether it is all there
        already); NotApplied when the mod cannot go in."""
        room = profile.room()
        writes, pieces, here = [], [], 0
        for addr, old, new in edit_words(profile, blob, mod):
            if word(addr) == new:
                here += 1
            elif word(addr) == old:
                writes.append((addr, new))
            else:
                raise sigfind.NotApplied('the word at %#x is %#x, neither the stock %#x nor %#x'
                                          % (dspfind.dsp_address(addr), word(addr), old, new))
        for addr, code in mod.code:
            if isinstance(code, str):
                with open(blob_path(code), 'rb') as f:
                    words = profile.code_words(f.read())
                code = code.relocate(profile, blob, edit_words(profile, blob, mod), words) \
                    if isinstance(code, DspCode) else words
            end = addr + profile.STEP * len(code)
            if room is None or not (room[0] <= addr and end <= room[1]):
                raise sigfind.NotApplied('code at %#x is not inside the %s %#x-%#x'
                                          % ((addr, profile.ROOM) + tuple(room or (0, 0))))
            now = [word(addr + profile.STEP * k) for k in range(len(code))]
            if tuple(now) == tuple(code):
                here += 1
            elif profile.room_free(blob, now):
                if dspfind.program_references(profile, blob, addr, end):
                    raise sigfind.NotApplied('the DSP program points into %#x-%#x' % (addr, end))
                pieces.append((addr, code))
            else:
                raise sigfind.NotApplied('the space at %#x is taken' % addr)
        if here and (writes or pieces):
            raise sigfind.NotApplied('it is half applied')
        return writes, pieces, here > 0

    for name in sorted(names):
        mod = mods[name]
        try:
            writes, pieces, present = plan(mod)
            ranges = ([(dspfind.dsp_address(a), dspfind.dsp_address(a) + profile.STEP) for a, _ in writes]
                      + [(a, a + profile.STEP * len(c)) for a, c in pieces])
            clash = [r for r in ranges for t in taken if r[0] < t[1] and t[0] < r[1]]
            if clash:
                raise sigfind.NotApplied('it overlaps an earlier mod at %#x' % clash[0][0])
        except sigfind.NotApplied as e:
            skip(name, str(e))
            continue
        if present:
            report[name] = ('present', '')
            print('%s: %s already applied' % (tag, mod.what))
            continue
        for addr, new in writes:
            profile.put(out, offset(addr), new)
            spans.setdefault(name, []).append((offset(addr), profile.WORD, 'dsp'))
        for addr, code in pieces:
            for k, value in enumerate(code):
                profile.put(out, offset(addr + profile.STEP * k), value)
            spans.setdefault(name, []).append((offset(addr), profile.WORD * len(code), profile.ROOM_KIND))
        taken += ranges
        report[name] = ('applied', '')
        print('%s: %s, %d words changed and %d placed' % (tag, mod.what, len(writes),
                                                         sum(len(c) for _, c in pieces)))
    errors = profile.verify(bytes(out[start:start + profile.length]))
    if errors:
        raise SystemExit('%s: the edited DSP program would not boot: %s' % (tag, '; '.join(errors)))
    return bytes(out)


# A routine of a mod's own code (dsp_<name>.s) that holds addresses of the
# program it goes into: the constants of the pairs of mvkl / mvkh, which the
# assembled words carry as the values `symbols` names and which are found in
# the program being patched. It is the routine's name, so it is read and
# assembled as one.
# symbols  ((value in the assembled words, where the program has it), ...), each
#          place a DspBuilt, DspCallTarget or DspSite
class DspCode(str):
    def __new__(cls, name, symbols):
        self = str.__new__(cls, name)
        self.symbols = tuple(symbols)
        return self

    def relocate(self, profile, blob, found, words):
        """`words` with each pair that builds a value of the symbols built for
        the program `blob` instead; `found` is the mod's edit_words."""
        return relocated(words, [(value, symbol_address(profile, blob, found, place))
                                 for value, place in self.symbols], self)


# An address built by an mvkl / mvkh pair somewhere in the program: sig is the
# words around it with the pair's own as *1, lo and hi the byte offsets of the
# two words in it, delta added to what they build.
DspBuilt = collections.namedtuple('DspBuilt', 'sig lo hi delta', defaults=(0,))

# What the stock word of an edit (the n-th of the mod's edits) branches or
# calls to; every edit of the mod's that names the same n must agree, so a
# list of them is given.
DspCallTarget = collections.namedtuple('DspCallTarget', 'edits')

# The address of the n-th edit's word, delta bytes on.
DspSite = collections.namedtuple('DspSite', 'edit delta')


def symbol_address(profile, blob, found, place):
    """The address in the program `blob` that `place` names; NotApplied when it
    is not found exactly once or the edits that name it differ."""
    if isinstance(place, DspSite):
        return found[place.edit][0] + place.delta
    if isinstance(place, DspCallTarget):
        targets = set()
        for n in place.edits:
            pc, old, _ = found[n]
            if old & 0x7C != 0x10:
                raise sigfind.NotApplied('the stock word at %#x is no branch or call' % pc)
            targets.add((pc & ~(dspfind.FETCH_PACKET - 1)) + 4 * dspfind.sign_extend(old >> 7 & 0x1FFFFF, 21))
        if len(targets) != 1:
            raise sigfind.NotApplied('the edits at %s do not aim at one address' % ', '.join(hex(found[n][0]) for n in place.edits))
        return targets.pop()
    at = dspfind.code_address(blob, profile.spans(blob), place.sig, 'the code that builds a DSP address')
    low, high = (program_word(profile, blob, at + place.lo), program_word(profile, blob, at + place.hi))
    if low & 0x7C != 0x28 or high & 0x7C != 0x68 or (low >> 23 & 0x1F, low >> 1 & 1) != (high >> 23 & 0x1F, high >> 1 & 1):
        raise sigfind.NotApplied('%#x holds no mvkl / mvkh pair' % at)
    return ((high >> 7 & 0xFFFF) << 16 | (low >> 7 & 0xFFFF)) + place.delta


def program_word(profile, blob, addr):
    return struct.unpack_from('<I', blob, dspfind.program_offset(profile, blob, addr))[0]


def relocated(words, values, name='the routine'):
    """`words` with the pair of mvkl / mvkh (within PAIR_WINDOW instructions, one
    register) that builds each old value of `values` ((old, new), ...) changed
    to build the new; NotApplied when a value is built by no pair."""
    words = list(words)
    wanted = {}
    for old, new in values:
        wanted[old] = new
    uses = dict.fromkeys(wanted, 0)
    recent = {}
    for n, w in enumerate(words):
        if w & 0x7C not in (0x28, 0x68):
            continue
        kind, reg, const = w & 0x7C, (w >> 1 & 1, w >> 23 & 0x1F), w >> 7 & 0xFFFF
        other = recent.pop((0x28 if kind == 0x68 else 0x68, reg), None)
        if other is None or n - other[0] > dspfind.PAIR_WINDOW:
            recent[kind, reg] = (n, const)
            continue
        low, high = (const, other[1]) if kind == 0x28 else (other[1], const)
        value = high << 16 | low
        if value in wanted:
            new = wanted[value]
            for at, half in ((n, new & 0xFFFF if kind == 0x28 else new >> 16),
                             (other[0], new >> 16 if kind == 0x28 else new & 0xFFFF)):
                words[at] = words[at] & ~(0xFFFF << 7) | half << 7
            uses[value] += 1
    for value, count in uses.items():
        if not count:
            raise sigfind.NotApplied('%s builds no %#x' % (name, value))
    return tuple(words)

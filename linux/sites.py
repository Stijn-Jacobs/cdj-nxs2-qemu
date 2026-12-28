# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the patch rows of a Linux player's stand-in table go in the player
running in the guest.

A patch row names its site by the code there, not by its address, so a new
build of the player needs no new row:

  sig=<word>,<word>,...   the instructions around the site, as 32-bit words;
                          a ? is a digit the code may have otherwise (the
                          offset of a branch or an adrp moves between builds),
                          *<n> is n words that may hold anything
  off=<n>                 the site is the word n bytes into the signature
  new=<word>,...          what is written there and on, word by word; bl@<n>
                          is a call to where the call n bytes into the
                          signature goes
  count=<n>               how many places have that code, all of them written
                          (default 1)

The signature is looked for in the executable segments of the player's ELF
file. Found exactly count times, the row goes into the guest's table once for
each place, as the stand-in's patch kind reads it: at= the site's address,
prev= and old= the words before and at it, and new= as words. The stand-in
writes the site only while the running player holds those two words there. A
signature found any other number of times leaves the row out, reported, and
the player starts without it.
"""

import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "modtools"))
import sigfind  # noqa: E402

PT_LOAD, PF_X = 1, 1


def code_segments(elf):
    """(file offset, size, address) of each executable segment of a
    little-endian ELF file, 32- or 64-bit."""
    if elf[4] == 2:
        phoff, = struct.unpack_from("<Q", elf, 0x20)
        phentsize, phnum = struct.unpack_from("<HH", elf, 0x36)
        heads = [struct.unpack_from("<IIQQQQ", elf, phoff + i * phentsize) for i in range(phnum)]
        return [(off, size, vaddr) for kind, flags, off, vaddr, _, size in heads if kind == PT_LOAD and flags & PF_X]
    phoff, = struct.unpack_from("<I", elf, 0x1C)
    phentsize, phnum = struct.unpack_from("<HH", elf, 0x2A)
    heads = [struct.unpack_from("<IIIIIII", elf, phoff + i * phentsize) for i in range(phnum)]
    return [(off, size, vaddr) for kind, off, vaddr, _, size, _, flags in heads if kind == PT_LOAD and flags & PF_X]


def call_target(elf, off):
    """File offset of where the bl at file offset off calls."""
    word, = struct.unpack_from("<I", elf, off)
    return off + 4 * (((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000)


def _hits(elf, want, mask):
    """(file offset, what to add for the address) of each place in the code of
    `elf` that holds `want` in the bits `mask` sets."""
    return [(off, vaddr - start) for start, size, vaddr in code_segments(elf)
            for off in sigfind.masked_hits(elf, want, mask, start, start + size, 4)]


def edits(elf, args):
    """(whether the row is in `elf` already, [(file offset, bytes without it,
    bytes with it)]) for a row that can be written into the player's file:
    one whose new words are given as they are, over words its signature gives
    in full, so that the file can be told apart with and without them."""
    want, mask = sigfind.word_signature(args["sig"])
    at = int(args["off"], 0)
    new = args["new"].split(",")
    if any(w.startswith("bl@") for w in new):
        raise sigfind.NotApplied("it writes a call that is worked out for each player")
    new = b"".join(struct.pack("<I", int(w, 0)) for w in new)
    end = at + len(new)
    if mask[at:end] != b"\xff" * len(new):
        raise sigfind.NotApplied("its signature does not give the words it replaces in full")
    count = int(args.get("count", "1"), 0)
    with_it = want[:at] + new + want[end:]
    for present, words in ((False, want), (True, with_it)):
        hits = _hits(elf, words, mask)
        if len(hits) == count:
            return present, [(off + at, want[at:end], new) for off, _ in hits]
    raise sigfind.NotApplied("its code is not in the player, or not %d times" % count)


def _present(elf, args):
    """Whether the player `elf` came with the row in it, from a patched update."""
    try:
        return "sig" in args and edits(elf, args)[0]
    except sigfind.NotApplied:
        return False


def find(elf, args):
    """(at, prev, old, [new, ...]) of each site of the row with these args in the
    player `elf`."""
    hits = _hits(elf, *sigfind.word_signature(args["sig"]))
    if len(hits) != int(args.get("count", "1"), 0):
        raise sigfind.NotApplied("its code is in the player %d times" % len(hits))
    found = []
    for start, to_address in hits:
        off = start + int(args["off"], 0)
        prev, old = struct.unpack_from("<II", elf, off - 4)
        new = []
        for i, word in enumerate(args["new"].split(",")):
            if word.startswith("bl@"):
                to = call_target(elf, start + int(word[3:], 0))
                new.append(0x94000000 | (to - (off + 4 * i)) >> 2 & 0x3FFFFFF)
            else:
                new.append(int(word, 0))
        found.append((off + to_address, prev, old, new))
    return found


def place(table, elf):
    """The stand-in table with each patch row's site found in the player
    `elf` (None when it is not in the image)."""
    rows = []
    for line in table.splitlines():
        words = line.split()
        if words[2] == "patch":
            args = dict(w.split("=", 1) for w in words[3:])
            try:
                if "sig" not in args:
                    raise sigfind.NotApplied("it names no code to find its site by")
                if elf is None:
                    raise sigfind.NotApplied("the player is not in the image")
                found = find(elf, args)
            except sigfind.NotApplied as e:
                print("stand-in %s left out: %s" % (words[0], "the player has it already" if elf and _present(elf, args) else e))
                continue
            kept = [w for w in words[3:] if w.split("=", 1)[0] not in ("sig", "off", "new", "count")]
            rows += [" ".join(words[:3] + ["at=%#x" % at, "prev=%#x" % prev, "old=%#x" % old,
                                           "new=" + ",".join("%#x" % w for w in new)] + kept) + "\n"
                     for at, prev, old, new in found]
            continue
        rows.append(" ".join(words) + "\n")
    return "".join(rows)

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

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mods"))
import sigpatch  # noqa: E402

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


def find(elf, args):
    """(at, prev, old, [new, ...]) of each site of the row with these args in the
    player `elf`."""
    want, mask = sigpatch.word_signature(args["sig"])
    hits = [(off, vaddr - start) for start, size, vaddr in code_segments(elf)
            for off in sigpatch.masked_hits(elf, want, mask, start, start + size, 4)]
    if len(hits) != int(args.get("count", "1"), 0):
        raise sigpatch.NotApplied("its code is in the player %d times" % len(hits))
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
                    raise sigpatch.NotApplied("it names no code to find its site by")
                if elf is None:
                    raise sigpatch.NotApplied("the player is not in the image")
                found = find(elf, args)
            except sigpatch.NotApplied as e:
                print("stand-in %s left out: %s" % (words[0], e))
                continue
            kept = [w for w in words[3:] if w.split("=", 1)[0] not in ("sig", "off", "new", "count")]
            rows += [" ".join(words[:3] + ["at=%#x" % at, "prev=%#x" % prev, "old=%#x" % old,
                                           "new=" + ",".join("%#x" % w for w in new)] + kept) + "\n"
                     for at, prev, old, new in found]
            continue
        rows.append(" ".join(words) + "\n")
    return "".join(rows)

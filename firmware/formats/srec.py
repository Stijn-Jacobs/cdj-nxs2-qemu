# SPDX-License-Identifier: GPL-2.0-or-later
"""Motorola S-records, as the SH players' MAIN and display sections carry
them (a 32-byte label, then CRLF-separated S1/S2/S3 lines), and the images
they are laid into.

The images differ on purpose, and the installed images depend on each:

  sparse()  zero-filled, based at the lowest record address, each record's
            data WITH its checksum byte: the next record overwrites that byte
            except where a run of records ends, so the gaps keep it. The
            installed MAIN of every S-record player is unpacked from this.
  flat()    0xFF-filled (erased flash), data without the checksum, based at
            the lowest address or at a given one.
"""

# Address bytes of each record type the players' sections carry; S1-S3 hold data.
ADDRESS_BYTES = {b"0": 2, b"1": 2, b"2": 3, b"3": 4, b"7": 4, b"8": 3, b"9": 2}
DATA = (b"1", b"2", b"3")


class RecordError(ValueError):
    pass


class ChecksumError(RecordError):
    pass


def parse(line):
    """(type, address, data) of one record line; raises RecordError saying
    what is wrong with it: not hex, a type it is not, a wrong length byte or
    a wrong checksum."""
    try:
        rec = bytes.fromhex(line[2:].decode("ascii"))
    except ValueError:
        raise RecordError("not hex: %r" % line[:20]) from None
    kind = line[1:2]
    if line[:1] != b"S" or kind not in ADDRESS_BYTES:
        raise RecordError("unknown record %r" % line[:6])
    if not rec or rec[0] != len(rec) - 1:
        raise RecordError("length byte wrong: %r" % line[:20])
    if sum(rec) & 0xFF != 0xFF:
        raise ChecksumError("checksum wrong: %r" % line[:20])
    n = ADDRESS_BYTES[kind]
    return kind, int.from_bytes(rec[1:1 + n], "big"), rec[1 + n:-1]


def records(lines, keep_sum=False, verify=False, strict=False, with_line=False):
    """(address, data) of every S1/S2/S3 line in `lines` (bytes). A line
    that does not parse is skipped, unless `verify` or `strict`: then it
    raises, and with `verify` so does a wrong checksum. `keep_sum` leaves the
    checksum byte on the data; `with_line` adds the line as it was given."""
    for given in lines:
        line = given.strip()
        if line[:1] != b"S" or line[1:2] not in DATA:
            continue
        nb = ADDRESS_BYTES[line[1:2]]
        try:
            rec = bytes.fromhex(line[2:].decode("ascii"))
        except ValueError:
            if verify or strict:
                raise
            continue
        if verify and sum(rec) & 0xFF != 0xFF:
            raise ChecksumError("bad S-record checksum: %r" % line[:24])
        addr, data = int.from_bytes(rec[1:1 + nb], "big"), rec[1 + nb:len(rec) if keep_sum else -1]
        yield (addr, data, given) if with_line else (addr, data)


def section_lines(section, label=32):
    """The record lines of a section, past its label."""
    return section[label:].split(b"\r\n")


def span(recs):
    return min(a for a, _ in recs), max(a + len(d) for a, d in recs)


def sparse(recs):
    """(base, image, coverage): zero-filled from the lowest address; coverage
    is 1 for every byte a record wrote."""
    lo, hi = span(recs)
    image = bytearray(hi - lo)
    cover = bytearray(hi - lo)
    for a, d in recs:
        image[a - lo:a - lo + len(d)] = d
        cover[a - lo:a - lo + len(d)] = b"\x01" * len(d)
    return lo, image, cover


def flat(recs, fill=0xFF, base=None, size=None):
    """(base, image): the records laid from `base` (default: the lowest
    address) in an image of `size` bytes (default: up to the highest)."""
    lo, hi = span(recs)
    base = lo if base is None else base
    image = bytearray([fill]) * (size if size is not None else hi - base)
    for a, d in recs:
        image[a - base:a - base + len(d)] = d
    return base, image

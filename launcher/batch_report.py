# SPDX-License-Identifier: GPL-2.0-or-later
"""The reports on a finished batch of runs <prefix>1..<prefix>n, read from each
run's /tmp/run-<tag>.txt, /tmp/bridge-main-<tag>.log and /tmp/<tag>/ snapshots.

  usage: python -m launcher.batch_report <report> <prefix> <n> [taps]

  load       one line per run: the load verdict and the key-press film
  errors     DJcont ErrEnd lines, and whether the detail waveform succeeded
  taps       a matrix, one column per tap (default CDJ_FWTRACE), zeros included
  snapshots  the words named in WORDS from each RAMSNAP snapshot; SNAPBASE is
             the snapshot's start address (default: that of RAMSNAP)
  dsp        the real DSP's exit lines and the E-8302 / E-7010 counts

The logs are read as bytes: firmware lines are Shift-JIS.
"""

import os
import re
import struct
import sys

from .host import rig_tmp

VERDICT = rb"VERDICT (LOADED|not-loaded)"


def _emit(line):
    sys.stdout.flush()
    sys.stdout.buffer.write(line + b"\n")
    sys.stdout.buffer.flush()


def _read(*path):
    """The file's bytes, or None when it is missing."""
    try:
        with open(os.path.join(rig_tmp(), *path), "rb") as f:
            return f.read()
    except OSError:
        return None


def _lines(data):
    # A Windows run writes CRLF.
    lines = data.replace(b"\r\n", b"\n").split(b"\n")
    return lines[:-1] if lines[-1] == b"" else lines


def _last(lines, pattern):
    return next((x for x in reversed(lines) if re.search(pattern, x)), b"")


def _count(lines, pattern):
    return sum(1 for x in lines if re.search(pattern, x))


def _tags(prefix, n):
    return ["%s%d" % (prefix, i) for i in range(1, int(n) + 1)]


def _verdict(tag):
    found = re.findall(VERDICT, _read("run-%s.txt" % tag) or b"")
    return found[-1] if found else b"-"


def load(prefix, n):
    for tag in _tags(prefix, n):
        data = _read("run-%s.txt" % tag)
        if data is None:
            continue
        lines = _lines(data)
        v = re.findall(rb"VERDICT (?:LOADED|not-loaded)", data)
        r = re.findall(rb"POSITION (?:yes|no) \(title-right bright px = [0-9-]*, REMAIN px = [0-9-]*", data)
        if r:
            r = r[-1].replace(b" (title-right bright px = ", b"/t", 1).replace(b", REMAIN px = ", b"/r", 1)
        else:
            found = re.findall(rb"REMAIN px = [0-9-]*", data)
            r = found[-1] if found else b""
        _emit(b"%-8s %-20s %-16s %-22s %s" % (
            tag.encode(), v[-1] if v else b"-", r or b"-", _last(lines, rb"^byte") or b"-",
            # Both the '  bit 0x10' and the KEYSEQ '  key 0x10:0x01' lines.
            _last(lines, rb"^  (bit|key)") or b"-"))


def errors(prefix, n):
    for tag in _tags(prefix, n):
        data = _read("bridge-main-%s.log" % tag)
        if data is None:
            _emit(b"  %s  (log missing)" % tag.encode())
            continue
        lines = _lines(data)
        # The waveform's success line is Shift-JIS; its ASCII tail is the anchor.
        _emit(b"  %-8s ErrEnd=%-4d detailWaveOK=%d" % (
            tag.encode(), _count(lines, rb"ErrEnd"), _count(lines, rb"size=[0-9]*,\*P=")))


def taps(prefix, n, wanted=""):
    wanted = wanted or os.environ.get("CDJ_FWTRACE", "")
    if not wanted:
        print("no taps given and CDJ_FWTRACE unset", file=sys.stderr, flush=True)
        return 1
    hexes = [b"%08x" % int(t, 0) for t in wanted.replace(",", " ").split()]
    _emit(b"%-9s %-11s" % (b"run", b"verdict") + b"".join(b" %10s" % h for h in hexes))
    for tag in _tags(prefix, n):
        row = b"%-9s %-11s" % (tag.encode(), _verdict(tag))
        data = _read("bridge-main-%s.log" % tag)
        if data is None:
            _emit(row + b" %10s" % b"?" * len(hexes) + b"   (log missing)")
            continue
        lines = _lines(data)
        _emit(row + b"".join(b" %10d" % _count(lines, rb"FWTRACE " + h) for h in hexes))


def _word(data, offset):
    if offset < 0 or offset + 4 > len(data):
        return b"%10s" % b"--------"
    return b" %08x" % struct.unpack_from("<I", data, offset)[0]


def snapshots(prefix, n, env=os.environ):
    words = env.get("WORDS", "").split()
    region, _, span = env.get("RAMSNAP", "").partition(":")
    base = env.get("SNAPBASE") or region
    if not words or not base:
        print("set WORDS, and RAMSNAP or SNAPBASE", file=sys.stderr, flush=True)
        return 1
    # A word outside the dumped region prints as dashes, which look like an
    # unreadable word; say so before the table.
    for w in words if span else []:
        if not int(base, 0) <= int(w, 0) < int(base, 0) + int(span, 0):
            print("  !! %s IS OUTSIDE THE SNAPSHOT (%s + %s) -- its column is NOT a measurement"
                  % (w, base, span), file=sys.stderr, flush=True)
    _emit(b"%-9s %-11s %-7s" % (b"run", b"verdict", b"snap") + b"".join(b" %9s" % w.encode() for w in words))
    for tag in _tags(prefix, n):
        verdict = _verdict(tag)
        for snap in ("idle0", "idle1", "after"):
            data = _read(tag, "ram-%s-%s-01.bin" % (tag, snap))
            row = b"%-9s %-11s %-7s" % (tag.encode(), verdict, snap.encode())
            if data is None:
                _emit(row + b"   <snapshot missing>")
            else:
                _emit(row + b"".join(_word(data, int(w, 0) - int(base, 0)) for w in words))


def dsp(prefix, n):
    exit_lines = (rb"c6x\[exit\]: (MAIN:|DSP struct|reply ids|[0-9.]* s run)|DSP thread|halt\]")
    for tag in _tags(prefix, n):
        data = _read("bridge-main-%s.log" % tag)
        if data is None:
            _emit(b"  %s  (log missing)" % tag.encode())
            continue
        lines = _lines(data)
        # The codes are matched with their "E-": a bare 7010 also matches
        # timestamps such as "37010 ms".
        _emit(b"  %s  E-8302=%d E-7010=%d arm-busy=%d arm-ok=%d" % (
            tag.encode(), _count(lines, rb"E-8302"), _count(lines, rb"E-7010"),
            _count(lines, rb"arm reply.*BUSY"), _count(lines, rb"arm reply.*armed")))
        for x in lines:
            if re.search(exit_lines, x):
                _emit(re.sub(rb"^qemu-system-sh4: info: ", b"      ", x)[:300])


REPORTS = {f.__name__: f for f in (load, errors, taps, snapshots, dsp)}

if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] not in REPORTS:
        sys.exit(__doc__)
    sys.exit(REPORTS[sys.argv[1]](*sys.argv[2:]))

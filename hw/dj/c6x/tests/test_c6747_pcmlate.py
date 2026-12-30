#!/usr/bin/env python3
"""The sound of an all-in-one's decks (-pcmlink) held up on a busy PC, at the
wait the launcher gives a mixer DSP with a host port (HPI_PCM_WAIT_MS):

  late     95 ms late once: every frame comes out, and nothing between them. At
           60 ms, the wait of the others, there must be a hole: the control.
  paused   one deck silent, the other plays on in the same stream: the other's
           frames all come out, and nothing is waited for in vain.
  stopped  no stream at all for a second, three times: each time the core stands
           still once, for no longer than the wait, and then runs on, and a host
           that reads its memory meanwhile is answered at once.

For the first it also says what a listener hears whose sound card holds 60, 80 or
100 ms: what is late there is a gap although the recording has none. Runs
tests/c6747_pcmlanes.s, started by the host's DSPINT."""
import ast
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import test_c6747_hpilink as link
from test_c6747_pcmlanes import CODE, ais

RATE = 44100
STEP = 441                      # 10 ms
LATE_S = 0.095
STOP_S = 1.0
SLACK_S = 0.08                  # of the PC the test runs on
MADE_UP = 1024                  # frames of made-up silence the player keeps (linux/standin/kinds/alsa.c)


def waits():
    """(with a host port, without) as the launcher has them, in ms."""
    source = (Path(__file__).resolve().parents[4] / "launcher" / "mixer_dsp.py").read_text(encoding="utf-8")
    given = {t.id: n.value.value for n in ast.parse(source).body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
             for t in n.targets if isinstance(t, ast.Name)}
    return given["HPI_PCM_WAIT_MS"], given["PCM_WAIT_MS"]


class Run:
    """c6747run with two decks of one lane each; `came` is [(when, bytes)]."""

    def __init__(self, out_dir, image, wait):
        ports = link.free_port(), link.free_port()
        self.p = subprocess.Popen([str(out_dir / "c6747run"), "-hpipreload", "-hpilink", str(ports[0]), "-pcmlink", str(ports[1]),
                                   "-pcmwait", str(wait), "-pcmin", "0.0.0,0.1.0", "-pcmout", "0.3.0,0.6.0", str(image)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        socks = [None, None]

        def dial(n):
            socks[n] = link.connect(ports[n])
        dials = [threading.Thread(target=dial, args=(n,)) for n in (0, 1)]
        for t in dials:
            t.start()
        for t in dials:
            t.join()
        self.host, self.pcm = link.Host(socks[0]), socks[1]
        self.pcm.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.came, self.n, self.start, self.reads = [], 0, None, []
        self.reader = None
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.listener.start()
        self.host.hpic_write(link.DSPINT)
        self.host.sync()

    def listen(self):
        try:
            while part := self.pcm.recv(65536):
                self.came.append((time.monotonic(), part))
        except OSError:
            pass

    def play(self, seconds, second=True):
        """Both decks in real time, frame n as n + 1; `second` False: the second deck is paused."""
        if self.start is None:
            self.start = time.monotonic() - self.n / RATE
        for _ in range(round(seconds * RATE / STEP)):
            words = b"".join((n + 1 << 8).to_bytes(4, "little") + (n + 1 << 8 if second else 0).to_bytes(4, "little")
                             for n in range(self.n, self.n + STEP))
            self.n += STEP
            time.sleep(max(0, self.start + self.n / RATE - time.monotonic()))
            self.pcm.sendall(words)

    def read_on(self):
        """The host reads a word again and again from now on; `reads` gets how long each took."""
        self.host.hpia_write(CODE)

        def go():
            while self.reader:
                start = time.monotonic()
                self.host.read_word(link.HPID)
                self.reads.append(time.monotonic() - start)
                time.sleep(0.002)
        self.reader = threading.Thread(target=go, daemon=True)
        self.reader.start()

    def end(self):
        """(when each frame came, its two words, frames waited for in vain)"""
        time.sleep(0.5)
        reader, self.reader = self.reader, None
        if reader:
            reader.join(5)
        self.host.s.close()
        self.pcm.shutdown(socket.SHUT_RDWR)
        out = self.p.communicate(timeout=60)[0]
        self.listener.join(5)
        when, data = [], bytearray()
        for at, part in self.came:
            data += part
            when += [at] * (len(data) // 8 - len(when))
        word = [int.from_bytes(data[k:k + 4], "little") >> 8 for k in range(0, len(when) * 8, 4)]
        return when, word[::2], word[1::2], int(re.search(r"pcm: (\d+) frames in waited for in vain", out)[1])


def between(words, first, last):
    """Where frames `first` to `last` of the decks came out."""
    return words.index(first), words.index(last)


def heard(when, words, holds):
    """ms without sound for a listener whose card holds `holds` s before it plays: frames that came
    too late, and the silence put in between them."""
    late = silent = run = played = 0
    begin = when[0] + holds
    for at, w in zip(when, words):
        run = 0 if w else run + 1
        if run > MADE_UP:
            continue
        silent += not w
        due = begin + played / RATE + late
        late += max(0, at - due)
        played += 1
    return round((late + silent / RATE) * 1000)


def late(out_dir, image, wait):
    """(frames of silence among the sound, whether all of it came, what is heard with 60, 80 and 100 ms)"""
    r = Run(out_dir, image, wait)
    r.play(1)
    time.sleep(max(0, r.start + r.n / RATE + LATE_S - time.monotonic()))
    r.play(1)               # the frames of the pause at once, then on in time
    when, words, _, _ = r.end()
    a, b = between(words, RATE // 2, 2 * RATE - 2 * STEP)
    part = words[a:b + 1]
    whole = [w for w in part if w] == list(range(RATE // 2, 2 * RATE - 2 * STEP + 1))
    return part.count(0), whole, [heard(when[a:b + 1], part, ms / 1000) for ms in (60, 80, 100)]


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    wait, short = waits()
    bad = 0

    def told(good, text):
        nonlocal bad
        bad += not good
        print("%s %s" % ("PASS" if good else "FAIL", text), flush=True)

    with tempfile.TemporaryDirectory(prefix="cdj-pcmlate-") as directory:
        d = Path(directory)
        subprocess.run([tic6x + "as", "-mlittle-endian", "-march=c674x", str(core / "tests/c6747_pcmlanes.s"), "-o", str(d / "p.o")],
                       check=True)
        subprocess.run([tic6x + "objcopy", "-O", "binary", "-j", ".text", str(d / "p.o"), str(d / "p.bin")], check=True)
        image = d / "p.ais"
        image.write_bytes(ais((d / "p.bin").read_bytes()))

        for ms in (wait, short):
            zeros, whole, gaps = late(out_dir, image, ms)
            good = whole and (zeros == 0) == (ms == wait)
            told(good, "late %.0f ms, wait %d ms%s: %d frames of silence in the recording, the sound %s; heard with a card that "
                 "holds 60, 80, 100 ms: gaps of %s ms" % (LATE_S * 1000, ms, "" if ms == wait else " (control: must have a hole)", zeros,
                                                          "whole" if whole else "NOT whole", ", ".join(map(str, gaps))))

        r = Run(out_dir, image, wait)
        r.play(1)
        r.play(1, second=False)
        r.play(1)
        when, one, two, vain = r.end()
        a, b = between(one, RATE // 2, 3 * RATE - 2 * STEP)
        want = list(range(RATE // 2, 3 * RATE - 2 * STEP + 1))
        good = one[a:b + 1] == want and two[a:b + 1] == [0 if RATE < w <= 2 * RATE else w for w in want]
        told(good and vain <= 1, "one deck paused: the other's sound %s, %d waits in vain, the one at the end included"
             % ("whole" if good else "NOT whole", vain))

        r = Run(out_dir, image, wait)
        r.play(1)
        r.read_on()
        for _ in range(3):
            time.sleep(STOP_S)
            r.start = None
            r.play(1)
        when, one, _, vain = r.end()
        a, b = between(one, RATE // 2, 4 * RATE - 2 * STEP)
        still = max(y - x for x, y in zip(when[a:b], when[a + 1:b + 1]))
        good = 3 <= vain <= 4 and still < wait / 1000 + SLACK_S and max(r.reads) < SLACK_S and one[a:b + 1].count(0) > 0
        told(good, "stopped three times for %.0f s: %d waits in vain, the one at the end included; the longest without a frame out "
             "%.0f ms; %d reads by the host, the longest %.0f ms" % (STOP_S, vain, still * 1000, len(r.reads), max(r.reads) * 1000))
    return bad


if __name__ == "__main__":
    sys.exit(main())

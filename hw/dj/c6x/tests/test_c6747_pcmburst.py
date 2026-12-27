#!/usr/bin/env python3
"""c6747run's -pcmlink with a sender on a busy host: it stands still for a moment and then sends all of that moment at
once. Up to half a second of it is played whole; of more, and of sound that was there before the core ran, only the end
is, and the first is said once. When the host holds the sender itself for more than that half second, the try asks for
more than the runner promises and says nothing: it is done again, and asks for less by what the host added. The
program is that of c6747_pcmlanes.s: McASP0 AXR0[0] slot 0 comes out on AXR0[3] slot 0. Needs no assembler."""
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_pcmlanes import ais, connect, free_port
from test_c6747_pcmstall import poke

RATE, LANES = 44100, 8
LAG, LAG_START = 22050, 4410
EARLY = RATE // 4                       # frames sent before the core runs
TRIES = 3
SETTLE = 2205                           # the first frames, while the program starts its transmitter


def program():
    code, ring, port, param, mcasp = [], 0x11801000, 0x01D02000, 0x01C04000, 0x01D00000
    rx = (4, port, 0x00030004, ring, 0x00040000, 0x4400, 0x000C0000, 4)
    tx = (4, ring, 0x00030004, port, 4, 0x4420, 12, 4)
    for at, words in ((0, rx), (0x400, rx), (0x20, tx), (0x420, tx)):
        for k, value in enumerate(words):
            code += poke(param + at + 4 * k, value)
    code += poke(0x01C01030, 3)
    for at, value in ((0x64, 0xFFFFFFFF), (0xA4, 0xFFFFFFFF), (0x68, 0x180F0), (0x6C, 0x200), (0xAC, 0x200), (0xB0, 7),
                      (0x78, 0x0F), (0xB8, 0x0F), (0x180, 2), (0x184, 2), (0x190, 2), (0x18C, 1), (0x198, 1), (0x19C, 1), (0x60, 0x18)):
        code += poke(mcasp + at, value)
    code += [0x10000] * 40                                                      # NOP 9: the transmitter two slots later
    code += poke(mcasp + 0xA0, 0x1800)
    code += [0] * (-len(code) % 8) + [0x10, 0x8000] + [0] * 6                   # B to itself, NOP 5
    return struct.pack("<%dI" % len(code), *code)


def ramp(first, n):
    """Frames whose first lane is their number, from 1 on, in the 24 bits a lane has."""
    return b"".join(struct.pack("<%di" % LANES, k << 8, *[0] * (LANES - 1)) for k in range(first, first + n))


def measured(sends, news):
    """What the host made of a try, from its sends (due, begun, done, frames sent by then) and what came out of the
    runner (when, the last frame): the s of the longest stand between two sends, the frames of the send after it, the s of the
    longest send, the most frames the runner was behind and the longest s in which it gave none of those."""
    stand, k = max((b[0] - a[2], k) for k, (a, b) in enumerate(zip(sends, sends[1:]), 1))
    behind, pause = 0, 0.
    for (at, last), (then, _) in zip(news, news[1:]):
        due = [(begun, total) for _, begun, _, total in sends if begun < then and total > last]
        if due:
            behind, pause = max(behind, due[-1][1] - last), max(pause, then - max(at, due[0][0]))
    return stand, sends[k][3] - sends[k - 1][3], max(done - begun for _, begun, done, _ in sends), behind, pause


def run(runner, image, stall):
    """What came of the frames sent, the runner's log and what measured() says: a second in real time, `stall`
    seconds of nothing, all that was due meanwhile, and half a second more. None for the stall: EARLY frames are there
    when the core starts."""
    link_port, port = free_port(), free_port()
    with tempfile.TemporaryFile("w+") as log:
        p = subprocess.Popen([runner, "-c", str(1 << 62), "-spilink", str(link_port), "-pcmlink", str(port), "-pcmin",
                              "0.0.0,0.0.1,0.0.2,0.0.3,0.1.0,0.1.1,0.1.2,0.1.3", "-pcmout", "0.3.0", str(image)],
                             stdout=subprocess.DEVNULL, stderr=log)
        came, sends, news = bytearray(), [], []
        try:
            with connect(port) as pcm:
                if stall is None:
                    pcm.sendall(ramp(1, EARLY))
                    time.sleep(0.2)
                with connect(link_port):                    # the core starts

                    def read():
                        try:
                            while part := pcm.recv(1 << 20):
                                came.extend(part)
                                whole = len(came) // 4 * 4
                                tail = came[max(0, whole - 256):whole]
                                last = max(struct.unpack("<%di" % (len(tail) // 4), tail), default=0) >> 8
                                if last > (news[-1][1] if news else 0):
                                    news.append((time.monotonic(), last))
                        except OSError:
                            pass
                    threading.Thread(target=read, daemon=True).start()
                    sent, start = EARLY if stall is None else 0, time.monotonic()
                    if stall is None:
                        time.sleep(0.5)
                        start = time.monotonic() - sent / RATE
                    end = int((1.5 + (stall or 0)) * RATE)
                    while sent < end:
                        t = time.monotonic() - start
                        if stall and 1 <= t < 1 + stall:
                            time.sleep(1 + stall - t)
                            t = time.monotonic() - start
                        n = min(int(t * RATE), end) - sent
                        frames, begun = ramp(sent + 1, n), time.monotonic()
                        pcm.sendall(frames)
                        sent += n
                        sends.append((start + t, begun, time.monotonic(), sent))
                        time.sleep(0.005)
                    time.sleep(1)
        finally:
            p.kill()
            p.wait()
        log.seek(0)
        values = struct.unpack("<%di" % (len(came) // 4), came[:len(came) // 4 * 4])
        return end, [v >> 8 for v in values if v], log.read(), measured(sends, news)


def main():
    runner, bad = str(Path(sys.argv[1]) / "c6747run"), 0
    with tempfile.TemporaryDirectory(prefix="cdj-pcmburst-") as d:
        image = Path(d) / "p.ais"
        image.write_bytes(ais(program()))
        for stall, most in ((0.207, 0), (0.45, 0), (0.9, None), (None, EARLY)):
            asked = stall
            for _ in range(TRIES):
                sent, got, log, (stand, at_once, send, behind, pause) = run(runner, image, asked)
                host = "stood %.0f ms, then %d frames at once, longest send %.0f ms; runner at most %d behind, silent %.0f ms" % (
                    1000 * stand, at_once, 1000 * send, behind, 1000 * pause)
                valid = most != 0 or stand * RATE <= LAG
                if valid:
                    break
                print("the host held the sender too long, once more (%s)" % host)
                asked = max(stall / 2, asked - (stand - stall))
            got = [v for v in got if v > SETTLE]
            while got[1:] and got[1] == got[0]:         # the first word, until the receiver's next
                del got[0]
            missing, said = sent - SETTLE - len(got), log.count("dropped (said once)")
            in_order = all(a < b for a, b in zip(got, got[1:])) and got[-1:] == [sent]
            if stall is None:
                good = in_order and EARLY - LAG_START <= missing + SETTLE < EARLY and not said
            elif most == 0:
                good = valid and in_order and not missing and not said
            else:
                good = in_order and missing > stall * RATE - LAG and said == 1
            bad += not good
            print("%s %s: %d frames of %d missing, said %d times (%s)" % (
                "PASS" if good else "FAIL", "sound from before the core ran" if stall is None else
                "%d ms of nothing" % (1000 * stall), missing, sent, said, host))
    return bad


if __name__ == "__main__":
    sys.exit(main())

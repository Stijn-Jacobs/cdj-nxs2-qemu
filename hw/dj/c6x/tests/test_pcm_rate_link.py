#!/usr/bin/env python3
"""pcm_rate between two sockets: the frames it sends on are the filter's however the stream was cut up, as many as the
ratio says; what the DSP sends comes back as it was; and one side's end is the other's."""
import math
import random
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

LANES, FRAMES = 8, 44100


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def connect(port):
    end = time.monotonic() + 10
    while True:
        try:
            return socket.create_connection(("127.0.0.1", port), 10)
        except ConnectionRefusedError:
            if time.monotonic() > end:
                raise
            time.sleep(0.01)


class Between:
    """The program with a player on one side and what stands for the DSP on the other, which comes last."""

    def __init__(self, program):
        dsp, port = free_port(), free_port()
        self.p = subprocess.Popen([program, "-in", "44100", "-out", "96000", "-lanes", str(LANES), "-listen", str(port), "-connect", str(dsp)])
        self.player = connect(port)
        time.sleep(0.2)
        with socket.create_server(("127.0.0.1", dsp)) as srv:
            srv.settimeout(10)
            self.dsp = srv.accept()[0]
        self.dsp.settimeout(10)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.player.close()
        self.dsp.close()
        self.p.kill()
        self.p.wait()

    def ended(self):
        try:
            return self.p.wait(5) == 0
        except subprocess.TimeoutExpired:
            return False


def rest_of(sock):
    data = bytearray()
    while part := sock.recv(1 << 16):
        data += part
    return bytes(data)


def through(program, sound, cuts):
    """What the DSP's side gets of the sound, sent in pieces of those sizes, and whether the program then ends."""
    with Between(program) as b:
        got = []
        reader = threading.Thread(target=lambda: got.append(rest_of(b.dsp)))
        reader.start()
        at = 0
        while at < len(sound):
            n = cuts()
            b.player.sendall(sound[at:at + n])
            at += n
        b.player.close()
        reader.join(20)
        return got[0] if got else b"", b.ended()


def session(program):
    tone = [int(2 ** 30 * math.sin(2 * math.pi * 1000 * n / 44100)) for n in range(FRAMES)]
    sound = b"".join(struct.pack("<%di" % LANES, *[s if lane == 5 else 0 for lane in range(LANES)]) for s in tone)
    whole, ended = through(program, sound, lambda: 256 * 4 * LANES)
    words = struct.unpack("<%di" % (len(whole) // 4), whole)
    yield "a second in is a second out, and the last frame arrives", len(whole) == 96000 * 4 * LANES and ended
    lane = words[5::LANES][9600:]
    re, im = (sum(s * f(2 * math.pi * 1000 * n / 96000) for n, s in enumerate(lane)) for f in (math.cos, math.sin))
    level = 20 * math.log10(2 * math.hypot(re, im) / len(lane) / 2 ** 30)
    yield "the tone is on its own lane, at its level (%.3f dB)" % level, abs(level) < 0.01 and not any(any(words[k::LANES]) for k in range(LANES) if k != 5)
    rnd = random.Random(1)
    yield "frames cut in two by the stream are the same", through(program, sound, lambda: rnd.randrange(1, 5000))[0] == whole

    with Between(program) as b:
        back = random.Random(2).randbytes(3 * (1 << 20) + 5)
        sender = threading.Thread(target=b.dsp.sendall, args=(back,))
        sender.start()              # more than the sockets hold, and the player reads none of it yet
        time.sleep(0.2)
        b.player.sendall(sound[:4 * LANES * 1470])
        got = b""
        while len(got) < 4 * LANES * 3200:
            got += b.dsp.recv(1 << 16)
        yield "a player that does not read still gets heard", got == whole[:4 * LANES * 3200]
        came = bytearray()
        while len(came) < len(back):
            came += b.player.recv(1 << 16)
        sender.join(10)
        yield "what the DSP sends comes back as it was", came == back
        b.dsp.close()
        yield "the DSP's end is the player's", rest_of(b.player) == b"" and b.ended()

    wrong = [["-in", "96000", "-out", "44100", "-lanes", "8", "-listen", "1", "-connect", "2"], ["-in", "44100"]]
    yield "it refuses a lower rate and half an order", all(subprocess.run([program, *a], stderr=subprocess.DEVNULL, timeout=5).returncode == 2 for a in wrong)


def main():
    bad = 0
    for what, good in session(str(Path(sys.argv[1]) / "pcm_rate")):
        bad += not good
        print("%s %s" % ("PASS" if good else "FAIL", what))
    return bad


if __name__ == "__main__":
    sys.exit(main())

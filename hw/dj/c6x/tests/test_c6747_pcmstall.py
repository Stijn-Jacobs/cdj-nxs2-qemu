#!/usr/bin/env python3
"""c6747run's -pcmlink with a listener that stops reading: the DSP runs on, and every frame that finds no room is counted
as not taken; only the one under way may be cut, and when the listener reads again its rest comes first, so that no later
frame is shifted. The program sends twelve words round and round through McASP0; needs no assembler."""
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_pcmlanes import ais, connect, free_port

FRAME = 4 * 12                          # twelve lanes: a full socket cuts such a frame in two
CYCLES = 30000000


def poke(address, value):
    """MVK and MVKH of both into A4 and A5, then STW A5,*A4."""
    halves = [reg << 23 | (v >> 16 * high & 0xFFFF) << 7 | (0x68 if high else 0x28) for reg, v in ((4, address), (5, value)) for high in (0, 1)]
    return halves + [5 << 23 | 4 << 18 | 1 << 9 | 0x74]


def program():
    code, ring, param, mcasp = [], 0x11801000, 0x01C04000, 0x01D00000
    for k in range(12):
        code += poke(ring + 4 * k, k + 1)
    for at, link in ((0x20, 0x4420), (0x420, 0x4420)):      # channel 1: three words an event, four events, and again
        for k, value in enumerate((4, ring, 0x00030004, 0x01D02000, 4, link, 12, 4)):
            code += poke(param + at + 4 * k, value)
    code += poke(0x01C01030, 2)
    for at, value in ((0xA4, 0xFFFFFFFF), (0xAC, 0x200), (0xB8, 0x0F), (0x18C, 1), (0x198, 1), (0x19C, 1), (0xA0, 0x1800)):
        code += poke(mcasp + at, value)                     # four slots; AXR3, 6 and 7 transmit
    code += [0] * (-len(code) % 8) + [0x10, 0x8000] + [0] * 6                   # B to itself, NOP 5
    return struct.pack("<%dI" % len(code), *code)


def run(runner, image, reads):
    """(what came, frames not taken) with a listener that reads from "the start", from "a while later" on, or only at
    "the end"; None when the DSP stood still."""
    port = free_port()
    p = subprocess.Popen([runner, "-c", str(CYCLES), "-fs", "1000000", "-pcmlink", str(port), "-pcmout",
                          ",".join("0.%d.%d" % (ser, slot) for ser in (3, 6, 7) for slot in range(4)), str(image)],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    came = bytearray()
    try:
        with connect(port) as link:
            if reads == "a while later":
                time.sleep(0.2)
            if reads == "the end":
                out = p.communicate(timeout=30)[0]
            while part := link.recv(1 << 16):
                came += part
            if reads != "the end":
                out = p.communicate(timeout=30)[0]
    except subprocess.TimeoutExpired:
        return None
    finally:
        p.kill()
        p.wait()
    return bytes(came), int(re.search(r"(\d+) frames out not taken", out)[1])


def main():
    runner, bad = str(Path(sys.argv[1]) / "c6747run"), 0
    frame = struct.pack("<12i", *[1 + 3 * slot + ser for ser in range(3) for slot in range(4)])
    with tempfile.TemporaryDirectory(prefix="cdj-pcmstall-") as d:
        image = Path(d) / "p.ais"
        image.write_bytes(ais(program()))
        total = 0
        for reads in ("the start", "the end", "a while later"):
            got = run(runner, image, reads)
            if not got:
                bad += 1
                print("FAIL read from %s: the DSP stood still" % reads)
                continue
            came, lost = got
            whole, cut = divmod(len(came), FRAME)
            # The DSP runs as fast as the host lets it, so even a listener that never stops may miss some.
            total = total or whole + bool(cut) + lost
            good = (whole > 1000 and came == (frame * (whole + 1))[:len(came)]
                    and whole + bool(cut) + lost == total and (lost > 0 or reads == "the start"))
            bad += not good
            print("%s read from %s: %d frames and %d bytes came, %d not taken" % ("PASS" if good else "FAIL", reads, whole, cut, lost))
    return bad


if __name__ == "__main__":
    sys.exit(main())

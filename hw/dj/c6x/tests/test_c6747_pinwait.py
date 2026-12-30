#!/usr/bin/env python3
"""c6747run -pollskip and a program that only waits for an input pin of its boot master, as a mixer's second DSP does while
nobody plays through it: the runner sleeps instead of turning in the loop, and the program gets on once
the pin rises (it then drives a pin of its own, which the master is told of). With -wclk that pin has a clock and the
program must not sleep past it. Needs no assembler."""
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_aisboot import Master, ais_image
from test_c6747_hpilink import connect, free_port
from test_c6747_wclk import A0, NOT, add, branch, ldw, mvk, nop, stw

WAITS, SAYS = 5 * 16 + 6, 5 * 16 + 5
WIRE = 16                               # a GPIO pin's number on the boot wire is this much higher
PAIR = 0x01E26000 + 0x10 + 0x28 * 2     # the registers of GP4 and GP5: DIR, OUT, SET, CLR, IN
QUIET = 1.5                             # s


def program():
    code = mvk(PAIR + 0x10, 4) + mvk(1 << 22, 3)
    top = len(code)
    code += [ldw(4, 5), nop(4), 5 << 18 | 3 << 13 | 0x7B << 5 | 0x18]      # and a3, a5, a0
    code += [branch(len(code), top, A0 | NOT), nop(5)]
    code += mvk(PAIR, 4) + mvk(0xFFDFFFFF, 5) + [stw(5, 4)] + mvk(PAIR + 8, 4) + mvk(1 << 21, 5) + [stw(5, 4)]
    code += [branch(len(code), len(code)), nop(5)]
    return b"".join(w.to_bytes(4, "little") for w in code)


def run(runner, options):
    """(whether it got on, the seconds slept)"""
    with tempfile.TemporaryDirectory(prefix="cdj-pinwait-") as d:
        port = free_port()
        p = subprocess.Popen([runner, "-c", "1000000000000000", "-osc", "24000000", *options, "-aisboot", str(port),
                              "-aislog", str(Path(d) / "ais.log")],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            boot = connect(port)
            master = Master(boot)
            master.boot(ais_image(program())[0])
            master.take(3)                                  # the ready pin
            time.sleep(QUIET)
            boot.sendall(bytes([ord("P"), WIRE + WAITS, 1]))
            boot.settimeout(10)
            on = [master.take(3) for _level in (0, 1)] == [bytes([ord("P"), WIRE + SAYS, level]) for level in (0, 1)]
            boot.close()
            said = p.communicate(timeout=20)[0]
            slept = re.search(r"waited for a pin: ([\d.]+) host s slept", said)
            return on, float(slept[1]) if slept else 0.0
        finally:
            p.kill()


def main():
    runner, bad = str(Path(sys.argv[1]) / "c6747run"), 0
    for options, sleeps in (([], False), (["-pollskip"], True), (["-pollskip", "-wclk", str(4 * 16 + 1)], False)):
        on, slept = run(runner, options)
        good = on and (slept > QUIET / 2) == sleeps
        bad += not good
        print("%s %s: got on %s, %.1f s slept" % ("PASS" if good else "FAIL", " ".join(options) or "no option", on, slept))
    return bad


if __name__ == "__main__":
    sys.exit(main())

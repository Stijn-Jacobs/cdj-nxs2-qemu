#!/usr/bin/env python3
"""c6747run with a core that never idles and no McASP running, as a DSP that polls a pin its host drives before it starts
its audio: the runner must keep looking at its links, also with -horizon on, where no slot is ever due. The program is one
branch to itself, booted over -aisboot; the host then writes and reads RAM over -hpilink and hangs up. Needs no assembler."""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_c6747_aisboot import Master, ais_image
from test_c6747_hpilink import HPID_INC, HWOB, RESULTS, Host, connect, free_port

SPIN = b"\x10\x00\x00\x00" + b"\x00\x80\x00\x00"       # here: b .S1 here; nop 5


def run(runner, horizon):
    with tempfile.TemporaryDirectory(prefix="cdj-horizon-") as d:
        aport, hport = free_port(), free_port()
        p = subprocess.Popen([runner, "-c", "1000000000000000", "-horizon", horizon, "-aisboot", str(aport), "-hpilink", str(hport),
                              "-aislog", str(Path(d) / "ais.log")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            boot, port = connect(aport), connect(hport)
            master, host = Master(boot), Host(port)
            master.boot(ais_image(SPIN)[0])
            port.settimeout(5)
            host.hpic_write(HWOB)
            host.hpia_write(RESULTS)
            got = host.read_word(HPID_INC)
            if got != 0xFFFFFFFF:
                return "the host reads 0x%08x" % got
            boot.close()
            port.close()
            return "" if "hung up" in p.communicate(timeout=5)[0] else "it did not end on the hang-up"
        except (OSError, subprocess.TimeoutExpired) as e:
            return "the running core's host gets no answer (%s)" % type(e).__name__
        finally:
            p.kill()


def main():
    said = {h: run(str(Path(sys.argv[1]) / "c6747run"), h) for h in ("off", "on")}
    for horizon, wrong in said.items():
        print("%s -horizon %s%s" % ("FAIL" if wrong else "PASS", horizon, ": " + wrong if wrong else ""))
    return any(said.values())


if __name__ == "__main__":
    sys.exit(main())

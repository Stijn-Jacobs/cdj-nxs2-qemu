# SPDX-License-Identifier: GPL-2.0-or-later
"""Boot a model's MAIN board alone, for bring-up: no GUI board, no link, no
media. Every access to a region the board does not model yet is logged
(-d unimp), which is the list of what to model next. The board runs for
[seconds] and quits through its monitor so the exit counters print.

  usage: CDJ_MODEL=<id> ./scripts/run/boot_main.sh <tag> [seconds]
  env:   MAIN_QEMU, LOGDIR, QEMU_D, ICOUNT, MAIN_ARGS, FLASH and MAIN_BOOT,
         as in the script's header
"""

import collections
import os
import re
import shlex
import subprocess

from scripts.run import cdj_monsock

from . import chain, deck, host, model
from .chain import nonempty
from .layout import Layout

UNIMP = re.compile(rb"^[a-z0-9_.-]+: unimplemented device (?:read|write)", re.M)


def command(lay, m, env, mon):
    """MAIN's QEMU command line; None, with the reason printed, without an image."""
    folder = model.extract_dir(lay, m)
    image = os.path.join(folder, "main_unpacked.bin")
    if not os.path.isfile(image):
        chain.err("no %s -- run scripts/firmware/prepare_firmware.sh --model %s --install <update>" % (image, m.id))
        return None
    from_flash = nonempty(env, "MAIN_BOOT", "flash" if m.boots_flash else "kernel") == "flash"
    flash = env.get("FLASH") or (os.path.join(folder, m.main_flash) if from_flash and m.main_flash else "")
    argv = [deck.main_qemu(lay, env, m), "-M", m.main_machine]
    if not from_flash:
        argv += ["-kernel", host.native(image)]
    if flash:
        argv += ["-drive", "if=pflash,format=raw,file=%s,snapshot=on" % host.native(flash)]
    argv += ["-nographic", "-d", nonempty(env, "QEMU_D", "unimp,guest_errors")]
    if env.get("ICOUNT"):
        argv += ["-icount", env["ICOUNT"]]
    return argv + shlex.split(env.get("MAIN_ARGS", "")) + ["-monitor", cdj_monsock.spec(mon)]


def stop(lay, main, mon):
    """On Windows ending a process runs no exit handlers, so MAIN is asked
    through its monitor first."""
    try:
        cdj_monsock.command(mon, "quit")
        main.wait(30)
    except (OSError, subprocess.TimeoutExpired):
        main.terminate()
        main.wait()


def main(argv):
    if not argv:
        chain.err("usage: CDJ_MODEL=<id> boot_main.sh <tag> [seconds]")
        return 1
    tag = argv[0]
    dur = int(argv[1]) if len(argv) > 1 else 30
    lay = Layout()
    try:
        m = model.load()
    except model.ModelError as e:
        chain.err(str(e))
        return 1
    if m.is_linux:
        chain.err("boot_main.sh: the %s runs Linux and has no MAIN board" % m.title)
        return 1
    env = host.with_qemu_dlls(dict(os.environ), lay.packaged)
    mon = "%s/cdj-%s-main-mon.sock" % (lay.tmp, tag)
    log = "%s/%s.main.log" % (host.native(nonempty(env, "LOGDIR", lay.tmp)), tag)
    qemu = command(lay, m, env, mon)
    if qemu is None:
        return 1
    chain.remove(mon)
    with open(log, "wb") as out:
        board = subprocess.Popen(qemu, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    chain.say("[%s] %s MAIN (%s) pid %d, %ds, log %s" % (tag, m.title, m.main_machine, board.pid, dur, host.posix(log)))
    try:
        chain.sleep(dur, until=lambda: board.poll() is not None)
    finally:
        if board.poll() is None:
            stop(lay, board, mon)
    chain.say("[%s] done; unmodelled regions touched:" % tag)
    with open(log, "rb") as f:
        touched = collections.Counter(UNIMP.findall(f.read()))
    for line, n in touched.most_common(20):
        chain.say("%7d %s" % (n, line.decode()))
    return 0

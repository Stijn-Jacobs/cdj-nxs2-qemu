# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the steps of a model's firmware install, all in this one process:

  python -m firmware.run [--temporary] --model <id> [--key <file>] <outdir> <update file>...

launcher/firmware.py starts it on the interpreter the steps need (the one with
the cryptography package for an encrypted update) and checks what it leaves in
<outdir>/extract/. Each step's own output goes to <outdir>/log/<step>.log; one
line per step says how it went. --temporary: <outdir> is removed afterwards,
so a failure does not point at its log.
"""

import contextlib
import importlib
import os
import shutil
import sys
import time
import traceback

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(EMU, "scripts", "firmware")


def sections(out, upd_files, mode):
    """extract/section<N>.bin, one per section: split out of the update's
    manifest, or (MODEL_SECTIONS files or whole) the update files as they are."""
    if mode == "manifest":
        tool("split_update")([upd_files[0], os.path.join(out, "extract")])
        return
    for i, src in enumerate(upd_files, 1):
        shutil.copyfile(src, os.path.join(out, "extract", "section%d.bin" % i))
        print("section%d.bin <- %s" % (i, os.path.basename(src)))


def tool(name):
    """The main(argv) of a tool in scripts/firmware/."""
    if TOOLS not in sys.path:
        sys.path.insert(0, TOOLS)
    return importlib.import_module(name).main


def call(fn, args):
    """Run one step; True when it finished without an error."""
    try:
        return not fn(args)
    except SystemExit as e:
        if e.code in (None, 0):
            return True
        print(e.code if isinstance(e.code, str) else "exit status %s" % e.code)
    except Exception:
        traceback.print_exc(file=sys.stdout)
    return False


def run(m, out, upd_files, key=None, temporary=False):
    """Every step of `m`'s install, in order, with <outdir> as the working
    directory. Returns False at the first step that fails."""
    from launcher import firmware
    from linux import prepare as linux_prepare

    os.chdir(out)
    print("steps:", flush=True)
    for name, how, args in firmware.plan(m, upd_files, key):
        t0 = time.time()
        log = os.path.join(out, "log", name + ".log")
        with open(log, "w", encoding="utf-8", errors="replace") as f:
            with contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
                if how == "sections":
                    ok = call(lambda a: sections(out, upd_files, m.sections), [])
                elif how == "linux":
                    ok = call(linux_prepare.main, [name] + args)
                else:
                    ok = call(tool(how[:-len(".py")]), args)
        if ok:
            print("  %-14s done (%d s)" % (name, time.time() - t0), flush=True)
            continue
        print("  %-14s FAILED%s" % (name, "" if temporary else " -- see " + log), flush=True)
        with open(log, encoding="utf-8", errors="replace") as f:
            sys.stderr.write("".join(f.readlines()[-20:]))
        return False
    return True


def main(argv):
    from launcher import model

    temporary = "--temporary" in argv
    argv = [a for a in argv if a != "--temporary"]
    model_id = key = None
    while argv[:1] in (["--model"], ["--key"]):
        if argv[0] == "--model":
            model_id = argv[1]
        else:
            key = argv[1]
        argv = argv[2:]
    if not model_id or len(argv) < 2:
        sys.stderr.write(__doc__[__doc__.index("  python"):])
        return 2
    return 0 if run(model.load(model_id), os.path.abspath(argv[0]), argv[1:], key, temporary) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

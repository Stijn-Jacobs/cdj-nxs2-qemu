# SPDX-License-Identifier: GPL-2.0-or-later
"""The stamp beside an installed DSP module (m.stamp) and the one comparison
setup and start share. The stamp names what the module was built from:

  generator  dsp_jitgen.py's GENERATOR_VERSION; the generated C changed meaning
  revision   its GENERATOR_REVISION; the generated C only got faster
  abi        C66X_JIT_ABI, the core structs the module is compiled against
  firmware   the sha256 of the player's main_unpacked.bin, the DSP program's source
             (the installed image's; the supported update's when none is installed)
  model      the player
  recipe     a mixer module's: the model's MODEL_MIXER_DSP_RECIPE, the number of
             its generator options; none is 0

The same stamp covers m.extra.so when the build installs a supplemental pass.

The core refuses a module of another ABI by itself and every compiled region
checks its code bytes, so a module of another firmware only loses speed. A
module of another generator version is the one that could compute wrongly, and
the core cannot tell. Start-up therefore loads none of the three kinds of
mismatch, nor a module with no stamp: it was built before stamps existed, so by
an older generator.

A module of an older revision is the same program, only slower: start-up loads
it and offers to build the faster one (see upgrade_due). So is a mixer module
of an older recipe: start-up loads it and says so, setup builds it again.

  python -m launcher dsp-stamp [--mixer | --dsp <name>] <folder>
                                           write the stamp of CDJ_MODEL's module
                                           (--mixer: of its mixer DSP's; --dsp:
                                           of the one that MODEL_DSPS row is)
"""

import collections
import os
import re
import sys

from . import firmware, host, mcu_chips, model
from .layout import Layout, program_command

STAMP = "m.stamp"
DECLINED = "m.declined"

Module = collections.namedtuple("Module", "path notice")


def paths(path):
    """The curated module followed by its optional, jointly stamped supplement."""
    if not path:
        return []
    extra = os.path.join(os.path.dirname(path), "m.extra.so")
    return [path] + ([extra] if os.path.isfile(extra) else [])


def _chain_sep():
    return ";" if host.is_windows() else ":"


def native_chain(path):
    return _chain_sep().join(host.native(p) for p in paths(path))


def chain_files(env):
    """The modules C66X_JIT names that exist, in load order."""
    return [p for p in env.get("C66X_JIT", "").split(_chain_sep()) if os.path.isfile(p)]


def _constant(path, pattern):
    with open(path, encoding="utf-8") as f:
        return re.search(pattern, f.read(), re.MULTILINE).group(1)


def _main_sha256(lay, m):
    if m.boots_images and "dsp" in dict(m.main_images):
        # A board given its images has the DSP's program in one of its own.
        name = dict(m.main_images)["dsp"]
        image = os.path.join(model.extract_dir(lay, m), name)
        return (firmware.sha256(image) if os.path.isfile(image) else
                next((sha for rel, sha in m.expected if rel.endswith("/" + name)), ""))
    installed = os.path.join(model.extract_dir(lay, m), "main_unpacked.bin")
    if os.path.isfile(installed):
        return firmware.sha256(installed)
    return firmware.stock_main_sha256(m)


def _generator(lay):
    return _constant(os.path.join(lay.emu, "hw", "dj", "c6x", "tools", "dsp_jitgen.py"), r"^GENERATOR_VERSION = (\d+)")


def auto_cache(lay):
    """Where the core keeps the modules it builds while a deck plays. It loads
    every one it finds there and cannot tell which generator built it, so each
    generator version has a folder of its own."""
    return os.path.join(lay.jit_cache, "auto-%s" % _generator(lay))


def current(lay, m, program=None):
    """What a module built now would be stamped with; `program` is the path of
    the DSP's program when it is not the model's MAIN."""
    c6x = os.path.join(lay.emu, "hw", "dj", "c6x")
    jitgen = os.path.join(c6x, "tools", "dsp_jitgen.py")
    return {"generator": _generator(lay),
            "revision": _constant(jitgen, r"^GENERATOR_REVISION = (\d+)"),
            "abi": _constant(os.path.join(c6x, "c66x_core_int.h"), r"^#define C66X_JIT_ABI (\d+)"),
            "firmware": firmware.sha256(program) if program else _main_sha256(lay, m),
            "model": m.id}


def write(folder, stamp):
    with open(os.path.join(folder, STAMP), "w", encoding="utf-8", newline="\n") as f:
        f.writelines("%s=%s\n" % kv for kv in stamp.items())


def _built(folder):
    """The stamp of the module in `folder`; None when it has none."""
    try:
        with open(os.path.join(folder, STAMP), encoding="utf-8") as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except OSError:
        return None


def differences(folder, stamp):
    """The stamp keys that differ between the module in `folder` and `stamp`,
    except the revision and the recipe, which only make a module slower; None
    when it has no stamp."""
    built = _built(folder)
    if built is None:
        return None
    return [k for k in stamp if k not in ("revision", "recipe") and built.get(k) != stamp[k]]


def _declined(folder):
    try:
        with open(os.path.join(folder, DECLINED), encoding="utf-8") as f:
            return int(f.read())
    except (OSError, ValueError):
        return 0


def upgrade_due(lay, m):
    """True when the installed module loads but is of an older generator
    revision (every module built before revisions existed is), and the user has
    not already declined this revision."""
    folder = os.path.join(lay.jit_cache, m.module_dir)
    stamp = current(lay, m)
    if not os.path.isfile(os.path.join(folder, "m.so")) or differences(folder, stamp) != []:
        return False
    built = _built(folder)
    return max(int(built.get("revision", 0)), _declined(folder)) < int(stamp["revision"])


def decline_upgrade(lay, m):
    """Remembers the current revision as declined, so start-up stops asking."""
    with open(os.path.join(lay.jit_cache, m.module_dir, DECLINED), "w", encoding="utf-8", newline="\n") as f:
        f.write(current(lay, m)["revision"] + "\n")


def _board_image(lay, m, row):
    """The file with the program of that MODEL_DSPS row's DSP: of its own, or
    for a - the board's image, which its chip loads the DSP from."""
    name = dict(m.main_images)["main"] if row.image == "-" else row.image
    return os.path.join(model.extract_dir(lay, m), name)


def mixer_image(lay, m):
    """The mixer DSP's program: the image of the MODEL_MCU row with a dsp=
    mark, which the DSP runs from, or of a mixer's MODEL_DSPS row with the
    players' lanes; "" when the model has none."""
    for row in m.dsps:
        if row.pcmin:
            return _board_image(lay, m, row)
    for row in m.mcus:
        if mcu_chips.mark(row, "dsp"):
            return os.path.join(model.extract_dir(lay, m), row.image.rsplit("/", 1)[-1])
    return ""


def mixer_current(lay, m):
    """What a mixer module built now would be stamped with: the stamp of the
    model's decks, but of the mixer DSP's program, which has to be installed,
    and with the number of the model's recipe."""
    return dict(current(lay, m, mixer_image(lay, m)), recipe=m.mixer_dsp_recipe)


def mixer_module(lay, m):
    """The mixer DSP module's path when it is installed and built from this
    code and this mixer program; else "" (the DSP then interprets)."""
    folder = os.path.join(lay.jit_cache, m.mixer_module_dir)
    path = os.path.join(folder, "m.so")
    if not m.mixer_dsp_gen_args or not os.path.isfile(path) or not os.path.isfile(mixer_image(lay, m)):
        return ""
    return path if differences(folder, mixer_current(lay, m)) == [] else ""


def mixer_outdated(path, m):
    """Whether the mixer module at `path` was built with an older recipe than the model's."""
    built = _built(os.path.dirname(path)) or {}
    return int(built.get("recipe", 0)) < int(m.mixer_dsp_recipe)


def mixer_lacks(lay, m):
    """Why mixer_module() finds none to load."""
    if not os.path.isfile(mixer_image(lay, m)):
        return "%s of the update is not installed" % os.path.basename(mixer_image(lay, m))
    if os.path.isfile(os.path.join(lay.jit_cache, m.mixer_module_dir, "m.so")):
        return "its module was built from other code or firmware"
    return "its module is not built"


def board_current(lay, m, row):
    """What a module of that MODEL_DSPS row's DSP built now would be stamped
    with; its program has to be installed."""
    return current(lay, m, _board_image(lay, m, row))


def board_module(lay, m, row):
    """The module of that MODEL_DSPS row's DSP, <module dir>-<row name>/m.so,
    when it is installed and built from this code and this program; else ""."""
    folder = os.path.join(lay.jit_cache, "%s-%s" % (m.module_dir, row.name))
    path = os.path.join(folder, "m.so")
    if not os.path.isfile(path) or not os.path.isfile(_board_image(lay, m, row)):
        return ""
    return path if differences(folder, board_current(lay, m, row)) == [] else ""


def build_command(lay, m):
    return (program_command() + " setup" if lay.packaged else "./setup.sh") + " --model %s" % m.id


def check(lay, m):
    """The model's installed module: its path when start-up may load it, and
    the banner lines to show, if any."""
    folder = os.path.join(lay.jit_cache, m.module_dir)
    path = os.path.join(folder, "m.so")
    build = "Rebuild it with %s (about 20-40 minutes)." % build_command(lay, m)
    if not os.path.isfile(path):
        return Module("", ("No DSP module for the %s yet: its DSP runs far below real time" % m.title,
                           "and the sound will gap. Build it once with %s" % build_command(lay, m),
                           "(about 20-40 minutes); mods do not affect it."))
    differ = differences(folder, current(lay, m))
    if differ is None:
        return Module("", ("The DSP module for the %s was built by an older generator and is not loaded;" % m.title,
                           "its DSP runs far below real time. " + build))
    if differ:
        return Module("", ("The DSP module for the %s was built from another %s and is not loaded;"
                           % (m.title, ", ".join(differ)), "its DSP runs far below real time. " + build))
    return Module(path, ())


def main(argv):
    lay, m = Layout(), model.load()
    stamp = current
    if argv[:1] == ["--mixer"]:
        stamp, argv = mixer_current, argv[1:]
    elif argv[:1] == ["--dsp"]:
        row = next((row for row in m.dsps if row.name in argv[1:2]), None)
        if not row:
            sys.stderr.write("%s has no DSP of that name (it has: %s)\n"
                             % (m.title, ", ".join(row.name for row in m.dsps) or "none"))
            return 2
        stamp, argv = lambda lay, m: board_current(lay, m, row), argv[2:]
    if len(argv) != 1 or not os.path.isdir(argv[0]):
        sys.stderr.write("usage: python -m launcher dsp-stamp [--mixer | --dsp <name>] <folder with the module>\n")
        return 2
    write(argv[0], stamp(lay, m))
    return 0

# SPDX-License-Identifier: GPL-2.0-or-later
"""From a fresh clone to a running, customised player, in one command, for
every player with a profile: asked, or named with --model.

  ./setup.sh                 walk through everything, asking as it goes
  ./setup.sh --dry-run       show every step and command, change nothing

Seven steps, each one safe to re-run and each one skipped when its result is
already there or the player does not need it:

  1 prerequisites   compilers, libraries and Python packages, with the exact
                    pacman / apt / brew command for whatever is missing
  2 build           what the player runs on (logs in logs/). An SH player:
                    QEMU 11.1.2 fetched and patched into its emulators, and
                    for the CDJ-2000NXS2 the DSP core library too. A Linux
                    player: QEMU for its virtual machine, the guest kernel and
                    the stand-in for the player's devices.
                    The packaged program brings them all prebuilt
  3 firmware        your own update file for the player, turned into the
                    images the emulator boots, each checked against a known
                    SHA-256. A Linux player's update is encrypted: it is
                    unpacked with the key file from your own player
  4 USB stick       a disk image made from a folder of your own music: either
                    a rekordbox USB export, or a plain folder of music files
                    that baken (github.com/M-Igashi/baken, MIT) analyses --
                    no rekordbox needed
  5 DSP module      for an SH player with a DSP profile: the DSP's hot code
                    compiled to a native module in ~/c14gen from two short
                    plays of your own firmware (15-40 min or more; asked, or
                    skipped with --skip-dsp). Built again when it was made from
                    other code. For an XDJ-XZ, XDJ-AZ or OPUS-QUAD the program of
                    its mixer; the other Linux players need none
  6 your setup      the CDJ-2000NXS2: one deck or two, Pro DJ Link, sound, a
                    MIDI controller. A Linux player: Pro DJ Link where it has
                    it, sound, a sound device for the headphones where the
                    player mixes itself, and a MIDI controller where one is
                    mapped for it. The other players ask nothing. Saved to
                    cdj.conf, which ./start.sh then uses
  7 mods            small on/off tweaks to how the player behaves, the ones
                    made for it (see mods/<mod>/mod.conf), all defaults in
                    one answer or one at a time, saved alongside your setup

A mixer has the first three steps and one of its own, the booth: which player
is on each channel, the master and headphones outputs and a MIDI controller.
./start.sh --booth then starts the mixer and its players.

options:
  --dry-run              print what would happen; run and write nothing
  -y, --yes              never ask: take the defaults and the options below
  --skip-build           leave step 2 out (a build tree you made yourself)
  --rebuild              run step 2 even when it is already built
  --skip-dsp             leave step 5 out (./start.sh says how to build the module later);
                         CDJ_BUILD_DSP=0 in the environment does the same
  --reconfigure          ask the step 6 and 7 questions again
  --model <id>           the player, one of players/ (cdj2000nxs2 by default);
                         asked when not given
  --firmware <file>      your update file for that player (re-installs the images);
                         C2KNXS2.UPD for the CDJ-2000NXS2
  --key <file>           with --firmware, for a player whose update is encrypted:
                         the key file from your own player, read while the update
                         is unpacked and not stored anywhere
  --any-firmware         with --firmware: install any update for that player, not just the
                         supported version (a modded file or another version); unsupported,
                         warns about what differs and may not boot
  --music <folder>       the rekordbox USB export to image (re-makes the stick)
  --tracks <folder>      a plain folder of music to image instead, analysed by baken
  --decks 1|2            --name <deck name>    (CDJ-2000NXS2)
  --djlink on|off        Pro DJ Link (CDJ-2000NXS2, DJM-900NXS2 and the
                         Linux players that have it)
  --audio on|off         sound
  --headphones off|<device>   the player's headphones output on a second sound device, by
                         name (the players that mix in their own software)
  --controller none|<profile>|learn            a MIDI controller (learn: CDJ-2000NXS2)
  --relay-port <port>    the controller relay's TCP port (CDJ-2000NXS2)
  --booth                only the booth: players on the channels of a mixer that is
                         set up
  --booth-mixer <id>     the booth's mixer, when more than one is set up
  --ch1 <id>|none        the player on that channel; also --ch2, --ch3 and --ch4
  --master default|<device>   the booth's master output, by the sound device's name;
                         --headphones and --controller are the mixer's there
  --build-dir <dir>      where the QEMU build trees go
  -h, --help

Nothing from Pioneer DJ / AlphaTheta is in this repository: the firmware file
and the music are yours, and they stay in extract/ on your machine.
"""

import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from . import baken, booth, chain, conf, deck, dsp_build, dsp_module, firmware, headphones, host, model, mods
from . import prerequisites, pythons, qemudata, vm, zig
from .console import Console, dropped_path, shown_log, stdin_is_tty
from .layout import Layout, commands, program_command, shown_path
from midi import profiles

USAGE = __doc__[__doc__.index("  ./setup.sh  "):__doc__.index("  -h, --help") + len("  -h, --help")] + "\n"

VALUE_OPTS = {"--model": ("model", "a player"), "--firmware": ("firmware", "a file"), "--key": ("key", "a file"),
              "--music": ("music", "a folder"),
              "--tracks": ("tracks", "a folder"),
              "--decks": ("decks", "1 or 2"), "--name": ("name", "a word"),
              "--djlink": ("djlink", "on or off"), "--audio": ("audio", "on or off"),
              "--headphones": ("headphones", "a sound device or off"),
              "--controller": ("controller", "a name"), "--relay-port": ("relay", "a number"),
              "--booth-mixer": ("booth_mixer", "a mixer"), "--master": ("master", "a sound device"),
              "--ch1": ("ch1", "a player or none"), "--ch2": ("ch2", "a player or none"),
              "--ch3": ("ch3", "a player or none"), "--ch4": ("ch4", "a player or none"),
              "--build-dir": ("build_dir", "a directory")}


ON_OFF = ("on", "1", "yes", "y", "off", "0", "no", "n")


class Options:
    def __init__(self):
        self.dry = self.yes = self.skip_build = self.rebuild = self.skip_dsp = self.reconfigure = False
        self.any_firmware = self.booth = False
        self.model = self.firmware = self.key = self.music = self.tracks = self.decks = self.name = self.djlink = ""
        self.audio = self.headphones = self.controller = self.relay = self.build_dir = ""
        self.booth_mixer = self.master = self.ch1 = self.ch2 = self.ch3 = self.ch4 = ""


def parse_args(argv):
    o = Options()
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry-run":
            o.dry = True
        elif a in ("-y", "--yes", "--non-interactive"):
            o.yes = True
        elif a == "--skip-build":
            o.skip_build = True
        elif a == "--rebuild":
            o.rebuild = True
        elif a == "--reconfigure":
            o.reconfigure = True
        elif a == "--skip-dsp":
            o.skip_dsp = True
        elif a == "--any-firmware":
            o.any_firmware = True
        elif a == "--booth":
            o.booth = True
        elif a in VALUE_OPTS:
            attr, what = VALUE_OPTS[a]
            if i + 1 >= len(argv) or not argv[i + 1]:
                sys.stderr.write("%s needs %s\n" % (a, what))
                raise SystemExit(2)
            if (attr in ("djlink", "audio") and argv[i + 1].lower() not in ON_OFF) or (
                    attr == "relay" and not argv[i + 1].isdigit()):
                sys.stderr.write("%s needs %s\n" % (a, what))
                raise SystemExit(2)
            setattr(o, attr, argv[i + 1])
            i += 1
        elif a in ("-h", "--help"):
            sys.stdout.write(commands(USAGE))
            raise SystemExit(0)
        else:
            sys.stderr.write(commands("unknown option: %s (see ./setup.sh --help)\n" % a))
            raise SystemExit(2)
        i += 1
    return o


def launcher_cmd(*args):
    """argv and environment that run this launcher as a child."""
    env = {k: v for k, v in os.environ.items() if k not in ("LAUNCHER_TTY_IN", "LAUNCHER_TTY_OUT")}
    return chain.launcher_argv() + list(args), chain.launcher_env(env)


def _mb(path):
    """du -sm: the folder's size in MB, rounded up."""
    total = 0
    for d, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return -(-total // (1 << 20))


STICK_MAX_MB = 2000  # FAT16's limit, as make_usb_image.py formats it
# The guest kernel's source (1.7 GB unpacked) and one arch's objects (1.6 GB),
# with room to spare.
KERNEL_BUILD_GB = 5


def stick_size_mb(folder):
    """(folder_mb, image_mb): the folder's size, and the size of a stick image
    that holds it with room to spare -- 15 % and 64 MB more, in whole 64 MB,
    at least 256 MB. make_test_stick.py sizes its image the same way."""
    mb = _mb(folder)
    return mb, max(256, (mb * 115 // 100 + 64 + 63) // 64 * 64)


def _onoff(v):
    return "1" if v.lower() in ("on", "1", "yes", "y") else "0"


def _yesno(v):
    return "on" if v == "1" else "off"


# How long a stopped player's programs may take to end.
STOP_WAIT_S = 20


class Setup:
    def __init__(self, o, start_after=True):
        self.o = o
        self.lay = Layout()
        self.con = Console(dry=o.dry, interactive=not o.yes and stdin_is_tty())
        self.platform = host.kind()
        self.ts = time.strftime("%Y%m%d-%H%M%S")
        self.start_after = start_after

    def run(self):
        con, lay, o = self.con, self.lay, self.o
        self.pkg = self._package_manager()
        self.cores = os.cpu_count() or 4
        self.wsl = self.platform == host.LINUX and _is_wsl()
        self.values = conf.load(lay.conf, warn=con.warn)
        c = dict({k: "" for k in conf.KEYS}, **self.values)
        if o.build_dir:
            c["QEMU_BUILD"] = ""
        # The build trees are a checkout's; the packaged program brings its QEMUs.
        if not lay.packaged:
            c["QEMU_BUILD"] = c["QEMU_BUILD"] or default_build(lay, o.build_dir)
            c["QEMU_EB_BUILD"] = c["QEMU_EB_BUILD"] or c["QEMU_BUILD"] + "-eb"
            self.jit_libdir = jit_libdir(os.environ)
            os.environ.update({"QEMU_BUILD": c["QEMU_BUILD"], "QEMU_EB_BUILD": c["QEMU_EB_BUILD"],
                               "C66X_JIT_LIBDIR": self.jit_libdir})
        self.c = c

        con._p("%sCDJ emulator setup%s" % (con.B, con.N))
        con.dim("the real firmware of a Pioneer DJ player or mixer, on emulated hardware")
        con.info("platform: %s%s, %s CPU threads%s" % (self.platform, " (WSL)" if self.wsl else "", self.cores,
                                                       ", packages via " + self.pkg if self.pkg else ""))
        con.info("this folder: %s" % host.posix(lay.emu if not lay.packaged else lay.data))
        if o.dry:
            con.warn("dry run: nothing is installed, built or written")
        if self.platform == host.UNKNOWN:
            con.die("only Windows (MSYS2), Linux and macOS are supported.")

        if o.booth:
            return self.booth_alone()
        self.choose_model()
        steps = self.steps()
        con.steps = len(steps)
        try:
            for step in steps:
                step()
        except SystemExit as e:
            if e.code and not o.dry:
                con.fail("the %s is not set up yet: ./setup.sh --model %s again, once that is fixed, finishes it"
                         % (self.model.title, self.model.id))
            raise
        return self.summary()

    def steps(self):
        """The player's steps. A mixer has no stick and no mods, and those are
        not counted either."""
        if not self.model.is_mixer:
            return [self.step_prerequisites, self.step_build, self.step_firmware, self.step_usb, self.step_dsp,
                    self.step_config, self.step_mods]
        dsp = [self.step_dsp] if self.model.builds_dsp_module or self.builds_mixer_module() else []
        return [self.step_prerequisites, self.step_build, self.step_firmware] + dsp + [self.step_booth]

    def choose_model(self):
        """The player this setup is for: --model, else asked (Enter keeps the
        one in cdj.conf, or the CDJ-2000NXS2). A run that cannot ask keeps it."""
        con, o, c = self.con, self.o, self.c
        # A mixer is offered once it is listed; a dry run shows it before.
        known = [m for m in model.machines() if m.listed or o.dry or not m.is_mixer]
        mixers = any(m.is_mixer for m in known)
        stored = c["CDJ_MODEL"] or model.DEFAULT
        wanted = o.model
        try:
            if not wanted:
                wanted = stored
                fresh = not os.path.isfile(self.lay.conf)
                if con.interactive and (fresh or o.reconfigure or con.ask_yn(
                        "player: %s. choose a different one?" % model.load(stored).title, "n")):
                    titles = {m.id: m.title for m in known}
                    wanted = con.choose("which player or mixer?" if mixers else "which player?", stored,
                                        groups=model.group_by_kind(known), labels=titles,
                                        aliases={t.lower(): m for m, t in titles.items()})
            self.model = model.load(wanted)
        except model.ModelError as e:
            con.die(str(e))
        if self.model.is_mixer:
            # ./start.sh alone still starts the player it did.
            self.configured = False
            con.info("mixer: %s (%d channels%s)" % (self.model.title, self.model.channels,
                                                   ", for the players of a booth" if self.model.has_audio else ""))
            if not self.model.has_audio:
                con.warn(self.model.silent_note)
            return
        c["CDJ_MODEL"] = self.model.id
        # Saved now: a later step that stops setup (no firmware for the new
        # player, say) would otherwise leave cdj.conf on the old one.
        if self.model.id != stored and not o.dry and os.path.isfile(self.lay.conf):
            conf.save(self.lay.conf, dict(self.values, CDJ_MODEL=self.model.id))
        # A rig's step 6 always saves a deck count, a Linux player's a
        # controller; a player chosen anew gets its own questions.
        self.configured = self.model.id == stored and os.path.isfile(self.lay.conf) and bool(
            c.get("CDJ_DECKS" if self.model.is_rig else "CDJ_CONTROLLER"))
        if self.model.is_linux:
            con.info("player: %s (a virtual machine; no deck setup%s)"
                     % (self.model.title, "" if self.builds_mixer_module() else ", no DSP module"))
        elif not self.model.is_rig:
            con.info("player: %s (one window; no deck setup%s)"
                     % (self.model.title, "" if self.model.has_dsp_module else ", no DSP code"))

    @property
    def fw_dir(self):
        return model.extract_dir(self.lay, self.model)

    def firmware_ready(self):
        return firmware.installed(self.fw_dir, self.model.id)

    def missing_parts(self):
        """The programs of the player's own chips (jog displays, mixer) that an
        installed firmware lacks: an older version did not unpack them, and the
        player starts without them."""
        if not self.firmware_ready():
            return []
        names = {image.rsplit("/", 1)[-1] for image in self.model.mcu_images}
        return sorted(n for n in names if not os.path.isfile(os.path.join(self.fw_dir, n)))

    def _package_manager(self):
        if self.platform == host.WINDOWS:
            return "pacman" if shutil.which("pacman") else ""
        if self.platform == host.MACOS:
            return "brew" if shutil.which("brew") else ""
        return next((p for p in ("apt-get", "dnf", "pacman", "zypper") if shutil.which(p)), "")

    def step_prerequisites(self):
        con, o = self.con, self.o
        con.step(1, "Prerequisites")
        if self.lay.packaged:
            con.good("the emulators, the compiler and Python come with this program")
            self.py = None
            self.py_tools = self.py_midi = self.py_any = sys.executable
            self.midi_fix = ""
            return
        if self.platform == host.WINDOWS:
            if not self.pkg:
                con.fail("this shell has no pacman, so it is not MSYS2 (Git Bash, perhaps).")
                con.info("Install MSYS2 from https://www.msys2.org, open %sMSYS2 MINGW64%s from" % (con.B, con.N))
                con.info("the Start menu, and run ./setup.sh from there.")
                if not o.dry:
                    raise SystemExit(1)
            elif os.environ.get("MSYSTEM") != "MINGW64":
                con.fail("this is the MSYS2 %s shell; the emulator is built in %sMSYS2 MINGW64%s."
                         % (os.environ.get("MSYSTEM", "?"), con.B, con.N))
                if not o.dry:
                    raise SystemExit(1)
        if self.platform == host.MACOS:
            if not self.pkg:
                con.fail("no Homebrew: the build's libraries and tools come from it.")
                con.info("Install it from https://brew.sh, then run ./setup.sh again.")
                if not o.dry:
                    raise SystemExit(1)
            # /usr/bin/gcc is a stub until the Command Line Tools are installed.
            if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
                con.fail("no Xcode Command Line Tools (the C compiler, make, git).")
                con.info("install them:  %sxcode-select --install%s   and run ./setup.sh again" % (con.B, con.N))
                if not o.dry:
                    raise SystemExit(1)

        missing = prerequisites.missing_prerequisites(self.platform,
                                                      [self.model.guest_arch] if "linux" in self.model.build else ())
        if not missing:
            con.good("build tools and libraries")
        else:
            con.fail("missing: %s" % " ".join(missing))
            pk = " ".join(prerequisites.packages_for(self.platform, missing)) + " "
            if self.platform == host.WINDOWS:
                con.info("install them:")
                for command in prerequisites.msys2_commands(missing):
                    con.info("  %s%s%s" % (con.B, command, con.N))
            elif self.platform == host.MACOS:
                con.info("install them:  %sbrew install %s%s" % (con.B, pk, con.N))
            elif self.pkg == "apt-get":
                con.info("install them:  %ssudo apt-get install -y %s%s" % (con.B, pk, con.N))
            else:
                con.info("install the equivalents of: %s(Debian package names)" % pk)
            if not o.skip_build and not o.dry:
                con.die("install the packages above, then run ./setup.sh again.")
        if "linux" in self.model.build:
            zig.ensure(con, self.lay)

        c = self.c
        self.py = pythons.Pythons(self.lay.emu, c["CDJ_MIDI_PYTHON"], c["CDJ_TOOLS_PYTHON"])
        self.py_any = self.py.first_with()
        if not self.py_any:
            con.die("no working Python 3 found (see above for the package).")
        if self.platform == host.WINDOWS:
            if self.py.windows_pythons:
                con.info("Windows Python: %s" % host.posix(self.py.windows_pythons[0]))
            else:
                con.info("no Windows Python found (python.org or the Microsoft Store)")
        win_hint = "install Python 3 for Windows (python.org, or the Microsoft Store), then run:"

        self.py_tools = ""
        if not self.model.is_mixer:
            self.check_stick_python(win_hint)
        self.check_midi_python(win_hint)
        self.check_room()

    def check_stick_python(self, win_hint):
        """The Python that makes the USB image, and what it reads of the music."""
        con, o = self.con, self.o
        self.py_tools = self.py.first_with("pyfatfs")
        if self.py_tools:
            con.good("Python for the USB image builder: %s (pyfatfs)" % host.posix(self.py_tools))
        else:
            con.warn("no Python with pyfatfs yet -- step 4 (the USB image) needs it")
            fix = self.py.pip_fix("-r requirements.txt")
            if not fix:
                con.info(win_hint)
                con.info("  %spy -3 -m pip install -r requirements.txt%s   and ./setup.sh again" % (con.B, con.N))
            else:
                con.info("fix:  %s%s%s" % (con.B, fix, con.N))
                if o.dry:
                    con.would(fix)
                elif con.ask_yn("run that now?", "y"):
                    if _run_fix(fix, self.lay.emu):
                        venv = self.py.prefer_venv()
                        self.py_tools = self.py.first_with("pyfatfs") or venv
                        if self.py_tools:
                            con.good("installed")

        # A Python set up before mutagen or pygame-ce joined requirements.txt
        # has pyfatfs, so the offer above never ran for it: make the same
        # offer here. The module is what `import` names, the package pip's.
        needs = {"mutagen": "a folder-of-music USB step",
                 "pygame": "the virtual deck app (--app)"}
        if self.model.key == "byok":
            needs["cryptography"] = "unpacking the %s's encrypted update" % self.model.title
        missing = [m for m in needs if self.py_tools and not pythons.has(self.py_tools, m)]
        if missing:
            fix = self.py.pip_fix("-r requirements.txt")
            if fix:
                for m in missing:
                    con.warn("no %s in %s -- %s needs it" % (m, host.posix(self.py_tools), needs[m]))
                con.info("fix:  %s%s%s" % (con.B, fix, con.N))
                if o.dry:
                    con.would(fix)
                elif con.ask_yn("run that now?", "y") and _run_fix(fix, self.lay.emu):
                    # The fix installs into .venv, which may not be py_tools.
                    self.py.prefer_venv()
                    self.py_tools = self.py.first_with("pyfatfs", *missing) or self.py_tools
        if self.py_tools and pythons.has(self.py_tools, "mutagen"):
            con.good("mutagen, for a folder-of-music USB step (tags, and BPM tags when present)")
        else:
            con.dim("no mutagen yet: same fix as above (-r requirements.txt) -- until then, a")
            con.dim("folder-of-music USB step reads no tags at all")
        # macOS decodes music itself, with afconvert.
        if self.py_tools and pythons.finds(self.py_tools, "numpy") and (
                self.platform == host.MACOS or shutil.which("ffmpeg") or pythons.finds(self.py_tools, "pygame")):
            con.good("can estimate a missing BPM (AAC/M4A and ALAC need ffmpeg, except on macOS)")
        else:
            con.dim("no numpy, or neither ffmpeg nor pygame-ce: a track with no BPM tag loads without a beat grid")

    def check_midi_python(self, win_hint):
        con = self.con
        self.py_midi = self.py.midi()
        midi_fix = self.py.pip_fix("mido python-rtmidi") or "py -3 -m pip install mido python-rtmidi"
        self.midi_fix = midi_fix
        if self.py_midi:
            con.good("Python for a MIDI controller: %s (mido, python-rtmidi)" % host.posix(self.py_midi))
        else:
            trouble = next(filter(None, (pythons.midi_trouble(pythons.argv_of(p)) for p in self.py.windows_pythons)), "")
            if trouble:
                self.midi_fix = trouble
                con.warn(trouble)
            else:
                con.dim("no Python with mido + python-rtmidi: fine unless you want a MIDI controller")
                if self.platform == host.WINDOWS and not self.py.windows_pythons:
                    con.dim(win_hint)
                con.dim("for one:  %s" % midi_fix)

        if self.model.is_rig:
            if pythons.has("python3", "PIL"):
                con.good("Pillow for the playhead scorer (python3)")
            else:
                fix = {host.WINDOWS: prerequisites.MSYS2_PACKAGES + " python-pillow",
                       # The scorer runs on python3 itself, not .venv; Homebrew's
                       # refuses a plain --user install (PEP 668).
                       host.MACOS: "python3 -m pip install --user --break-system-packages Pillow"}.get(
                    self.platform, "sudo apt-get install -y python3-pil" if self.pkg == "apt-get"
                    else "python3 -m pip install --user Pillow")
                con.dim("no Pillow for python3: the rig runs, only its end-of-run playhead score fails (%s)" % fix)

    def check_room(self):
        con = self.con
        # The build trees and the DSP code cache take about 3 GB.
        where = os.path.dirname(host.native(self.c["QEMU_BUILD"]))
        try:
            free_mb = shutil.disk_usage(where).free // (1 << 20)
        except OSError:
            free_mb = None
        if free_mb is not None and free_mb < 4000:
            con.warn("only %d MB free where the build goes (%s); it needs ~3 GB" % (free_mb, where))
        if self.cores < 4:
            con.warn("%d CPU threads: one deck may not keep up with real time" % self.cores)

    def env(self):
        """The environment with this setup's build trees, as start gets them from cdj.conf."""
        return dict(os.environ, **{k: v for k, v in self.c.items() if v})

    def outputs(self):
        return outputs(self.lay, self.model, self.env())

    def binaries(self):
        return binaries(self.lay, self.model, self.env())

    def check_kernel_space(self, build):
        """Stops setup before the guest kernel build when the disk it goes on
        cannot hold it: its source and objects take KERNEL_BUILD_GB, less what
        an earlier run left there (on macOS a sparse disk image, which grows on
        the same disk)."""
        where = host.native(build)
        while not os.path.isdir(where) and os.path.dirname(where) != where:
            where = os.path.dirname(where)
        try:
            free_gb = shutil.disk_usage(where).free / (1 << 30)
        except OSError:
            return
        need_gb = KERNEL_BUILD_GB - _mb(host.native(build)) / 1024
        if free_gb < need_gb:
            self.con.die("the guest kernel's build needs about %.0f GB more free in %s, and that disk has %.1f GB.\n"
                         "      Free some space there, or build elsewhere: ./setup.sh --build-dir <a folder on a disk "
                         "with room>" % (need_gb, build, free_gb))

    def repair_keymaps(self):
        """The display-board QEMU needs its keymaps before its VNC server starts,
        and the deck's screen is that VNC server; so does a Linux player's QEMU
        when --app puts its screen on VNC. A development build leaves the
        keymaps in qemu-bundle/ as links into a source tree that was never
        installed, so the links dangle and QEMU refuses to start: the deck then
        waits for a screen that never comes. Copy real files in their place."""
        con = self.con
        main, gui, _ = self.binaries()
        exe, tree = (main, vm.build_tree(self.c)) if self.model.is_linux else (gui, self.c["QEMU_EB_BUILD"])
        if not exe or not os.path.exists(exe):
            return
        if getattr(self.o, "dry", False):
            con.dim("keymaps: would be copied beside %s" % os.path.basename(exe))
            return
        try:
            written = qemudata.ensure_keymaps(exe, tree, source_tree=os.path.join(self.lay.root, "qemu-src"))
        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            con.fail("keymaps: %s" % exc)
            return
        con.dim("keymaps: %d copied beside %s" % (len(written), os.path.basename(exe)))

    def build_phases(self):
        """The player's build.sh phases, with that of the QEMU its mixer's MCU
        runs in unless CDJ_MIXER_DSP=0 leaves the mixer to the stand-in."""
        env = dict(os.environ, CDJ_MIXER_DSP=os.environ.get("CDJ_MIXER_DSP") or "1")
        chips = [row.chip for row in vm.wanted_mcus(self.model, env)]
        return self.model.build + sorted({chip.qemu[3] for chip in chips if chip.qemu})

    def step_build(self):
        con, o, lay = self.con, self.o, self.lay
        con.step(2, "Build the emulators")
        main, _, _ = self.binaries()
        if lay.packaged:
            con.good("prebuilt: %s" % os.path.dirname(main))
            return
        needed = self.build_phases()
        trees = [self.c[knob] for phase, knob in (("main", "QEMU_BUILD"), ("display", "QEMU_EB_BUILD"))
                 if phase in needed]
        if "vm" in needed:
            trees.append(host.posix(vm.build_tree(self.c)))
        if "m68k" in needed:
            trees.append(host.posix(os.path.dirname(self.outputs()["m68k"])))
        if trees:
            con.info("build trees: %s" % ", ".join(trees))
        if o.skip_build:
            con.dim("skipped (--skip-build)")
            self.repair_keymaps()
            return
        bash = host.find_bash() or "bash"
        out = self.outputs()
        qemu = os.path.basename(out.get("vm", "")).split(".")[0]
        user = "the mixer's emulator" if self.model.is_mixer else "the virtual machine the player runs in"
        phases = (
            (1, "source", os.path.join(lay.root, "qemu-src", "hw", "sh4"),
             "needs git and network access to gitlab.com; delete a half-cloned qemu-src/ and retry",
             "QEMU 11.1.2 source (a shallow git clone, ~100 MB)"),
            (2, "patches", "",
             "a patch that does not apply means qemu-src/ is not a clean v11.1.2: delete it and re-run",
             "this project's patches to QEMU"),
            (3, "main", out["main"],
             "a missing library shows as a meson 'Dependency ... not found' above; step 1 lists the package",
             "the MAIN emulator (SH-4 + the player boards; the long one, 10-40 min)"),
            (4, "display", out["display"],
             "same toolchain as 2.3; if that worked, look for a disk-full or gtk3 error above",
             "the SH-2A emulator (the display board, and an SH-2A MAIN)"),
            (5, "dsp", out["dsp"], "the DSP library needs only gcc and make",
             "the DSP core library for the run-time JIT"),
            (6, "vm", out.get("vm"),
             "a missing library shows as a meson 'Dependency ... not found' above; step 1 lists the package",
             "%s (%s; 10-30 min)" % (user, qemu)),
            (7, "linux", out.get("linux"),
             prerequisites.kernel_phase_hint(self.platform, self.model.guest_arch),
             "the guest kernel and the stand-in for the player's devices (10-30 min)"),
            (8, "m68k", out.get("m68k"),
             "a missing library shows as a meson 'Dependency ... not found' above; step 1 lists the package",
             "the ColdFire emulator (qemu-system-m68k with the CDJ-400 board; 5-20 min)"),
            (9, "runner", out.get("runner"), "it needs only gcc and make", "the runner of the mixer's DSP programs"),
        )
        needs_source = bool({"main", "display", "vm", "m68k"} & set(needed))

        def built(name, artifact):
            # The linux phase makes two files; the kernel is the long one.
            # After a pull that changed their sources it rebuilds what changed.
            if name == "linux":
                stale = vm.stale_guest(lay, self.model.guest_arch)
                if stale:
                    con.dim("changed since it was built: %s" % ", ".join(os.path.basename(p) for p in stale))
                    return False
            also = [vm.standin(lay, self.model.guest_arch)] if name == "linux" else []
            return artifact and all(os.path.exists(p) for p in [artifact] + also)

        for n, name, artifact, hint, label in phases:
            if (name in ("main", "display", "dsp", "vm", "linux", "m68k", "runner") and name not in needed) or (
                    name in ("source", "patches") and not needs_source):
                continue
            if built(name, artifact) and not o.rebuild:
                con.good("%s  %s(already built: %s)%s" % (label, con.D, artifact, con.N))
                continue
            con._p("  %s2.%d%s %s" % (con.B, n, con.N, label))
            log = os.path.join(lay.logs, "build-%s-%d-%s.log" % (self.ts, n, name))
            env = dict(os.environ, JOBS=str(self.cores), GUEST_ARCH=self.model.guest_arch,
                       LINUX_BUILD=linux_build(o.build_dir))
            if name == "linux" and not o.dry:
                self.check_kernel_space(env["LINUX_BUILD"])
            if not con.run_phase(label, log, hint, [bash, host.posix(os.path.join(lay.emu, "build.sh")), name],
                                 rel=lay.emu, env=env):
                con.die("the build stopped at phase 2.%d" % n)
        self.repair_keymaps()

    def step_firmware(self):
        con, o, lay, m = self.con, self.o, self.lay, self.model
        con.step(3, "Firmware (your own update file)")
        shown = shown_path(lay, self.fw_dir)
        parts = self.missing_parts()
        if parts and not o.firmware:
            con.warn("the firmware in %s/ was unpacked by an older version, without %s." % (shown, " and ".join(parts)))
            con.warn("The %s's own mixer and the displays in its jog wheels need that." % m.title)
            again = "%s --firmware <your %s>%s" % (dsp_module.build_command(lay, m), m.upd[0],
                                                   " --key <your key file>" if m.key == "byok" else "")
            if o.dry or not con.interactive or not con.ask_yn("unpack your update file again now?", "y") \
                    or not con.interactive:
                con.info("%s unpacks it; until then the player starts without them" % again)
                return
        if self.firmware_ready() and not parts and not o.firmware:
            con.good("firmware images in %s/ (checked when they were installed)" % shown)
            return
        if not m.fw_steps:
            con.die("the %s has no firmware to install: only its face is drawn" % m.title)
        names = " ".join(m.upd)
        con.info("The emulator boots the %s's own firmware, and this repository" % m.title)
        con.info("contains none of it. You need Pioneer DJ's public update file for the")
        con.info("%s, %sversion %s%s (%s), from their support site." % (
            m.title, con.B, m.fw_version, con.N, names))
        if len(m.upd) > 1:
            con.info("It is %d files; name any one of them, the others must lie beside it." % len(m.upd))
        upd = o.firmware
        while not upd or not os.path.isfile(upd):
            if not con.interactive:
                if o.dry:
                    con.would("scripts/firmware/prepare_firmware.sh --model %s --install <your %s>" % (m.id, names))
                    return
                con.die("no firmware: pass --firmware /path/to/%s" % m.upd[0])
            if upd:
                con.warn("no such file: %s" % upd)
            upd = dropped_path(con.ask("path to %s (drag the file here):" % m.upd[0], ""),
                               self.platform == host.WINDOWS)
        key = o.key
        if m.key == "byok":
            con.info("The update is encrypted. It opens with the key file from your own %s;" % m.title)
            con.info("the key is read while the update is unpacked, and not copied or stored.")
            while not key or not os.path.isfile(key):
                if not con.interactive:
                    if o.dry:
                        con.would("scripts/firmware/prepare_firmware.sh --model %s --install --key <your key file> %s"
                                  % (m.id, upd))
                        return
                    con.die("no key: pass --key /path/to/your %s key file" % m.title)
                if key:
                    con.warn("no such file: %s" % key)
                key = dropped_path(con.ask("path to your %s key file (drag the file here):" % m.title, ""),
                                   self.platform == host.WINDOWS)
        force = any(os.path.exists(os.path.join(self.fw_dir, f)) for f in m.images)
        label = "unpacking and verifying %s" % os.path.basename(upd)
        log = os.path.join(lay.logs, "firmware.log")
        argv, env = launcher_cmd("firmware", "--model", m.id, "--install", *(["--force"] if force else []),
                                 *(["--any-firmware"] if o.any_firmware else []),
                                 *(["--key", key] if m.key == "byok" else []), upd)
        hint = ("the log says what could not be unpacked" if o.any_firmware else
                "only the v%s update (sha256 %s...) is supported; the log says which image differed; "
                "--any-firmware installs another one anyway" % (m.fw_version, m.upd_sha256[0][:8]))
        if m.key == "byok" and self.py:
            # The decryption needs cryptography, which the launcher's own Python may lack.
            crypto_py = self.py.first_with("cryptography")
            if not crypto_py and not o.dry:
                con.die("no Python with the cryptography package (see step 1): %s" % self.py.pip_fix("cryptography"))
            env["PYTHON"] = crypto_py or ""
        if not con.run_phase(label, log, hint, argv, rel=lay.emu, env=env):
            con.die("the firmware was not installed; nothing in %s/ changed" % shown)
        if self.firmware_ready() and not o.dry:
            con.good("%d images installed in %s/" % (len(m.images), shown))
            differ = firmware.differing_images(self.fw_dir, m)
            if differ:
                con.warn("unsupported firmware: %s not the v%s images" % (" ".join(differ), m.fw_version))

    def make_image(self, folder, expect_pioneer=True):
        con, lay = self.con, self.lay
        if expect_pioneer and not os.path.isdir(os.path.join(folder, "PIONEER")):
            con.warn("no PIONEER/ folder in %s: the deck browses rekordbox's database, so\n"
                     "      loose files will not show up. Export a playlist to a folder with rekordbox (Export\n"
                     "      mode, 'USB') and use that folder." % folder)
        mb, size = stick_size_mb(folder)
        if size > STICK_MAX_MB:
            con.fail("%s holds %d MB; the stick image is FAT16, at most 2 GB. Export fewer tracks." % (folder, mb))
            return False
        py = self.py_tools
        if not py:
            if not self.o.dry:
                con.fail("no Python with pyfatfs (see step 1)")
                return False
            py = "<a python with pyfatfs>"
        con.info("%d MB of music -> a %d MB FAT16 image (copied fresh for every run)" % (mb, size))
        argv = (pythons.argv_of(py) if py != sys.executable else host.python_argv()) + host.module(
            "scripts.media.make_usb_image") + [folder, lay.usb_image, str(size)]
        return con.run_phase("USB image from %s" % os.path.basename(folder.rstrip("/\\")),
                             os.path.join(lay.logs, "usb-image.log"),
                             "pyfatfs failing on import is usually setuptools>=81: pip install 'setuptools<81'",
                             argv, rel=lay.emu)

    def make_image_from_tracks(self, tracks):
        """Read tags (and estimate a missing BPM) with collection_xml.py, hand
        the result to baken's `expressport --generate-analysis` (no rekordbox
        needed), and image what it writes."""
        con, o, lay = self.con, self.o, self.lay
        baken_bin = baken.ensure(con, lay, o)
        if not baken_bin:
            if o.dry:
                baken_bin = "<baken>"
            else:
                con.warn("no baken: imaging %s as plain files instead -- the deck will still browse" % tracks)
                con.warn("and play them (a real NXS2 falls back to a plain folder browse when a stick")
                con.warn("has no rekordbox database at all), just with no waveform, beat grid or BPM")
                return self.make_image(tracks, expect_pioneer=False)
        py = self.py_tools
        if not py:
            if not o.dry:
                con.fail("no Python with pyfatfs (see step 1)")
                return False
            py = "<a python with pyfatfs>"
        shown = shown_path(lay, lay.usb_image)
        stage = tempfile.mkdtemp(prefix="cdj-baken-")
        try:
            xml_path = os.path.join(stage, "collection.xml")
            argv = (pythons.argv_of(py) if py != sys.executable else host.python_argv()) + host.module(
                "scripts.media.collection_xml") + [tracks, xml_path]
            log = os.path.join(lay.logs, "collection-xml.log")
            if not con.run_phase("reading tags and estimating any missing BPM", log,
                                 "no audio files in that folder, or no mutagen -- the log says which",
                                 argv, rel=lay.emu):
                return False
            if not o.dry:
                for line in host.read_text(log).splitlines():
                    if line.startswith("note: "):
                        con.warn(line[len("note: "):])
            device = os.path.join(stage, "device")
            os.makedirs(device, exist_ok=True)
            argv = baken.expressport_argv(baken_bin, xml_path, device)
            if not con.run_phase("baken: writing the device export from %s"
                                 % os.path.basename(tracks.rstrip("/\\")),
                                 os.path.join(lay.logs, "baken-expressport.log"),
                                 "baken's own log above says which track failed and why", argv, rel=lay.emu):
                return False
            if o.dry:
                con.would("python3 -m scripts.media.make_usb_image %s %s" % (device, shown))
                return True
            return self.make_image(device)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _choose_usb_source(self):
        con = self.con
        con.info("Two ways to fill the stick: a folder already exported by rekordbox, or a")
        con.info("plain folder of your own music (mp3, FLAC, AAC/M4A, WAV, AIFF, ALAC), which")
        con.info("baken (github.com/M-Igashi/baken, MIT) analyses instead -- no rekordbox")
        con.info("needed. Nothing is uploaded anywhere.")
        which = con.choose("rekordbox export, or a folder of music?", "rekordbox", "rekordbox", "folder")
        prompt = "folder of music:" if which == "folder" else "folder of your rekordbox USB export:"
        path = dropped_path(con.ask(prompt, ""), self.platform == host.WINDOWS)
        return (None, path) if which == "folder" else (path, None)

    def step_usb(self):
        con, o, lay = self.con, self.o, self.lay
        con.step(4, "USB stick (your own music)")
        shown = shown_path(lay, lay.usb_image)
        if o.music and o.tracks:
            con.die("--music and --tracks name two different sources; pass only one")
        music, tracks = o.music, o.tracks

        if os.path.isfile(lay.usb_image) and not music and not tracks:
            con.good("USB image: %s (%d MB)" % (shown, -(-os.path.getsize(lay.usb_image) // (1 << 20))))
            if not (con.interactive and con.ask_yn("make a new one from another folder?", "n")):
                return
            music, tracks = self._choose_usb_source()

        if not music and not tracks:
            if not con.interactive:
                if o.dry:
                    con.would("python3 -m scripts.media.make_usb_image <your rekordbox export> %s" % shown)
                    con.would("python3 -m scripts.media.collection_xml <a folder of music> collection.xml, baken expressport "
                              "--generate-analysis, then make_usb_image %s" % shown)
                    return
                con.die("no USB image: pass --music <a rekordbox export folder>, or --tracks <a folder of music>")
            music, tracks = self._choose_usb_source()

        if not o.dry:
            os.makedirs(lay.extract, exist_ok=True)
        if tracks:
            while not os.path.isdir(tracks):
                if not con.interactive:
                    con.die("no such folder: %s" % tracks)
                con.warn("no such folder: %s" % tracks)
                tracks = dropped_path(con.ask("folder of music:", ""), self.platform == host.WINDOWS)
            if not self.make_image_from_tracks(tracks):
                con.die("no USB image was made")
            return

        while not music or not os.path.isdir(music):
            if not con.interactive:
                con.die("no USB image: pass --music /path/to/your/rekordbox/export")
            con.info("Point me at a folder with your own music exported by rekordbox (the")
            con.info("folder that holds PIONEER/ and the tracks). Nothing is uploaded anywhere.")
            if music:
                con.warn("no such folder: %s" % music)
            music = dropped_path(con.ask("music folder:", ""), self.platform == host.WINDOWS)
        if not self.make_image(music):
            con.die("no USB image was made")

    def deck_ready(self):
        dsp = self.binaries()[2]
        return not gaps(self.lay, self.model, self.env()) and (not dsp or os.path.exists(dsp))

    def step_dsp(self):
        con, o, lay, m = self.con, self.o, self.lay, self.model
        con.step(4 if self.model.is_mixer else 5, "DSP module")
        mixer = self.builds_mixer_module()
        if not mixer and not m.builds_dsp_module:
            con.dim("not needed for the %s: %s" % (m.title, "its sound comes from the player's own Linux"
                                                   if m.is_linux else "its DSP is not emulated"))
            return
        if not m.is_rig and firmware.differing_images(self.fw_dir, m):
            con.dim("not built for unsupported firmware: the generator needs the DSP idle loop of the supported update")
            return
        shown = "~/c14gen" if not lay.packaged else lay.jit_cache
        folder = self._module_folder()
        module = dsp_module.mixer_module(lay, m) if mixer else dsp_module.check(lay, m).path
        outdated = mixer and module and dsp_module.mixer_outdated(module, m)
        if module and not outdated:
            con.good("DSP module: %s/%s/m.so (built from this code)" % (shown, folder))
            return
        stands_in = mixer and not m.is_mixer    # an all-in-one player has a simple mix as well
        con.info("The %s's %sDSP program runs through a native module generated from your" % (m.title, "mixer's " if mixer else ""))
        con.info("own firmware and installed in %s/%s. Without it %s." % (
            shown, folder, "the emulator mixes in its place" if stands_in else "the sound gaps"))
        if outdated:
            con.warn("the installed module works, but was built with an older recipe; a new one runs faster")
        elif os.path.isfile(os.path.join(lay.jit_cache, folder, "m.so")):
            con.warn("the installed module was not built from this code, so it is built again")
        build = dsp_module.build_command(lay, m)
        if o.skip_dsp or os.environ.get("CDJ_BUILD_DSP") == "0":
            con.dim("skipped (%s): %s builds it later" % ("--skip-dsp" if o.skip_dsp else "CDJ_BUILD_DSP=0", build))
        elif not o.dry and not self.deck_ready():
            con.warn("the DSP module needs the emulators, the firmware and the USB stick first;")
            con.warn("run %s once they are there" % build)
        else:
            lacks = [] if o.dry else self._module_lacks()
            if lacks:
                con.warn("no DSP module, it cannot be built here: %s" % "; ".join(lacks))
                return
            jobs = dsp_build.wanted_jobs(os.environ, host.free_memory_mb())
            minutes = dsp_build.build_minutes(jobs)
            con.info("Building it takes about %d to %d minutes on this PC and ~2 GB of free disk. The %s"
                     % (minutes, minutes + 10, m.title))
            con.info("%s before it is built%s; Ctrl-C stops the build," % (
                "plays" if stands_in else "starts", ", with the simple mix" if stands_in else ", but its sound gaps"))
            con.info("and %s does it later or goes on with it." % build)
            if not con.ask_yn("build it now?", "y"):
                con.dim("skipped; %s builds it later" % build)
            elif o.dry or self._players_stopped(build):
                self._build_module()

    def _players_stopped(self, build):
        """Whether no player runs that would starve the build's own play; one
        that does is stopped here when the user agrees."""
        con = self.con
        if not chain.running_qemus():
            return True
        con.warn("a player is still running, and the build needs the computer to itself.")
        if con.interactive and con.ask_yn("stop it now?", "y") and con.interactive:
            from . import start
            start.stop(self.lay)
            # A Linux player's launcher ends the programs of its chips after it.
            deadline = time.time() + STOP_WAIT_S
            while chain.running_qemus():
                if time.time() > deadline:
                    break
                time.sleep(0.5)
            else:
                return True
            con.warn("an emulator still runs that this did not start, end it first: "
                     + ", ".join("%s (process %d)" % (name, pid) for pid, name in chain.running_qemus().items()))
        con.warn("no DSP module yet: close the player, then %s builds it" % build)
        return False

    def builds_mixer_module(self):
        """Whether the model's DSP is that of its mixer, and is to run."""
        return bool(self.model.mixer_dsp_gen_args) and os.environ.get("CDJ_MIXER_DSP") != "0"

    def _module_folder(self):
        return self.model.mixer_module_dir if self.builds_mixer_module() else self.model.module_dir

    def _module_build(self):
        """The command that builds the model's module, and its environment."""
        return (chain.launcher_argv() + ["run", "dsp_build"] + (["--mixer"] if self.builds_mixer_module() else []),
                chain.launcher_env(dict(os.environ, CDJ_MODEL=self.model.id)))

    def _module_lacks(self):
        """Why this PC cannot build the module, one line each."""
        cmd, env = self._module_build()
        r = subprocess.run(cmd + ["--preflight"], capture_output=True, text=True, errors="replace", env=env)
        return (r.stdout + r.stderr).strip().splitlines() if r.returncode != 0 else []

    def _build_module(self):
        con, o, lay, m = self.con, self.o, self.lay, self.model
        cmd, env = self._module_build()
        dest = os.path.join(lay.jit_cache, self._module_folder())
        log = os.path.join(lay.logs, "dsp-module-%s.log" % self.ts)
        if o.dry:
            con.would("%s > %s, which runs:" % (" ".join(cmd), shown_log(log, lay.emu)))
            r = subprocess.run(cmd + ["--dry-run"], capture_output=True, text=True, env=env)
            for line in (r.stdout + r.stderr).splitlines():
                con._p("      " + line)
            return
        later = dsp_module.build_command(lay, m)
        try:
            ok = con.run_phase("DSP module: profile, generate, profile-guided build", log,
                               "the player's own log is %s; %s tries again"
                               % (os.path.join(lay.logs, m.id + "-*.log") if self.builds_mixer_module() else
                                  os.path.join(lay.tmp, "bridge-main-prof1.log"), later),
                               cmd, rel=lay.emu, env=env)
        except KeyboardInterrupt:
            # Ctrl-C reached the headless deck too, which stopped in order.
            con._p("")
            con.warn("stopped; setup goes on without the module, %s goes on with the build" % later)
            return
        if not ok:
            con.warn("setup goes on without the module, %s builds it" % later)
        else:
            con.good("installed %s/m.so: it loads from now on"
                     % (host.posix(dest) if lay.packaged else "~/c14gen/" + self._module_folder()))

    def step_config(self):
        con, o, c, lay = self.con, self.o, self.c, self.lay
        con.step(6, "Your setup")
        if not self.model.is_rig and not self.model.is_linux and not self.model.supports("midi"):
            con.dim("nothing to ask: the %s starts as one window with your stick" % self.model.title)
            self.ask5 = self._conf_differs()
            return
        asked = bool(o.decks or o.name or o.djlink or o.audio or o.headphones or o.controller or o.relay)
        if self.configured and not o.reconfigure and not asked:
            con.good("keeping your setup in cdj.conf (./setup.sh --reconfigure to change it)")
            self.ask5 = self._conf_differs()
        else:
            self.ask5 = True
        if self.ask5:
            if self.model.is_rig:
                self._questions()
            elif self.model.is_linux:
                self._linux_questions()
            else:
                self._ask_controller([p for p in self._profiles() if profiles.booth_mapping(p)], learn=False)
            if not lay.packaged:
                c["CDJ_MIDI_PYTHON"] = host.posix(self.py_midi or "")
                c["CDJ_TOOLS_PYTHON"] = host.posix(self.py_tools or "")
            if not o.dry:
                conf.save(lay.conf, self._conf_values(mods.load(lay, self.model.id)))
        # A kept setup still takes the Pythons found now, e.g. after installing mido.
        if not self.ask5 and not lay.packaged and (
                (self.py_midi and not _same(self.py_midi, c["CDJ_MIDI_PYTHON"]))
                or (self.py_tools and not _same(self.py_tools, c["CDJ_TOOLS_PYTHON"]))):
            c["CDJ_MIDI_PYTHON"] = host.posix(self.py_midi or c["CDJ_MIDI_PYTHON"])
            c["CDJ_TOOLS_PYTHON"] = host.posix(self.py_tools or c["CDJ_TOOLS_PYTHON"])
            self.ask5 = True

    def _conf_differs(self):
        """Whether cdj.conf lacks something this run decided (the player, a
        build directory), so that a kept setup still writes it."""
        return not os.path.isfile(self.lay.conf) or any(self.c[k] != self.values.get(k, "") for k in conf.KEYS)

    def _conf_values(self, mod_list):
        c = self.c
        values = dict(self.values)
        values.update({k: c[k] for k in conf.KEYS})
        for m in mod_list:
            confkey = mods.conf_key(m.env)
            val = c.get(confkey, "")
            values[confkey] = val if val in (m.on, m.off) else (m.on if m.default == "on" else m.off)
            if mods.without_its_mod(mod_list, m, values):
                values[confkey] = ""        # not chosen yet: its own default counts once its mod is on
        return values

    def _save_conf(self, mod_list):
        con, o, lay = self.con, self.o, self.lay
        values = self._conf_values(mod_list)
        if o.dry:
            con.info("(dry run) would write cdj.conf:")
            for line in conf.render(values).splitlines():
                con._p("      " + line)
        else:
            conf.save(lay.conf, values)
            con.good("saved to cdj.conf")

    def step_mods(self):
        con, o, c, lay = self.con, self.o, self.c, self.lay
        con.step(7, "Mods")
        mod_list = mods.load(lay, self.model.id)
        other = [m.key for m in mods.load(lay) if m not in mod_list]
        if other:
            con.dim("not made for the %s: %s (docs/mods.md)" % (self.model.title, ", ".join(other)))
        if not mod_list:
            con.dim("no mods are offered for the %s yet: skipped" % self.model.title)
            if self.ask5:
                self._save_conf([])
            return
        con.info("Small on/off tweaks to how the deck behaves, each with its own default;")
        con.info("./setup.sh --reconfigure asks again, or edit cdj.conf by hand.")
        if self.configured and not o.reconfigure:
            con.good("keeping your mods in cdj.conf (./setup.sh --reconfigure to change them)")
            ask7 = False
        else:
            ask7 = True
            con.info("The defaults:")
            for m in mod_list:
                if not m.part_of:
                    con.info("  %-3s  %s" % (m.default, m.description))
            take_defaults = con.ask_yn("use the defaults?", "y")
            for m in mod_list:
                confkey = mods.conf_key(m.env)
                if mods.without_its_mod(mod_list, m, c):
                    c[confkey] = ""
                    continue
                if take_defaults:
                    c[confkey] = mods.default(mod_list, m.env)
                    continue
                on = {n.key for n in mod_list if c.get(mods.conf_key(n.env), "") == n.on} | {m.key}
                if mods.missing_need([m], on):
                    con.dim("%s: only together with %s, so off" % (m.description, m.needs))
                    c[confkey] = m.off
                    continue
                cur = c.get(confkey, "")
                cur = "on" if cur == m.on else "off" if cur == m.off else m.default
                ans = con.choose("%s?" % m.description, cur, "on", "off")
                c[confkey] = m.on if ans == "on" else m.off
        if self.ask5 or ask7:
            self._save_conf(mod_list)

    def _questions(self):
        con, o, c = self.con, self.o, self.c
        con.info("Two decks run on a shared Pro DJ Link network and SYNC to each other, but")
        con.info("need roughly twice the CPU of one (this machine: %d threads)." % self.cores)
        if o.decks not in ("", "1", "2"):
            con.die("--decks takes 1 or 2")
        c["CDJ_DECKS"] = o.decks or con.choose("how many decks?", c["CDJ_DECKS"] or "1", "1", "2")
        name = o.name or con.ask("a name for the deck windows and logs:", c["CDJ_NAME"] or "show")
        c["CDJ_NAME"] = re.sub(r"[^A-Za-z0-9]", "", name) or "show"
        self._ask_djlink("1" if c["CDJ_DECKS"] == "2" else "0")
        self._ask_sound()
        self._ask_controller(self._profiles(), learn=True)

        # Windows reserves whole port ranges for Hyper-V and WSL, and a bind
        # inside one fails.
        want = int(o.relay or c["CDJ_RELAY_PORT"] or 7202)
        port = host.pick_tcp_port(want, keep=False)     # a start picks it for itself
        c["CDJ_RELAY_PORT"] = str(port)
        if port != want:
            con.warn("TCP %d is reserved or in use here; the controller relay uses %d" % (want, port))

    def _ask_djlink(self, default):
        con, o, c = self.con, self.o, self.c
        if o.djlink:
            c["CDJ_DJLINK"] = _onoff(o.djlink)
        else:
            djlink = c["CDJ_DJLINK"] or default
            c["CDJ_DJLINK"] = _onoff(con.choose("Pro DJ Link network?", _yesno(djlink), "on", "off"))
        # Windows reserves whole UDP port ranges for Hyper-V and WSL, and a bind inside one fails.
        group_ip, _, group_port = (c["CDJ_GROUP"] or "239.77.77.1:45000").rpartition(":")
        gport = int(group_port or 45000)
        gfree = host.pick_udp_port(gport)
        if gfree != gport and c["CDJ_DJLINK"] == "1":
            con.warn("UDP %d is reserved by Windows; Pro DJ Link uses %d" % (gport, gfree))
        c["CDJ_GROUP"] = "%s:%d" % (group_ip or "239.77.77.1", gfree)

    def _profiles(self):
        return sorted(os.path.splitext(os.path.basename(f))[0]
                      for f in glob.glob(os.path.join(self.lay.emu, "midi", "controllers", "*.json")))

    def _ask_sound(self):
        con, o, c = self.con, self.o, self.c
        if o.audio:
            c["CDJ_AUDIO"] = _onoff(o.audio)
        else:
            c["CDJ_AUDIO"] = _onoff(con.choose("sound?", "on" if (c["CDJ_AUDIO"] or "1") == "1" else "off",
                                               "on", "off"))

    def _ask_headphones(self):
        """CDJ_HEADPHONES: off, or the sound device the player's headphones
        output plays on beside the master's."""
        con, o, c = self.con, self.o, self.c
        kept = c["CDJ_HEADPHONES"] or headphones.OFF
        if o.headphones:
            c["CDJ_HEADPHONES"] = headphones.OFF if o.headphones.lower() in ("off", "0", "no", "n") else o.headphones
            return
        if (c["CDJ_AUDIO"] or "1") != "1" or o.dry:
            c["CDJ_HEADPHONES"] = kept
            return
        env = vm.with_dlls(self.lay, self.env())
        qemu = vm.qemu_binary(self.lay, self.model.guest_arch, env)
        found = headphones.devices(host.native(qemu), env) if qemu else None
        if not found:
            c["CDJ_HEADPHONES"] = kept
            return
        con.info("the headphones output, what you cue, can play on a second sound device,")
        con.info("the PC's own or a DJ controller's:")
        c["CDJ_HEADPHONES"] = self._ask_device("headphones on?", headphones.OFF, headphones.choices(found), kept)
        if c["CDJ_HEADPHONES"] == headphones.OFF or headphones.split(c["CDJ_HEADPHONES"])[1] or len(found) < 2:
            c["CDJ_MASTER"] = ""
            return
        con.info("and the master, what the audience hears:")
        c["CDJ_MASTER"] = self._ask_device("master on?", headphones.DEFAULT, [d[0] for d in found],
                                           c["CDJ_MASTER"] or headphones.DEFAULT)

    def _ask_device(self, question, first, names, kept):
        """One of the sound devices `names`, or `first`, which is number 0."""
        con = self.con
        options = [first] + names + ([kept] if kept not in [first] + names else [])
        for i, name in enumerate(options):
            con.info("  %2d  %s%s" % (i, name, "  (not connected now)" if i > len(names) else ""))
        while True:
            a = con.ask(question + " (number or name)", kept)
            pick = next((name for name in options if name.lower() == a.lower()), None)
            if pick is None and a.isdigit() and int(a) < len(options):
                pick = options[int(a)]
            if pick:
                return pick
            con.warn("answer a number from 0 to %d" % (len(options) - 1))

    def booth_alone(self):
        """./setup.sh --booth: the players on the channels of a mixer that is
        set up already."""
        con, o = self.con, self.o
        self.py_midi = pythons.Pythons(self.lay.emu, self.c["CDJ_MIDI_PYTHON"], self.c["CDJ_TOOLS_PYTHON"]).midi() \
            if not self.lay.packaged else sys.executable
        self.midi_fix = "./setup.sh names the package"
        mixers = [m for m in model.machines() if m.mixes_a_booth or o.dry and m.is_mixer]
        if not mixers:
            con.die("no mixer makes sound here yet.\n   ./setup.sh --booth --dry-run shows what comes.")
        there = [m for m in mixers if self.is_ready(m)]
        if o.booth_mixer:
            mixer = self._named("--booth-mixer", o.booth_mixer)
            if not mixer.is_mixer:
                con.die("--booth-mixer %s: the %s is not a mixer." % (mixer.id, mixer.title))
            if mixer not in mixers and mixer.id not in [m.id for m in mixers]:
                con.die("--booth-mixer %s: the %s makes no sound here yet." % (mixer.id, mixer.title))
            if not o.dry and not self.is_ready(mixer):
                self._not_set_up("--booth-mixer", mixer)
        elif not there and not o.dry:
            con.die("no mixer is set up on this computer yet.\n   ./setup.sh --model %s sets one up."
                    % booth.default_mixer(mixers).id)
        else:
            kept = self.values.get("CDJ_BOOTH_MIXER", "")
            choice = there or mixers
            mixer = next((m for m in choice if m.id == kept), booth.default_mixer(choice))
            if len(there) > 1:
                titles = {m.id: m.title for m in there}
                mixer = model.load(con.choose("which mixer?", mixer.title, groups=model.group_by_kind(there),
                                              labels=titles, aliases={t.lower(): i for i, t in titles.items()}))
        con._p("\n%sYour booth%s" % (con.B + con.C, con.N))
        if not self.ask_booth(mixer):
            return 1
        con._p("\nStart it with %s./start.sh --booth%s" % (con.B, con.N))
        return 0

    def step_booth(self):
        """A mixer's last step: saves what the steps before chose, then asks
        for the booth unless there is one."""
        con, o, lay = self.con, self.o, self.lay
        con.step(con.steps, "Your booth")
        self.booth = None
        if not lay.packaged and self.py_midi:
            self.c["CDJ_MIDI_PYTHON"] = host.posix(self.py_midi)
        if self.model.supports("djlink") and (o.djlink or con.interactive):
            con.info("On Pro DJ Link the mixer lights a player's ON AIR as its faders open.")
            self._ask_djlink("0")
        if not o.dry:
            self.values = self._conf_values([])
            conf.save(lay.conf, self.values)
        if not self.model.mixes_a_booth and (self.model.listed or not o.dry):
            con.info("the %s makes no sound here yet, so there is no booth" % self.model.title)
            con.info("to make. ./setup.sh --booth --dry-run shows what comes.")
            return
        named = any(getattr(o, "ch%d" % n) for n in range(1, booth.MAX_CHANNELS + 1))
        if self.values.get("CDJ_BOOTH_MIXER") == self.model.id and not (o.reconfigure or named):
            self.booth = booth.saved(self.values)
            con.good("keeping your booth in cdj.conf (./setup.sh --booth changes it)")
            return
        con.info("A booth is a mixer with players on its channels. The sound")
        con.info("comes from the mixer alone.")
        if self.booth_players() and not con.ask_yn("put players on the channels now?", "y"):
            con.dim("skipped; ./setup.sh --booth does it later")
            return
        self.booth = self.ask_booth(self.model)

    def is_ready(self, m):
        return not gaps(self.lay, m, self.env())

    def _named(self, option, model_id):
        try:
            return model.load(model_id)
        except model.ModelError as e:
            self.con.die("%s: %s" % (option, e))

    def _not_set_up(self, option, m):
        self.con.die("%s %s: the %s is not set up yet.\n   ./setup.sh --model %s sets it up." % (option, m.id, m.title, m.id))

    def booth_players(self):
        """The players set up here that can be on a channel. A dry run on a
        computer without any goes on with the default one."""
        ready = [m for m in model.machines() if not booth.why_not(m) and self.is_ready(m)]
        return ready or ([model.load(model.DEFAULT)] if self.o.dry else [])

    def ask_booth(self, mixer):
        """The booth's questions, its summary, and cdj.conf: the Booth, or None
        when no player is there to be asked about."""
        con, o = self.con, self.o
        players = self.booth_players()
        if not players:
            con.warn("no player that goes on a channel is set up yet, so there")
            con.info("is no booth to make. Set one up, then make the booth:")
            con.info("  %s./setup.sh --model %s%s" % (con.B, model.DEFAULT, con.N))
            con.info("  %s./setup.sh --booth%s" % (con.B, con.N))
            return None
        if o.dry and not (self.is_ready(mixer) and self.is_ready(players[0])):
            con.warn("(dry run) shown as if the %s and" % mixer.title)
            con.info("the %s were set up" % players[0].title)
        try:
            kept = booth.saved(self.values)
        except model.ModelError as e:
            con.warn(str(e))
            kept = None
        while True:
            channels = self._ask_channels(mixer, players, kept)
            master, phones = self._ask_booth_outputs(mixer, kept)
            made = booth.Booth(mixer, channels, master, phones, self._ask_booth_controller(mixer, kept))
            con._p()
            for line in booth.drawing(made):
                con._p(line)
            con._p()
            much, lines = booth.load(made, self.cores)
            (con.warn if much else con.info)(lines[0])
            for line in lines[1:]:
                con.info(("   " if much else "") + line)
            con._p()
            # "n" asks again, with these answers as the defaults.
            if con.ask("Save this booth? (y, n: choose again)", "y").lower() in ("y", "yes"):
                break
            kept = made
            for name in ("ch1", "ch2", "ch3", "ch4", "master", "headphones", "controller"):
                setattr(o, name, "")
        if o.dry:
            con.info("(dry run) would write to cdj.conf:")
            for k, v in made.values().items():
                con.info("    %s=%s" % (k, shlex.quote(v)))
        else:
            self.values = dict(self.values, **made.values())
            conf.save(self.lay.conf, self.values)
            con.good("saved to cdj.conf")
        return made

    def _ask_channels(self, mixer, players, kept):
        con, o = self.con, self.o
        ids = {m.id: m for m in players}
        named = {n: getattr(o, "ch%d" % n) for n in range(1, booth.MAX_CHANNELS + 1) if getattr(o, "ch%d" % n)}
        for n, want in named.items():
            if n > mixer.channels:
                con.die("--ch%d: the %s has %d channels." % (n, mixer.title, mixer.channels))
            if want.lower() == booth.NONE:
                continue
            m = self._named("--ch%d" % n, want)
            if booth.why_not(m):
                con.die("--ch%d %s: the %s goes on no channel: %s." % (n, m.id, m.title, booth.why_not(m)))
            if not o.dry and m.id not in ids:
                self._not_set_up("--ch%d" % n, m)
            ids.setdefault(m.id, m)
        titles = dict({i: m.title for i, m in ids.items()}, **{booth.NONE: "not connected"})
        groups = [("Set up on this computer", list(ids)), ("Or", [booth.NONE])]
        aliases = {t.lower(): i for i, t in titles.items()}
        if kept and kept.mixer.id == mixer.id:
            wish = [m if m and m.id in ids else None for m in kept.channels]
        else:
            wish = None
        menu = con.interactive or o.dry
        if con.interactive and len(named) < mixer.channels:
            self._say_left_out()
        while True:
            chosen = []
            for n in range(1, mixer.channels + 1):
                default = wish[n - 1] if wish else booth.default_player(
                    n, list(ids.values()), chosen, self.c["CDJ_MODEL"] or model.DEFAULT)
                if default and default in chosen and not booth.twice(default):
                    default = None
                while True:
                    pick = named.get(n, "").lower()
                    if not pick:
                        pick = con.choose("channel %d?" % n, titles[default.id if default else booth.NONE],
                                          groups=groups, labels=titles, aliases=aliases, menu=menu)
                        menu = False
                    m = ids.get(pick)
                    if not m or booth.twice(m) or m not in chosen:
                        break
                    if n in named:
                        con.die("--ch%d %s: the %s can be on one channel only." % (n, m.id, m.title))
                    con.warn("the %s can be on one channel only" % m.title)
                chosen.append(m)
            if any(chosen):
                return chosen
            if not con.interactive:
                con.die("a booth needs a player on one of its channels.")
            con.warn("a booth needs a player on one of its channels")
            named = {}

    def _say_left_out(self):
        """Why a player that is set up is not in the list of channels."""
        left = [m for m in model.machines()
                if not m.is_mixer and booth.why_not(m) and self.is_ready(m)]
        if left:
            self.con.info("Set up here too, but not for a channel:")
        for m in left:
            self.con.info("  %s: %s" % (m.title, booth.why_not(m)))

    def _ask_booth_outputs(self, mixer, kept):
        """(master, headphones): the mixer's two outputs, on this computer's
        sound devices."""
        con, o = self.con, self.o
        master = o.master or (kept.master if kept else headphones.DEFAULT)
        phones = o.headphones or (kept.headphones if kept else headphones.OFF)
        if phones.lower() in ("off", "0", "no", "n"):
            phones = headphones.OFF
        if (o.master and o.headphones) or not con.interactive:
            return master, phones
        if o.dry:
            con.info("(dry run) the outputs are asked for here, of the sound")
            con.info("devices of this computer")
            return master, phones
        env = vm.with_dlls(self.lay, self.env())
        found = headphones.devices(host.native(binaries(self.lay, mixer, env)[0]), env)
        if not found or len(found) < 2:
            con.warn("only one sound device: MASTER plays on it, HEADPHONES is" if found else
                     "the sound devices cannot be listed: MASTER plays on the")
            con.info("off. Connect a second one to cue, then ./setup.sh --booth." if found else
                     "default one, HEADPHONES is off.")
            return master, phones
        if not o.master:
            con.info("MASTER is what the audience hears:")
            master = self._ask_device("MASTER on?", headphones.DEFAULT, [d[0] for d in found], master)
        if not o.headphones:
            con.info("HEADPHONES is what you cue:")
            phones = self._ask_device("HEADPHONES on?", headphones.OFF, headphones.choices(found), phones)
        return master, phones

    def _ask_booth_controller(self, mixer, kept):
        """The controller that plays the booth: any with a mapping for one
        (midi/booth.py). The question is a player's, which leaves its answer in
        CDJ_CONTROLLER: that one is put back."""
        con, o, c = self.con, self.o, self.c
        mapped = [p for p in self._profiles() if profiles.booth_mapping(p)]
        if not mapped:
            if o.controller not in ("", booth.NONE):
                con.warn("no MIDI controller is mapped for the %s yet" % mixer.title)
            else:
                con.dim("no MIDI controller is mapped for the %s yet" % mixer.title)
            return booth.NONE
        own, c["CDJ_CONTROLLER"] = c["CDJ_CONTROLLER"], kept.controller if kept else ""
        self._ask_controller(mapped, learn=False, what="booth")
        answer, c["CDJ_CONTROLLER"] = c["CDJ_CONTROLLER"], own
        return answer

    def _ask_controller(self, profiles, learn, what=""):
        """CDJ_CONTROLLER: none, one of `profiles` (midi/controllers/), or with
        `learn` a new one taught now. `what` it plays: the model, without."""
        con, o, c, lay = self.con, self.o, self.c, self.lay
        detected = ""
        if self.py_midi:
            r = subprocess.run(pythons.argv_of(self.py_midi) + [
                "-c", "import mido; print('\\n'.join(mido.get_input_names()))"],
                capture_output=True, text=True)
            inputs = r.stdout.lower()
            for p in profiles:
                m = re.search(r'"match":\s*"([^"]*)"', host.read_text(os.path.join(lay.emu, "midi", "controllers",
                                                                          p + ".json")))
                if m and m.group(1).lower() in inputs:
                    detected = p
                    break
            if detected:
                con.good("found a connected controller: %s" % detected)
        if learn:
            con.info("MIDI controller: 'none', one of: %s, or 'learn' to teach it a new one" % " ".join(profiles))
        else:
            con.info("MIDI controller: 'none', or one of: %s" % " ".join(profiles))
        ctl = o.controller or con.ask("controller?", c["CDJ_CONTROLLER"] or detected or "none")
        if ctl == "learn" and learn:
            if not self.py_midi and not o.dry:
                con.warn("learning needs a Python with mido + python-rtmidi (%s);" % self.midi_fix)
                con.warn("no controller for now -- run ./setup.sh --reconfigure after installing them")
                ctl = "none"
            else:
                cname = con.ask("a short name for it (e.g. ddj-400):", "my-controller")
                cname = re.sub(r"[^a-z0-9-]", "", cname.lower().replace(" ", "-"))
                py = self.py_midi or "python"
                if o.dry:
                    con.would("%s midi/learn.py new --controller %s; %s midi/learn.py map --controller %s"
                              % (py, cname, py, cname))
                else:
                    argv = pythons.argv_of(self.py_midi) + host.module("midi.learn")
                    ok = subprocess.run(argv + ["new", "--controller", cname, "--name", cname],
                                        cwd=lay.emu).returncode == 0 and subprocess.run(
                        argv + ["map", "--controller", cname, "--prefix", c["CDJ_NAME"]],
                        cwd=lay.emu).returncode == 0
                    if not ok:
                        con.warn("the learn session did not finish; the controller is saved as far as it got")
                ctl = cname
        elif ctl != "none" and ctl not in profiles:
            con.warn("%s has no %s -- no controller for now"
                     % (ctl, "profile in midi/controllers/" if learn else "mapping for the " + (what or self.model.title)))
            ctl = "none"
        c["CDJ_CONTROLLER"] = ctl
        if ctl != "none" and not self.py_midi:
            con.warn("the bridge needs a Python with mido + python-rtmidi; until then ./start.sh runs without it")
            con.warn("  %s" % self.midi_fix)

    def _linux_questions(self):
        """A Linux player has one window: Pro DJ Link where it supports it,
        sound, and a controller where one is mapped for it
        (midi/mappings/<controller>-<player>.json)."""
        con, o, c, lay = self.con, self.o, self.c, self.lay
        if self.model.supports("djlink"):
            self._ask_djlink("0")
        self._ask_sound()
        if self.model.supports("headphones"):
            self._ask_headphones()
        mapped = [p for p in self._profiles() if vm.mapping(lay, self.model, p) or vm.plays_alone(self.model, p)]
        if mapped:
            self._ask_controller(mapped, learn=False)
        else:
            if o.controller not in ("", "none"):
                con.warn("no MIDI controller is mapped for the %s yet -- no controller" % self.model.title)
            c["CDJ_CONTROLLER"] = "none"

    def summary(self):
        con, c, lay, o = self.con, self.c, self.lay, self.o
        missing = {} if o.dry else gaps(lay, self.model, self.env())
        if missing:
            return self.not_ready(missing)
        con._p("\n%sReady.%s" % (con.B + con.G, con.N))
        if self.model.is_mixer:
            return self.mixer_summary()
        run = program_command() if lay.packaged else "./start.sh"
        if not self.model.is_rig:
            con.info("player       %s" % self.model.title)
            if self.model.is_linux:
                if self.model.supports("djlink"):
                    con.info("Pro DJ Link  %s" % self._djlink_summary())
                con.info("sound        %s" % _yesno(c["CDJ_AUDIO"] or "1"))
                if self.model.supports("headphones"):
                    con.info("headphones   %s%s" % (c["CDJ_HEADPHONES"] or headphones.OFF,
                                                    ", master %s" % c["CDJ_MASTER"] if c["CDJ_MASTER"] else ""))
            if self.model.supports("midi"):
                ctl = c["CDJ_CONTROLLER"] or "none"
                con.info("controller   %s%s" % (ctl, " (on the player's panel port)" if ctl != "none" else ""))
            if self.model.has_dsp_module or self.builds_mixer_module():
                con.info("DSP module   %s" % self._module_summary())
            con.info("start it:    %s%s%s      stop: Ctrl-C (or close the window)" % (con.B, run, con.N))
            return self.offer_start()
        decks = c["CDJ_DECKS"] or "1"
        name = c["CDJ_NAME"] or "show"
        con.info("decks        %s (%s1%s)" % (decks, name, ", %s2" % name if decks == "2" else ""))
        djl = c["CDJ_DJLINK"] or "0"
        con.info("Pro DJ Link  %s%s" % (_yesno(djl), " (%s)" % c["CDJ_GROUP"] if djl == "1" else ""))
        con.info("sound        %s" % _yesno(c["CDJ_AUDIO"] or "1"))
        ctl = c["CDJ_CONTROLLER"] or "none"
        con.info("controller   %s%s" % (ctl, " (relay on 127.0.0.1:%s)" % c["CDJ_RELAY_PORT"] if ctl != "none" else ""))
        con.info("DSP module   %s" % self._module_summary())
        mod_line = ", ".join("%s=%s" % (m.key, "on" if c.get(mods.conf_key(m.env)) == m.on else "off")
                              for m in mods.load(lay, self.model.id))
        con.info("mods         %s" % mod_line)
        con.info("start it:    %s%s%s      stop: Ctrl-C (or %s stop from another shell)" % (con.B, run, con.N, run))
        return self.offer_start()

    def _module_summary(self):
        mixer = self.builds_mixer_module()
        if dsp_module.mixer_module(self.lay, self.model) if mixer else dsp_module.check(self.lay, self.model).path:
            return "built (%s)" % self._module_folder()
        return "none usable yet: %s (%s builds it)" % (
            "the emulator's simple mix plays" if mixer and not self.model.is_mixer else "the sound will gap", dsp_module.build_command(self.lay, self.model))

    def _djlink_summary(self):
        djl = self.c["CDJ_DJLINK"] or "0"
        return _yesno(djl) + (" (%s)" % self.c["CDJ_GROUP"] if djl == "1" else "")

    def mixer_summary(self):
        con, m = self.con, self.model
        con.info("mixer        %s" % m.title)
        if m.supports("djlink"):
            con.info("Pro DJ Link  %s" % self._djlink_summary())
        if self.booth:
            con.info("start it:    %s./start.sh --booth%s, with its players" % (con.B, con.N))
        else:
            con.info("start it:    %s./start.sh --model %s%s, the mixer alone" % (con.B, m.id, con.N))
            if m.mixes_a_booth:
                con.info("a booth:     %s./setup.sh --booth%s puts players on its channels" % (con.B, con.N))
            else:
                con.warn(m.silent_note)
        return 0

    def not_ready(self, missing):
        """The closing word of a setup that left the player without something
        it needs: what, and the command that makes each part."""
        con, m = self.con, self.model
        con._p("\n%sNot ready:%s the %s still needs %s." % (con.B + con.R, con.N, m.title, describe(m, missing)))
        rerun = {"build": "./setup.sh --model %s%s" % (m.id, " (without --skip-build)" if self.o.skip_build else ""),
                 "firmware": "./setup.sh --model %s --firmware <%s>%s"
                             % (m.id, m.upd[0], " --key <your key file>" if m.key == "byok" else ""),
                 "stick": "./setup.sh --model %s --music <your rekordbox USB folder>" % m.id}
        for part in missing:
            con.info("%-22s %s%s%s" % (PARTS[part] + ":", con.B, rerun[part], con.N))
        con.info("./start.sh starts it once they are there.")
        return 1

    def offer_start(self):
        con = self.con
        if not self.o.dry and con.interactive and self.start_after and con.ask_yn("start the deck now?", "y"):
            from . import start

            return start.main([])
        return 0


def ready(lay):
    if not os.path.isfile(lay.conf):
        return False
    try:
        player = model.load(conf.load(lay.conf).get("CDJ_MODEL") or None)
    except model.ModelError:
        return False
    return not gaps(lay, player, start_env(conf.load(lay.conf)))


PARTS = {"build": "the emulator build", "firmware": "your firmware", "stick": "the USB stick"}


def describe(m, missing):
    """The parts of gaps() in words: "the emulator build and your firmware"."""
    words = [PARTS[p] + (" and key" if p == "firmware" and m.key == "byok" else "") for p in missing]
    return " and ".join(words) if len(words) < 3 else ", ".join(words[:-1]) + " and " + words[-1]


def start_env(values):
    """The environment with cdj.conf's settings (its build trees) over it."""
    return dict(os.environ, **{k: v for k, v in values.items() if v})


def default_build(lay, base=""):
    """Where the MAIN emulator's build tree goes when cdj.conf names none:
    under `base`, else the home folder. On Windows QEMU's tracetool cannot
    relate paths across drives, so there the build trees share this source's
    drive (and must be on NTFS)."""
    windows = host.kind() == host.WINDOWS
    if not base:
        base = "/" + (host.native(lay.emu)[:1].lower() or "c") if windows else host.home()
    return os.path.join(base, "qemu-build-mingw" if windows else "qemu-build").replace("\\", "/")


def jit_libdir(env):
    return env.get("C66X_JIT_LIBDIR") or os.path.join(host.home(), "build", "c6x")


def outputs(lay, m, env):
    """{build.sh phase: the file it builds} for the emulator phases, in the
    build trees `env` names (QEMU_BUILD, QEMU_EB_BUILD, C66X_JIT_LIBDIR)."""
    sfx = host.exe_suffix()
    main = env.get("QEMU_BUILD") or default_build(lay)
    out = {"main": os.path.join(host.native(main), "qemu-system-sh4" + sfx),
           "display": os.path.join(host.native(env.get("QEMU_EB_BUILD") or main + "-eb"), "qemu-system-sh4eb" + sfx),
           "dsp": os.path.join(jit_libdir(env), "libc66x.so")}
    if m.main_is_m68k:
        out["m68k"] = os.path.join(deck.m68k_build_tree(dict(env, QEMU_BUILD=main)), "qemu-system-m68k" + sfx)
    if m.main_arch == "aarch64" and not m.is_linux:
        out["vm"] = deck.main_qemu(lay, {k: v for k, v in env.items() if k != "MAIN_QEMU"}, m)
    if "runner" in m.build:
        out["runner"] = os.path.join(jit_libdir(env), "c6747run" + sfx)
    if m.is_linux:
        out["vm"] = os.path.join(vm.build_tree(env), vm.ARCH[m.guest_arch][0] + sfx)
        out["linux"] = vm.kernel(lay, m.guest_arch)
    return out


def binaries(lay, m, env):
    """(MAIN, display, DSP library) the player runs on; "" for what it does not use."""
    if lay.packaged:
        if m.is_linux:
            return vm.qemu_binary(lay, m.guest_arch, env), "", ""
        if not m.is_rig:
            return deck.main_qemu(lay, env, m), "", ""
        main, gui = lay.qemu_binaries()
        return main, gui, os.path.join(lay.runtime, "qemu", "libc66x.so")
    out = outputs(lay, m, env)
    if m.is_linux:
        return vm.qemu_binary(lay, m.guest_arch, env) or out["vm"], "", ""
    if not m.is_rig:
        if m.main_arch == "aarch64":
            return out["vm"], "", ""
        # A big-endian MAIN runs on the display board's sh4eb build, a ColdFire
        # MAIN on the m68k build.
        return out["m68k" if m.main_is_m68k else "display" if m.main_is_eb else "main"], "", ""
    return out["main"], out["display"], out["dsp"]


def gaps(lay, m, env):
    """What setup has not made yet for the player m, by the part of setup that
    makes it: {"build" | "firmware" | "stick": [paths]}, only the parts with
    something missing. `env` is the one the player starts with, so MAIN_QEMU
    and GUI_QEMU count as a build. Starting needs no DSP library."""
    main, gui, _dsp = binaries(lay, m, env)
    need = [env.get("MAIN_QEMU") or main, gui and (env.get("GUI_QEMU") or gui)]
    if m.is_linux:
        need += [vm.kernel(lay, m.guest_arch), vm.standin(lay, m.guest_arch)]
    folder, shown = model.extract_dir(lay, m), model.shown_dir(lay, m)
    missing = {"build": [p for p in need if p and not os.path.exists(p)],
               "firmware": [shown + "/" + n for n in m.images if not os.path.isfile(os.path.join(folder, n))],
               "stick": [lay.usb_image] if m.has_stick and not os.path.isfile(lay.usb_image) else []}
    return {part: paths for part, paths in missing.items() if paths}


def linux_build(build_dir=""):
    """Where build.sh builds the guest kernel: LINUX_BUILD, else under
    --build-dir beside the QEMU build trees, else build.sh's ~/linux-build."""
    if os.environ.get("LINUX_BUILD"):
        return os.environ["LINUX_BUILD"]
    return host.posix(os.path.join(build_dir or host.home(), "linux-build"))


def _is_wsl():
    try:
        with open("/proc/version") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def _same(a, b):
    return bool(a) and bool(b) and host.native(a) == host.native(b)


def _run_fix(fix, cwd):
    """Run a pip_fix command the way the shell did (it may use shell syntax)."""
    if host.is_windows():
        return subprocess.run(shlex.split(fix), cwd=cwd).returncode == 0
    return subprocess.run(["/bin/sh", "-c", fix], cwd=cwd).returncode == 0


def main(argv, start_after=True):
    """Run setup; with start_after False it does not offer to start the player."""
    o = parse_args(argv)
    try:
        return Setup(o, start_after).run()
    except KeyboardInterrupt:
        sys.stderr.write("\n")
        return 130

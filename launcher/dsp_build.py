# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a profile-guided DSP JIT module from your own firmware, the way the
maintainers build theirs. scripts/run/rig.sh and the one-window players load
~/c14gen/curated[-<model>]/m.so and leave the run-time auto-JIT off.

About 15-40 minutes, more on a slow PC; no recording. One headless deck boots, loads a track and
plays PLAY_S (default 60; 45 for the rig player, whose play also sweeps MASTER TEMPO
and the tempo fader; a one-window player's play turns MASTER TEMPO on, MODEL_PROFILE_STEPS)
seconds with no module; its machine writes the
profile at exit. After the instrumented build a second such run, with that
module loaded, collects the profile-guided counts. A short play is enough
because the hot code is the decoder every play runs: on the CDJ-2000 fw 4.33 a
module from boot plus 15 s of play compiles the same 8.4 G of a 10.57 G-cycle
play recording as one from 270 s, and replays it EXACT and faster.

The module is installed with an m.stamp beside it naming what it was built
from (dsp_module.py); ./start.sh compares it with the current values.

  1 tools     the DSP core library (libc66x.so) the generator plans against
  2 profile   one headless deck plays with no module (warm_jit.py)
              and writes C66X_JIT_PROFILE
  3 generate  hw/dj/c6x/tools/dsp_jitgen.py turns the profile into C
  4 PGO       an instrumented build, a second play with it for the
              profile-guided counts, then the build that uses them

A build that is stopped goes on where it was the next time, down to the single
compiled file, as long as it would be built from the same things (progress.txt
in WORK). One that fails starts over.

  usage: scripts/build/build_dsp_module.sh [--reuse-profile] [--web] [--one-step] [--dry-run] [--preflight]
         scripts/build/build_dsp_supplement.sh <profile folder> <new folder>
  env:   CDJ_MODEL=<id>  the player (default cdj2000nxs2). The module installs to
                 ~/c14gen/curated[-<id>]/m.so
         WORK=<dir>   profile and generated C (default extract/dsp-module)
         JOBS=<n>     parallel compiler jobs (default: the threads, at most 14, and
                 no more than the free memory holds at 1.2 GB each)
         PLAY_S=60|45 seconds the deck plays, each time
         DSP_MODULE_DIR=<dir>   install there instead of ~/c14gen/<module>
         C66X_JIT_LIBDIR   where the DSP core is built (~/build/c6x)
         C66X_JIT_LIB      a prebuilt core library to use instead (the packaged
                 program's); C66X_JIT_PYTHON the Python to generate with and
                 C66X_JIT_CC the compiler, where it can build profile-guided
         MEDIA_IMG_SRC     the USB image (default extract/usbmedia3.img)

--preflight only checks disk space and tools, and says why it would not run.
--one-step does the next step that is not done yet (a play, the generator or
one compilation) and ends, for a PC that is needed in between.
--reuse-profile skips the profile run and builds from the one in WORK.
--web stops after generating, into WORK/gen-web, the C a browser build links
in (scripts/web/build_wasm.sh DSP_MODULE_C). Its functions hold 150 states
instead of 1500: Chrome's optimising compiler took a page from 5 to 14 GB on
the 0.5-1.4 MB functions of the default split, and the tab died.
DSP_SUPPLEMENT=1, on a model with MODEL_DSP_SUPPLEMENT_ARGS, also installs
m.extra.so (what build_dsp_supplement.sh builds by itself), loaded after m.so; off by
default, since its gain was measured on one broad private profile only and
not on this short-play one. DSP_SUPPLEMENT_JOBS defaults to JOBS, at most 6; both modules
share the installed m.stamp. DSP_SUPPLEMENT_PROFILE can name a private
profile of a broader workload.
A model with MODEL_DSP_LEFTOVER_ARGS instead always gets an m.extra.so built
with those options from what the training play still interpreted with the
module loaded, unless DSP_SUPPLEMENT=1 asks for the private pass.
--mixer [PROFILE_DIR...] builds the module of an all-in-one player's mixer DSP
instead (a model with MODEL_MIXER_DSP_GEN_ARGS), into <its module>-mixer: the
player runs headless with its mixer chain (mixer_play.py, the model's
MODEL_MIXER_PLAY_STEPS) where a deck plays above. Profile folders named are used
in place of the first play. MIXER_PLAY=<command> is another play: it runs the
mixer chain with the decks playing for a few seconds of DSP time and ends it.
"""

import concurrent.futures
import glob
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from . import chain, deck, dsp_module, host, mixer_dsp, model
from .chain import nonempty, say
from .layout import Layout

NEED_MB = 2000
# The files the generator splits the C into. gcc's memory grows with a file's
# size (2.5 GB for 12.5 MB), so their number does not follow the jobs: fewer
# jobs on larger files would take as much memory as many.
CHUNKS = 16
# Free memory one compiler job takes, and what the build needs at all: one job
# and the deck it plays.
JOB_MB = 1200
NEED_RAM_MB = 2000
MAX_JOBS = 14
# The maintainers' recipe. A short play counts few queued-branch entries: at
# --qmin 30000 only 76 of those regions qualify on the CDJ-2000.
GEN_ARGS = ("--roots 1300 --min 20000 --kernels 48 --loops 24 --lmin 0 --qroots 160 --qmin 4000 "
            "--cold 2000").split()
# The flags dsp_jitgen.py compiles with. -ffp-contract=off and -frounding-math
# keep the DSP's arithmetic exact.
FLAGS = ["-O2", "-std=gnu11", "-fPIC", "-fvisibility=hidden", "-ffp-contract=off", "-frounding-math",
         "-march=native", "-w"]


# What a module is compiled and linked from, to try a compiler with.
PROBE = "#include <math.h>\n#include <stdint.h>\n#include <string.h>\nint probe(void) { return 0; }\n"


class BuildError(Exception):
    pass


class StepDone(Exception):
    """--one-step has done its step."""


def default_jobs(free_mb, cpus):
    """Parallel jobs for a PC with `cpus` threads and `free_mb` of memory free
    (None: unknown)."""
    jobs = min(MAX_JOBS, cpus or 4)
    return jobs if free_mb is None else max(1, min(jobs, free_mb // JOB_MB))


def wanted_jobs(env, free_mb):
    """The jobs a build with this environment runs: JOBS, else default_jobs."""
    return int(nonempty(env, "JOBS", str(default_jobs(free_mb, os.cpu_count()))))


def build_minutes(jobs):
    """Roughly how long a whole build takes: about 10 minutes of playing and
    generating, and 60 minutes of compiling shared between the jobs."""
    return 5 * round((10 + 60 / jobs) / 5)


class Compiler:
    """A C compiler and the options of its own profile-guided build. gcc
    writes .gcda files; clang (macOS's gcc is clang) writes .profraw files
    that llvm-profdata merges into one .profdata."""

    def __init__(self, argv):
        self.argv = argv
        try:
            # zig leaves an empty a.o in the folder it is asked in.
            with tempfile.TemporaryDirectory() as d:
                r = subprocess.run(argv + ["--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd=d)
            version = r.stdout if r.returncode == 0 else ""
        except OSError:
            version = ""
        self.version, self.works = version, bool(version)
        self.clang = "clang" in version
        self.profdata = _llvm_profdata() if self.clang else []
        self.counts = "*.profraw" if self.clang else "*.gcda"

    def lacks(self):
        """Why it cannot build a module; "" when it can."""
        if not self.works:
            hint = {host.MACOS: " (xcode-select --install)",
                    host.LINUX: " (on Debian and Ubuntu: sudo apt install build-essential)"}.get(host.kind(), "")
            return "needs %s on PATH%s" % (self.argv[0], hint)
        if self.clang and not self.profdata:
            return ("%s here is clang, and its profile-guided build needs llvm-profdata (Xcode's, via xcrun)"
                    % os.path.basename(self.argv[0]))
        return self.probe()

    def probe(self):
        """Builds a small instrumented library: a compiler without the C
        library's headers, linker or profile runtime would else only fail
        after the profile run."""
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(self.argv + ["-shared", "-fPIC", "-march=native", "-fprofile-generate", "-x", "c", "-",
                                            "-o", os.path.join(d, "probe.so")],
                               input=PROBE, capture_output=True, text=True, errors="replace")
        if r.returncode == 0:
            return ""
        said = [line for line in r.stderr.splitlines() if "error" in line]
        return ("%s cannot build a shared library here (%s); install the C library's headers"
                % (os.path.basename(self.argv[0]), said[0].strip() if said else "no message"))

    def instrument(self, counts_dir):
        if self.clang:
            return ["-fprofile-generate=" + counts_dir]
        return ["-fprofile-generate", "-fprofile-update=single", "-fprofile-dir=" + counts_dir]

    def use(self, counts_dir, run):
        """The options that build with the counts, merged first where they need it."""
        if not self.clang:
            return ["-fprofile-use", "-fprofile-partial-training", "-fprofile-correction", "-Wno-missing-profile",
                    "-fprofile-dir=" + counts_dir]
        merged = os.path.join(os.path.dirname(counts_dir), "m.profdata")
        run(self.profdata + ["merge", "-o", merged, counts_dir], "llvm-profdata could not merge the profile")
        return ["-fprofile-use=" + merged]


def _llvm_profdata():
    try:
        if subprocess.run(["xcrun", "--find", "llvm-profdata"], capture_output=True).returncode == 0:
            return ["xcrun", "llvm-profdata"]
    except OSError:
        pass
    return ["llvm-profdata"] if shutil.which("llvm-profdata") else []


def compiler(env):
    """C66X_JIT_CC (the packaged program's own) where it can build
    profile-guided, else the gcc on PATH: the zig of the Linux and macOS
    packages has neither clang's profile runtime nor llvm-profdata."""
    if env.get("C66X_JIT_CC"):
        own = Compiler(shlex.split(env["C66X_JIT_CC"]))
        if own.works and not own.clang:
            return own
    return Compiler(["gcc"])


class Build:
    one_step = False

    def __init__(self, lay, m, env, dry=False, web=False, reuse=False):
        self.lay, self.m, self.env, self.dry, self.web, self.reuse = lay, m, env, dry, web, reuse
        self.module_dir = self.folder()
        work = (os.path.join(lay.jit_cache, "build-" + m.id) if lay.packaged else
                os.path.join(lay.extract, "dsp-module" + self.module_dir[len("curated"):]))
        self.work = host.native(nonempty(env, "WORK", work))
        # gcc's profile runtime and the DSP core open their files by ANSI
        # names, so under a user name outside ASCII the counts of a Windows
        # build land elsewhere and are not found.
        self.moved = host.is_windows() and not env.get("WORK") and not self.work.isascii()
        if self.moved:
            self.work = host.native(os.path.join(env.get("PUBLIC", r"C:\Users\Public"), "cdj-dsp-build", m.id))
        self.prof = self.path("profile")
        self.gen = self.path("gen-web" if web else "gen")
        self.obj = self.path("pgo")
        self.counts = self.path("pgo", "prof")
        self.leftover = self.path("leftover")
        self.progress, self.done = self.path("progress.txt"), set()
        self.dest = host.native(nonempty(env, "DSP_MODULE_DIR", os.path.join(lay.jit_cache, self.module_dir)))
        self.libdir = nonempty(env, "C66X_JIT_LIBDIR", os.path.join(host.home(env), "build", "c6x"))
        self.lib = host.native(nonempty(env, "C66X_JIT_LIB", os.path.join(self.libdir, "libc66x.so")))
        self.c6x = host.native(os.path.join(lay.emu, "hw", "dj", "c6x"))
        self.stick = host.native(nonempty(env, "MEDIA_IMG_SRC", lay.usb_image))
        # The rig player's profile play also sweeps MASTER TEMPO and the tempo
        # fader, which takes longer than the plain play of a one-window model.
        self.play_s = nonempty(env, "PLAY_S", "45" if m.is_rig else "60")
        self.free_mb = host.free_memory_mb()
        self.jobs = wanted_jobs(env, self.free_mb)
        self.cc = compiler(env)

    def folder(self):
        return self.m.module_dir

    def stamp(self):
        return dsp_module.current(self.lay, self.m)

    def play_steps(self):
        """What the plays do. A stopped build goes on only with the same steps:
        its profile lacks the code that changed ones run."""
        return self.m.load_steps, self.m.profile_steps

    def path(self, *names):
        return host.native(os.path.join(self.work, *names))

    def resume(self):
        """Reads what an earlier build from the same things finished before it
        was stopped, or starts anew. A dry run shows every step, also where
        the firmware that names the build is not there yet."""
        if self.dry:
            return
        made_from = repr((self.stamp(), self.generator_args(), FLAGS, self.cc.argv, self.cc.version, self.play_s,
                          self.play_steps()))
        made_from = hashlib.sha256(made_from.encode()).hexdigest()
        first, *done = host.read_text(self.progress).splitlines() or [""]
        if first == made_from and done and not self.reuse and not self.web:
            self.done = set(done)
            say("going on with the build that was stopped")
        else:
            os.makedirs(self.work, exist_ok=True)
            with open(self.progress, "w", encoding="utf-8") as f:
                f.write(made_from + "\n")

    def finished(self, what):
        with open(self.progress, "a", encoding="utf-8") as f:
            f.write(what + "\n")

    def step(self, what, work, *args):
        if what in self.done:
            say("done before: " + what)
            return
        work(*args)
        if self.dry:
            return
        self.finished(what)
        if self.one_step:
            raise StepDone(what)

    def tool(self, argv, failed):
        """Print a command, then run it unless --dry-run."""
        say("+ " + shlex.join(argv))
        if not self.dry and subprocess.run(argv, env=self.env).returncode != 0:
            raise BuildError(failed)

    def fresh(self, *folders):
        for d in folders if not self.dry else ():
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)

    def preflight(self):
        """What keeps the build from running, one line each."""
        lacks, d = [], self.work
        while not os.path.isdir(d):
            d = os.path.dirname(d)
        free = shutil.disk_usage(d).free >> 20
        if free < NEED_MB:
            lacks.append("needs ~%d GB free for the build, and %s has %d GB; set WORK=<a folder on a bigger disk>"
                         % (NEED_MB // 1000, d, free // 1000))
        if self.free_mb is not None and self.free_mb < NEED_RAM_MB:
            lacks.append("needs ~%.1f GB of free memory and has %.1f GB; close other programs"
                         % (NEED_RAM_MB / 1000, self.free_mb / 1000))
        cc = self.cc.lacks()
        lacks += [cc] if cc else []
        if not self.env.get("C66X_JIT_LIB"):
            lacks += ["needs %s on PATH" % t for t in ("make", "pkg-config") if not shutil.which(t)]
        elif not os.path.isfile(self.lib):
            lacks.append("needs " + self.lib)
        lacks += ["needs %s (./setup.sh makes it)" % f for f in deck.missing_images(self.lay, self.m)]
        if self.m.has_stick and not os.path.isfile(self.stick):
            lacks.append("needs the USB image %s (./setup.sh makes it)" % self.stick)
        return lacks

    def core_library(self):
        if self.env.get("C66X_JIT_LIB"):
            say("prebuilt: " + self.lib)
            return
        libdir = host.posix(self.libdir)
        self.tool(["make", "-C", host.posix(self.c6x), "-j%d" % self.jobs, "O=" + libdir, libdir + "/libc66x.so"],
                  "the DSP core did not build")

    def played(self, rc, tag):
        """Whether the track played. A deck whose auto-load missed sits on the
        browse list: its profile is then the idle DSP, and a module built from
        it leaves all of playback to the interpreter -- it replays EXACT and
        runs no faster than no module."""
        if not self.m.is_rig:
            return rc == 0
        words = re.findall(r"nonzero PCM words (\d+)", host.read_text(self.deck_log(tag)))
        return bool(words) and int(words[-1]) > 0

    def deck_log(self, tag):
        return os.path.join(self.lay.tmp, "bridge-main-%s1.log" % tag)

    def play(self, tag, outputs, knobs):
        """One headless play. The miss is occasional and the next play usually
        loads, so a missed one is run once more, from empty output folders."""
        env = dict(self.env, MODULE="none", AUTOJIT="0", PLAY_S=self.play_s, **knobs)
        self.fresh(*outputs)
        for _ in range(2):
            shown = ["%s=%s" % (k, env[k]) for k in ("MODULE", "AUTOJIT", "PLAY_S", *knobs)]
            say("+ %s warm_jit %s" % (" ".join(shown), tag))
            if self.dry or self.played(chain.run_script("warm_jit", [tag], env), tag):
                return
            if chain.stop_requested():
                raise BuildError("stopped")
            say("the deck did not play the track; trying once more")
            self.fresh(*outputs)
        raise BuildError("the deck never played the track (see %s); run it again" % self.deck_log(tag))

    def profile(self):
        # Decks left running starve the profiled one until it misses its load.
        stale = 0 if self.dry else len(chain.running_qemus())
        if stale:
            raise BuildError("%d QEMU process(es) still running: ./start.sh stop, or end them yourself, "
                             "then run this again" % stale)
        self.play("prof", [self.prof], {"C66X_JIT_PROFILE": self.prof})
        if not self.dry and not _has_profile(self.prof):
            raise BuildError("no profile in %s: the deck did not shut down cleanly" % self.prof)

    def generate(self, profile, out, args):
        self.fresh(out)
        python = nonempty(self.env, "C66X_JIT_PYTHON", sys.executable)
        self.tool([python, self.c6x + "/tools/dsp_jitgen.py", profile, out + "/m", "--lib", self.lib, "--no-cc",
                   *args, "--jobs", str(CHUNKS)], "the generator failed")
        if not self.dry and not glob.glob(os.path.join(glob.escape(out), "m.*.c")):
            raise BuildError("the generator wrote no C into %s" % out)

    def profiles(self):
        """What the generator reads: a folder, or several with commas between."""
        return self.prof

    def generator_args(self):
        args = list(GEN_ARGS)
        if self.m.is_rig:
            # The rig players' DSP program never sets a directed rounding mode,
            # so their float ops compile to plain host ops.
            args += ["--clean-prof", self.prof, "--clean-roots", "2000", "--qprof", self.prof, "--nearest"]
        return args + self.m.dsp_gen_args.split() + (["--fn-nodes", "150"] if self.web else [])

    def compile(self, label, gen, out, jobs, extra=()):
        """Every generated file of `gen` into out/m.so. Object names are
        relative, compiled from inside `out`: gcc names each .gcda after its
        object, and mingw's gcov cannot join an absolute name onto
        -fprofile-dir. Both builds use the same names, so the profile matches."""
        cc = self.cc.argv + FLAGS + ["-I", self.c6x, *extra]
        say("+ %s -c <each of %s/m.*.c>, then -shared -o %s/m.so  (%s)" % (shlex.join(cc), gen, out, label))
        if self.dry:
            return
        sources = sorted(host.native(f) for f in glob.glob(os.path.join(glob.escape(gen), "m.*.c")))
        objects = [os.path.basename(f)[:-2] + ".o" for f in sources]
        kept = [os.path.join(out, o) for o in objects if "%s %s" % (label, o) in self.done]
        for f in glob.glob(os.path.join(glob.escape(out), "*.o")) + [os.path.join(out, "m.so")]:
            if f not in kept:
                chain.remove(f)

        def one(source, obj):
            if os.path.join(out, obj) in kept:
                return 0
            # After Ctrl-C the running compilers end; start no further ones.
            failed = chain.stop_requested() or subprocess.run(cc + ["-c", source, "-o", obj], cwd=out,
                                                              env=self.env).returncode
            if not failed:
                self.finished("%s %s" % (label, obj))
            return failed

        with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
            built = not any(list(pool.map(one, sources, objects)))
        if chain.stop_requested():
            raise BuildError("stopped")
        if not built or subprocess.run(self.cc.argv + ["-shared", *extra, "-o", "m.so", *objects], cwd=out,
                                       env=self.env).returncode != 0:
            raise BuildError("the %s build failed" % label)

    def profile_guided(self):
        if not any(what.startswith("instrumented") for what in self.done):
            self.fresh(self.obj, self.counts)
        self.step("instrumented build", self.compile, "instrumented", self.gen, self.obj, self.jobs,
                  self.cc.instrument(self.counts))
        self.step("training play", self.train)
        # The counts are merged here, where clang needs it, so not before the play.
        self.step("profiled build", lambda: self.compile("profiled", self.gen, self.obj, self.jobs,
                                                         self.cc.use(self.counts, self.tool)))

    def train(self):
        # The counts are written when the deck quits and the module is unloaded.
        # A leftover supplement is generated from what this play still
        # interprets: the instrumented build has the same regions as the
        # profiled one.
        outputs, knobs = [self.counts], {"DSP_TRAIN_MODULE": self.obj + "/m.so"}
        if self.m.dsp_leftover_args:
            outputs.append(self.leftover)
            knobs["C66X_JIT_PROFILE"] = self.leftover
        self.play("train", outputs, knobs)
        if not self.dry:
            n = sum(name.endswith(self.cc.counts[1:]) for _, _, names in os.walk(self.counts) for name in names)
            if not n:
                raise BuildError("the training run wrote no profile (see %s)" % self.deck_log("train"))
            say("  %d profile files" % n)

    def supplement(self, profile, out, args, jobs):
        """Regeneration of the model's extra regions from `profile`: a separate,
        bounded pass that preserves the curated pass's loops and queued
        branches. The core loads it second, so its regions override
        overlapping roots."""
        self.generate(profile, out, args)
        self.compile("supplement", out, out, jobs)

    def supplements(self):
        """Builds the m.extra.so this model or DSP_SUPPLEMENT=1 asks for; its
        path, or "" for none."""
        if self.env.get("DSP_SUPPLEMENT") == "1" and self.m.dsp_supplement_args:
            args = self.m.dsp_supplement_args
            profile = host.native(nonempty(self.env, "DSP_SUPPLEMENT_PROFILE", self.prof))
        elif self.m.dsp_leftover_args:
            args, profile = self.m.dsp_leftover_args, self.leftover
            if not self.dry and not _has_profile(profile):
                raise BuildError("the training run wrote no leftover profile (see %s)" % self.deck_log("train"))
        else:
            return ""
        out = self.path("supplement")
        self.supplement(profile, out, args.split(), int(nonempty(self.env, "DSP_SUPPLEMENT_JOBS", str(min(6, self.jobs)))))
        return out + "/m.so"

    def install(self, extra):
        say("+ install %s/m.so%s and its stamp in %s" % (self.obj, " and " + extra if extra else "", self.dest))
        if self.dry:
            return
        os.makedirs(self.dest, exist_ok=True)
        chain.remove(os.path.join(self.dest, dsp_module.STAMP))
        _replace(self.obj + "/m.so", os.path.join(self.dest, "m.so"))
        chain.remove(os.path.join(self.dest, "m.extra.so"))
        if extra:
            _replace(extra, os.path.join(self.dest, "m.extra.so"))
        dsp_module.write(self.dest, self.stamp())
        for f in glob.glob(os.path.join(glob.escape(self.obj), "*.o")) + [self.progress]:
            chain.remove(f)

    def run(self):
        try:
            self.build()
        except BuildError:
            # What failed may come from a finished step, so the next build repeats them all.
            if not self.dry and not chain.stop_requested():
                chain.remove(self.progress)
            raise
        finally:
            # A folder every user of the PC reads keeps no translated firmware,
            # also not that of a build that failed or was stopped.
            if self.moved and not self.dry and not self.web:
                shutil.rmtree(self.work, ignore_errors=True)

    def build(self):
        started = time.monotonic()
        say("DSP module: work in %s, %d jobs, installs to %s/m.so" % (self.work, self.jobs, self.dest))
        if self.dry:
            say("(dry run: every command is printed, none is run)")
        lacks = self.preflight()
        for line in lacks:
            say(line)
        if lacks and not self.dry:
            raise BuildError("not started (see above)")

        self.resume()
        stage("1/4 the core library")
        self.core_library()
        if self.reuse and _has_profile(self.profiles().split(",")[0]):
            stage("2/4 profile")
            say("using the profile in %s" % self.profiles())
        else:
            stage("2/4 profiling a play with no module (slower than real time)")
            self.step("profile play", self.profile)
        stage("3/4 generating C from the profile")
        self.step("generated C", self.generate, self.profiles(), self.gen, self.generator_args())
        if self.web:
            say("browser module C in %s (%d s); build the page with DSP_MODULE_C=%s"
                % (self.gen, time.monotonic() - started, self.gen))
            return
        stage("4/4 profile-guided build (%d parallel jobs)" % self.jobs)
        self.profile_guided()
        self.install(self.supplements())
        say("installed %s/m.so in %d min; the next start loads it" % (self.dest, (time.monotonic() - started) // 60))


class MixerBuild(Build):
    """The module of an all-in-one player's or a mixer's own DSP. c6747run runs that
    program, and it writes the profile and the counts when it ends."""

    def __init__(self, lay, m, env, dry=False, given=()):
        super().__init__(lay, m, env, dry)
        self.given = [host.native(os.path.abspath(d)) for d in given]
        self.reuse = bool(given)
        self.runner = mixer_dsp.runner_path(self.env) or os.path.join(
            os.path.dirname(self.lib) if lay.packaged else self.libdir, "c6747run" + host.exe_suffix())

    def folder(self):
        return self.m.mixer_module_dir

    def stamp(self):
        return dsp_module.mixer_current(self.lay, self.m)

    def play_steps(self):
        return self.env.get("MIXER_PLAY") or self.m.mixer_play_steps

    def preflight(self):
        lacks = super().preflight()
        image = dsp_module.mixer_image(self.lay, self.m)
        if not os.path.isfile(image):
            lacks.append("needs %s, which an older version did not unpack; %s --firmware <your %s>%s does"
                         % (os.path.basename(image), dsp_module.build_command(self.lay, self.m), self.m.upd[0],
                            " --key <your key file>" if self.m.key == "byok" else ""))
        if self.lay.packaged and not os.path.isfile(self.runner):
            lacks.append("needs " + self.runner)
        if not self.env.get("MIXER_PLAY") and not self.m.mixer_play_steps:
            lacks.append("the %s has no steps that play its mixer (MODEL_MIXER_PLAY_STEPS); set MIXER_PLAY" % self.m.title)
        return lacks

    def core_library(self):
        super().core_library()
        if not self.lay.packaged and not self.env.get("CDJ_MIXER_DSP_RUNNER"):
            bash = host.find_bash() or "bash"
            self.env.update(JOBS=str(self.jobs), C66X_JIT_LIBDIR=self.libdir)
            self.tool([bash, host.posix(os.path.join(self.lay.emu, "build.sh")), "runner"],
                      "the DSP's runner did not build")

    def play(self, tag, outputs, knobs):
        knobs = {"CDJ_MIXER_DSP_PROFILE" if tag == "prof" else "C66X_JIT":
                 self.prof if tag == "prof" else self.obj + "/m.so"}
        env = chain.launcher_env(dict(self.env, CDJ_MIXER_DSP_RUNNER=self.runner, **knobs))
        if env.get("MIXER_PLAY"):
            argv = [host.find_bash() or "bash", "-c", env["MIXER_PLAY"]]
        else:
            argv = [sys.executable, "-m", "launcher.mixer_play"]
            env["MIXER_PLAY_STEPS"] = self.m.mixer_play_steps
        self.fresh(*outputs)
        for again in (False, True):
            say("+ %s %s" % (" ".join("%s=%s" % k for k in knobs.items()), shlex.join(argv)))
            if self.dry or subprocess.run(argv, env=env).returncode == 0:
                return
            if chain.stop_requested():
                raise BuildError("stopped")
            if not again:
                say("the play failed; once more")
                self.fresh(*outputs)
        raise BuildError("the player never played its mixer (see logs/%s-*.log)" % self.m.id)

    def profiles(self):
        for d in self.given:
            if not self.dry and not _has_profile(d):
                raise BuildError("no profile in %s" % d)
        return ",".join(self.given) or self.prof

    def generator_args(self):
        return self.m.mixer_dsp_gen_args.split()

    def supplements(self):
        return ""


def stage(what):
    if chain.stop_requested():
        raise BuildError("stopped")
    say("\n=== %s  (%s)" % (what, time.strftime("%H:%M:%S")))


def _has_profile(folder):
    path = os.path.join(folder, "profile.txt")
    return os.path.isfile(path) and os.path.getsize(path) > 0


def _replace(src, dst):
    shutil.copy2(src, dst + ".new")
    os.replace(dst + ".new", dst)


def _supplement_only(build, profile, out):
    args = nonempty(build.env, "DSP_SUPPLEMENT_ARGS", build.m.dsp_supplement_args).split()
    if not args:
        raise BuildError("no DSP supplement for %s" % build.m.id)
    if not _has_profile(profile):
        raise BuildError("missing private DSP profile: %s" % profile)
    if os.path.exists(out):
        raise BuildError("%s exists: name a new folder" % out)
    started = time.monotonic()
    build.core_library()
    jobs = int(nonempty(build.env, "JOBS", str(min(6, build.jobs))))
    build.supplement(host.native(os.path.abspath(profile)), host.native(os.path.abspath(out)), args, jobs)
    say("supplement built: %s/m.so (%d s, %d jobs)" % (out, time.monotonic() - started, jobs))


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        sys.stdout.write(__doc__[__doc__.index("  usage:"):__doc__.index("\n--preflight only")])
        return 0
    mixer = argv[:1] == ["--mixer"]
    given = [a for a in argv[1:] if not a.startswith("-")] if mixer else []
    argv = [a for a in argv[1:] if a.startswith("-")] if mixer else argv
    supplement = argv[:1] == ["--supplement"]
    options = [] if supplement else argv
    unknown = [a for a in options if a not in ("--reuse-profile", "--web", "--one-step", "--dry-run", "--preflight")]
    if unknown or supplement and len(argv) != 3:
        chain.err("unknown option: %s (--help)" % unknown[0] if unknown else
                  "usage: CDJ_MODEL=<id> build_dsp_supplement.sh <profile folder> <new folder>")
        return 2
    try:
        m = model.load()
    except model.ModelError as e:
        chain.err(str(e))
        return 2
    if mixer and not m.mixer_dsp_gen_args:
        chain.err("%s has no mixer DSP module (MODEL_MIXER_DSP_GEN_ARGS)" % m.id)
        return 2
    env = dict(os.environ, CDJ_MODEL=m.id)
    if mixer:
        given = [d for a in given for d in a.split(",")]
        build = MixerBuild(Layout(), m, env, "--dry-run" in options, given)
    else:
        build = Build(Layout(), m, env, "--dry-run" in options, "--web" in options, "--reuse-profile" in options)
    build.one_step = "--one-step" in options
    if "--preflight" in options:
        lacks = build.preflight()
        for line in lacks:
            say(line)
        return 1 if lacks else 0
    try:
        if supplement:
            _supplement_only(build, host.native(argv[1]), host.native(argv[2]))
        else:
            build.run()
    except StepDone as e:
        say("one step done: %s; run this again for the next" % e)
    except (BuildError, OSError) as e:
        # OSError: a full disk, or an m.so a running deck holds open.
        # "FAILED " at the start of a line is what setup's log check looks for.
        say("FAILED %s" % e)
        return 1
    return 0

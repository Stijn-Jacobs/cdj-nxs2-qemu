# SPDX-License-Identifier: GPL-2.0-or-later
"""Start the player the way setup configured it (cdj.conf): one or two
CDJ-2000NXS2 windows with the controller relay, an older player's window, or
a Linux player's virtual machine, and, if you chose a MIDI controller, the
bridge. Ctrl-C stops everything.

  usage: ./start.sh             start
         ./start.sh --model <id>   start that player (cdj2000nxs2, the default,
                                 an older one, or a Linux player: see docs/models.md);
                                 setup.sh stores the one you chose in cdj.conf
         ./start.sh --app       start with the virtual deck app as the window
                                 (every player that has a face in players/; a player
                                 without one keeps its plain window)
         ./start.sh --web [lan] serve the deck as a web page as well: on this
                                 PC only, or with "lan" on its LAN address with
                                 a key made at each start in the printed URL
                                 (the NXS2 so far)
         ./start.sh --service   boot into the service manual's SERVICE MODE
                                 screen instead of the player (see "Service
                                 mode" in docs/using-the-deck.md)
         ./start.sh --net       give the player a network card to the
                                 internet, for its online features (the
                                 RK3399 Linux players)
         ./start.sh --headphones <device>|off
                                 the player's headphones output on a second
                                 sound device, for this start (see "Headphones"
                                 in docs/using-the-deck.md)
         ./start.sh --stick <drive>
                                 play from the USB stick in this computer, for
                                 this start: its drive letter on Windows (E:),
                                 its place on macOS (/Volumes/NAME), its
                                 partition on Linux (/dev/sdb1). The stick
                                 is only read: what the player writes is gone
                                 when it stops
         ./start.sh --booth     start the mixer and the players of the booth
                                 ./setup.sh --booth made, with the sound
                                 from the mixer, all in one window (--no-app:
                                 a window for each)
         ./start.sh stop        stop the running players from another shell
         ./start.sh --dry-run   show what would be started
  env:   every knob of scripts/run/rig.sh still works (AUDIODEV=, NOSOUND=1,
         GUI_DISPLAY=, PRIO=, TBFAST=0, ...). CDJ_MCU=0 starts an XDJ-AZ
         or OPUS-QUAD without its microcontrollers' own firmware,
         CDJ_MIXER_DSP=0 without its mixer's sound processor.
"""

import glob
import ipaddress
import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import boot_deck, booth_run, chain, conf, controller, deck, dsp_build, dsp_module, firmware, host, mixer_dsp, model, mods, pythons, real_stick, setup, sites, snapshot, units, vm
from .chain import nonempty, say
from .console import stdin_is_tty
from .layout import Layout, commands
from midi import profiles


def _python_cmd(value, default=()):
    """A recorded Python: an absolute path (possibly with spaces, possibly an
    MSYS2 /c/... one) or a command such as "py -3"."""
    if not value:
        return list(default)
    if host.is_file(host.native(value)):
        return [host.native(value)]
    argv = shlex.split(value)
    return argv if argv and shutil.which(argv[0]) else []


def _app_python(lay, c, web=False):
    """The Python the virtual deck app (or with `web`, the web deck, which
    needs no pygame) runs on, or None once it has said what that Python lacks.
    setup installs Pillow and pygame into .venv/, so the app runs there when it
    exists; this interpreter is for setups without one."""
    venv = os.path.join(lay.emu, ".venv", "bin", "python")
    app_py = _python_cmd(c["CDJ_APP_PYTHON"],
                         [venv] if os.access(venv, os.X_OK) else host.python_argv())
    need = "PIL" if web else "pygame, PIL"
    if not lay.packaged and subprocess.run(app_py + ["-c", "import " + need],
                                           capture_output=True).returncode:
        if web:
            chain.err("the web deck needs Pillow in %s:" % " ".join(app_py))
            chain.err("  %s -m pip install Pillow" % " ".join(app_py))
            return None
        chain.err("the virtual deck app needs pygame-ce and Pillow in %s:" % " ".join(app_py))
        chain.err("  %s -m pip install -r requirements.txt   (or: pygame-ce Pillow)" % " ".join(app_py))
        chain.err("or run without --app (the plain deck windows).")
        return None
    return app_py


def _vnc_screens(lay, env, decks):
    """Each deck's screen to a VNC server on loopback and a frame file, for
    the app and the web deck to draw."""
    env["GUI_DISPLAY"] = "vnc"
    vnc_want = int(nonempty(env, "CDJ_APP_VNC_BASE", "5920"))
    # A port another program (or a leftover QEMU) holds makes the display
    # board's QEMU exit at once, and the app then waits for its screen forever.
    vnc_base = host.pick_port_block(vnc_want + 1, int(decks)) - 1
    if vnc_base != vnc_want:
        say("TCP %d+ is reserved or in use here; the deck app's VNC screens use %d+ instead" % (
            vnc_want, vnc_base))
    env["CDJ_APP_VNC_BASE"] = str(vnc_base)
    # Both QEMU and a Windows Python want a native path here.
    env["CDJ_APP_FRAME_DIR"] = env.get("CDJ_APP_FRAME_DIR") or (
        host.native(env["TMPDIR"]) if env.get("TMPDIR") else lay.tmp)


WEB_PORT = 7210
MIXER_APP_PORT = booth_run.PANEL_PORT
# The app's screen ports of a mixer, clear of those a player started at the same moment looks for.
MIXER_VNC_BASE = 5930


def _web_command(lay, c, env, decks, web):
    """(argv, URL) of the web deck; `web` is "1" (this PC) or "lan". None
    once it has said why it cannot run."""
    py = _app_python(lay, c, web=True)
    if py is None:
        return None
    bind = "127.0.0.1"
    if web == "lan":
        bind = host.lan_address()
        if bind is None or not ipaddress.ip_address(bind).is_private:
            chain.err("--web lan: this PC has no private LAN address (%s); try --web alone" % bind)
            return None
        env["CDJ_WEB_TOKEN"] = secrets.token_urlsafe(16)
        if host.is_windows():
            say("Windows may ask whether Python may use the network: allow it on private networks.")
    port = host.pick_tcp_port(WEB_PORT)
    argv = py + host.module("app.web_deck") + ["--decks", decks, "--prefix", c["CDJ_NAME"],
                 "--relay", "127.0.0.1:" + env["RELAY_PORT"], "--vnc-base", env["CDJ_APP_VNC_BASE"],
                 "--frame-dir", env["CDJ_APP_FRAME_DIR"], "--bind", bind, "--port", str(port)]
    url = "http://%s:%d/" % (bind, port)
    if web == "lan":
        url += "?k=" + env["CDJ_WEB_TOKEN"]
    return argv, url


# What build.sh exits with when a build tool is not installed.
NO_TOOLS = 3
# The build.sh phases that make an emulator.
QEMU_PHASES = ("main", "display", "vm", "m68k")


def _stale_builds(lay, env, phases):
    """{phase: build tree} of the build.sh phases whose build is older than its
    sources, judged by scripts/build/source_stamp.sh, which build.sh stamps
    them with."""
    bash = host.find_bash()
    if lay.packaged or not bash:
        return {}
    script = '. "%s"; CDJ_EMU_DIR="%s"; cdj_stale_builds %s' % (
        host.posix(os.path.join(lay.scripts, "build", "source_stamp.sh")), host.posix(lay.emu), " ".join(phases))
    out = subprocess.run([bash, "-c", script], env=env, capture_output=True, text=True).stdout
    return dict(line.split(" ", 1) for line in out.splitlines() if " " in line)


def _build_env(player, env):
    """`env` with what build.sh needs to find this player's builds."""
    if not player.is_linux:
        return env
    return dict(env, GUEST_ARCH=player.guest_arch, LINUX_BUILD=setup.linux_build(),
                QEMU_VM_BUILD=host.posix(vm.build_tree(env)))


def stale_builds(lay, player, env):
    """{build.sh phase: [what is older than its sources]} of the emulators the
    player runs on and, of a Linux player, its guest kernel and stand-in."""
    phases = vm.build_phases(player, env) if player.is_linux else [p for p in player.build if p in QEMU_PHASES]
    # Side by side: on Windows each takes a second or two.
    with ThreadPoolExecutor() as pool:
        guest = pool.submit(vm.stale_guest, lay, player.guest_arch) if player.is_linux else None
        stale = {phase: [tree] for phase, tree in _stale_builds(lay, _build_env(player, env), phases).items()}
        if guest and guest.result():
            stale["linux"] = guest.result()
    return stale


def builds_current(lay, player, env):
    """Whether the emulators of `player` are as new as their sources. When not,
    says which are older and the command that builds them, and builds nothing
    itself: a mixer and a booth only start (STALE_CHECK=0: the old build)."""
    stale = stale_builds(lay, player, env) if env.get("STALE_CHECK", "1") == "1" else {}
    if stale:
        chain.err("the %s's emulator is older than its source." % player.title)
        chain.err("  ./build.sh %s   builds it again" % " ".join(stale))
        chain.err("  STALE_CHECK=0   before the command starts the old build")
    return not stale


def _rebuild_if_stale(lay, player, env, dry):
    """The boards and patches are compiled into the QEMU binaries, so after a
    pull that changed them the decks would run the old code; a Linux player's
    guest kernel and stand-in and the mixer DSP's runner likewise. Rebuilds
    what is older than its sources, so a stale build never runs silently.
    A build whose tools are not installed is kept, with what to install said.
    False only when the rebuild ran and failed. STALE_CHECK=0 skips the
    check."""
    if player.is_mixer:
        return builds_current(lay, player, env) or dry
    if env.get("STALE_CHECK", "1") != "1":
        return True
    stale = stale_builds(lay, player, env)
    if not stale:
        return True
    phases = list(stale)
    shown = ("GUEST_ARCH=%s " % player.guest_arch if "linux" in stale else "") + "./build.sh " + " ".join(phases)
    say("the emulator's source has changed since it was last built:")
    for path in sum(stale.values(), []):
        say("    " + path)
    if dry:
        say("%s would run to pick the changes up" % shown)
        return True
    slow = "vm" in stale or any(p.endswith("/Image") for p in stale.get("linux", []))
    say("rebuilding now (%s), or set STALE_CHECK=0 to start the old build:" % (
        "up to 30 min" if slow else "a few minutes"))
    env = _build_env(player, env)
    for phase in phases:
        code = subprocess.run([host.find_bash(), host.posix(os.path.join(lay.emu, "build.sh")), phase],
                              env=env).returncode
        if code == NO_TOOLS:
            say("starting with the old build (%s) until the tools above are installed" % ", ".join(
                os.path.basename(p.rstrip("/")) for p in stale[phase]))
        elif code:
            chain.err("the rebuild failed (./build.sh %s); STALE_CHECK=0 ./start.sh starts the old build" % phase)
            return False
        elif phase in QEMU_PHASES:
            env = dict(env, PATCHED="1")        # the next one finds hw/patches/ applied
    return True


def _net_backend_ok(qemu):
    """True when this QEMU has the 'user' (slirp) netdev that --net needs. A vm
    QEMU built without libslirp lists no 'user' backend. The Arm QEMUs have no
    default machine and without one print no list."""
    try:
        out = subprocess.run([qemu, "-M", "none", "-netdev", "help"], capture_output=True, text=True)
    except OSError:
        return False
    return "user" in (out.stdout + out.stderr).split()


_LIBSLIRP_HINT = ("install libslirp (macOS: brew install libslirp; "
                  "Debian/Ubuntu: apt install libslirp-dev) and retry, or start without --net; "
                  "MSYS2's MINGW64 has no libslirp, so on Windows --net is not available yet")


def _ensure_net_backend(lay, player, env, dry):
    """--net puts the player behind QEMU's 'user' (slirp) NAT. A vm QEMU built
    before libslirp was required has no such backend; rebuild it (./build.sh vm)
    and re-check. False when it is still missing (libslirp absent)."""
    if dry:
        return True
    qemu = vm.qemu_binary(lay, player.guest_arch, env)
    if qemu and _net_backend_ok(qemu):
        return True
    if lay.packaged:
        chain.err("--net does not work in this package: its QEMU was built without libslirp (MSYS2 has none for "
                  "Windows); start without --net")
        return False
    say("the virtual machine's QEMU has no 'user' network backend, which --net needs; rebuilding it")
    if subprocess.run([host.find_bash(), host.posix(os.path.join(lay.emu, "build.sh")), "vm"],
                      env=env).returncode != 0:
        chain.err("the vm QEMU build failed; " + _LIBSLIRP_HINT)
        return False
    qemu = vm.qemu_binary(lay, player.guest_arch, env)
    if qemu and _net_backend_ok(qemu):
        return True
    chain.err("the rebuilt QEMU still has no 'user' backend; " + _LIBSLIRP_HINT)
    return False


def _finish_setup(lay, player, missing, dry, named):
    """Says what setup has not made for the player yet (setup.gaps) and, at a
    terminal, offers to run setup now: True once it has made everything.
    `named`: the player came from --model rather than cdj.conf."""
    chain.err("the %s is not set up yet: it still needs %s. Run ./setup.sh to finish it."
              % (player.title, setup.describe(player, missing)))
    if not named and "build" in missing and len(missing.get("firmware", ())) == len(player.images):
        chain.err("(cdj.conf names the %s; for another player: ./setup.sh --model <id>)" % player.title)
    if dry or not stdin_is_tty():
        return False
    try:
        ans = input(commands("run ./setup.sh now? [Y/n] ")).strip() or "y"
    except EOFError:
        print()
        return False
    if ans[:1] not in "Yy" or setup.main(["--model", player.id], start_after=False) != 0:
        return False
    return not setup.gaps(lay, player, setup.start_env(conf.load(lay.conf)))


def _offer_faster_module(lay, player, env, dry):
    """The installed DSP module still loads, but the generator has since got
    faster. Asks once per revision, and only at a terminal."""
    if (dry or not player.builds_dsp_module or not stdin_is_tty()
            or env.get("C66X_JIT") or env.get("MODULE") == "none" or not dsp_module.upgrade_due(lay, player)):
        return
    say("the DSP module for the %s was built by an older generator; a new one runs faster." % player.title)
    try:
        ans = input("build it now (about %d minutes)? [y/N] " % dsp_build.build_minutes(
            dsp_build.wanted_jobs(env, host.free_memory_mb()))).strip().lower()
    except EOFError:
        print()
        return
    if ans[:1] != "y":
        dsp_module.decline_upgrade(lay, player)
        say("keeping the old module (%s builds the faster one)" % dsp_module.build_command(lay, player))
        return
    if subprocess.run(chain.launcher_argv() + ["run", "dsp_build"],
                      env=chain.launcher_env(dict(env, CDJ_MODEL=player.id))).returncode != 0:
        chain.err("the DSP module build failed; starting with the old one")


def _rig_log(env):
    """The rig's log behind the virtual deck, in logs/. Every player of a booth
    is a start of its own, so each has its own."""
    n = env.get("CDJ_BOOTH_PLAYER")
    return "booth-ch%s-rig.log" % n if n else "rig.log"


def _warn_about_module(lay, player, env):
    """Behind the virtual deck the rig writes to logs/rig.log, so what it says
    about a DSP module that is missing or no longer fits is said here too."""
    if env.get("C66X_JIT") or env.get("MODULE"):
        return
    notice = dsp_module.check(lay, player).notice
    if notice:
        chain.warn_banner(*notice)


# cdj.conf: the players whose start no longer asks to build the DSP module.
NEVER_ASK_DSP = "CDJ_NO_DSP_QUESTION"


def _offer_mixer_module(lay, player, env, dry):
    """An all-in-one about to start with the simple mix because its mixer has no
    DSP module (mixer_dsp.settle said so): at a terminal, and where this PC can
    build it, offers to do that now and starts with the player's own mixer.
    "never" is remembered for this player in cdj.conf."""
    if (dry or not stdin_is_tty() or env.get(mixer_dsp.TOLD) != "1"
            or chain.running_qemus()):       # a running player would starve the build's own play
        return
    values = conf.load(lay.conf)
    never = values.get(NEVER_ASK_DSP, "").split()
    if player.id in never:
        return
    cmd = chain.launcher_argv() + ["run", "dsp_build", "--mixer"]
    build_env = chain.launcher_env(dict(os.environ, CDJ_MODEL=player.id))
    if subprocess.run(cmd + ["--preflight"], capture_output=True, env=build_env).returncode != 0:
        return
    minutes = dsp_build.build_minutes(dsp_build.wanted_jobs(env, host.free_memory_mb()))
    try:
        ans = input("build the DSP module now (about %d to %d minutes; later: %s)? [y/N/never] "
                    % (minutes, minutes + 10, dsp_module.build_command(lay, player))).strip().lower()
    except EOFError:
        print()
        return
    if ans == "never":
        conf.save(lay.conf, dict(values, **{NEVER_ASK_DSP: " ".join(never + [player.id])}))
        say("the start does not ask this again for the %s" % player.title)
    if ans[:1] != "y":
        return
    if subprocess.run(cmd, env=build_env).returncode != 0:
        chain.err("the DSP module build failed; starting with the simple mix")
        return
    del env["CDJ_MIXER_DSP"], env[mixer_dsp.TOLD]
    mixer_dsp.settle(lay, player, env)


def _deck_qemus():
    """The process ids of the SH players' QEMUs that run now."""
    return {pid for pid, name in chain.running_qemus().items() if name.startswith("qemu-system-sh4")}


def _end(pid):
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def stop(lay):
    """Ask every running rig to stop its decks in order, then end those of
    their QEMUs that are still there. What starts after the request runs on."""
    qemus = _deck_qemus()
    # A Linux player's QEMU is a stock one, so only the one start ran is ended.
    for f in glob.glob(os.path.join(lay.tmp, "cdj-vm-*.pid")):
        pid = chain.RunFile.read(f)
        if pid:
            _end(int(pid))
    runs = {f: chain.RunFile.read(f) for f in glob.glob(os.path.join(lay.tmp, "cdj-run-*"))}
    runs = {f: request for f, request in runs.items() if request}
    for request in runs.values():
        open(request, "a").close()
    deadline = time.time() + 75
    while any(chain.RunFile.read(f) == request for f, request in runs.items()) and time.time() < deadline:
        time.sleep(0.5)
    for pid in qemus & _deck_qemus():
        _end(pid)
    say("stopped.")
    return 0


def main(argv):
    dry, app, service, model_id, web, net, phones = False, None, None, "", "", False, ""
    booth, lay, drive = False, Layout(), ""
    args = iter(argv)
    for a in args:
        if a == "stop":
            return stop(lay)
        if a == "--dry-run":
            dry = True
        elif a == "--app":
            app = True
        elif a == "--no-app":
            app = False
        elif a == "--web":
            web = "1"
        elif a == "lan" and web:
            web = "lan"
        elif a == "--service":
            service = True
        elif a == "--no-service":
            service = False
        elif a == "--net":
            net = True
        elif a == "--booth":
            booth = True
        elif a == "--headphones":
            phones = next(args, "")
            if not phones:
                chain.err("--headphones needs a sound device or off")
                return 2
        elif a == "--stick":
            drive = next(args, "")
            if not drive:
                chain.err("--stick needs the drive of a USB stick in this computer, such as E:, /Volumes/NAME or /dev/sdb1")
                return 2
        elif a == "--model":
            model_id = next(args, "")
            if not model_id:
                chain.err("--model needs a player (one of: %s)" % " ".join(model.list_models()))
                return 2
        elif a in ("-h", "--help"):
            usage, knobs = __doc__[__doc__.index("  usage:"):].split("  env:", 1)
            sys.stdout.write(commands(usage + "  env:" + knobs))
            return 0
        else:
            chain.err("unknown argument: %s (./start.sh --help)" % a)
            return 2
    if booth and model_id:
        chain.err("--booth starts the mixer and players ./setup.sh --booth chose, so it takes no --model")
        return 2
    if booth and drive:
        chain.err("--stick is for a player on its own, so --booth does not take it")
        return 2
    if booth and dry:
        return booth_run.main(lay, conf.load(lay.conf, warn=chain.err), dry, app)
    if not os.path.isfile(lay.conf):
        chain.err("no cdj.conf yet -- run ./setup.sh first (it builds, prepares the firmware")
        chain.err("and the USB stick, and asks how you want the decks set up).")
        return 1
    values = conf.load(lay.conf, warn=chain.err)
    if booth:
        return booth_run.main(lay, values, dry, app)
    c = conf.with_start_defaults(values)
    if os.environ.get("CDJ_BOOTH_PLAYER"):
        c.update(booth_run.player_settings(os.environ, c))
    if os.environ.get("CDJ_BOOTH_SPEAKERS"):
        c["CDJ_AUDIO"] = "1"    # a booth's mixer: cdj.conf's "sound" is of a player on its own
    if os.environ.get("CDJ_APP_ATTACH"):
        app = True              # drawn in the booth's window
    if phones:
        c["CDJ_HEADPHONES"] = phones
    try:
        player = model.load(model_id or c["CDJ_MODEL"] or None)
    except model.ModelError as e:
        chain.err(str(e))
        return 2
    missing = setup.gaps(lay, player, setup.start_env(values))
    if ((player.supports("stick_folder") and nonempty(os.environ, "MEDIA_MODE", "img") != "img")
            or (player.supports("stick_image") and os.environ.get("MEDIA_IMG_SRC"))):
        missing.pop("stick", None)
    if drive:
        missing.pop("stick", None)
    if missing:
        return main(argv) if _finish_setup(lay, player, missing, dry, bool(model_id)) else 1
    flags = _leave_out_unsupported(player, c, {"app": app, "web": web, "service": service, "net": net})
    app, web, service, net = flags["app"], flags["web"], flags["service"], flags["net"]
    if drive and not _real_stick(player, drive):
        return 1
    left_off = mods.left_off(lay, player.id, c, os.environ)
    if left_off:
        say("not made for the %s, so left off: %s (docs/mods.md)" % (player.title, ", ".join(m.key for m in left_off)))
    offered = mods.load(lay, player.id)
    alone = mods.missing_need(offered, mods.chosen(offered, c, os.environ))
    if alone:
        chain.err(alone + " (./setup.sh --reconfigure)")
        return 1
    if app and not player.is_rig and not player.app_face:
        say("the virtual deck app has no face for the %s yet; starting its plain window" % player.title)
    differ = firmware.differing_images(model.extract_dir(lay, player), player)
    off = [] if player.is_linux else sites.find(lay, player).switched_off(player)
    if differ or off:
        chain.warn_banner("The installed firmware is not the supported update (unsupported, may not boot):",
                          *(["Not the v%s images: %s" % (player.fw_version, " ".join(differ))] if differ else []),
                          *(["Switched off for it:"] + ["  - " + line for line in off] if off else []))
    if player.launch == "vm":
        env = dict(lay.runtime_env() if lay.packaged else {}, **os.environ)
        env.update(DJLINK=c["CDJ_DJLINK"], GROUP=c["CDJ_GROUP"])
        mixer_dsp.settle(lay, player, env)
        if c["CDJ_AUDIO"] != "1":
            env["NOSOUND"] = "1"
        env.update(CDJ_HEADPHONES=c["CDJ_HEADPHONES"], CDJ_MASTER=c["CDJ_MASTER"])
        for k in ("QEMU_BUILD", "QEMU_EB_BUILD", "CDJ_CABINET"):
            if c[k]:
                env[k] = c[k]
        mods.apply(mods.load(lay, player.id), c, env)
        if not _rebuild_if_stale(lay, player, env, dry):
            return 1
        _offer_mixer_module(lay, player, env, dry)
        if net and not _ensure_net_backend(lay, player, env, dry):
            return 1
        use_app = (c["CDJ_APP"] == "1" if app is None else app) and bool(player.app_face)
        app_cmd = _face_app(lay, c, player, env) if use_app else []
        if app_cmd is None:
            return 1
        bridge = _vm_bridge(lay, player, c)
        return vm.start(player, env, dry, bridge, app_cmd, net)
    if not player.is_rig:
        # A board without a screen has the app's window or none.
        use_app = (c["CDJ_APP"] == "1" or not player.has_window) if app is None else app
        if player.is_mixer and not player.has_audio:
            say(player.silent_note)
        elif player.is_mixer and not os.environ.get("CDJ_BOOTH_DSP"):
            say("the %s alone has nothing to play: ./start.sh --booth starts it with players." % player.title)
        return _start_deck(lay, player, c, dry, use_app and bool(player.app_face))
    if app is None:
        # The packaged program's window is the virtual deck app unless the
        # settings say otherwise.
        app = c["CDJ_APP"] == "1" or (lay.packaged and "CDJ_APP" not in values)
    if service is None:
        service = nonempty(os.environ, "SERVICE", "0") == "1" or c["CDJ_SERVICE"] == "1"
    env = dict(os.environ)
    env["SERVICE"] = "1" if service else "0"
    # mods.apply applies every mod's own cdj.conf choice (high_fps,
    # live_clock, ...) unless the caller's own environment already set that
    # knob. SERVICE MODE is not a mod (see above): it has no folder in mods/.
    mods.apply(mods.load(lay, player.id), c, env)
    for k in ("QEMU_BUILD", "QEMU_EB_BUILD"):
        if c[k]:
            env[k] = c[k]
    if lay.packaged:
        env["MAIN_QEMU"], env["GUI_QEMU"] = lay.qemu_binaries()
    env.update(RELAY_PORT=c["CDJ_RELAY_PORT"], DJLINK=c["CDJ_DJLINK"], GROUP=c["CDJ_GROUP"])
    # setup.sh already steered CDJ_RELAY_PORT clear, but another player can have
    # it now, and Windows reserves new ranges on every boot. Pick it here, for as
    # long as this start runs.
    if not env.get("CDJ_BOOTH_RELAY"):      # a booth has picked it, and told the others
        want = int(env["RELAY_PORT"])
        env["RELAY_PORT"] = str(host.pick_tcp_port(want))
        if env["RELAY_PORT"] != str(want):
            say("TCP %s is reserved or in use here; the controller relay uses %s instead" % (
                want, env["RELAY_PORT"]))
    # This is now the port every consumer gets told (below, and live.py's own
    # spawn of the relay): live.py must not re-pick on its own, or a port that
    # drifted between the two checks reaches the app/bridge but not the relay
    # that actually bound (RELAY_PORT_FIXED tells it this one is already good).
    env["RELAY_PORT_FIXED"] = "1"
    # rig.py only warns about Pro DJ Link's own UDP port (it is equality-tested
    # against master's rig.sh, which does the same); steer it here instead, the
    # way setup.sh already does once at setup time.
    if host.is_windows() and env["DJLINK"] == "1":
        host_ip, _, gport = env["GROUP"].rpartition(":")
        fixed = host.pick_udp_port(int(gport))
        if fixed != int(gport):
            say("UDP %s is reserved by Windows; Pro DJ Link uses %d instead" % (gport, fixed))
            env["GROUP"] = "%s:%d" % (host_ip, fixed)
    if c["CDJ_AUDIO"] != "1":
        env["NOSOUND"] = "1"
    # One frame of 24 hours: the rig lives until Ctrl-C and writes nothing per frame.
    for k, v in (("FRAMES", "1"), ("MOTION_MS", "86400000"), ("AUTOLOAD", "0")):
        env[k] = nonempty(env, k, v)
    decks = "2" if c["CDJ_DECKS"] == "2" else "1"
    # Both decks otherwise boot as PLAYER No. 1, and identical claims deadlock
    # Pro DJ Link's device-number negotiation forever (see boot_deck.py). A
    # caller's own PLAYERNO wins; rig.sh/live.sh have no such default, since
    # they are the developer-facing knobs this one sets for a plain start.
    if decks == "2" and env["DJLINK"] == "1":
        env["PLAYERNO"] = nonempty(env, "PLAYERNO", "%N%")
    launch = chain.script_argv("live_linked" if decks == "2" else "live", [c["CDJ_NAME"], decks])

    if not _rebuild_if_stale(lay, player, env, dry):
        return 1
    _offer_faster_module(lay, player, env, dry)
    if app:
        _warn_about_module(lay, player, env)

    # The virtual deck app (app/virtual_deck.py) and the web deck
    # (app/web_deck.py) replace the display board's QEMU window: each deck's
    # screen goes to a VNC server on loopback and a frame file, and they draw
    # the player around it.
    app_cmd, web_cmd = [], []
    if app or web:
        _vnc_screens(lay, env, decks)
    if web:
        got = _web_command(lay, c, env, decks, web)
        if got is None:
            return 1
        web_cmd, web_url = got
    if app:
        app_py = _app_python(lay, c)
        if app_py is None:
            return 1
        # Where boot_deck.py logs each display board, for the app to point at
        # when a deck's screen never comes.
        env["CDJ_APP_GUI_LOGS"] = host.posix(nonempty(env, "LOGDIR", lay.tmp))
        env["CDJ_APP_LOG"] = env.get("CDJ_APP_LOG") or os.path.join(lay.logs, "app.log")
        app_cmd = app_py + host.module("app.virtual_deck") + ["--decks", decks,
                            "--prefix", c["CDJ_NAME"], "--relay", "127.0.0.1:" + env["RELAY_PORT"],
                            "--vnc-base", env["CDJ_APP_VNC_BASE"], "--frame-dir", env["CDJ_APP_FRAME_DIR"]]
        if player.app_face:
            app_cmd += ["--model", player.app_face]

    bridge = []
    py = _midi_python(lay, c) if c["CDJ_CONTROLLER"] != "none" else []
    if py:
        bridge = py + ["-u"] + host.module("midi.bridge") + ["--controller", c["CDJ_CONTROLLER"],
                       "--relay", "127.0.0.1:" + env["RELAY_PORT"], "--prefix", c["CDJ_NAME"]]

    say("decks: %s (%s)   Pro DJ Link: %s   sound: %s   controller: %s   window: %s%s" % (
        decks, c["CDJ_NAME"], "on " + env["GROUP"] if env["DJLINK"] == "1" else "off",
        "on" if c["CDJ_AUDIO"] == "1" else "off", c["CDJ_CONTROLLER"], "virtual deck app" if app else "browser" if web else "QEMU",
        "   SERVICE MODE" if service else ""))
    if dry:
        say("would run:  RELAY_PORT=%s DJLINK=%s GROUP=%s%s%s%s %s" % (
            env["RELAY_PORT"], env["DJLINK"], env["GROUP"], " NOSOUND=1" if env.get("NOSOUND") == "1" else "",
            " QEMU_BUILD=" + env["QEMU_BUILD"] if env.get("QEMU_BUILD") else "",
            " SERVICE=1" if service else "", _shown(launch)))
        if bridge:
            say("and:        %s > logs/bridge.log" % " ".join(shlex.quote(a) for a in bridge))
        if app_cmd:
            say("with:       GUI_DISPLAY=vnc CDJ_APP_VNC_BASE=%s, then %s"
                % (env["CDJ_APP_VNC_BASE"], " ".join(shlex.quote(a) for a in app_cmd)))
        if web_cmd:
            say("web deck:   %s > logs/web.log" % " ".join(shlex.quote(a) for a in web_cmd))
        return 0
    boot_deck.claim_names(lay, env, [c["CDJ_NAME"] + str(n + 1) for n in range(int(decks))])
    if web_cmd:
        say("deck in the browser: %s" % web_url)
    return run(lay, env, launch, bridge, app_cmd, web_cmd)


# How start leaves out a feature the player does not support: the cdj.conf
# keys it resets and the environment knobs it drops (a flag is cleared).
_CONF_OFF = {"two_decks": {"CDJ_DECKS": "1"}, "djlink": {"CDJ_DJLINK": "0"}, "app": {"CDJ_APP": "0"},
             "service": {"CDJ_SERVICE": "0"}, "midi": {"CDJ_CONTROLLER": "none"},
             "headphones": {"CDJ_HEADPHONES": "off"}}
_KNOBS_OFF = {"service": ("SERVICE",), "snapshot": ("SNAPSHOT",), "stick_image": ("MEDIA_IMG_SRC", "MEDIA_IMG_SRC2"),
              "stick_folder": ("MEDIA_MODE",), "prio": ("PRIO",)}


def _leave_out_unsupported(player, c, flags):
    """Says, one line each, which model.FEATURES this start is asked for (by
    cdj.conf `c`, the flags {app, web, service, net} or the environment) that
    the player does not support, and leaves them out. Returns the flags."""
    env = os.environ
    asked = {"two_decks": c["CDJ_DECKS"] == "2", "djlink": c["CDJ_DJLINK"] == "1",
             "app": c["CDJ_APP"] == "1" if flags["app"] is None else flags["app"],
             "web": bool(flags["web"]),
             "service": (c["CDJ_SERVICE"] == "1" or env.get("SERVICE") == "1") if flags["service"] is None
             else flags["service"],
             "net": flags["net"],
             "midi": c["CDJ_CONTROLLER"] != "none", "headphones": c["CDJ_HEADPHONES"] != "off",
             "snapshot": bool(env.get("SNAPSHOT")),
             "stick_image": bool(env.get("MEDIA_IMG_SRC") or env.get("MEDIA_IMG_SRC2")),
             "stick_folder": nonempty(env, "MEDIA_MODE", "img") != "img", "prio": bool(env.get("PRIO"))}
    for feature in model.FEATURES:
        if asked[feature] and not player.supports(feature):
            say("%s is not supported on the %s; starting without it" % (model.FEATURES[feature], player.title))
            c.update(_CONF_OFF.get(feature, {}))
            for knob in _KNOBS_OFF.get(feature, ()):
                env.pop(knob, None)
            if feature in flags:
                flags[feature] = False
    return flags


def _real_stick(player, drive):
    """Has this start play from the stick in `drive`, served for as long as this
    program runs. False once it has said why it cannot."""
    if not player.has_stick:
        chain.err("the %s takes no USB stick" % player.title)
        return False
    if os.environ.get("SNAPSHOT") and not snapshot.cold(os.environ):
        chain.err("SNAPSHOT: a saved start holds the stick it was made with; start without it to use --stick")
        return False
    try:
        disk = real_stick.Disk(drive)
    except real_stick.NoStick as e:
        chain.err("the stick in %s cannot be used: %s" % (drive, e))
        return False
    say("USB stick: %s, %s, %.1f GB, only read: what the player writes to it is gone when it stops"
        % (drive, disk.system.upper(), disk.size / 1e9))
    if disk.system == "exfat" and not units.reads_exfat(player.id):
        chain.warn_banner("This stick is formatted exFAT, and the %s is not on rekordbox's list" % player.title,
                          "of players that read it: it may not see the stick at all. FAT32 works on every player.")
    os.environ.update(MEDIA_IMG_SRC=real_stick.Server(disk).url, MEDIA_MODE="img", CDJ_COLD="1")
    os.environ.pop("SNAPSHOT", None)
    return True


def _midi_python(lay, c):
    """The Python the controller bridge runs on, the one setup recorded (on
    Windows a native one), or [] once it has said that it is missing."""
    py = _python_cmd(c["CDJ_MIDI_PYTHON"], host.python_argv() if lay.packaged else ())
    if not py:
        say("controller '%s' is configured but the Python with mido +" % c["CDJ_CONTROLLER"])
        say("python-rtmidi (%s) is not there; starting" % (c["CDJ_MIDI_PYTHON"] or "none recorded"))
        say("without it (install them, then ./setup.sh)")
        return py
    trouble = pythons.midi_trouble(py)
    if trouble:
        say("starting without the controller '%s': %s" % (c["CDJ_CONTROLLER"], trouble))
        return []
    return py


def _alone(lay, player):
    """The bridge's --booth for one Linux player, which takes its lines at --relay."""
    return "1:%s:%s:0" % (player.id, booth_run.tag(lay, 0, player))


def _vm_bridge(lay, player, c):
    """The controller bridge's command for a Linux player, which takes its
    lines on the player's panel port (vm.start adds it), or None."""
    if c["CDJ_CONTROLLER"] == "none":
        named = [name for name, _ in profiles.available()]
        own = any(vm.mapping(lay, player, name) for name in named)
        if own or any(vm.plays_alone(player, name) for name in named):
            say("a MIDI controller can play the %s: ./setup.sh --reconfigure sets one up, or run" % player.title)
            say("midi/bridge.py --controller <name> %s --relay 127.0.0.1:<the panel port below>" % (
                "--model " + player.id if own else "--booth " + _alone(lay, player)))
        return None
    mapping = vm.mapping(lay, player, c["CDJ_CONTROLLER"])
    alone = not mapping and vm.plays_alone(player, c["CDJ_CONTROLLER"])
    if not mapping and not alone:
        say("controller '%s' has no mapping for the %s; starting without it" % (c["CDJ_CONTROLLER"], player.title))
        return None
    py = _midi_python(lay, c)
    if not py:
        return None
    py += ["-u"] + host.module("midi.bridge") + ["--controller", c["CDJ_CONTROLLER"]]
    if alone:
        return py + ["--booth", _alone(lay, player)]
    return py + ["--mapping", mapping, "--model", player.id]


def _start_deck(lay, player, c, dry, app=False):
    """An older player: one window, none of the NXS2 rig around it. With the
    app, its screen goes to a VNC server and the app draws the player around
    it, sending the drawn keys to the panel socket the host keyboard uses."""
    env = dict(os.environ)
    if lay.packaged:
        env["MAIN_QEMU"] = lay.packaged_qemu(player.main_arch)
        if player.dsps:
            # Their runner is beside the DSP core.
            env.setdefault("C66X_JIT_LIB", lay.runtime_env()["C66X_JIT_LIB"])
    elif not env.get("MAIN_QEMU"):
        for k in ("QEMU_BUILD", "QEMU_EB_BUILD"):
            if c[k]:
                env[k] = c[k]
    env.update(DJLINK=c["CDJ_DJLINK"], GROUP=c["CDJ_GROUP"])
    if player.supports("djlink"):
        say("Pro DJ Link: %s" % ("on " + env["GROUP"] if env["DJLINK"] == "1" else "off"))
    mods.apply(mods.load(lay, player.id), c, env)
    if c["CDJ_AUDIO"] != "1":
        env["NOSOUND"] = "1"
    if not _rebuild_if_stale(lay, player, env, dry):
        return 1
    _offer_faster_module(lay, player, env, dry)
    decks = 2 if c["CDJ_DECKS"] == "2" else 1
    if app and decks > 1:
        # The app sends every key to the one panel port it is given.
        say("the virtual deck app drives one older deck so far; starting the %d plain windows" % decks)
        app = False
    app_cmd, relays, bridge = [], [], []
    booth_relay = env.get("CDJ_BOOTH_RELAY", "")
    if not player.is_mixer and (booth_relay or c["CDJ_CONTROLLER"] != "none"):
        relays, bridge = _deck_relays(lay, player, c, env, decks, booth_relay)
    # A mixer's controls go to its panel stand-in (launcher/mixer_relay.py): the
    # window's, and in a booth, which names the port, its controller's.
    fed = mixer_dsp.panel_fed(player)
    port = nonempty(env, "CDJ_BOOTH_PANEL", "") if fed else ""
    if fed and (app or port):
        port = port or str(host.pick_tcp_port(MIXER_APP_PORT))
        env["CDJ_MIXER_APP"] = "%s:%s" % (booth_run.tag(lay, 0, player), port)
    if app:
        app_cmd = _face_app(lay, c, player, env)
        if app_cmd is None:
            return 1
        if fed:
            app_cmd += ["--relay", "127.0.0.1:" + port]
            return deck.start(player, env, dry, app_cmd, decks)
        if relays:
            # The relay has the panel's ports; the app is one more client of it.
            app_cmd += ["--panel-port", "0", "--relay", "127.0.0.1:%d" % relays[0][1]]
            return deck.start(player, env, dry, app_cmd, decks, relays, bridge)
        env["CDJ_PANEL_KEYSOCK"] = nonempty(env, "CDJ_PANEL_KEYSOCK", str(deck.free_udp_block(deck.PANEL_KEY_PORT)))
        env["CDJ_PANEL_STATESOCK"] = nonempty(env, "CDJ_PANEL_STATESOCK",
                                              str(deck.free_udp_block(deck.PANEL_STATE_PORT)))
        app_cmd += ["--panel-port", env["CDJ_PANEL_KEYSOCK"], "--state-port", env["CDJ_PANEL_STATESOCK"]]
    return deck.start(player, env, dry, app_cmd, decks, relays, bridge)


def _deck_relays(lay, player, c, env, decks, booth_relay):
    """([(tag, port)] of each deck's relay, the controller's command or []),
    with the panel ports they take in `env`. In a booth, which gives the port,
    the controller is the booth's own."""
    bridge = []
    if not booth_relay:
        bridge = _midi_python(lay, c)
        if not bridge:
            return [], []
    for knob, wanted in (("CDJ_PANEL_KEYSOCK", deck.PANEL_KEY_PORT), ("CDJ_PANEL_STATESOCK", deck.PANEL_STATE_PORT)):
        env[knob] = nonempty(env, knob, str(deck.free_udp_block(wanted, decks)))
    relays, port = [], int(booth_relay or c["CDJ_RELAY_PORT"])
    for n in range(1, decks + 1):
        port = port if booth_relay else host.pick_tcp_port(port)
        relays.append(("%s%d" % (c["CDJ_NAME"], n), port))
        port += 1
    if bridge:
        bridge = bridge + ["-u"] + host.module("midi.bridge") + ["--controller", c["CDJ_CONTROLLER"]]
        for n, (tag, port) in enumerate(relays, 1):
            bridge += ["--booth", "%d:%s:%s:%d" % (n, player.id, tag, port)]
    return relays, bridge


def _face_app(lay, c, player, env):
    """The virtual deck app's command for a player with a face file, with the
    player's screen moved to a VNC server on loopback (GUI_DISPLAY in env);
    the caller adds where the app finds the panel. None once it has said what
    the app's Python lacks."""
    app_py = _app_python(lay, c)
    if app_py is None:
        return None
    vnc_want = int(nonempty(env, "CDJ_APP_VNC_BASE", str(MIXER_VNC_BASE if player.is_mixer else 5920)))
    vnc_base = host.pick_port_block(vnc_want + 1, 1) - 1    # deck N's port is the base + N
    if vnc_base != vnc_want:
        say("TCP %d+ is reserved or in use here; the deck app's VNC screen uses %d+ instead" % (
            vnc_want, vnc_base))
    env["GUI_DISPLAY"] = "vnc=127.0.0.1:%d" % (vnc_base + 1 - 5900)
    env["CDJ_APP_LOG"] = env.get("CDJ_APP_LOG") or os.path.join(lay.logs, player.id + "-app.log")
    return app_py + host.module("app.virtual_deck") + ["--model", player.app_face,
                     "--decks", "1", "--prefix", c["CDJ_NAME"], "--vnc-base", str(vnc_base)]


def _shown(argv):
    if os.path.basename(argv[0]).startswith("bash"):
        argv = ["bash"] + argv[1:]
    return " ".join(argv)


def run(lay, env, launch, bridge, app_cmd, web_cmd=()):
    os.makedirs(lay.logs, exist_ok=True)
    # A booth names the file it stops this player by.
    env["LAUNCHER_STOP_FILE"] = chain.stop_file() or "%s/cdj-stop-%d" % (lay.tmp, os.getpid())
    chain.remove(env["LAUNCHER_STOP_FILE"])
    env = chain.launcher_env(env)
    stop = lambda *_: open(env["LAUNCHER_STOP_FILE"], "a").close()
    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: chain.hangup(stop))
    helpers = []
    try:
        if bridge:
            # The bridge reconnects on its own, so it can start before the relay is up.
            helpers.append(controller.Bridge(bridge, lay.logs))
            say("controller bridge running (log: logs/bridge.log)")
        if web_cmd:
            with open(os.path.join(lay.logs, "web.log"), "wb") as log:
                helpers.append(subprocess.Popen(web_cmd, env=env, stdout=log, stderr=subprocess.STDOUT))
        if env["SERVICE"] == "1":
            say("the first boot takes a minute; SERVICE MODE appears once the logo clears.")
        else:
            say("the first boot takes a minute; then press USB (or LINK) to browse, load a track and play.")
        if not app_cmd:
            rc = subprocess.Popen(launch, env=env).wait()
            why = chain.stop_reason(env["LAUNCHER_STOP_FILE"])
            if why:
                chain.err(why)
            return rc or int(bool(why))
        # With the app, the rig runs behind it and lives as long as its window:
        # closing the window or Ctrl-C stops the decks.
        name = _rig_log(env)
        with open(os.path.join(lay.logs, name), "wb") as log:
            rig = subprocess.Popen(launch, env=env, stdout=log, stderr=subprocess.STDOUT)
        say("decks starting (logs: logs/%s, logs/app.log); the virtual deck window opens now." % name)
        window = chain.open_app(app_cmd, env)
        while window.poll() is None and rig.poll() is None and not os.path.exists(env["LAUNCHER_STOP_FILE"]):
            time.sleep(0.5)
        why = chain.stop_reason(env["LAUNCHER_STOP_FILE"])
        if rig.poll() and not why:
            why = "the decks stopped by themselves (exit code %d): see logs/%s" % (rig.returncode, name)
        open(env["LAUNCHER_STOP_FILE"], "a").close()
        if window.poll() is None:
            window.terminate()
        rig.wait()
        if why:
            chain.err(why)
            return 1
        say("stopped.")
        return 0
    finally:
        for p in helpers:
            p.terminate()
        chain.remove(env["LAUNCHER_STOP_FILE"])

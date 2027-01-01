# SPDX-License-Identifier: GPL-2.0-or-later
"""Start one older player: a model whose profile says MODEL_LAUNCH=deck. The
CDJ-2000 and the CDJ-2000NXS run their display board inside the MAIN
emulator; the XDJ-1000, XDJ-700 and CDJ-900NXS have none, MAIN draws the
screen. Either way one QEMU process makes a deck's window; there is no second
board and no DSP rig, and a relay only for a MIDI controller. Two decks are two such processes, each with
its own log, panel key port (the first deck's plus one), MAC and VNC screen,
sharing the USB stick, the DSP module and the Pro DJ Link segment.

A deck starts from its saved ready screen: the first start with a given build,
firmware, stick and settings boots as usual and scripts/run/snapshot_deck.py
saves the 'idle' point once the screen shows the deck ready (players/<id>/
screen.json "ready", else after MODEL_IDLE_S); every later start restores it.
SNAPSHOT=loaded saves and restores the first track loaded instead (the
profile's MODEL_LOAD_STEPS). CDJ_COLD=1 (or SNAPSHOT=none) boots cold. With
two decks both boot plain, as each holds its own identity.
Points are cached per build, firmware, medium, MAIN_ARGS and guest-shaping
knobs (snapshot.py), which also drops a player's older ones.
"""

import os
import shlex
import shutil
import signal
import socket
import subprocess
import time

from scripts.run import cdj_monsock

from . import chain, controller, cores, dsp_module, headphones, host, mcu_chips, mixer_dsp, model, mods, real_stick, sites, snapshot, stick_copy, units
from .boot_deck import CODE_CACHE, window_display
from .chain import ifset, nonempty, say, warn_banner
from .host import pick_tcp_port
from .layout import Layout
from .rig import DEFAULT_GROUP, default_audiodev

# The panel key socket's UDP port, which the key scripts send to.
PANEL_KEY_PORT = 40124
# Where an older deck sends MAIN's frame to the panel MCU, for the app's lamps.
PANEL_STATE_PORT = 40024


def m68k_build_tree(env):
    """Where ./build.sh m68k puts qemu-system-m68k: QEMU_M68K_BUILD, else
    beside the SH emulators' tree."""
    main = nonempty(env, "QEMU_BUILD", "/c/qemu-build-mingw" if host.is_windows()
                    else os.path.join(host.home(), "qemu-build"))
    return host.native(nonempty(env, "QEMU_M68K_BUILD", main + "-m68k"))


def udp_free(port):
    """True when nothing on this host holds UDP `port` on loopback."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        return False
    finally:
        s.close()
    return True


def free_udp_block(wanted, count=1, free=udp_free, reserved=None):
    """`wanted`, or the next base below it where wanted .. wanted+count-1 are
    all unreserved, not in use and no other start's: a deck's panel key port, so
    a second deck started beside the first still gets its keys."""
    ranges = host.windows_reserved_ranges("udp") if reserved is None else reserved
    base = host.cdj_ports.pick(wanted, "udp", count, step=-1, ranges=ranges, busy=lambda port, _kind: not free(port))
    if base is None:
        raise SystemExit("this computer has no free UDP port below %d: the player cannot start" % wanted)
    return base


def main_qemu(lay, env, m):
    """The MAIN emulator: MAIN_QEMU, else the one in QEMU_BUILD. The older
    boards are machines of the same qemu-system-sh4 as the NXS2's MAIN; a
    big-endian MAIN (MODEL_MAIN_ARCH=sh4eb) is one of the display board's
    qemu-system-sh4eb, in QEMU_EB_BUILD, and a ColdFire MAIN
    (MODEL_MAIN_ARCH=m68k) one of qemu-system-m68k, in QEMU_M68K_BUILD."""
    if lay.packaged:
        return lay.packaged_qemu(m.main_arch)
    if env.get("MAIN_QEMU"):
        return host.native(env["MAIN_QEMU"])
    if m.main_is_m68k:
        return os.path.join(m68k_build_tree(env), "qemu-system-m68k" + host.exe_suffix())
    if m.main_arch == "aarch64":
        # The tree ./build.sh vm makes, beside the SH emulators'.
        main = nonempty(env, "QEMU_BUILD", "/c/qemu-build-mingw" if host.is_windows()
                        else os.path.join(host.home(), "qemu-build"))
        build = nonempty(env, "QEMU_VM_BUILD", main + "-vm")
        return os.path.join(host.native(build), "qemu-system-aarch64" + host.exe_suffix())
    # The trees build_windows.sh and build.sh make.
    knob, win, unix = (("QEMU_EB_BUILD", "/c/qemu-build-mingw-eb", "qemu-build-eb") if m.main_is_eb
                       else ("QEMU_BUILD", "/c/qemu-build-mingw", "qemu-build"))
    build = env.get(knob) or (win if host.is_windows() else os.path.join(host.home(), unix))
    return os.path.join(host.native(build), "qemu-system-%s%s" % (m.main_arch, host.exe_suffix()))


def missing_images(lay, m):
    folder, shown = model.extract_dir(lay, m), model.shown_dir(lay, m)
    return [shown + "/" + n for n in m.images if not os.path.isfile(os.path.join(folder, n))]


def dsp_env(lay, m, env, found=None):
    """The DSP knobs a model's profile sets: the busy-wait loop the core skips,
    the interrupt fast path, and the module built by build_dsp_module.sh (when its
    stamp fits) unless MODULE=none or C66X_JIT names one by hand. `found` is the
    sites of the MAIN image that runs (sites.find), the installed one's when None."""
    knobs = {}
    found = found or sites.find(lay, m)
    idle = found.dsp_idle()
    if m.dsp_idle_knob and idle:
        knobs[m.dsp_idle_knob] = nonempty(env, m.dsp_idle_knob, idle)
        if m.dsp_isr_fast:
            knobs["C66X_IDLE_ISR_FAST"] = nonempty(env, "C66X_IDLE_ISR_FAST", m.dsp_isr_fast)
    creg9 = found.dsp_creg9()
    if creg9:
        knobs["CDJ_C6727_CREG9"] = nonempty(env, "CDJ_C6727_CREG9", creg9)
    if m.dsp_mhz:
        knobs["CDJ_C6747_MHZ"] = nonempty(env, "CDJ_C6747_MHZ", m.dsp_mhz)
    if env.get("C66X_JIT") or env.get("MODULE") == "none":
        return knobs
    module = dsp_module.check(lay, m)
    if module.path:
        knobs["C66X_JIT"] = dsp_module.native_chain(module.path)
    if module.notice:
        warn_banner(*module.notice)
    return knobs


def link_group(env):
    """The Pro DJ Link segment (ip:port) when DJLINK=1, else an empty string."""
    if env.get("DJLINK") != "1":
        return ""
    ip, _, port = nonempty(env, "GROUP", DEFAULT_GROUP).rpartition(":")
    return "%s:%d" % (ip, host.pick_udp_port(int(port)))


def deck_tag(m, n):
    """What names deck n's files: the model id, with the number from deck 2 on."""
    return m.id if n == 1 else "%s-%d" % (m.id, n)


def deck_display(display, n):
    """GUI_DISPLAY for deck n: a vnc=host:D display moves up one per deck, so
    the app finds deck n's screen on its base port plus n."""
    if n == 1 or not display.startswith("vnc="):
        return display
    head, _, number = display.rpartition(":")
    return "%s:%d" % (head, int(number) + n - 1)


def _selected_mods(lay, m, env):
    return [knob[len("CDJ_MAIN_"):].lower() for row in mods.load(lay, m.id)
            for knob in mods.env_names(row.env)
            if knob.startswith("CDJ_MAIN_") and env.get(knob) == "1"]


def patched_kernel(lay, m, env, kernel, tag):
    """MAIN with the mods cdj.conf switched on patched in, as a copy under tmp;
    the image itself when none is on."""
    names = _selected_mods(lay, m, env)
    if not names:
        return kernel
    patched = os.path.join(lay.tmp, "cdj-%s-main.bin" % tag)
    subprocess.run(mods.patch_argv(lay, m.id, kernel, patched, *names), check=True)
    return patched


def patched_flash(lay, m, env, flash, tag):
    """(flash image, snapshot=) for a MAIN that boots from flash, with the
    mods cdj.conf switched on patched in. PERSIST=1 boots a writable copy under
    data/, so the settings the firmware keeps in flash outlive the run."""
    names = _selected_mods(lay, m, env)
    if env.get("PERSIST") == "1":
        os.makedirs(lay.data, exist_ok=True)
        dest = os.path.join(lay.data, "flash-%s.bin" % tag)
        if not os.path.isfile(dest):
            shutil.copyfile(flash, dest)
            say("[%s] made %s: the deck's settings now persist" % (tag, dest))
        if names:
            subprocess.run(mods.patch_argv(lay, m.id, "--flash", dest, dest, *names), check=True)
        return dest, "off"
    if not names:
        return flash, "on"
    dest = os.path.join(lay.tmp, "cdj-%s-flash.bin" % tag)
    subprocess.run(mods.patch_argv(lay, m.id, "--flash", flash, dest, *names), check=True)
    return dest, "on"


def stick_image(lay, env):
    """The stick image the deck boots: MEDIA_IMG_SRC, else the one setup made.
    It is attached as a snapshot, or copied (stick_copy.py), so the image itself
    is never written."""
    return nonempty(env, "MEDIA_IMG_SRC", lay.usb_image)


def serial_log(lay, env, tag):
    """Where deck `tag`'s serial console goes: CDJ_SERIAL_LOG, else
    logs/<tag>.log. A run that must not share the file with the one before it
    (QEMU on Windows can still hold it for a moment after quit) names its own."""
    return nonempty(env, "CDJ_SERIAL_LOG", os.path.join(lay.logs, tag + ".log"))


def runs_already(m, logs):
    """Say so, and True, when another start has these consoles: a second one of
    the player in this folder, which would use the first one's files."""
    try:
        for path in logs:
            host.cdj_ports.hold_file(path)
    except host.cdj_ports.NameTaken:
        chain.err("the %s is running already: stop it first (./start.sh stop)" % m.title)
        return True
    return False


def machine_option(folder, m):
    """-M of a machine that is given its images as properties: the machine,
    one name=<image> for each MODEL_MAIN_IMAGES entry, then MODEL_MAIN_MACHINE_OPTS."""
    images = ["%s=%s" % (name, host.native(os.path.join(folder, file))) for name, file in m.main_images]
    return ",".join([m.main_machine] + images + [p for p in m.main_machine_opts.split(",") if p])


def command(lay, m, env, n=1, main=None, extra=()):
    """(argv, env) of deck n's QEMU. The stick is a snapshot, so the
    firmware's writes to it never reach the image. `main` runs another MAIN
    image in place of the installed one, with the sites found in it; `extra`
    is more QEMU options, the boot wires of the board's own DSPs
    (mixer_dsp.board_dsps)."""
    tag = deck_tag(m, n)
    folder = model.extract_dir(lay, m)
    env = host.with_qemu_dlls(dict(env), lay.packaged)
    env["CDJ_ATA"] = "1"
    found = sites.find(lay, m, None if m.boots_flash else main)
    sr_seed_slot = found.sr_seed_slot()
    if sr_seed_slot is not None:
        env["CDJ_SR_SEED_SLOT"] = sr_seed_slot
    for name, value in (found.main_idle() or mcu_chips.idle_env(m.main_idle)).items():
        env[name] = ifset(env, name, value)
    if m.main_pace:
        env["CDJ_RR_PACE_US"] = ifset(env, "CDJ_RR_PACE_US", m.main_pace)
    if m.has_dsp_module:
        env.update(dsp_env(lay, m, env, found))
    if m.display_upd:
        env["CDJ_BF531_UPD"] = host.native(os.path.join(folder, model.DISPLAY_UPD_IMAGE))
    if m.display_flash:
        env["CDJ_M16C_GUI"] = host.native(os.path.join(folder, m.display_flash))
    first_key_port = int(nonempty(env, "CDJ_PANEL_KEYSOCK", str(free_udp_block(PANEL_KEY_PORT))))
    env["CDJ_PANEL_KEYSOCK"] = str(first_key_port + n - 1)
    if env.get("CDJ_PANEL_STATESOCK"):
        env["CDJ_PANEL_STATESOCK"] = str(int(env["CDJ_PANEL_STATESOCK"]) + n - 1)
    if m.boots_images:
        image = os.path.join(folder, dict(m.main_images)["main"])
        boot = []
    elif m.boots_flash:
        image, snap = patched_flash(lay, m, env, main or os.path.join(folder, m.main_flash), tag)
        boot = ["-drive", "if=pflash,format=raw,file=%s,snapshot=%s" % (host.native(image), snap)]
    else:
        image = patched_kernel(lay, m, env, main or os.path.join(folder, "main_unpacked.bin"), tag)
        boot = ["-kernel", host.native(image)]
    # point_dir() keys a saved point by it.
    env["MAIN_IMAGE"] = host.native(image)
    machine = machine_option(folder, m) if m.boots_images else m.machine_arg
    argv = [main_qemu(lay, env, m), "-M", machine, "-name", m.title if n == 1 else "%s %d" % (m.title, n),
            *CODE_CACHE, *boot, "-serial", "file:" + host.native(serial_log(lay, env, tag))]
    argv += ["-serial", "null"] * (m.serials - 1)
    if m.main_ram:
        argv += ["-m", m.main_ram]
    if m.main_icount:
        argv += ["-icount", m.main_icount]
    if m.has_stick:
        argv += ["-drive", "if=none,id=usbstk,file=%s,format=raw,snapshot=on" % host.native(stick_image(lay, env)),
                 "-device", "usb-storage,drive=usbstk,port=1,id=stick"]
    if m.has_window:
        notes = []
        display = window_display(deck_display(nonempty(env, "GUI_DISPLAY", "gtk"), n), m.id, notes)
        for _level, text in notes:
            say(text)
        # The window has an absolute pointer (so the host never grabs the mouse),
        # and QEMU then hides the host cursor over it unless show-cursor is on.
        argv += ["-display", display]
    else:
        argv += ["-display", "none", "-monitor", "none"]
    # A mixer has something to play only in a booth, whose hub brings it.
    if m.has_audio and nonempty(env, "NOSOUND", "0") != "1" and (not m.is_mixer or env.get("CDJ_BOOTH_SPEAKERS")):
        # The same ring, prefill and latency cap (ms) as the NXS2's rig.
        env["CDJ_DSP_AUDIO"] = nonempty(env, "CDJ_DSP_AUDIO", "1:3000:150:450")
        audio = nonempty(env, "AUDIODEV", default_audiodev())
        audio, phones = headphones.booth(argv[0], env, audio) if m.is_mixer else (audio, "")
        argv += ["-audio", audio] + (["-audiodev", phones] if phones else [])
    group = link_group(env)
    if group:
        # QEMU's socket backend carries one frame per datagram; every deck on
        # the group sees the others. The firmware reads its MAC from flash,
        # which is empty here, so each deck on one segment needs its own, on
        # the wire and in the packets the firmware builds.
        argv += ["-netdev", "socket,id=djlink,mcast=" + group]
        env["GROUP"] = group
        env["CDJ_ETHER_MAC"] = nonempty(env, "CDJ_ETHER_MAC", "02:00:00:00:00:0%N%").replace("%N%", str(n))
        own_mac = found.get("own_mac")
        if own_mac is not None:
            chain.hold_wire_mac(env, own_mac)
    argv += list(extra)
    argv += shlex.split(env.get("MAIN_ARGS", ""))
    return argv, env


def board_mcus(lay, m, env):
    """The further microcontrollers of a player's board (MODEL_MCU), each the
    machine of its chip in the QEMU that runs the board: the board's QEMU
    options, a socket for each link and wire of theirs, and each one's command
    as (name, argv). CDJ_MCU=0 leaves them out."""
    args, runs = [], []
    if env.get("CDJ_MCU") == "0":
        return args, runs
    port = host.port_base(env)
    for row in m.mcus:
        argv = [main_qemu(lay, env, m), "-M", mcu_chips.machine_option(row), *CODE_CACHE, row.chip.image_option,
                host.native(os.path.join(model.extract_dir(lay, m), row.image.rsplit("/", 1)[-1])),
                "-display", "none", "-monitor", "none"]
        argv += mcu_chips.icount_args(row)
        for near, far in ((row.name, row.link),) + row.wires:
            port = pick_tcp_port(port)
            args += ["-chardev", "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on" % (near, port)]
            argv += ["-chardev", "socket,id=%s,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on" % (far, port)]
            port += 1
        runs.append((row.name, argv))
    return args, runs


def point_dir(tmp, argv, env, media, point, left_out=()):
    """Where a deck started with (argv, env) from command() keeps a saved
    point: keyed by its QEMU, MAIN and display images, stick, DSP module,
    MAIN_ARGS, sound device and the guest-shaping knobs, and the knobs of
    command() a caller left out."""
    files = [argv[0], env["MAIN_IMAGE"]] + [env[k] for k in ("CDJ_BF531_UPD", "CDJ_M16C_GUI") if k in env] + [media]
    # The sound device and the DSP module shape the machine as well.
    files += dsp_module.chain_files(env)
    audio = snapshot.machine_audio(argv[argv.index("-audio") + 1]) if "-audio" in argv else ""
    options = (env.get("MAIN_ARGS", "") + " " + audio + " " + snapshot.knobs(env)
               + "".join(" -" + k for k in sorted(left_out)))
    return os.path.join(snapshot.root(tmp, files, options), point)


def plan_snapshot(lay, m, argv, env, n=1):
    """Adds what SNAPSHOT asks for to argv. Returns the argv of the driver that
    reaches and saves the point, or None when there is nothing to save. Only
    deck 1 saves it: two decks would write the same files."""
    asked = bool(env.get("SNAPSHOT")) and not snapshot.cold(env)
    point = snapshot.default_point(env, m)
    if not point:
        return None
    if point not in snapshot.POINTS:
        raise SystemExit("SNAPSHOT point %r: known points are %s" % (point, ", ".join(snapshot.POINTS)))
    if not m.snapshot:
        raise SystemExit("SNAPSHOT: a saved point of the %s would come back without its display" % m.title)
    if not (m.idle_s and m.load_steps):
        raise SystemExit("SNAPSHOT: %s sets no MODEL_IDLE_S and MODEL_LOAD_STEPS to reach a point" % units.name(m.id))
    try:
        where = point_dir(lay.tmp, argv, env, stick_image(lay, env), point)
    except FileNotFoundError as e:
        if asked:
            raise
        say("no saved start: %s is not there yet" % e.filename)
        env["SNAPSHOT"] = ""
        return None
    if snapshot.saved(where, ("main.vm",)):
        argv += snapshot.restore_args(where)
        say("starting from the saved '%s' point %s" % (point, host.native(where)))
        return None
    if n > 1:
        return None
    env["SNAPSHOT_ROOT"] = host.native(os.path.dirname(where))
    mon = "%s/cdj-deck-%s-%d-mon.sock" % (lay.tmp, m.id, os.getpid())    # a second start has its own
    argv += ["-monitor", cdj_monsock.spec(mon)] + snapshot.SAVE_ARGS
    env.update({"MODEL_IDLE_S": m.idle_s, "MODEL_LOAD_STEPS": m.load_steps, "MODEL_READY": snapshot.ready_spec(m.id)})
    say("no saved '%s' point for this build, firmware and knobs yet: the deck boots and saves it on the way" % point)
    return host.python_argv() + host.module("scripts.run.snapshot_deck") + ["--reach", point, mon, where]


# A program that ends this soon with an error never came up.
NOT_UP_S = 30


def not_up(m, lay, runners, programs, qemus):
    """What to say of a program the board needs that ended with an error, with
    the last thing it said, or "". `programs` run the commands of `runners`."""
    for (name, _argv), p in zip(runners, programs):
        if p.poll() in (None, 0):
            continue
        for q in qemus:         # a board that is ending takes them with it
            try:
                q.wait(1)
                return ""
            except subprocess.TimeoutExpired:
                pass
        log = os.path.join(lay.logs, "%s-%s.log" % (m.id, name))
        said = [line for line in host.read_text(log).splitlines() if line.strip()]
        return "the %s's %s did not come up (exit code %d): %s" % (
            m.title, name, p.returncode, said[-1].strip() if said else "it said nothing")
    return ""


def relay_command(lay, env, n, tag, port):
    """The relay of deck `n` (scripts/run/midi_relay.py), which takes a
    controller's and the app's lines for `tag` on TCP `port` and has the deck's
    panel ports of `env` to itself."""
    keys, state = (int(env[k]) + n - 1 for k in ("CDJ_PANEL_KEYSOCK", "CDJ_PANEL_STATESOCK"))
    return host.python_argv() + ["-u"] + host.module("scripts.run.midi_relay") + ["--tags", tag, "--port", str(port),
                                 "--socket-pattern", str(keys), "--state-pattern", str(state), "-q"]


def start(m, env, dry, app_cmd=(), decks=1, relays=(), bridge=()):
    """Run the player until its window closes. With app_cmd, the virtual deck
    app is the window (the player's screen is on VNC) and closing it stops the
    player. With decks=2 a second QEMU runs beside the first, and the player
    stops once every deck has. `relays` is each deck's (tag, TCP port) where
    more than the app or the keyboard plays it, and `bridge` the command of the
    controller that does."""
    lay = Layout()
    missing = missing_images(lay, m)
    if missing:
        chain.err("missing firmware images: %s -- run ./setup.sh --model %s --firmware <the update file>"
                  % (" ".join(missing), m.id))
        return 1
    if m.has_stick and not real_stick.served(stick_image(lay, env)) and not os.path.isfile(lay.usb_image):
        chain.err("no USB image yet -- run ./setup.sh --music <your rekordbox USB folder>")
        return 1
    if not dry and runs_already(m, [serial_log(lay, env, deck_tag(m, n)) for n in range(1, decks + 1)]):
        return 1
    if decks > 1 and not env.get("CDJ_PANEL_KEYSOCK"):
        env = dict(env, CDJ_PANEL_KEYSOCK=str(free_udp_block(PANEL_KEY_PORT, decks)))
    if decks > 1:
        # Linked decks each hold their own identity (MAC, player number); one
        # saved start would give every deck the first one's.
        env = dict(env, SNAPSHOT=env.get("SNAPSHOT") or "none")
    dsp_args, dsp_runners = mixer_dsp.board_dsps(m, model.extract_dir(lay, m), lay.logs, env)
    mcu_args, mcu_runs = board_mcus(lay, m, env)
    dsp_runners = mcu_runs + dsp_runners
    runs = [command(lay, m, env, n, extra=mcu_args + dsp_args) for n in range(1, decks + 1)]
    reach = plan_snapshot(lay, m, runs[0][0], runs[0][1])
    for n, (argv, deck_env) in enumerate(runs[1:], 2):
        plan_snapshot(lay, m, argv, deck_env, n)
    if m.has_stick:
        say("%s: %s with the USB stick." % (m.title, "one window" if decks == 1 else "%d windows sharing one" % decks))
    if decks > 1 and runs[0][1].get("DJLINK") == "1" and not sites.find(lay, m).has("own_mac"):
        say("the firmware's own MAC was not found in this image, "
            "so two linked decks may not settle their device numbers.")
    dsp_envs = {name: mixer_dsp.board_env(lay, m, name, env) for name, _argv in dsp_runners}
    relay_cmds = [relay_command(lay, env, n, *relay) for n, relay in enumerate(relays, 1)]
    if dry:
        knobs = ["CDJ_ATA", "CDJ_BF531_UPD", "CDJ_M16C_GUI", "CDJ_PANEL_KEYSOCK", "CDJ_PANEL_STATESOCK", "CDJ_DSP_AUDIO", "CDJ_C6747_IDLE",
                 "CDJ_C6727_IDLE", "CDJ_C6727_CREG9", "C66X_IDLE_ISR_FAST", "C66X_JIT", "CDJ_ETHER_MAC", "CDJ_MPOKE"]
        for name, argv in dsp_runners:
            module = dsp_envs[name].get("C66X_JIT", "") if env.get("CDJ_BOOTH_DSP") else ""
            say("would run:  %s%s" % ("C66X_JIT=%s " % module if module else "", " ".join(shlex.quote(a) for a in argv)))
        for argv, deck_env in runs:
            say("would run:  %s %s" % (" ".join("%s=%s" % (k, deck_env[k]) for k in knobs if k in deck_env),
                                       " ".join(shlex.quote(a) for a in argv)))
        for argv in relay_cmds:
            say("and:        %s" % " ".join(shlex.quote(a) for a in argv))
        if bridge:
            say("and:        %s > logs/bridge.log" % " ".join(shlex.quote(a) for a in bridge))
        if app_cmd:
            say("with:       GUI_DISPLAY=%s, then %s" % (env["GUI_DISPLAY"], " ".join(shlex.quote(a) for a in app_cmd)))
        return 0
    os.makedirs(lay.logs, exist_ok=True)
    kept = []
    if m.has_stick and stick_copy.wanted(env) and not real_stick.served(stick_image(lay, env)):
        thrown_away = "if=none,id=usbstk,file=%s,format=raw,snapshot=on" % host.native(stick_image(lay, env))
        for n, (argv, _deck_env) in enumerate(runs, 1):
            kept.append(stick_copy.Copies(lay, deck_tag(m, n)))
            argv[argv.index(thrown_away)] = ("if=none,id=usbstk,file=%s,format=raw"
                                             % host.native(kept[-1].add(stick_image(lay, env))))
            kept[-1].make()
    if reach:
        gone = snapshot.claim(runs[0][1]["SNAPSHOT_ROOT"], m.id)
        if gone:
            say("%d older saved starts of the %s (other build, firmware or knobs) removed" % (gone, m.title))
    say("the first boot takes a minute; close the window or press Ctrl-C to stop.")
    dhcp = None
    if env.get("DJLINK") == "1" and nonempty(env, "DJLINK_DHCP", "1") == "1":
        # The deck announces itself only once it holds a lease. One server
        # answers every deck on the segment (DJLINK_DHCP=0: it runs already).
        with open(os.path.join(lay.tmp, "cdj-%s-dhcpd.log" % m.id), "wb") as log:
            dhcp = subprocess.Popen(host.python_argv() + host.module("scripts.net.dhcp_server") +
                                    [runs[0][1]["GROUP"]], stdout=log, stderr=subprocess.STDOUT)
    helpers = []
    for argv, (tag, _port) in zip(relay_cmds, relays):
        with open(os.path.join(lay.logs, "relay-%s.log" % tag), "wb") as log:
            helpers.append(subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT))
    if bridge:
        helpers.append(controller.Bridge(bridge, lay.logs))
        say("controller bridge running (log: logs/bridge.log)")
    if dsp_runners:
        cores.reserve(env)
    mixing = mixer_dsp.sound_row(m)
    dsps = []
    for name, argv in dsp_runners:
        with open(os.path.join(lay.logs, "%s-%s.log" % (m.id, name)), "wb") as log:
            dsps.append(subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT,
                                         env=mcu_chips.own_env(m.mcus, name, dsp_envs[name])))
        if mixing and name == mixing.name:
            cores.place(dsps[-1], env)
    qemus = [subprocess.Popen(argv, env=deck_env) for argv, deck_env in runs]
    driver = subprocess.Popen(reach, env=runs[0][1]) if reach else None
    window = chain.open_app(app_cmd, runs[0][1]) if app_cmd else None
    began, why, asked = time.monotonic(), "", False
    try:
        while (any(q.poll() is None for q in qemus) and not (window and window.poll() is not None)
               and not chain.stop_requested() and not why):
            time.sleep(0.5)
            if time.monotonic() - began < NOT_UP_S:
                why = not_up(m, lay, dsp_runners, dsps, qemus)
    except KeyboardInterrupt:
        asked = True
    failed = [q.returncode for q in qemus if q.poll() not in (None, 0) and abs(q.returncode) != signal.SIGTERM]
    if failed and not (why or asked or chain.stop_requested()):
        why = "the %s's emulator stopped by itself (exit code %d): its own message is above" % (m.title, failed[0])
    for q in qemus:
        if q.poll() is None:
            q.terminate()
        q.wait()
    for helper in (driver, dhcp, window, *helpers, *dsps):
        if helper:
            helper.terminate()
    for copy in kept:
        copy.close()
    if why:
        chain.err("%s. The start is stopped." % why)
        return 1
    say("stopped.")
    return 0

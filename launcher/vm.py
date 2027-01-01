# SPDX-License-Identifier: GPL-2.0-or-later
"""Start a Linux player: a model whose profile says MODEL_LAUNCH=vm. The
player's own root file system boots in a QEMU virt machine on the guest kernel
built from linux/kernel/, with the overlay of its family (linux/image.py) and
virtio devices for the rest:

  screen      virtio-gpu at MODEL_SCREEN, in the window (GUI_DISPLAY), or on
              VNC in the virtual deck app's (--app), which drives the panel
  touch       virtio-tablet: the window's mouse is the touch screen (the
              i.MX6 players' touch controller is a stand-in that reads it)
  sound       virtio-sound on the host's audio device (AUDIODEV, NOSOUND=1)
  headphones  with CDJ_HEADPHONES, a second virtio-sound on another device,
              for the player's headphones output (headphones.py)
  eMMC        <extract>/emmc.img, 16 GB of which only what is written takes room,
              which the guest formats once (emmc.py)
  USB stick   the stick image setup made, or MEDIA_IMG_SRC, as a snapshot
              (the guest's writes never reach it, and it stays in for the run);
              MEDIA_IMG_SRC2 a second one, in the second slot of MODEL_USB
  panel       a virtio-serial port, TCP CDJ_VM_PANEL_PORT on loopback: lines
              "<unit> <byte> <bit> <0|1>", or midi/bridge.py's
              "<tag> <field>:<val>:<op>", change the frames the stand-in
              returns for the player's sub-MCUs; the lamps come back on it
  QMP         TCP CDJ_VM_QMP_PORT on loopback, for screenshots and input
  MCUs        the sub-MCUs of MODEL_MCU run their own firmware, each in the
              QEMU machine of its chip (mcu_chips.py) on a virtio-serial
              port of the player (mcu_links); the stand-in's framelink sends
              their frames there. Each takes about one host core; with
              CDJ_MCU=0, or without their firmware or that machine, the
              stand-in answers for them. CDJ_MCU_QEMU names a QEMU with the
              machine when the player's has none
  mixer DSP   with CDJ_MIXER_DSP=1, the mixer MCU of MODEL_MCU (its row
              marked dsp) runs too, with the mixer's DSP program in
              c6747run on its DSP link mixing the decks (mixer_dsp.py).
              Off by default: it runs slower than real time
  network     with --net, virtio-net behind QEMU's NAT, for the player's
              online features (rekordbox cloud, streaming); with Pro DJ Link
              (DJLINK=1), virtio-net on the link's multicast segment (GROUP)
              instead, the one every other player started with it is on:
              the player's own link monitor takes its address there (a
              DHCP lease, else AutoIP); none otherwise

SNAPSHOT=<point> (idle or loaded) starts the player from that saved point;
when it is not saved yet the player boots as usual and vm_snapshot.Reach
drives it there and saves it (the profile's MODEL_IDLE_S, MODEL_IDLE_LIT and
MODEL_LOAD_STEPS). Points are cached per QEMU, guest, stick, eMMC image and
machine options (vm_snapshot.py). Not with deck MCUs running that read the
deck's controls: the player then boots as usual and saves nothing.

The serial console goes to logs/<model>.log. The same command runs on
Windows, macOS and Linux: only the accelerator (accel()), the window and the
sound backend differ per host; on Windows PRIO raises its priority as it does
the rig's. VM_QEMU names another qemu-system-aarch64.
"""

import os
import platform
import queue
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from linux import image
from midi import profiles
from scripts.run import cdj_monsock

from . import chain, controller, cores, deck_panel, emmc, headphones, host, mcu_chips, mixer_dsp, model, mods, real_stick, snapshot, stick_copy, units, vm_snapshot
from .boot_deck import CODE_CACHE, window_display
from .chain import RunFile, nonempty, say
from .deck import link_group
from .host import pick_tcp_port
from .layout import Layout
from .panel_share import PanelShare
from .rig import host_audiodev, raise_priority

# Per guest arch: its QEMU, the host CPUs that run it natively, and the CPU
# QEMU emulates for it everywhere else (TCG, one host thread per vCPU).
ARCH = {
    "arm64": ("qemu-system-aarch64", ("arm64", "aarch64"), "max,pauth-impdef=on"),
    # The i.MX6 players' Cortex-A9 userland, on the nearest CPU the virt machine offers.
    "arm": ("qemu-system-arm", (), "cortex-a15"),
}

# Every port the player opens is a fixed distance from host.port_base
# (CDJ_MCU_PORT), so players started side by side keep to their own ranges.
MCU_PORT = host.MCU_PORT
PANEL_PORT = MCU_PORT + host.PANEL_OFFSET
QMP_PORT = MCU_PORT + host.QMP_OFFSET
DECK_PORT = MCU_PORT + host.DECK_OFFSET
# Where the deck MCUs' LCDs go on VNC for the app, from deck 1's up.
MCU_SCREEN_PORT = 5941
# Up to here the player and its deck MCUs together keep every thread busy.
PLAYER_END_S = 2          # how long a player takes to end once its links close
FEW_THREADS = 4


def guest_dir(lay, arch):
    """The guest kernel and the stand-in for one guest arch: the packaged
    program's own, else what setup built into the extract folder."""
    if lay.packaged:
        return os.path.join(lay.runtime, "linux", arch)
    return os.path.join(lay.extract, "linux", arch)


def stale_guest(lay, arch):
    """The guest kernel and stand-in of `arch` that are older than their
    sources (scripts/build/source_stamp.sh, which build.sh stamps them with):
    after a pull that changed linux/, ./build.sh linux rebuilds them."""
    bash = host.find_bash()
    if lay.packaged or not bash:
        return []
    script = '. "%s"; CDJ_EMU_DIR="%s"; cdj_stale_guest "%s"' % (
        host.posix(os.path.join(lay.scripts, "build", "source_stamp.sh")), host.posix(lay.emu),
        host.posix(guest_dir(lay, arch)))
    out = subprocess.run([bash, "-c", script], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.strip()]


def pid_file(lay, m):
    """Where a running player's QEMU process id is, for ./start.sh stop."""
    return os.path.join(lay.tmp, "cdj-vm-%s-%d.pid" % (m.id, os.getpid()))


class ConsoleLog:
    """The file the player's serial console goes to, written from here: QEMU
    writes a -serial file: itself, a byte at a time and with its global lock
    held, so while the disk is busy with something else the sound, the panel
    and the MCUs' links would all wait for a line of the log."""

    def __init__(self, path):
        self.file = open(path, "wb", buffering=0)
        self.lines = queue.SimpleQueue()
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.option = "tcp:127.0.0.1:%d" % self.listener.getsockname()[1]
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.writer.start()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            conn = self.listener.accept()[0]
            with conn:
                for data in iter(lambda: conn.recv(65536), b""):
                    self.lines.put(data)
        except OSError:
            pass
        self.lines.put(b"")

    def _write(self):
        for data in iter(self.lines.get, b""):
            try:
                self.file.write(data)
            except OSError:             # a full disk: the line is lost, the player goes on
                pass
        self.file.close()

    def close(self):
        """Once QEMU has ended: the rest of what it said reaches the file."""
        try:
            # Ends an accept() still waiting; a player not yet accepted is before it in the queue.
            socket.create_connection(self.listener.getsockname(), 1).close()
        except OSError:
            pass
        self.writer.join(5)
        self.listener.close()


def console_log(lay, m, argv):
    """A ConsoleLog of logs/<model>.log, with the player's command `argv` sent to it."""
    console = ConsoleLog(os.path.join(lay.logs, m.id + ".log"))
    argv[argv.index("-serial") + 1] = console.option
    return console


def kernel(lay, arch):
    return os.path.join(guest_dir(lay, arch), "Image")


def standin(lay, arch):
    return os.path.join(guest_dir(lay, arch), "standin.so")


def mapping(lay, m, controller):
    """The controller's mapping for this player (profiles.mapping_for), or
    None: a Linux player's panel has its own fields, so a mapping made for the
    CDJ-2000NXS2 does not drive it."""
    return profiles.mapping_for(controller, m.id, os.path.join(lay.emu, "midi", "mappings"))


def plays_alone(m, controller):
    """Whether the controller plays this player's one deck by the names of its
    own mapping's actions (midi/booth.py), without a mapping made for it."""
    return m.kind == "player" and bool(profiles.booth_mapping(controller))


def build_tree(env):
    """Where ./build.sh vm puts the VM's QEMU: QEMU_VM_BUILD, else beside the
    SH emulators' tree."""
    main = nonempty(env, "QEMU_BUILD", "/c/qemu-build-mingw" if host.is_windows() else
                    os.path.join(host.home(), "qemu-build"))
    return host.native(nonempty(env, "QEMU_VM_BUILD", main + "-vm"))


def qemu_binary(lay, arch, env):
    """VM_QEMU, else the packaged program's, else the build tree's, else one on PATH."""
    name = ARCH[arch][0] + host.exe_suffix()
    if env.get("VM_QEMU"):
        return env["VM_QEMU"]
    if lay.packaged:
        return os.path.join(lay.runtime, "qemu", name)
    built = os.path.join(build_tree(env), name)
    return built if os.path.isfile(built) else shutil.which(name)


def accel(arch):
    """-accel and -cpu: the host's own CPU where it is the guest's arch and
    the OS lets QEMU use it (HVF on macOS, KVM on Linux), else TCG."""
    _qemu, native, emulated = ARCH[arch]
    if platform.machine().lower() in native:
        k = host.kind()
        # 0 where macOS itself runs in a virtual machine.
        if k == host.MACOS and subprocess.run(["sysctl", "-n", "kern.hv_support"],
                                              capture_output=True).stdout.strip() == b"1":
            return ["-accel", "hvf", "-cpu", "host"]
        if k == host.LINUX and os.access("/dev/kvm", os.R_OK | os.W_OK):
            return ["-accel", "kvm", "-cpu", "host"]
    return ["-accel", "tcg,thread=multi", "-cpu", emulated]


def _opt(path):
    """A path inside a QEMU option list, where a comma separates options."""
    return host.native(path).replace(",", ",,")


def _drive(path, drive_id, fmt, extra=""):
    return "file=%s,format=%s,if=virtio,id=%s%s" % (_opt(path), fmt, drive_id, extra)


def _drive_at(argv, drive_id):
    return next(i for i, a in enumerate(argv) if a.startswith("file=") and (",id=%s," % drive_id) in a + ",")


def with_dlls(lay, env):
    """`env` with MSYS2's mingw64 on PATH, where a QEMU from a checkout's
    build tree finds its DLLs."""
    dll_dir = host.qemu_dll_dir()
    if dll_dir and not lay.packaged and dll_dir.lower() not in env.get("PATH", "").lower().split(os.pathsep):
        return dict(env, PATH=dll_dir + os.pathsep + env.get("PATH", ""))
    return env


class WavFile:
    """A WAVE file QEMU's wav backend records into, written from here through a
    pipe: QEMU would write it with its global lock held, and a busy disk would
    stall the player as with the console log. QEMU truncates the file each time
    it opens it, and so does this."""

    def __init__(self, path):
        self.path = path
        open(path, "wb").close()        # a folder that is not there fails the start, as in QEMU
        self.chunks = queue.SimpleQueue()
        self.closing = False
        if host.is_windows():
            # Two instances, each with its reader: one is listening while the other is read.
            self.option = r"\\.\pipe\cdj-wav-%d-%d" % (os.getpid(), id(self))
            pipes = [self._instance(), self._instance()]
        else:
            self.option = os.path.join(tempfile.mkdtemp(prefix="cdj-wav-"), "pipe")
            os.mkfifo(self.option)
            pipes = [None]
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.writer.start()
        self.readers = [threading.Thread(target=self._read, args=(pipe,), daemon=True) for pipe in pipes]
        for reader in self.readers:
            reader.start()

    def _instance(self):
        import _winapi
        # Type 0 is a pipe of bytes.
        return _winapi.CreateNamedPipe(self.option, _winapi.PIPE_ACCESS_INBOUND, 0, 2, 65536, 65536, 0, _winapi.NULL)

    def _opened(self, pipe):
        """Waits for the next opening of the pipe and gives what comes through it."""
        if pipe is None:
            with open(self.option, "rb", buffering=0) as fifo:
                yield from iter(lambda: fifo.read(65536), b"")
            return
        import _winapi
        try:
            try:
                _winapi.ConnectNamedPipe(pipe)
            except OSError as e:
                if e.winerror != 232:   # ERROR_NO_DATA: opened and closed again already
                    raise
            while True:
                yield _winapi.ReadFile(pipe, 65536)[0]
        except OSError:                 # the other end closed
            pass
        finally:
            _winapi.CloseHandle(pipe)

    def _read(self, pipe):
        while True:
            new = True
            for chunk in self._opened(pipe):
                if chunk:
                    if new:
                        self.chunks.put(None)
                        new = False
                    self.chunks.put(chunk)
            # An opening that brought nothing is close() ending the wait.
            if new and self.closing:
                return
            if pipe is not None:
                pipe = self._instance()

    def _write(self):
        f = None
        for chunk in iter(self.chunks.get, b""):
            try:
                if chunk is None:
                    if f:
                        f.close()
                    f = open(self.path, "wb", buffering=0)
                elif f:
                    f.write(chunk)
            except OSError:             # a full disk, as for the console log
                pass
        if f:
            f.close()

    def close(self):
        """Once QEMU has ended: the rest of what it recorded reaches the file."""
        self.closing = True
        end = time.monotonic() + 5
        while any(r.is_alive() for r in self.readers) and time.monotonic() < end:
            try:
                open(self.option, "wb").close()
            except OSError:             # every instance is between two openings
                pass
            time.sleep(0.02)
        self.chunks.put(b"")
        self.writer.join(30)
        if not host.is_windows():
            os.remove(self.option)
            os.rmdir(os.path.dirname(self.option))


def wav_files(argv):
    """A WavFile for each file a wav sound device of the player's command `argv`
    records into, with the device sent to its pipe."""
    files = []
    for i, arg in enumerate(argv):
        match = re.match(r"(?:driver=)?wav,(?:.*?,)??path=([^,]+)", arg)
        if match:
            files.append(WavFile(match.group(1)))
            argv[i] = arg[:match.start(1)] + files[-1].option + arg[match.end(1):]
    return files


def mod_knobs(lay, m, env):
    """{knob: value} of the player's mods that this start sets."""
    return {name: env[name] for mod in mods.load(lay, m.id) for name in mods.env_names(mod.env) if env.get(name)}


def command(lay, m, env, net=False, link=""):
    """(argv, env) of the player's QEMU, with `net` its network card, or with
    `link` (ip:port) one on that Pro DJ Link segment. The guest initrd and the
    eMMC image it names are made by prepare()."""
    folder, memory = model.extract_dir(lay, m), emmc.path(lay, m)
    width, height = m.screen.split("x")
    env = dict(env)
    env["CDJ_VM_PANEL_PORT"] = str(pick_tcp_port(int(nonempty(env, "CDJ_VM_PANEL_PORT", str(host.port_base(env) + host.PANEL_OFFSET)))))
    qmp = pick_tcp_port(int(nonempty(env, "CDJ_VM_QMP_PORT", str(host.port_base(env) + host.QMP_OFFSET))))
    # A busy panel port moves the panel up, possibly onto the QMP port.
    if str(qmp) == env["CDJ_VM_PANEL_PORT"]:
        qmp = pick_tcp_port(qmp + 1)
    env["CDJ_VM_QMP_PORT"] = str(qmp)
    # QEMU's own buffering: the decks' Core Audio tuning leaves virtio-sound silent.
    audio = "none" if nonempty(env, "NOSOUND", "0") == "1" else nonempty(env, "AUDIODEV", host_audiodev())
    notes = []
    display = window_display(nonempty(env, "GUI_DISPLAY", "gtk"), m.id, notes)
    for _level, text in notes:
        say(text)
    env = with_dlls(lay, env)
    qemu = host.native(qemu_binary(lay, m.guest_arch, env))
    audio, phones, outputs = headphones.plan(qemu, env, audio)
    # For mcu_links: a mixer DSP sends the outputs this start plays, and no others.
    env.pop("CDJ_OUTPUTS", None)
    env.update(knob.split("=", 1) for knob in outputs)
    # The mods' knobs reach the guest on the kernel command line; the
    # overlay's start script hands them to the player's stand-in.
    knobs = ["%s=%s" % knob for knob in mod_knobs(lay, m, env).items()]
    # net.ifnames=0 keeps the network card eth0, the name the player's own
    # network code expects.
    cmdline = ["console=ttyAMA0 rdinit=/init logo.nologo vt.global_cursor_default=0"]
    if net or link:
        cmdline.append("net.ifnames=0")
    if link:
        cmdline.append("cdj.djlink")
    # The kernel talks on the serial port only: on the screen, no penguins and
    # no blinking cursor before the start script draws there.
    argv = [qemu, "-M", "virt"] + accel(m.guest_arch) + [
        "-smp", m.guest_smp, "-m", m.guest_mem, "-name", m.title,
        "-kernel", host.native(kernel(lay, m.guest_arch)),
        "-initrd", host.native(os.path.join(folder, "guest-initrd.cpio")),
        "-append", " ".join(cmdline + knobs + outputs),
        # The network card's ROM is for booting over the network, and the
        # packaged program does not have it. The virt machine adds a card itself.
        "-global", "virtio-net-pci.romfile=",
        "-device", "virtio-gpu-pci,xres=%s,yres=%s" % (width, height),
        "-device", "virtio-keyboard-pci", "-device", "virtio-tablet-pci",
        # vda, vdb, then vdc: the order the overlay's start script mounts them in.
        "-drive", _drive(memory, "emmc", emmc.form(memory), ",cache=" + emmc.cache(memory)),
        "-drive", _drive(stick(lay, env), "stick", "raw", ",snapshot=on"),
    ] + second_stick(m, env) + [
        "-audio", audio + ",model=virtio",
        "-device", "virtio-serial-pci",
        "-chardev", "socket,id=panel,host=127.0.0.1,port=%s,server=on,wait=off" % env["CDJ_VM_PANEL_PORT"],
        "-device", "virtserialport,chardev=panel,name=cdj.panel",
        "-qmp", "tcp:127.0.0.1:%s,server=on,wait=off" % env["CDJ_VM_QMP_PORT"],
        "-serial", "file:" + host.native(os.path.join(lay.logs, m.id + ".log")),
        "-display", display, "-no-reboot"]
    # SLIRP serves the interface DHCP; the overlay's net-up unit brings it up.
    if link:
        argv += ["-netdev", "socket,id=djlink,mcast=" + link, "-device",
                 "virtio-net-pci,netdev=djlink,mac=" + link_mac(env)]
    elif net:
        argv += ["-netdev", "user,id=net0", "-device", "virtio-net-pci,netdev=net0"]
    # Last, so that every other device keeps its place without it.
    return argv + phones, env


def link_mac(env):
    """CDJ_ETHER_MAC, else one of its own for every player running here: the
    panel port, which no two running players share, above a zero low byte.
    Players with the same MAC drop each other's frames as their own, and an
    all-in-one claims each of its decks and its mixer under the next MACs up
    (the XDJ-AZ: +1 .. +4)."""
    port = int(env["CDJ_VM_PANEL_PORT"])
    return nonempty(env, "CDJ_ETHER_MAC", "02:00:00:%02x:%02x:00" % (port >> 8, port & 0xFF))


def stick(lay, env):
    return nonempty(env, "MEDIA_IMG_SRC", lay.usb_image)


# When the disk is full the player gets an error for the write, as from a full
# stick. QEMU would stop the whole player otherwise.
WHEN_FULL = ",werror=report"


def keep_sticks(lay, m, argv, env):
    """With MEDIA_COPY=keep, the player's sticks in argv made copies that stay
    (stick_copy.py)."""
    if not stick_copy.wanted(env):
        return None
    kept = stick_copy.Copies(lay, m.id)
    first = _drive_at(argv, "stick")
    if not real_stick.served(stick(lay, env)):
        argv[first] = _drive(kept.add(stick(lay, env)), "stick", "raw", WHEN_FULL)
    if any(",id=stick2," in a for a in argv):
        argv[_drive_at(argv, "stick2")] = _drive(kept.add(env["MEDIA_IMG_SRC2"]), "stick2", "raw", WHEN_FULL)
    elif m.records_to == 2:
        argv[first + 1:first + 1] = ["-drive", _drive(kept.add(None), "stick2", "raw", WHEN_FULL)]
    if not kept.planned:
        return None
    kept.make()
    return kept


def second_stick(m, env):
    """The drive options for MEDIA_IMG_SRC2, vdc, when the player has a
    second USB slot."""
    if not env.get("MEDIA_IMG_SRC2"):
        return []
    if len(m.usb) < 2:
        say("the %s has one USB port; starting without MEDIA_IMG_SRC2" % m.title)
        return []
    return ["-drive", _drive(env["MEDIA_IMG_SRC2"], "stick2", "raw", ",snapshot=on")]


def player_chips():
    """The chips that run in the player's own QEMU and can run now."""
    return [c for c in mcu_chips.CHIPS.values() if not c.qemu and not c.unavailable]


def has_mcu_machine(qemu, env=None, chip=None):
    """Whether that QEMU was built with the machine of `chip` (a mcu_chips
    entry), or of every chip that runs in the player's QEMU."""
    return all(mcu_chips.has_machine(c, qemu, env) for c in ([chip] if chip else player_chips()))


def mcu_qemu(lay, chip, player_qemu, env):
    """The QEMU that runs `chip`: CDJ_MCU_QEMU, else the player's own, for a
    chip that has no QEMU of its own; else the program of its build tree."""
    if not chip.qemu:
        return env.get("CDJ_MCU_QEMU") or player_qemu
    program, knob, tree, _phase = chip.qemu
    program += host.exe_suffix()
    if lay is not None and lay.packaged:
        return os.path.join(lay.runtime, "qemu", program)
    build = env.get(knob) or (tree.replace("qemu-build", "/c/qemu-build-mingw") if host.is_windows() else
                              os.path.join(host.home(), tree))
    return os.path.join(host.native(build), program)


def wanted_mcus(m, env):
    """The rows of MODEL_MCU this start asks for: those with a DSP under
    CDJ_MIXER_DSP=1, the others, and one that runs without its DSP (dsprom=),
    unless CDJ_MCU=0."""
    return [row for row in m.mcus
            if mixer_dsp.wanted(row, env) or env.get("CDJ_MCU") != "0"
            and (not mcu_chips.mark(row, "dsp") or mcu_chips.mark(row, "dsprom"))]


def build_phases(m, env):
    """The build.sh phases that make the programs this start runs on the host:
    the player's QEMU, that of an MCU with one of its own, and the mixer DSP's
    runner. Those the caller names are not a build of this checkout."""
    phases = [] if env.get("VM_QEMU") else ["vm"]
    for row in wanted_mcus(m, env):
        dsp = mixer_dsp.wanted(row, env)
        if dsp and not mixer_dsp.runner_path(env):
            continue
        phases += [row.chip.qemu[3]] if row.chip.qemu else []
        phases += ["runner"] if dsp and not env.get("CDJ_MIXER_DSP_RUNNER") else []
    return sorted(set(phases))


def _say_silent(m, mcus, env):
    """Says which outputs of this start only the mixer's DSP makes, when it does not run."""
    roles = [role for row in m.mcus for role in mixer_dsp.outputs(row, env)]
    if roles and "mixer-dsp" not in dict(mcus):
        say("the %s stay silent: the mixer's own program makes them, and it does not run in this start (docs/dsp-module.md)"
            % " and ".join(roles))


def patched_mcu_image(lay, m, row, image_path, env):
    """The firmware image of an MCU: a copy with the routines in it of the mods
    that are on, for the part the row's port is named after (cdj.mixer:
    mixer_<name>.s), or the image itself when there are none."""
    part = row.name.rsplit(".", 1)[-1]
    names = mods.mcu_routines(lay, m.id, part, env)
    if not names:
        return image_path
    out = os.path.join(lay.tmp, "cdj-vm-%s-%s.bin" % (m.id, part))
    done = subprocess.run(mods.patch_argv(lay, m.id, image_path, out, *names), capture_output=True, text=True)
    for line in done.stdout.splitlines():
        say(line)
    if done.returncode:
        raise SystemExit("the firmware of %s is not patched: %s" % (row.name, done.stderr.strip()))
    return out


def mcu_links(lay, m, qemu, env):
    """The player's sub-MCUs that run their own firmware (MODEL_MCU), unless
    CDJ_MCU=0 (a row with a dsp= mark and no dsprom=: with CDJ_MIXER_DSP=1): the options that
    give the player's QEMU a virtio-serial port for each one's link, and each
    MCU's command, the machine of its chip in the same QEMU with its SPI on
    the far end of that port, with the programs a dsp row's chain adds after
    it. Says why one that should run does not."""
    vm_args, mcus = [], []
    port = host.port_base(env)
    wanted = wanted_mcus(m, env)
    for chip in {row.chip.name: row.chip for row in wanted if row.chip.unavailable}.values():
        say("the %s cannot run yet, %s: the stand-in answers for its MCUs" % (chip.name, chip.unavailable))
    wanted = [row for row in wanted if not row.chip.unavailable]
    qemus = {row.chip.name: mcu_qemu(lay, row.chip, qemu, env) for row in wanted}
    absent = {row.chip.name: row.chip for row in wanted if not has_mcu_machine(qemus[row.chip.name], env, row.chip)}
    if absent:
        for chip in absent.values():
            fix = "" if lay.packaged else " (./build.sh %s builds one that has)" % (chip.qemu[3] if chip.qemu else "vm")
            say("%s has no %s machine%s: the stand-in answers for the MCUs"
                % (host.native(qemus[chip.name]), chip.machine, fix))
        wanted = [row for row in wanted if row.chip.name not in absent]
    missing = set()
    ran = []
    for row in wanted:
        image_path = os.path.join(model.extract_dir(lay, m), row.image.rsplit("/", 1)[-1])
        if not os.path.isfile(image_path):
            missing.add(os.path.basename(image_path))
            continue
        image_path = patched_mcu_image(lay, m, row, image_path, env)
        extra = mixer_dsp.chain(row, image_path, env, m.id, m.mixer_dsp_horizon, m.mixer_dsp_poll_sigs) if mcu_chips.mark(row, "dsp") else ([], [], [])
        if not extra:
            continue
        port = pick_tcp_port(port)
        chardev = "mcu%d" % len(mcus)
        # nodelay: Nagle would hold the rest of an answer sent in pieces until
        # the first was acked.
        vm_args += ["-chardev", "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on" % (chardev, port),
                    "-device", "virtserialport,chardev=%s,name=%s" % (chardev, row.name)] + extra[0]
        # icount=<shift>: an MCU whose firmware needs its own time to pass
        # by the instructions it runs, as on the chip, not by the host's clock.
        mcus.append((row.name, [qemus[row.chip.name], "-M", mcu_chips.machine_option(row)] + CODE_CACHE
                     + [row.chip.image_option, host.native(image_path), "-display", "none"] + mcu_chips.icount_args(row)
                     + ["-chardev", "socket,id=%s,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on" % (row.link, port)]
                     + extra[1]))
        mcus += extra[2]
        ran.append(row)
        port += 1
    if missing:
        say("no %s in %s (setup takes it from the update file): the stand-in answers for that MCU"
            % (", ".join(sorted(missing)), model.shown_dir(lay, m)))
    threads = os.cpu_count()
    if threads and threads <= FEW_THREADS and any(row.deck for row in ran):
        say("this computer has %d processor threads: if the sound stutters, start with CDJ_MCU=0, "
            "which leaves out the deck microcontrollers" % threads)
    _say_silent(m, mcus, env)
    return vm_args, mcus


def deck_mcus(m, mcus):
    """The rows of MODEL_MCU that are a deck's, by port name, for those of
    `mcus` (as mcu_links gave them) that run."""
    running = {name for name, _argv in mcus}
    return {row.name: row for row in m.mcus if row.deck and row.name in running}


def deck_controls(m, mcus, env):
    """Each deck MCU's own inputs, its jog wheel, touch, tempo slider and
    keys as the player's MODEL_DECK_PANEL wires them: the player's QEMU
    options for the ports the stand-in forwards the decks' controls on
    (cdj.deckpanel<n>), and the programs that turn them into the MCU's inputs
    (deck_panel.py), whose options are added to its command. An MCU whose
    row is marked display has none: it only draws."""
    vm_args, panels = [], []
    port = host.port_base(env) + host.DECK_OFFSET
    board = m.deck_panel
    decks = deck_mcus(m, mcus)
    for name, argv in mcus:
        row = decks.get(name)
        if not row or row.display or not board:
            continue
        pins = deck_panel.inputs(board)
        ports = []
        for _ in range(1 + len(pins)):
            port = pick_tcp_port(port)
            ports.append(port)
            port += 1
        server = "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on"
        vm_args += ["-chardev", server % ("deckpanel%d" % row.deck, ports[0]),
                    "-device", "virtserialport,chardev=deckpanel%d,name=cdj.deckpanel%d" % (row.deck, row.deck)]
        for pin, pin_port in zip(pins, ports[1:]):
            argv += ["-chardev", server % (pin, pin_port)]
        panels.append(("deck%d-panel" % row.deck,
                       [sys.executable, *host.module("launcher.deck_panel"), m.id]
                       + [str(p) for p in ports]))
    return vm_args, panels


def jog_screens(m, mcus):
    """With the app: the LCD of each MCU whose row says screen on a loopback
    VNC server of its own instead of no display, and the app's options that
    show each as its deck's on-jog display, or the one beside the deck."""
    opts = []
    port = MCU_SCREEN_PORT
    rows = {row.name: row for row in m.mcus if row.screen}
    for name, argv in mcus:
        row = rows.get(name)
        if not row:
            continue
        port = pick_tcp_port(port)
        argv[argv.index("-display") + 1] = "vnc=127.0.0.1:%d" % (port - 5900)
        opts += ["--jog-screen", "%s=%d" % (row.deck, port)]
        port += 1
    return opts


def _start_mcus(lay, m, mcus, env):
    """The MCUs' QEMUs, each logging to logs/<model>-<port name>.log. They
    connect once the player's QEMU listens. Returns (name, process, log path)
    of each."""
    started = []
    for name, argv in mcus:
        path = os.path.join(lay.logs, "%s-%s.log" % (m.id, name))
        with open(path, "wb") as log:
            own = mixer_dsp.runner_env(lay, m, env) if name == "mixer-dsp" else mcu_chips.own_env(m.mcus, name, env)
            started.append((name, subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, env=own), path))
        if name == "mixer-dsp":
            cores.place(started[-1][1], env)
    if mcus:
        say("MCU firmware started: %s" % ", ".join(name for name, _argv in mcus))
    return started


def stopped_mcus(mcus):
    """(name, what it said) of each of _start_mcus's that no longer runs, with
    the last line it logged."""
    stopped = []
    for name, proc, path in mcus:
        if proc.poll() is None:
            continue
        with open(path, encoding="utf-8", errors="replace") as log:
            lines = log.read().split("\n")
        last = next((line for line in reversed(lines) if line.strip()), "no output")
        stopped.append((name, "%s stopped with exit code %d: %s" % (name, proc.returncode, last)))
    return stopped


def _running_mcus(mcus):
    """Those of _start_mcus's that still run; says of each other one that it
    stopped. A deck's MCU and the program that turns its controls into its
    inputs are no use without each other: where one stopped the other is
    stopped too, and the stand-in has the deck."""
    stopped = set()
    gone = stopped_mcus(mcus)
    for name, message in gone:
        say(message)
        stopped.update(re.findall(r"deck\d", name))
    running = [mcu for mcu in mcus if mcu[0] not in dict(gone)]
    for name, proc, _path in running:
        if stopped.intersection(re.findall(r"deck\d", name)):
            proc.terminate()
            proc.wait()
    for deck in sorted(stopped):
        say("the stand-in answers for %s's MCU from here" % deck)
    return [mcu for mcu in running if mcu[1].poll() is None]


def _supervise_mcus(qemu, mcus):
    """_running_mcus while the player runs. A player that is ending closes its
    MCUs' links first, so theirs stop before it has; that is no fault of
    theirs and is not said."""
    if not stopped_mcus(mcus):
        return mcus
    try:
        qemu.wait(PLAYER_END_S)
    except subprocess.TimeoutExpired:
        return _running_mcus(mcus)
    return mcus


def plan_snapshot(lay, m, argv, env):
    """Adds what SNAPSHOT asks for to argv, once prepare() has made the guest
    initrd the point is keyed by. Returns the vm_snapshot.Reach that reaches
    and saves the point, or None when it starts from the saved one."""
    point = env.get("SNAPSHOT", "")
    if point not in snapshot.POINTS:
        raise SystemExit("SNAPSHOT point %r: known points are %s" % (point, ", ".join(snapshot.POINTS)))
    if env.get("MEDIA_IMG_SRC2"):
        raise SystemExit("SNAPSHOT: a saved start holds one stick; start without MEDIA_IMG_SRC2")
    if not m.idle_s or (point == "loaded" and not m.load_steps):
        raise SystemExit("SNAPSHOT: %s sets no MODEL_IDLE_S%s to reach a point"
                         % (units.name(m.id), " and MODEL_LOAD_STEPS" if point == "loaded" else ""))
    memory = emmc.path(lay, m)
    where = vm_snapshot.point_dir(lay.tmp, argv, memory, stick(lay, env), point)
    if vm_snapshot.saved(where, memory):
        argv[_drive_at(argv, "emmc")] = _drive(os.path.join(where, "emmc.qcow2"), "emmc", "qcow2",
                                               ",cache=unsafe,snapshot=on")
        argv[_drive_at(argv, "stick")] = _drive(os.path.join(where, "stick.qcow2"), "stick", "qcow2", ",snapshot=on")
        argv += snapshot.restore_args(where)
        say("starting from the saved '%s' point %s" % (point, host.native(where)))
        return None
    snapshot.claim(os.path.dirname(where), m.id)
    # Paused at power-on until the driver has moved both disks onto the
    # point's overlays, so the stick image needs no throwaway one of its own.
    mon = "%s/cdj-vm-%s-%d-snap.sock" % (lay.tmp, m.id, os.getpid())     # a second start has its own
    i = _drive_at(argv, "stick")
    argv[i] = argv[i].replace(",snapshot=on", "")
    argv += ["-S", "-qmp", cdj_monsock.spec(mon)] + snapshot.SAVE_ARGS
    say("no saved '%s' point yet: the player boots and saves it on the way" % point)
    return vm_snapshot.Reach(cdj_monsock, mon, os.path.dirname(where), point, os.path.join(lay.tmp, "cdj-vm-%s-after" % m.id),
                             m.idle_s, m.load_steps, int(env["CDJ_VM_PANEL_PORT"]), m.screen, memory, m.idle_lit)


def cabinet(env):
    """CDJ_CABINET, the folder the update's cabinet image was unpacked into,
    or None. Its encryption/ holds the certificates the player's Pro DJ Link
    encrypts with, the same in every unit of a model; the update carries the
    image in its own encryption, which setup cannot open."""
    folder = env.get("CDJ_CABINET")
    if not folder:
        return None
    if not os.path.isdir(os.path.join(folder, "encryption")):
        raise SystemExit("CDJ_CABINET names %s, which has no encryption folder: point it at the folder "
                         "your update's cabinet image was unpacked into" % folder)
    return folder


def prepare(lay, m, env):
    """The guest initrd for the installed firmware and the current overlay,
    and, the first time, a blank eMMC image and the folder QEMU opens its
    console log in."""
    os.makedirs(lay.logs, exist_ok=True)
    folder = model.extract_dir(lay, m)
    image.guest_initrd(m, folder, standin(lay, m.guest_arch), cabinet(env),
                       {name for name, value in mod_knobs(lay, m, env).items() if value != "0"})
    emmc.make(lay, m)


def _helpers(lay, env, bridge, app):
    """The controller bridge and the app window, those asked for."""
    helper = None
    if bridge:
        # It connects once QEMU listens, and again whenever the link drops.
        helper = controller.Bridge(bridge, lay.logs)
        say("controller bridge on the panel port (log: logs/bridge.log)")
    return helper, chain.open_app(app, env) if app else None


def start(m, env, dry, bridge=None, app=(), net=False):
    """Run the player until its window closes or Ctrl-C; with `bridge`, the
    controller bridge's command, that bridge too, on the panel port; with
    `app`, the virtual deck app's command (GUI_DISPLAY then puts the screen on
    VNC), which is the window and drives the panel port; with both, they share
    that port (panel_share.py); with `net`, the
    network card; with
    DJLINK=1 in env, on the Pro DJ Link segment GROUP.
    start.main has checked that setup made everything it needs (setup.gaps)."""
    lay = Layout()
    if snapshot.cold(env):
        env = {k: v for k, v in env.items() if k != "SNAPSHOT"}
    link = link_group(env)
    if link and net:
        say("Pro DJ Link and --net would share the player's one network port; it goes on the link")
        net = False
    argv, env = command(lay, m, env, net, link)
    if link:
        say("Pro DJ Link on %s, MAC %s: the player takes a DHCP lease there, else an AutoIP address"
            % (link, link_mac(env)))
    links, mcus = mcu_links(lay, m, argv[0], env)
    mixes = mixer_dsp.who_mixes(lay, m, mcus, env)
    if mixes:
        say(mixes)
    if env.get("SNAPSHOT") and not all(row.display for row in deck_mcus(m, mcus).values()):
        # A player restored with the links of MCUs that read the deck's controls
        # takes no keys from the panel port. One that only draws starts again
        # at its splash and draws what the player sends it from then on.
        say("SNAPSHOT does not work with the deck microcontrollers running, so this is an ordinary start; "
            "start with CDJ_MCU=0 to use it")
        del env["SNAPSHOT"]
    controls, panels = deck_controls(m, mcus, env)
    argv += links + controls
    mcus += panels
    share = PanelShare(env["CDJ_VM_PANEL_PORT"]) if bridge and app else None
    if bridge or app:
        relay = ["--relay", "127.0.0.1:%s" % (share.port if share else env["CDJ_VM_PANEL_PORT"])]
        bridge = bridge and bridge + relay
        app = app and app + relay + jog_screens(m, mcus) + mixer_dsp.app_wait(m, mcus)
    if dry:
        say("would build %s/guest-initrd.cpio, then run:  %s" % (model.shown_dir(lay, m), " ".join(shlex.quote(a) for a in argv)))
        if env.get("SNAPSHOT"):
            say("from the saved '%s' point when there is one (or saving it on the way)" % env["SNAPSHOT"])
        if bridge:
            say("and:        %s > logs/bridge.log" % " ".join(shlex.quote(a) for a in bridge))
        if app:
            say("with:       %s" % " ".join(shlex.quote(a) for a in app))
        for name, mcu in mcus:
            say("and %s:  %s" % (name, " ".join(shlex.quote(a) for a in mcu)))
        return 0
    prepare(lay, m, env)
    reach = plan_snapshot(lay, m, argv, env) if env.get("SNAPSHOT") else None
    kept = keep_sticks(lay, m, argv, env)
    say("%s: a virtual machine with the USB stick; its console is logs/%s.log." % (m.title, m.id))
    say("panel port 127.0.0.1:%s, QMP 127.0.0.1:%s" % (env["CDJ_VM_PANEL_PORT"], env["CDJ_VM_QMP_PORT"]))
    say("the first boot takes a minute; close the window or press Ctrl-C to stop.")
    raise_priority(lay, env, m.id)
    console = console_log(lay, m, argv)
    wavs = wav_files(argv)
    if any(name == "mixer-dsp" for name, _argv in mcus):
        cores.reserve(env)
    qemu = subprocess.Popen(argv, env=env)
    running = RunFile(pid_file(lay, m), str(qemu.pid))
    running_mcus = _start_mcus(lay, m, mcus, env)
    helper = window = None
    failed = False
    if reach:
        reach.start()
        if reach.uses_panel and (bridge or app):
            # The panel port takes one connection, and the load steps need it.
            say("the %s opens once the point is saved" % ("virtual deck app" if app else "controller bridge"))
    try:
        while qemu.poll() is None and not (window and window.poll() is not None):
            if (bridge or app) and not (helper or window) and not (reach and reach.uses_panel and not reach.done()):
                if share:
                    share.start()
                helper, window = _helpers(lay, env, bridge, app)
            # With the app, closing its window stops the player.
            time.sleep(0.5)
            running_mcus = _supervise_mcus(qemu, running_mcus)
        # start.sh stop ends it with SIGTERM, on Windows its exit code then.
        failed = bool(qemu.returncode) and abs(qemu.returncode) != signal.SIGTERM
        if failed:
            say("QEMU stopped by itself (exit code %d): its own message is above." % qemu.returncode)
    except KeyboardInterrupt:
        pass
    finally:
        if qemu.poll() is None:
            qemu.terminate()
            qemu.wait()
        for p in [helper, window] + [proc for _name, proc, _log in running_mcus]:
            if p:
                p.terminate()
        if share:
            share.close()
        for wav in wavs:
            wav.close()
        host.finish_wav(env.get("AUDIODEV"))
        host.finish_wav(env.get("HEADPHONES_AUDIODEV"))
        running.close()
        console.close()
        if reach:
            reach.clean()
        if kept:
            kept.close()
    say("stopped.")
    return int(failed)

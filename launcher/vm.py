# SPDX-License-Identifier: GPL-2.0-or-later
"""Start a Linux player: a model whose profile says MODEL_LAUNCH=vm. The
player's own root file system boots in a QEMU virt machine on the guest kernel
built from linux/kernel/, with the overlay of its family (linux/image.py) and
virtio devices for the rest:

  screen      virtio-gpu at MODEL_SCREEN, in the window (GUI_DISPLAY)
  touch       virtio-tablet: the window's mouse is the touch screen
  sound       virtio-sound on the host's audio device (AUDIODEV, NOSOUND=1)
  eMMC        <extract>/emmc.img, a sparse 16 GB image the guest formats once
  USB stick   the stick image setup made, as a snapshot (the guest's writes
              never reach it)
  panel       a virtio-serial port, TCP CDJ_VM_PANEL_PORT on loopback: lines
              "<unit> <byte> <bit> <0|1>", or midi/bridge.py's
              "<tag> <field>:<val>:<op>", change the frames the stand-in
              returns for the player's sub-MCUs; the lamps come back on it
  QMP         TCP CDJ_VM_QMP_PORT on loopback, for screenshots and input

The serial console goes to logs/<model>.log. The same command runs on
Windows, macOS and Linux: only the accelerator (accel()), the window and the
sound backend differ per host. VM_QEMU names another qemu-system-aarch64.
"""

import os
import platform
import shlex
import shutil
import subprocess

from linux import image

from . import chain, host, mods, model
from .boot_deck import window_display
from .chain import nonempty, say
from .host import pick_tcp_port
from .layout import Layout
from .rig import default_audiodev

# Per guest arch: its QEMU, the host CPUs that run it natively, and the CPU
# QEMU emulates for it everywhere else (TCG, one host thread per vCPU).
ARCH = {
    "arm64": ("qemu-system-aarch64", ("arm64", "aarch64"), "max,pauth-impdef=on"),
    # The i.MX6 players' Cortex-A9 userland, on the nearest CPU the virt machine offers.
    "arm": ("qemu-system-arm", (), "cortex-a15"),
}

PANEL_PORT = 40140
QMP_PORT = 40141

# The unit's eMMC data partition holds five 2 GB track caches.
EMMC_SIZE = 16 << 30


def guest_dir(lay, arch):
    """The guest kernel and the stand-in for one guest arch: the packaged
    program's own, else what setup built into the extract folder."""
    if lay.packaged:
        return os.path.join(lay.runtime, "linux", arch)
    return os.path.join(lay.extract, "linux", arch)


def kernel(lay, arch):
    return os.path.join(guest_dir(lay, arch), "Image")


def standin(lay, arch):
    return os.path.join(guest_dir(lay, arch), "standin.so")


def mapping(lay, m, controller):
    """The controller's mapping for this player, midi/mappings/<controller>-<model>.json,
    or None: a Linux player's panel has its own fields, so a mapping made for
    the CDJ-2000NXS2 does not drive it."""
    path = os.path.join(lay.emu, "midi", "mappings", "%s-%s.json" % (controller, m.id))
    return path if os.path.isfile(path) else None


def build_tree(env):
    """Where ./build.sh vm puts the VM's QEMU: QEMU_VM_BUILD, else beside the
    SH emulators' tree."""
    main = nonempty(env, "QEMU_BUILD", os.path.join(host.home(), "qemu-build"))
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
        if k == host.MACOS:
            return ["-accel", "hvf", "-cpu", "host"]
        if k == host.LINUX and os.access("/dev/kvm", os.R_OK | os.W_OK):
            return ["-accel", "kvm", "-cpu", "host"]
    return ["-accel", "tcg,thread=multi", "-cpu", emulated]


def _opt(path):
    """A path inside a QEMU option list, where a comma separates options."""
    return host.native(path).replace(",", ",,")


def create_sparse(path, size):
    """A file of `size` zero bytes that takes no disk space until written.
    NTFS has to be asked for a sparse file first. Its length is set by
    writing the last byte: a truncate on Windows writes every zero."""
    with open(path, "wb") as f:
        if host.is_windows():
            import ctypes
            import msvcrt
            from ctypes import wintypes

            fsctl_set_sparse = 0x900C4
            done = wintypes.DWORD()
            ctypes.windll.kernel32.DeviceIoControl(wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno())),
                                                   fsctl_set_sparse, None, 0, None, 0, ctypes.byref(done), None)
        f.seek(size - 1)
        f.write(bytes(1))


def missing(lay, m, env):
    """What setup has not made yet for this player, as messages."""
    folder = model.extract_dir(lay, m)
    out = ["%s/%s (./setup.sh --model %s --firmware <%s> --key <your key file>)" % (m.extract, n, m.id, m.upd[0])
           for n in m.images if not os.path.isfile(os.path.join(folder, n))]
    out += ["%s (./setup.sh --model %s builds it)" % (p, m.id)
            for p in (kernel(lay, m.guest_arch), standin(lay, m.guest_arch)) if not os.path.isfile(p)]
    qemu = qemu_binary(lay, m.guest_arch, env)
    if not qemu or not os.path.isfile(qemu):
        out.append("%s (./setup.sh --model %s builds it)" % (ARCH[m.guest_arch][0], m.id))
    return out


def command(lay, m, env):
    """(argv, env) of the player's QEMU. The guest initrd and the eMMC image
    it names are made by prepare()."""
    folder = model.extract_dir(lay, m)
    width, height = m.screen.split("x")
    env = dict(env)
    env["CDJ_VM_PANEL_PORT"] = str(pick_tcp_port(int(nonempty(env, "CDJ_VM_PANEL_PORT", str(PANEL_PORT)))))
    qmp = pick_tcp_port(int(nonempty(env, "CDJ_VM_QMP_PORT", str(QMP_PORT))))
    # A busy panel port moves the panel up, possibly onto the QMP port.
    if str(qmp) == env["CDJ_VM_PANEL_PORT"]:
        qmp = pick_tcp_port(qmp + 1)
    env["CDJ_VM_QMP_PORT"] = str(qmp)
    audio = "none" if nonempty(env, "NOSOUND", "0") == "1" else nonempty(env, "AUDIODEV", default_audiodev())
    notes = []
    display = window_display(nonempty(env, "GUI_DISPLAY", "gtk"), m.id, notes)
    for _level, text in notes:
        say(text)
    # A QEMU from a checkout's build tree finds its DLLs in MSYS2's mingw64.
    dll_dir = host.qemu_dll_dir()
    if dll_dir and not lay.packaged and dll_dir.lower() not in env.get("PATH", "").lower().split(os.pathsep):
        env["PATH"] = dll_dir + os.pathsep + env.get("PATH", "")
    # The mods' knobs reach the guest on the kernel command line; the
    # overlay's start script hands them to the player's stand-in.
    knobs = ["%s=%s" % (name, env[name]) for mod in mods.load(lay, m.id)
             for name in mods.env_names(mod.env) if env.get(name)]
    argv = [host.native(qemu_binary(lay, m.guest_arch, env)), "-M", "virt"] + accel(m.guest_arch) + [
        "-smp", m.guest_smp, "-m", m.guest_mem, "-name", m.title,
        "-kernel", host.native(kernel(lay, m.guest_arch)),
        "-initrd", host.native(os.path.join(folder, "guest-initrd.cpio")),
        "-append", " ".join(["console=ttyAMA0 rdinit=/init"] + knobs),
        "-device", "virtio-gpu-pci,xres=%s,yres=%s" % (width, height),
        "-device", "virtio-keyboard-pci", "-device", "virtio-tablet-pci",
        # vda, then vdb: the order the overlay's start script mounts them in.
        "-drive", "file=%s,format=raw,if=virtio,cache=unsafe" % _opt(os.path.join(folder, "emmc.img")),
        "-drive", "file=%s,format=raw,if=virtio,snapshot=on" % _opt(lay.usb_image),
        "-audio", audio + ",model=virtio",
        "-device", "virtio-serial-pci",
        "-chardev", "socket,id=panel,host=127.0.0.1,port=%s,server=on,wait=off" % env["CDJ_VM_PANEL_PORT"],
        "-device", "virtserialport,chardev=panel,name=cdj.panel",
        "-qmp", "tcp:127.0.0.1:%s,server=on,wait=off" % env["CDJ_VM_QMP_PORT"],
        "-serial", "file:" + host.native(os.path.join(lay.logs, m.id + ".log")),
        "-display", display, "-no-reboot"]
    return argv, env


def prepare(lay, m):
    """The guest initrd for the installed firmware and the current overlay,
    and a blank eMMC image the first time."""
    folder = model.extract_dir(lay, m)
    image.guest_initrd(m, folder, standin(lay, m.guest_arch))
    emmc = os.path.join(folder, "emmc.img")
    if not os.path.isfile(emmc):
        create_sparse(emmc, EMMC_SIZE)


def start(m, env, dry, bridge=None):
    """Run the player until its window closes or Ctrl-C; with `bridge`, the
    controller bridge's command, that bridge too, on the panel port."""
    lay = Layout()
    gaps = missing(lay, m, env)
    if gaps:
        chain.err("the %s cannot start yet; missing:" % m.title)
        for line in gaps:
            chain.err("  " + line)
        return 1
    if not os.path.isfile(lay.usb_image):
        chain.err("no USB image yet -- run ./setup.sh --music <your rekordbox USB folder>")
        return 1
    argv, env = command(lay, m, env)
    if bridge:
        bridge = bridge + ["--relay", "127.0.0.1:" + env["CDJ_VM_PANEL_PORT"]]
    if dry:
        say("would build %s/guest-initrd.cpio, then run:  %s" % (m.extract, " ".join(shlex.quote(a) for a in argv)))
        if bridge:
            say("and:        %s > logs/bridge.log" % " ".join(shlex.quote(a) for a in bridge))
        return 0
    os.makedirs(lay.logs, exist_ok=True)
    prepare(lay, m)
    say("%s: a virtual machine with the USB stick; its console is logs/%s.log." % (m.title, m.id))
    say("panel port 127.0.0.1:%s, QMP 127.0.0.1:%s" % (env["CDJ_VM_PANEL_PORT"], env["CDJ_VM_QMP_PORT"]))
    say("the first boot takes a minute; close the window or press Ctrl-C to stop.")
    qemu = subprocess.Popen(argv, env=env)
    helper = None
    if bridge:
        # It connects once QEMU listens, and again whenever the link drops.
        with open(os.path.join(lay.logs, "bridge.log"), "wb") as log:
            helper = subprocess.Popen(bridge, stdout=log, stderr=subprocess.STDOUT)
        say("controller bridge on the panel port (log: logs/bridge.log)")
    try:
        qemu.wait()
    except KeyboardInterrupt:
        qemu.terminate()
        qemu.wait()
    finally:
        if helper:
            helper.terminate()
    say("stopped.")
    return 0

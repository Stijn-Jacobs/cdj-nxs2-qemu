# SPDX-License-Identifier: GPL-2.0-or-later
"""Start a Linux player: a model whose profile says MODEL_LAUNCH=vm. The
player's own root file system boots in a QEMU virt machine on the guest kernel
built from linux/kernel/, with the overlay of its family (linux/image.py) and
virtio devices for the rest:

  screen      virtio-gpu at MODEL_SCREEN, in the window (GUI_DISPLAY), or on
              VNC in the virtual deck app's (--app), which drives the panel
  touch       virtio-tablet: the window's mouse is the touch screen, on the
              RK3399 players (the i.MX6 family's DirectFB reads no input yet)
  sound       virtio-sound on the host's audio device (AUDIODEV, NOSOUND=1)
  eMMC        <extract>/emmc.img, a sparse 16 GB image the guest formats once
  USB stick   the stick image setup made, or MEDIA_IMG_SRC, as a snapshot
              (the guest's writes never reach it, and it stays in for the run)
  panel       a virtio-serial port, TCP CDJ_VM_PANEL_PORT on loopback: lines
              "<unit> <byte> <bit> <0|1>", or midi/bridge.py's
              "<tag> <field>:<val>:<op>", change the frames the stand-in
              returns for the player's sub-MCUs; the lamps come back on it
  QMP         TCP CDJ_VM_QMP_PORT on loopback, for screenshots and input
  network     with --net, virtio-net behind QEMU's NAT, for the player's
              online features (rekordbox cloud, streaming); none otherwise

The serial console goes to logs/<model>.log. The same command runs on
Windows, macOS and Linux: only the accelerator (accel()), the window and the
sound backend differ per host; on Windows PRIO raises its priority as it does
the rig's. VM_QEMU names another qemu-system-aarch64.
"""

import os
import platform
import shlex
import shutil
import subprocess
import time

from linux import image

from . import host, mods, model
from .boot_deck import window_display
from .chain import nonempty, remove, say
from .host import pick_tcp_port
from .layout import Layout
from .rig import host_audiodev, raise_priority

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
    return os.path.join(lay.tmp, "cdj-vm-%s.pid" % m.id)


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


def command(lay, m, env, net=False):
    """(argv, env) of the player's QEMU, with `net` its network card. The
    guest initrd and the eMMC image it names are made by prepare()."""
    folder = model.extract_dir(lay, m)
    width, height = m.screen.split("x")
    env = dict(env)
    env["CDJ_VM_PANEL_PORT"] = str(pick_tcp_port(int(nonempty(env, "CDJ_VM_PANEL_PORT", str(PANEL_PORT)))))
    qmp = pick_tcp_port(int(nonempty(env, "CDJ_VM_QMP_PORT", str(QMP_PORT))))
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
    # A QEMU from a checkout's build tree finds its DLLs in MSYS2's mingw64.
    dll_dir = host.qemu_dll_dir()
    if dll_dir and not lay.packaged and dll_dir.lower() not in env.get("PATH", "").lower().split(os.pathsep):
        env["PATH"] = dll_dir + os.pathsep + env.get("PATH", "")
    # The mods' knobs reach the guest on the kernel command line; the
    # overlay's start script hands them to the player's stand-in.
    knobs = ["%s=%s" % (name, env[name]) for mod in mods.load(lay, m.id)
             for name in mods.env_names(mod.env) if env.get(name)]
    # net.ifnames=0 keeps the network card eth0, the name the player's own
    # network code expects.
    cmdline = ["console=ttyAMA0 rdinit=/init logo.nologo vt.global_cursor_default=0"]
    if net:
        cmdline.append("net.ifnames=0")
    # The kernel talks on the serial port only: on the screen, no penguins and
    # no blinking cursor before the start script draws there.
    argv = [host.native(qemu_binary(lay, m.guest_arch, env)), "-M", "virt"] + accel(m.guest_arch) + [
        "-smp", m.guest_smp, "-m", m.guest_mem, "-name", m.title,
        "-kernel", host.native(kernel(lay, m.guest_arch)),
        "-initrd", host.native(os.path.join(folder, "guest-initrd.cpio")),
        "-append", " ".join(cmdline + knobs),
        "-device", "virtio-gpu-pci,xres=%s,yres=%s" % (width, height),
        "-device", "virtio-keyboard-pci", "-device", "virtio-tablet-pci",
        # vda, then vdb: the order the overlay's start script mounts them in.
        "-drive", "file=%s,format=raw,if=virtio,cache=unsafe" % _opt(os.path.join(folder, "emmc.img")),
        "-drive", "file=%s,format=raw,if=virtio,snapshot=on" % _opt(nonempty(env, "MEDIA_IMG_SRC", lay.usb_image)),
        "-audio", audio + ",model=virtio",
        "-device", "virtio-serial-pci",
        "-chardev", "socket,id=panel,host=127.0.0.1,port=%s,server=on,wait=off" % env["CDJ_VM_PANEL_PORT"],
        "-device", "virtserialport,chardev=panel,name=cdj.panel",
        "-qmp", "tcp:127.0.0.1:%s,server=on,wait=off" % env["CDJ_VM_QMP_PORT"],
        "-serial", "file:" + host.native(os.path.join(lay.logs, m.id + ".log")),
        "-display", display, "-no-reboot"]
    # SLIRP serves the interface DHCP; the overlay's net-up unit brings it up.
    if net:
        argv += ["-netdev", "user,id=net0", "-device", "virtio-net-pci,netdev=net0"]
    return argv, env


def prepare(lay, m):
    """The guest initrd for the installed firmware and the current overlay,
    and a blank eMMC image the first time."""
    folder = model.extract_dir(lay, m)
    image.guest_initrd(m, folder, standin(lay, m.guest_arch))
    emmc = os.path.join(folder, "emmc.img")
    if not os.path.isfile(emmc):
        create_sparse(emmc, EMMC_SIZE)


def start(m, env, dry, bridge=None, app=(), net=False):
    """Run the player until its window closes or Ctrl-C; with `bridge`, the
    controller bridge's command, that bridge too, on the panel port; with
    `app`, the virtual deck app's command (GUI_DISPLAY then puts the screen on
    VNC), which is the window and drives the panel port; with `net`, the
    network card.
    start.main has checked that setup made everything it needs (setup.gaps)."""
    lay = Layout()
    argv, env = command(lay, m, env, net)
    if bridge:
        bridge = bridge + ["--relay", "127.0.0.1:" + env["CDJ_VM_PANEL_PORT"]]
    if app:
        app = app + ["--relay", "127.0.0.1:" + env["CDJ_VM_PANEL_PORT"]]
    if dry:
        say("would build %s/guest-initrd.cpio, then run:  %s" % (m.extract, " ".join(shlex.quote(a) for a in argv)))
        if bridge:
            say("and:        %s > logs/bridge.log" % " ".join(shlex.quote(a) for a in bridge))
        if app:
            say("with:       %s" % " ".join(shlex.quote(a) for a in app))
        return 0
    os.makedirs(lay.logs, exist_ok=True)
    prepare(lay, m)
    say("%s: a virtual machine with the USB stick; its console is logs/%s.log." % (m.title, m.id))
    say("panel port 127.0.0.1:%s, QMP 127.0.0.1:%s" % (env["CDJ_VM_PANEL_PORT"], env["CDJ_VM_QMP_PORT"]))
    say("the first boot takes a minute; close the window or press Ctrl-C to stop.")
    raise_priority(lay, env, m.id)
    qemu = subprocess.Popen(argv, env=env)
    with open(pid_file(lay, m), "w") as f:
        f.write(str(qemu.pid))
    helper = None
    if bridge:
        # It connects once QEMU listens, and again whenever the link drops.
        with open(os.path.join(lay.logs, "bridge.log"), "wb") as log:
            helper = subprocess.Popen(bridge, stdout=log, stderr=subprocess.STDOUT)
        say("controller bridge on the panel port (log: logs/bridge.log)")
    window = subprocess.Popen(app, env=env) if app else None
    try:
        # With the app, closing its window stops the player.
        while qemu.poll() is None and not (window and window.poll() is not None):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if qemu.poll() is None:
            qemu.terminate()
            qemu.wait()
        for p in (helper, window):
            if p:
                p.terminate()
        remove(pid_file(lay, m))
    say("stopped.")
    return 0

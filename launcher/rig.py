# SPDX-License-Identifier: GPL-2.0-or-later
"""The live rig: one or two decks running the real DSP, with the DSP's own
McBSP0 PCM as audio (CDJ_C6X_AUDIO). The deck starts playing by itself at the
end of the load; PLAY pauses and resumes. The machine is paced to real time
(icount sleep=on,align=on); unpaced it overfills or underruns the PCM ring.

  usage: bash scripts/run/rig.sh [prefix=show] [film-frames=120]
  env:   DJLINK=1 (Pro DJ Link on; 0 = off)   GROUP=<ip:port> (own segment)
         DJLINK=tap:<adapter> puts one deck on a TAP-Windows6 adapter instead (see scripts/run/rig.sh)
         DJLINK=vmnet:<interface> puts the decks on the Mac's own network (docs/pro-dj-link.md)
         NDECKS=1 (2 for both DJ-202 sides)   GUI_DISPLAY=gtk|cocoa|none   AUDIODEV=<-audio spec, %TAG% ok>
         RING=3000 PREFILL=150 MAXLAT=450 (ms)   NOSOUND=1   WARM=0 (1 = throwaway warm-up wave first)
         SERVICE=1 boots into SERVICE MODE instead of playing a track
"""

import os
import re
import subprocess

from . import boot_deck, chain, dsp_module, host, mods, sites
from . import model as cdj_model
from .chain import export_default, ifset, nonempty, warn_banner
from .layout import Layout

DEFAULT_GROUP = "239.77.77.1:45000"
TAP_HOST_IP = "192.168.50.1"


def host_audiodev():
    """The host's audio backend with QEMU's own buffering."""
    k = host.kind()
    if k == host.WINDOWS:
        # QEMU has no WASAPI audiodev, but SDL2's Windows backend is WASAPI.
        return "sdl"
    if k == host.MACOS:
        return "coreaudio"
    # WSLg's PulseAudio socket, but only when this really is a WSL guest that
    # has one: passing that path on an ordinary Linux host makes
    # pa_context_connect() fail ("Connection refused") and the deck comes up
    # with no audio backend at all. Elsewhere libpulse finds the session's own
    # server by itself (PULSE_SERVER, or $XDG_RUNTIME_DIR/pulse/native).
    wslg = "/mnt/wslg/PulseServer"
    if os.path.exists(wslg):
        return "pa,server=unix:%s" % wslg
    return "pa"


def default_audiodev():
    """The decks' audiodev: about 200 ms queued and a 5 ms timer."""
    if host.kind() == host.MACOS:
        # Core Audio's buffer-length is per buffer, times buffer-count, not the
        # total as for pa, so pa's 200000 would queue 800 ms; 8 x 23 ms is
        # about pa's 200 ms in all.
        return host_audiodev() + ",out.buffer-length=23220,out.buffer-count=8,timer-period=5000"
    return host_audiodev() + ",out.buffer-length=200000,timer-period=5000"


def jit_module(env, m):
    """The DSP JIT module: the first that exists of C66X_JIT (named by hand),
    ~/c14gen/$MODULE/m.so (MODULE=none: no module) and the model's own module
    (built by ./setup.sh, and only while its stamp fits)."""
    if env.get("C66X_JIT") or env.get("MODULE") == "none":
        return env.get("C66X_JIT", "")
    lay = Layout()
    cands = [os.path.join(lay.jit_cache, env["MODULE"], "m.so")] if env.get("MODULE") else []
    cands.append(dsp_module.check(lay, m).path)
    for c in cands:
        if os.path.isfile(c):
            return host.native(c)
    return ""


def tap_adapter(ifname, ndecks):
    """DJLINK=tap:<ifname>: the adapter name, once it is fit to carry the deck.
    The deck and the host share the adapter's segment, and the host end of it
    is the rig's DHCP server."""
    if not host.is_windows():
        raise SystemExit("DJLINK=tap: needs Windows (TAP-Windows6)")
    if int(ndecks) > 1:
        raise SystemExit("DJLINK=tap:%s: a TAP-Windows6 adapter carries one deck, NDECKS=%s" % (ifname, ndecks))
    setup = ("one-time setup: install TAP-Windows6, rename the adapter to %s, then: "
             "netsh interface ip set address \"%s\" static %s 255.255.255.0 (details in scripts/run/rig.sh)"
             % (ifname, ifname, TAP_HOST_IP))
    has_ip = host.adapter_has_address(ifname, TAP_HOST_IP)
    if has_ip is None:
        raise SystemExit("DJLINK=tap:%s: no adapter of that name; %s" % (ifname, setup))
    if not has_ip:
        raise SystemExit("DJLINK=tap:%s: the adapter has no %s; %s" % (ifname, TAP_HOST_IP, setup))
    return ifname


def vmnet_interface(ifname):
    """DJLINK=vmnet:<interface>: the interface name, once this start may use
    it. macOS lets only root bridge a program to a real interface; the ticket
    is asked for beforehand, since MAIN's output goes to its log."""
    if host.kind() != host.MACOS:
        raise SystemExit("DJLINK=vmnet: needs macOS")
    if not re.fullmatch(r"[A-Za-z0-9]+", ifname):
        raise SystemExit("DJLINK=vmnet:<interface>: which network? en0, for one (ifconfig lists them)")
    if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode:
        raise SystemExit("DJLINK=vmnet:%s: macOS lets only an administrator bridge a program to the network; "
                         "run 'sudo -v' in this Terminal, then start again" % ifname)
    return ifname


def rig_env(env, tag, ndecks, frames):
    """rig.sh's knobs, applied to `env`. Returns the argument for the rig's
    DHCP server (the Pro DJ Link group, or tap:<host ip>) when the rig should
    run one."""
    say, warn = chain.say, chain.err
    m = cdj_model.load()
    found = sites.find(Layout(), m)
    for name, value in m.rig_env.items():
        export_default(env, name, value)
    if m.dsp_idle_knob and found.dsp_idle():
        export_default(env, m.dsp_idle_knob, found.dsp_idle())
        if m.dsp_isr_fast:
            export_default(env, "C66X_IDLE_ISR_FAST", m.dsp_isr_fast)
    if found.dsp_play():
        export_default(env, "CDJ_C6X_PLAY", found.dsp_play())
    sr_seed_slot = found.sr_seed_slot()
    if sr_seed_slot is not None:
        env["CDJ_SR_SEED_SLOT"] = sr_seed_slot
    if env.get("NOSOUND", "0") != "1":
        # Ring/prefill/cap 3000/150/450 ms; a narrower band ping-pongs between
        # underruns and trims. The larger buffer rides over a host sink that
        # drains slower than the DSP produces under load; the model's
        # resampler (CDJ_C6X_AUDIO_ASRC) absorbs the rest.
        env["CDJ_C6X_AUDIO"] = "1:%s:%s:%s" % (nonempty(env, "RING", "3000"), nonempty(env, "PREFILL", "150"),
                                               nonempty(env, "MAXLAT", "450"))
        env["CDJ_AUDIODEV"] = nonempty(env, "AUDIODEV", default_audiodev())
    chain.unset(env, "CDJ_AUDIO_LIVE", "CDJ_AUDIO_OUT")
    say("[%s] %s real-DSP deck(s): tags %s1 .. %s%s (controller mapping: cdjA -> %s1, cdjB -> %s2)"
        % (tag, ndecks, tag, tag, ndecks, tag, tag))
    say("[%s] audio: %s  ring/prefill/cap %s/%s/%s ms" % (
        tag, env.get("CDJ_AUDIODEV") or "off", nonempty(env, "RING", "3000"), nonempty(env, "PREFILL", "150"),
        nonempty(env, "MAXLAT", "450")))
    if nonempty(env, "AUTOLOAD", "1") == "1":
        say("[%s] each deck loads the first track and starts playing by itself (AUTOLOAD=0 leaves that to you)." % tag)
        say("[%s] the screen may stay on the BROWSE list after the auto-load: BROWSE toggles to the waveform view." % tag)

    # A raw FAT16 image instead of vvfat: vvfat commits the whole tree on every
    # guest write with the BQL held, which stalls the machine when the firmware
    # rewrites export.pdb.
    export_default(env, "MEDIA_MODE", "img")
    # The display board's RTOS idle loop becomes a halt, which frees most of a
    # core. The hook checks the opcode first. Empty = no hook.
    env["CDJ_GUI_IDLE_PC"] = ifset(env, "CDJ_GUI_IDLE_PC", found.gui_idle())
    if host.is_windows():
        export_default(env, "QEMU_BUILD", "/c/qemu-build-mingw")
        export_default(env, "QEMU_EB_BUILD", "/c/qemu-build-mingw-eb")
    # With a module the run-time auto-JIT is off, so no compiler runs
    # mid-session. AUTOJIT=1 keeps it on beside a module, AUTOJIT=0 turns it off.
    chosen = bool(env.get("C66X_JIT") or env.get("MODULE"))
    env["C66X_JIT"] = jit_module(env, m)
    export_default(env, "C66X_JIT_AUTO", host.native(dsp_module.auto_cache(Layout())))
    autojit = env.get("AUTOJIT", "")
    if autojit == "0" or (autojit != "1" and env["C66X_JIT"]):
        chain.unset(env, "C66X_JIT_AUTO")
    own = dsp_module.check(Layout(), m)
    if own.notice and not chosen:
        warn_banner(*own.notice)
    # Both knobs take the routines' addresses; 1 asks for the ones found in this image.
    if env.get("CDJ_NATIVE_LIBC", "1") in ("", "1"):
        env["CDJ_NATIVE_LIBC"] = found.native_pcs("native_memcmp", "native_strlen") or "0"
    if env.get("CDJ_NATIVE_COPY") == "1":
        env["CDJ_NATIVE_COPY"] = found.native_pcs("native_memcpy", "native_memset", "native_movmem") or "0"
    if not found.board_image:
        # The board's status reads of MAIN RAM sit at addresses of the CDJ-2000NXS2 1.87 MAIN.
        export_default(env, "CDJ_RAM_DIAG", "0")

    # Pro DJ Link, on by default. DJLINK=0 turns it off; DJLINK=tap:<adapter>
    # attaches the deck to a host TAP adapter (one deck) instead of the segment,
    # DJLINK=vmnet:<interface> to the Mac's own network and its DHCP server.
    #  CDJ_NETDEV        a multicast segment shared by every deck on GROUP;
    #                    QEMU's socket backend carries one frame per datagram.
    #  CDJ_ETHER_PHYADS  0,1,5. The link-up gate is link_status(0) | link_status(1).
    #  CDJ_ETHER_MAC     a distinct MAC per deck (%N% = deck number).
    # The deck will not announce without a DHCP lease, so a DHCP server runs
    # as long as the rig.
    export_default(env, "DJLINK", "1")
    dhcp = netdev = None
    if env["DJLINK"].startswith("tap:"):
        adapter = tap_adapter(env["DJLINK"][4:], ndecks)
        netdev, dhcp, where = "tap,id=djlink,ifname=" + adapter, "tap:" + TAP_HOST_IP, "adapter %s (host %s)" % (
            adapter, TAP_HOST_IP)
    elif env["DJLINK"].startswith("vmnet:"):
        interface = vmnet_interface(env["DJLINK"][6:])
        netdev, where = "vmnet-bridged,id=djlink,ifname=" + interface, "the network on " + interface
    elif env["DJLINK"] == "1":
        group = nonempty(env, "GROUP", DEFAULT_GROUP)
        # Windows reserves UDP ranges for Hyper-V/WSL, and a bind inside one
        # fails with only "Unknown error" from QEMU.
        gport = int(group.rsplit(":", 1)[-1])
        if host.in_ranges(gport, host.windows_reserved_ranges("udp")):
            warn("[%s] \u26a0 UDP port %d is in a Windows RESERVED range -- the" % (tag, gport))
            warn("[%s]   netdev cannot bind it and MAIN will not start. Pick another:" % tag)
            warn("[%s]   GROUP=239.77.77.1:45000 bash scripts/run/live_linked.sh %s" % (tag, tag))
            warn("[%s]   (netsh int ipv4 show excludedportrange protocol=udp)" % tag)
        netdev, dhcp, where = "socket,id=djlink,mcast=" + group, group, group
    if netdev:
        export_default(env, "CDJ_NETDEV", netdev)
        export_default(env, "CDJ_ETHER_PHYADS", "0,1,5")
        env["CDJ_ETHER_MAC"] = ifset(env, "CDJ_ETHER_MAC", "02:00:00:00:00:0%N%")
        if nonempty(env, "DJLINK_DHCP", "1") != "1":
            dhcp = None
        say("[%s] Pro DJ Link ON: %s, MAC %s, %s" % (
            tag, where, env["CDJ_ETHER_MAC"], "leases -> /tmp/cdj-%s-dhcpd.log" % tag if dhcp else "addresses from that network"))
        if env["DJLINK"] == "1":
            say("[%s]   watch it: python3 -m scripts.net.capture_link %s /tmp/cdj-%s.pcap  (score with scripts.net.score_link)"
                % (tag, group, tag))
    else:
        say("[%s] Pro DJ Link off (DJLINK=0)" % tag)
    # MAIN/DSP lockstep quantum. It sets how coarsely MAIN sees the DSP's play
    # position; at 16 ms the Pro DJ Link beat sender misses a few beats. One
    # deck can afford 4 ms, two decks cannot.
    export_default(env, "CDJ_C6X_QUANTUM_US", "4000" if str(ndecks) == "1" else "16000")
    # The start-up burst needs more DSP cycles per second than a slow host has, which
    # stalls the machine's clock and starves the audio sink. The DSP clock may fall to
    # what the host delivers, down to this many MHz, but never below a clock at which
    # the DSP has dropped an audio interrupt.
    # The floor is a clock at which the MP3 decoder still outruns play. It decodes
    # 291 frames per 10 s at 100 MHz, 591 at 129 and 994 at 168 (10.25 per MHz above
    # 71); play uses 383, and 444 at +16 % tempo, so 109 and 115 MHz only break even.
    # With a floor of 100 a busy host left the deck there for 50 to 90 s on end: 0.77x
    # in bursts, under 50 of the 150 frames (2 s) ahead that LOOP IN, hot cue record
    # and MEMORY require, and the DSP thread 93-99 % busy, so the clock could not rise.
    # At 125 the decoder runs 1.4x real time and those 2 s are back in 5. A host that
    # cannot deliver the floor runs late: wall over virtual time in the c6x[tick] sync line.
    export_default(env, "CDJ_C6X_GOVERN", "125")
    # A new heartbeat supersedes the queued ones on the GUI side, so keys reach
    # the screen quickly. 16, not 2: a queue of 2 starves the GUI link.
    export_default(env, "CDJ_SPILINK_FRESH", "16")
    # A receive that finds the queue empty gets the newest heartbeat again
    # after 20 ms; a starved GUI link driver gives up and the display freezes.
    export_default(env, "CDJ_GUI_LINK_IDLE_MS", "20")
    # Every mod the caller left unset gets its registry default.
    mod_list = mods.load(Layout(), m.id)
    for m in mod_list:
        value = m.off if mods.without_its_mod(mod_list, m, env) else mods.default(mod_list, m.env)
        for name in mods.env_names(m.env):
            export_default(env, name, value)
    # Diagnostic re-read and scan of every DMA'd display frame; off.
    export_default(env, "CDJ_GUI_FRAME_SCAN", "0")
    # TOUCH=1 (default): a click/drag in the display window, or a 'touch'/'tap'
    # on the panel key socket, becomes the report's touch X/Y (bytes 0x16..0x19).
    env["CDJ_TOUCH"] = nonempty(env, "TOUCH", "1")
    # MAXLAG=<ms>: cap how far a deck may fall behind real time. Without a cap a
    # deck that falls behind catches up by running fast, and the audio
    # resampler then plays up to 4 % sharp; with two decks and MASTER TEMPO the
    # worst lateness went from 20-54 s to 1 s at 250. 0 = QEMU's catch-up.
    env["CDJ_ICOUNT_MAXLAG_MS"] = nonempty(env, "MAXLAG", "250")
    # TBFAST=1 (default): seven QEMU fast paths (TB lookup, FPSCR exits,
    # code-page store checks, getenv cache, MMIO splitting) that remove most of
    # MAIN's emulation overhead. TBFAST=0 runs the plain QEMU paths.
    if nonempty(env, "TBFAST", "1") == "1":
        for k, v in (("CDJ_TB_FPSCR", "1"), ("CDJ_TB_XPAGE", "1"), ("CDJ_TB_CALLPRED", "1"), ("CDJ_SMC", "2"),
                     ("CDJ_ENVCACHE", "1"), ("CDJ_JC_HASH", "1"), ("CDJ_IOSPLIT", "1")):
            export_default(env, k, v)
    say("[%s] icount %s  DSP thread %s  module %s  native libc %s" % (
        tag, nonempty(env, "ICOUNT", "shift=2,sleep=on,align=on"), nonempty(env, "DSPTHREAD", "2"),
        env["C66X_JIT"] or "<none: auto-JIT into %s>" % (env.get("C66X_JIT_AUTO") or "off"), env["CDJ_NATIVE_LIBC"]))
    # SNAP=none: no RAM snapshots at the play key. Each 29 MB memsave stalls the
    # machine just as the track starts (0.5x for ~10 s), and the rig never
    # scores them.
    env.update({"LADDER": "0", "W1": "0", "THIN": nonempty(env, "THIN", "0"), "HOLDS": "0", "C6X": "1",
                "KEYBITS": "0x00", "SNAP": nonempty(env, "SNAP", "none"),
                "ICOUNT": nonempty(env, "ICOUNT", "shift=2,sleep=on,align=on"),
                "DSPTHREAD": nonempty(env, "DSPTHREAD", "2"), "GUI_DISPLAY": nonempty(env, "GUI_DISPLAY", "gtk"),
                "JOBS": str(ndecks), "WARMUP": nonempty(env, "WARM", "0"), "FILMN": str(frames),
                "MOTION_MS": nonempty(env, "MOTION_MS", "5000")})
    return dhcp


def raise_priority(lay, env, tag):
    """PRIO=AboveNormal|High|Normal: Windows priority class for every QEMU
    this start runs and for its mixer's DSP, set by a helper that ends with
    this process. A busy desktop otherwise keeps the vCPUs off the CPU."""
    prio = nonempty(env, "PRIO", "AboveNormal")
    if host.is_windows() and prio != "Normal":
        ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe")
        with open(os.path.join(lay.tmp, "%s-prio.txt" % tag), "wb") as log:
            subprocess.Popen([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              os.path.join(lay.run, "raise_priority.ps1"), "-Seconds", "0", "-Class", prio,
                              "-Parent", str(os.getpid())],
                             stdout=log, stderr=subprocess.STDOUT)
        chain.say("[%s] QEMU priority %s (PRIO=Normal to disable; log /tmp/%s-prio.txt)" % (tag, prio, tag))


def main(argv):
    tag = argv[0] if argv else "show"
    frames = argv[1] if len(argv) > 1 else "120"
    lay = Layout()
    env = dict(os.environ)
    ndecks = nonempty(env, "NDECKS", "1")
    # First, so that a second start under this name leaves the first one its logs.
    boot_deck.claim_names(lay, env, ["%s%d" % (tag, i) for i in range(1, int(ndecks) + 1)])
    for i in range(1, int(ndecks) + 1):
        chain.remove(os.path.join(lay.tmp, "bridge-main-%s%d.log" % (tag, i)))
        chain.remove(os.path.join(lay.tmp, "bridge-gui-%s%d.log" % (tag, i)))
    helpers = []
    group = rig_env(env, tag, ndecks, frames)
    if group:
        with open(os.path.join(lay.tmp, "cdj-%s-dhcpd.log" % tag), "wb") as log:
            helpers.append(subprocess.Popen(host.python_argv() + host.module("scripts.net.dhcp_server") + [
                group], stdout=log, stderr=subprocess.STDOUT))
    raise_priority(lay, env, tag)
    if cdj_model.load().tablet_peer:
        if group and not group.startswith("tap:"):
            with open(os.path.join(lay.tmp, "cdj-%s-tablet.log" % tag), "wb") as log:
                helpers.append(subprocess.Popen(host.python_argv() + host.module("scripts.net.tablet_peer") + [
                    group], stdout=log, stderr=subprocess.STDOUT))
        else:
            chain.err("[%s] this player's browse keys go to its tablet, which needs DJLINK=1 (not tap: or vmnet:)" % tag)
    try:
        return chain.run_script("play_real_dsp", [tag, ndecks], env)
    finally:
        for p in helpers:
            p.terminate()

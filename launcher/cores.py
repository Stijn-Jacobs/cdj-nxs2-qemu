# SPDX-License-Identifier: GPL-2.0-or-later
"""A processor core for the DSP that mixes. That program needs nearly all of one
core and sets the speed of a whole booth, and the program that happens to run on
the core's other hyperthread takes a good part of it. On Windows and Linux a
process hands the processors it may use down to what it starts, so the launcher
gives the core up for itself (reserve) before it starts anything and puts only
the DSP on it (place): boards, hub and players then stay off it. macOS has no
such setting.

CDJ_DSP_CORE=auto picks the core, a number names one of its logical processors,
and off leaves it all to the system. Unset is auto for a booth and off for a
mixer or player by itself. Beside two CDJ-2000NXS2 on a PC of 8 cores the
DJM-450's DSP took 0.70 of its own core, and 0.87 where Windows put it.
"""

import ctypes
import glob
import os
import re

from . import host
from .chain import say

KNOB = "CDJ_DSP_CORE"
# Below this many cores the players need every one of them themselves.
MIN_CORES = 8


def numbers(text):
    """The numbers of a list as the kernel writes them: 0-3,8 is 0, 1, 2, 3 and 8."""
    out = []
    for part in text.strip().split(","):
        if part:
            first, _, last = part.partition("-")
            out += range(int(first), int(last or first) + 1)
    return out


def _read(path):
    try:
        with open(path, encoding="ascii") as f:
            return f.read()
    except OSError:
        return ""


def _linux(root="/sys/devices"):
    """(how fast its kind is, its logical processors) of each core."""
    seen = {}
    fast = numbers(_read(root + "/cpu_core/cpus"))      # there on a processor with two kinds of cores
    for folder in glob.glob(root + "/system/cpu/cpu[0-9]*"):
        cpu = int(re.search(r"\d+$", folder)[0])
        both = numbers(_read(folder + "/topology/thread_siblings_list")) or [cpu]
        capacity = _read(folder + "/cpu_capacity").strip()
        seen[tuple(both)] = int(capacity) if capacity else int(cpu in fast)
    return [(kind, both) for both, kind in seen.items()]


def parse_windows(data):
    """_linux's list from GetLogicalProcessorInformationEx's RelationProcessorCore
    records; none on a machine with several processor groups."""
    cores, at = [], 0
    while at + 8 <= len(data):
        size = int.from_bytes(data[at + 4:at + 8], "little")
        if size < 48:
            break
        mask, group = int.from_bytes(data[at + 32:at + 40], "little"), int.from_bytes(data[at + 40:at + 42], "little")
        if group:
            return []
        cores.append((data[at + 9], tuple(n for n in range(64) if mask >> n & 1)))
        at += size
    return cores


def _windows():
    ask = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
    size = ctypes.c_uint32(0)
    ask(0, None, ctypes.byref(size))
    data = ctypes.create_string_buffer(size.value)
    return parse_windows(data.raw[:size.value]) if ask(0, data, ctypes.byref(size)) else []


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = ctypes.c_void_p
    return k


def allowed():
    """The logical processors this process may use; none named where the system
    has no such setting."""
    if not host.is_windows():
        return set(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else set()
    k, own, system = _kernel32(), ctypes.c_size_t(), ctypes.c_size_t()
    k.GetProcessAffinityMask(ctypes.c_void_p(k.GetCurrentProcess()), ctypes.byref(own), ctypes.byref(system))
    return {n for n in range(64) if own.value >> n & 1}


def allow(cpus, proc=None):
    """Lets `proc`, or this process, use these logical processors only. False when
    the system refuses or cannot."""
    if not host.is_windows():
        if not hasattr(os, "sched_setaffinity"):
            return False
        try:
            os.sched_setaffinity(proc.pid if proc else 0, cpus)
        except OSError:
            return False
        return True
    k = _kernel32()
    handle = int(proc._handle) if proc else k.GetCurrentProcess()
    return bool(k.SetProcessAffinityMask(ctypes.c_void_p(handle), ctypes.c_size_t(sum(1 << n for n in cpus))))


def cores():
    if host.is_windows():
        return _windows()
    return _linux() if hasattr(os, "sched_setaffinity") else []


def pick(found, usable, wanted="auto"):
    """The core for the DSP, as its logical processors, or () for none: the one
    `wanted` is on, else the last of the fastest kind, for the system's own work
    gathers on the first. Only one this process may use whole."""
    whole = [(kind, both) for kind, both in found if set(both) <= usable]
    if wanted != "auto":
        return next((both for _kind, both in whole if int(wanted) in both), ())
    if len(whole) < MIN_CORES:
        return ()
    fastest = max(kind for kind, _both in whole)
    return max(both for kind, both in whole if kind == fastest)


def reserve(env, default="off"):
    """Before anything is started: keeps this process and all it starts off the
    DSP's core, and names that core in `env` for the launcher of the mixer.
    `default` is for a CDJ_DSP_CORE that is unset or empty."""
    wanted = env.get(KNOB) or default
    if wanted != "auto" and not wanted.isdigit():
        return
    usable = allowed()
    core = pick(cores(), usable, wanted)
    # The core is already out of the set when the booth that started this one took it.
    if core and allow(usable - set(core)):
        env[KNOB] = str(core[0])
        say("processor core of the mixer's DSP: logical processor %d, its core kept free of the rest" % core[0])
    elif wanted == "auto":
        env[KNOB] = "off"         # the mixer's launcher does not try again


def place(proc, env):
    """Puts the DSP that mixes on the core reserve() set aside."""
    if env.get(KNOB, "").isdigit():
        allow({int(env[KNOB])}, proc)

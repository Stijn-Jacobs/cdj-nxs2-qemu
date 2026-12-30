# SPDX-License-Identifier: GPL-2.0-or-later
"""The player's headphones output on a sound device of its own.

CDJ_HEADPHONES in cdj.conf is `off`, or a device by the name the host's own
sound settings show. The player computes that output itself, from its channel
CUE and MASTER CUE buttons and the headphones MIX and LEVEL knobs. The guest
then has a second sound card for it, which only plays, and the stand-in copies
the output there (linux/standin/kinds/alsa_side.c, the headphones= of the
player's alsa row). The master stays on the default device, or goes to the one
CDJ_MASTER names: a DJ controller whose driver shows its two stereo outputs as
two devices, as Roland's does for the DJ-202 (MASTER OUTPUT and CUE OUTPUT),
takes both.

`<device> [3-4]` is a DJ controller that shows one 4-channel device instead, as
Roland's driver does for the DJ-202 on a Mac: the headphones play on its
channels 3-4 and the master on its 1-2, unless CDJ_MASTER names another device.
SDL and Core Audio have that, so Windows and macOS only.

HEADPHONES_AUDIODEV=<QEMU -audiodev value without id> replaces the lookup, as
AUDIODEV does the master's: HEADPHONES_AUDIODEV=wav,path=phones.wav records
it.
"""

import os
import re
import subprocess

from .chain import say
from .rig import host_audiodev

OFF = "off"
DEFAULT = "default"
PAIR = " [3-4]"
# QEMU's audio backends with out.device-channels and out.first-channel.
PAIR_BACKENDS = ("sdl", "coreaudio")
# What SDL opens at most.
SDL_CHANNELS = 8


def split(choice):
    """(device name, whether its channels 3-4 are meant)."""
    return (choice[:-len(PAIR)], True) if choice.endswith(PAIR) else (choice, False)


def _run(argv, env):
    try:
        return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _pulse_sinks(env):
    """The PulseAudio or PipeWire sinks: (description, channels, sink name)."""
    r = _run(["pactl", "list", "sinks"], dict(env, LC_ALL="C"))
    if not r or r.returncode:
        return None
    sinks = []
    for block in re.split(r"^Sink #", r.stdout.decode("utf-8", "replace"), flags=re.M)[1:]:
        found = [re.search(r"^\s*%s: (.+)$" % field, block, re.M) for field in ("Description", "Name")]
        spec = re.search(r"^\s*Sample Specification: .*?(\d+)ch\b", block, re.M)
        if all(found):
            sinks.append((found[0].group(1).strip(), int(spec.group(1)) if spec else 2, found[1].group(1).strip()))
    return sinks


def _backend():
    return host_audiodev().split(",")[0]


def devices(qemu, env):
    """The host's playback devices, (name, channels, the name the backend
    takes) each, or None when they cannot be listed: a QEMU without this
    repository's patches, or no pactl on Linux."""
    backend = _backend()
    if backend == "pa":
        return _pulse_sinks(env)
    r = _run([qemu, "-M", "none", "-display", "none", "-audiodev", backend + ",id=list,out.name=help"], env)
    if not r or r.returncode:
        return None
    found = re.findall(r"^(\d+)\t(.+?)\r?$", r.stdout.decode("utf-8", "replace"), re.M)
    return [(name, int(channels), name) for channels, name in found]


def choices(found):
    """What CDJ_HEADPHONES can be, of the devices `found`."""
    pairs = _backend() in PAIR_BACKENDS
    names = []
    for name, channels, _key in found:
        names += [name] + ([name + PAIR] if pairs and channels >= 4 else [])
    return list(dict.fromkeys(names))


def _find(name, found):
    return next((d for d in found if name in (d[0], d[2])), None)


def _named(device, channels=0):
    """The options that open `device` (of devices()), all its `channels` if given.
    Core Audio does not mix a stereo stream into a device of more channels, so
    it always gets them."""
    if _backend() == "coreaudio" and device[1] > 2:
        channels = device[1]
    return ",out.name=" + device[2].replace(",", ",,") + (
        ",out.device-channels=%d" % min(channels, SDL_CHANNELS) if channels else "")


def _master(env, found, audio, paired):
    """The master's audiodev: AUDIODEV, else CDJ_MASTER, else the first two
    channels of the headphones' own device `paired`, else the default device."""
    name = env.get("CDJ_MASTER") or DEFAULT
    if env.get("AUDIODEV"):
        return audio
    if name != DEFAULT:
        device = _find(name, found)
        if device:
            return audio + _named(device, device[1] if device == paired else 0)
        say("the master's sound device '%s' is not there: it plays on the default one" % name)
        return audio
    return audio + _named(paired, paired[1]) if paired else audio


def booth(qemu, env, audio):
    """(the mixer's audiodev in a booth, that of its headphones or ""): `audio`
    on the device CDJ_BOOTH_MASTER names, unless AUDIODEV says all of it, and
    the headphones where the hub brings them (CDJ_BOOTH_PHONES)."""
    env = dict(env, CDJ_MASTER=env.get("CDJ_BOOTH_MASTER") or DEFAULT, CDJ_HEADPHONES=env.get("CDJ_BOOTH_HEADPHONES") or OFF)
    phones = ""
    if env.get("CDJ_BOOTH_PHONES"):
        audio, phones = outputs(qemu, env, audio)
    if not phones and env["CDJ_MASTER"] != DEFAULT and not env.get("AUDIODEV"):
        audio = _master(env, devices(qemu, env) or [], audio, None)
    return audio, phones


def outputs(qemu, env, audio):
    """(the master's audiodev, the headphones' or "") for the CDJ_HEADPHONES of
    `env`. A device that is not there is said and left out."""
    choice = env.get("CDJ_HEADPHONES") or OFF
    override = env.get("HEADPHONES_AUDIODEV")
    if audio == "none" or (choice == OFF and not override):
        return audio, ""
    if override:
        driver, _, options = override.partition(",")
        dev = "%s,id=headphones%s" % (driver, "," + options if options else "")
    else:
        found = devices(qemu, env)
        if found is None:
            say("the sound devices cannot be listed (%s): starting without the headphones output"
                % ("no pactl" if os.name != "nt" and host_audiodev().startswith("pa")
                   else "this QEMU is older than the option"))
            return audio, ""
        name, pair = split(choice)
        match = _find(name, found)
        if not match or (pair and choice not in choices(found)):
            say("the headphones' sound device '%s' is not there: starting without the headphones output "
                "(there is: %s)" % (choice, ", ".join(choices(found)) or "none"))
            return audio, ""
        driver, _, options = host_audiodev().partition(",")
        dev = "%s,id=headphones%s%s" % (driver, "," + options if options else "", _named(match, match[1] if pair else 0))
        if pair:
            dev += ",out.first-channel=2"
        audio = _master(env, found, audio, match if pair else None)
        say("headphones on %s" % choice)
    return audio, dev


def plan(qemu, env, audio):
    """(the master's audiodev, QEMU's options for the headphones, the knobs of
    the guest's command line) for the CDJ_HEADPHONES of `env`. A device that
    is not there is said and left out: the player starts without it."""
    audio, dev = outputs(qemu, env, audio)
    if not dev:
        return audio, [], []
    return (audio, ["-audiodev", dev, "-device", "virtio-sound-pci,audiodev=headphones,streams=1"],
            ["CDJ_OUTPUTS=headphones"])

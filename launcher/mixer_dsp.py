# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ_MIXER_DSP=1: an all-in-one player's mixer on its own chips. The mixer
MCU (a MODEL_MCU row marked dsp) runs its firmware in QEMU's imxrt10xx
machine as the deck MCUs do; the DSP program its update carries for the
mixer DSP runs in c6747run (CDJ_MIXER_DSP_RUNNER, with the module C66X_JIT
names) on the MCU's DSP link, and mixes the decks the stand-in's alsa row
sends it on the player's cdj.audio port, its main out going back the same
way. The mixer's panel is the user's hands: mixer_panel.py hands the MCU the
controls the stand-in forwards on cdj.mixpanel, as its panel MCU and fader
board would."""
import os
import sys

from . import host
from .chain import say
from .host import pick_tcp_port

# The first of the chain's TCP ports, past the MCU links' (vm.MCU_PORT).
PORT = 40170


def chain(image_path, env):
    """For the MCU on image_path: (the player's QEMU options, the MCU's QEMU
    options, the other programs as (name, argv)), or None without a runner."""
    runner = env.get("CDJ_MIXER_DSP_RUNNER", "")
    if not os.path.isfile(runner):
        say("CDJ_MIXER_DSP=1 needs CDJ_MIXER_DSP_RUNNER, the path of a built c6747run; the stand-in mixer plays")
        return None
    ports, port = [], PORT
    for _ in range(9):
        port = pick_tcp_port(port)
        ports.append(port)
        port += 1
    spi, ready, pcm, panel, request, faders, controls, push, matrix = ports
    client = "socket,id=%s,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on"
    server = "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on"
    vm_args = ["-chardev", client % ("mixaudio", pcm), "-device", "virtserialport,chardev=mixaudio,name=cdj.audio",
               "-chardev", server % ("mixpanel", controls),
               "-device", "virtserialport,chardev=mixpanel,name=cdj.mixpanel"]
    # The MCU's DSP link and ready line; its panel MCU's SPI and request line
    # (GPIO2_IO03); its own keys: the rotary push (GPIO2_IO00), active low, and
    # the key matrix on GPIO3 (column data 2, clock 4, rows 3 and 1); the
    # fader board on its eighth serial port.
    mcu_args = ["-chardev", client % ("lpspi4", spi), "-chardev", client % ("gpio2.5", ready),
                "-chardev", server % ("lpspi1", panel), "-chardev", server % ("gpio2.3", request),
                "-chardev", server % ("gpio2.0", push), "-chardev", server % ("matrix3.2.4.3.1", matrix)]
    mcu_args += ["-serial", "null"] * 7 + ["-serial", "tcp:127.0.0.1:%d,server=on,wait=off,nodelay=on" % faders]
    dsp = [runner, "-c", "1000000000000000", "-pollskip", "-spifree", "-spilink", str(spi), "-spiready", str(ready),
           "-pcmlink", str(pcm), host.native(image_path)]
    panel_source = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "mixer_panel.py"),
                    str(controls), str(panel), str(request), str(faders), str(push), str(matrix)]
    return vm_args, mcu_args, [("mixer-dsp", dsp), ("mixer-panel", panel_source)]

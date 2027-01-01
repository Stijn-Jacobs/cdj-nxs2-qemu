# SPDX-License-Identifier: GPL-2.0-or-later
"""CDJ_MIXER_DSP=1: an all-in-one player's mixer on its own chips. The mixer
MCU (a MODEL_MCU row with a dsp= mark) runs its firmware in QEMU as the deck
MCUs do; the DSP program its update carries for the mixer DSP runs in
c6747run (CDJ_MIXER_DSP_RUNNER, or the one build_mixer_dsp_module.sh builds
beside the DSP core, with the module C66X_JIT names) on the MCU's
DSP link, and mixes the decks the stand-in's alsa row sends it on the
player's cdj.audio port, its main out going back the same way. The mixer's
panel is the user's hands: mixer_panel.py hands the MCU the controls the
stand-in forwards on cdj.mixpanel, as its panel MCU and fader board would,
as the player's mixer_panel.json lays them out.

The row's marks wire the MCU's pins (mcu_chips.py names the pins of a chip):

  dsp=<link>:<pin>  the DSP link, its kind and the MCU's pin it is on; the
                    DSP's boot and host port are links of their own, joined
                    with +: dsp=ais:aisboot+hpi:hpi
  ready=<pin>       the DSP's ready line, an input of the MCU (a spi link's)
  panel=<pin>       the panel MCU's SPI, which the MCU takes the panel frame from
  request=<pin>     the panel MCU's request line, one exchange per falling edge
  push=<pin>        the MCU's own rotary push, active low
  matrix=<keys>     the MCU's key matrix of the browse and LOAD keys
  faders=serial<n>  the serial port of the MCU the fader board is on
  panelm=<port>     the MCU's serial link to its panel controller
  pcmin=<lanes> pcmout=<lanes>
                    the DSP's audio lanes (c6747run's -pcmin and -pcmout),
                    mcasp.serializer.slot each; without them its own default
  dsphigh=<pins>    the DSP's GPIO inputs the board holds high, bank.bit each
                    (c6747run's -gpiohigh)
  headphones=<lanes> booth=<lanes>
                    the pair of each of the player's other outputs, asked of
                    the DSP after the pcmout= lanes when the start has a sound
                    device for it (CDJ_OUTPUTS, which headphones.py sets)
  capture=<lanes>   the pair the player reads back from its sound card, as its
                    recorder does; asked of the DSP last, in every start. The
                    player's alsa row then has capture=dsp

The MCU's own inputs the layout names (its converter channels, its encoder's
timer) are pins of their own, which mixer_panel.py drives.

A row with dsprom=<pin> as well runs without CDJ_MIXER_DSP=1 too, as the deck
MCUs do: its MCU and its panel, for the lamps the MCU lights itself, and no
DSP on the link. What it makes of the DSP's words, the level meters, stays
dark then, and the stand-in mixes.
"""
import os
import re
import sys
from collections import namedtuple

from . import dsp_module, host
from .chain import say, warn_box
from .host import pick_tcp_port
from .mcu_chips import DSP_NUMBERS, LANES, ChipError, mark, pin_ok
from .mixer_panel import endpoints, inputs, layout, layout_path

# c6747run's options for each kind of DSP link: the option that takes the
# port the MCU's end is on, the option for the line that says the DSP is
# ready (or ""), the options the link brings along, and the option that names
# the image the link's far end holds (or "": the image is the runner's own
# argument). A DSP the MCU boots by an AIS link takes no image of its own.
Link = namedtuple("Link", "port ready flags image")
LINKS = {"spi": Link("-spilink", "-spiready", ("-spifree",), ""),
         "ais": Link("-aisboot", "", (), "-aisimage"),
         "hpi": Link("-hpilink", "", (), "")}

# How long the runner waits for the decks' next frame before the DSP runs on
# with silence (c6747run's own is 20 ms). On a busy host the player hands its
# sound over up to 40 ms late, while its sound card still holds 60 to 100 ms,
# so a longer wait costs nothing and the silence would be heard as a gap. A
# stream that ends is waited for once, not on every frame.
PCM_WAIT_MS = 60
# With a host port the runner answers the mixer's CPU while it waits, so it can
# wait out a longer hiccup of the player: on a busy PC its sound came more than
# 60 ms late, and the silence put in then was a hole of 10 ms in the master. All
# decks come in one stream, which goes on while one of them is paused.
HPI_PCM_WAIT_MS = 200

# How long the DSP that mixes waits for the booth's hub before it runs on with
# silence. Longer than any hiccup of a player, whose sound stays whole; not for
# ever, since the hub in turn waits for the DSP's output, which may start later
# than its input.
BOOTH_WAIT_MS = "1000"

DSP_PINS = r"\d\.\d+(,\d\.\d+)*"
# The outputs beside the master, as the stand-in's alsa row names them.
OUTPUTS = ("headphones", "booth")
# And what the player reads back from its card, in every start.
CAPTURE = "capture"

PLAYER_RATE = "44100"       # frames a second of every player's sound


# What kind of pin of the chip each endpoint of a panel layout is, in the order
# the chain takes its ports in (the host's controls link comes after the
# serial ones that sit before it, as it always has).
ENDPOINTS = {"panel": "spi", "request": "gpio", "faders": "serial", "push": "gpio", "matrix": "matrix",
             "panelm": "serial"}


def wiring(row, player):
    """The row's marks as ([(link kind, pin)], {name: pin}), for the endpoints
    the player's panel layout names; ChipError for a row that leaves one out or
    names a pin its chip has not, or a link kind with no runner option yet."""
    where = "MODEL_MCU row %s" % row.name
    links = []
    for part in mark(row, "dsp").split("+"):
        kind, _colon, pin = part.partition(":")
        if kind not in LINKS or not pin or any(kind == k for k, _p in links):
            raise ChipError("%s: dsp=%s names a link kind that is not one of: %s"
                            % (where, mark(row, "dsp") or "(missing)", ", ".join(LINKS)))
        if not pin_ok(row.chip, kind, pin):
            raise ChipError("%s: dsp=%s:%s is not a %s pin of the %s" % (where, kind, pin, kind, row.chip.name))
        links.append((kind, pin))
    named = endpoints(layout(player))
    if named - set(ENDPOINTS):
        raise ChipError("%s: %s's mixer_panel.json names endpoints with no pin kind here: %s"
                        % (where, player, ", ".join(sorted(named - set(ENDPOINTS)))))
    wanted = {name: ENDPOINTS[name] for name in ENDPOINTS if name in named}
    if any(LINKS[kind].ready for kind, _pin in links):
        wanted = {"ready": "gpio", **wanted}
    pins = {}
    for key, pin_kind in wanted.items():
        pins[key] = mark(row, key)
        if not pins[key]:
            raise ChipError("%s: a dsp row needs %s=" % (where, key))
        if pin_kind == "serial" and not pin_ok(row.chip, pin_kind, pins[key]):
            raise ChipError("%s: %s=%s is not a serial port of the %s" % (where, key, pins[key], row.chip.name))
        if pin_kind != "serial" and not pin_ok(row.chip, pin_kind, pins[key]):
            raise ChipError("%s: %s=%s is not a %s pin of the %s" % (where, key, pins[key], pin_kind, row.chip.name))
    for key in ("pcmin", "pcmout", CAPTURE) + OUTPUTS:
        if mark(row, key) and not re.fullmatch(LANES, mark(row, key)):
            raise ChipError("%s: %s=%s is not a list of mcasp.serializer.slot lanes" % (where, key, mark(row, key)))
    if mark(row, "dsphigh") and not re.fullmatch(DSP_PINS, mark(row, "dsphigh")):
        raise ChipError("%s: dsphigh=%s is not a list of bank.bit pins" % (where, mark(row, "dsphigh")))
    for key in OUTPUTS + (CAPTURE,):
        if mark(row, key) and (mark(row, key).count(",") != 1 or not mark(row, "pcmout")):
            raise ChipError("%s: %s= wants two lanes, left and right, beside pcmout=" % (where, key))
    for pin in inputs(layout(player)):
        if not any(pin_ok(row.chip, kind, pin) for kind in row.chip.pins):
            raise ChipError("%s: %s's mixer_panel.json has an input on %s, which is not a pin of the %s"
                            % (where, player, pin, row.chip.name))
    return links, pins


def outputs(row, env):
    """The row's outputs beside the master that this start plays, in the order of
    CDJ_OUTPUTS: the stand-in reads their pairs in that order after the master's."""
    return [role for role in env.get("CDJ_OUTPUTS", "").split(",") if role in OUTPUTS and mark(row, role)]


def runner_path(env):
    """The c6747run to start: the one CDJ_MIXER_DSP_RUNNER names, else the one
    beside the DSP core, the package's or the built one ("" without either)."""
    if env.get("CDJ_MIXER_DSP_RUNNER"):
        built = [env["CDJ_MIXER_DSP_RUNNER"]]
    else:
        folder = (os.path.dirname(env.get("C66X_JIT_LIB", "")) or env.get("C66X_JIT_LIBDIR")
                  or os.path.join(host.home(env), "build", "c6x"))
        built = [host.native(os.path.join(folder, "c6747run" + host.exe_suffix()))]
    return next((path for path in built if os.path.isfile(path)), "")


# Set by settle when its warning has said that the simple mix plays, and why.
TOLD = "CDJ_MIXER_DSP_TOLD"


def settle(lay, m, env):
    """CDJ_MIXER_DSP in `env`, where the caller set none: on when the player's
    mixer DSP can keep up here, so with its runner and its native module built
    (setup does both) and the MCUs not turned off (CDJ_MCU=0)."""
    if m.mixer_dsp_gen_args and not env.get("CDJ_MIXER_DSP"):
        env["CDJ_MIXER_DSP"] = "0"
        if env.get("CDJ_MCU") == "0":
            return
        module = dsp_module.mixer_module(lay, m)
        if not runner_path(env):
            lacks = "c6747run, which runs it, is missing"
        elif module:
            env["CDJ_MIXER_DSP"] = "1"
            if dsp_module.mixer_outdated(module, m):
                say("the %s's mixer module was built with an older recipe; %s builds a faster one"
                    % (m.title, dsp_module.build_command(lay, m)))
            return
        else:
            lacks = dsp_module.mixer_lacks(lay, m)
        env[TOLD] = "1"
        warn_box("simple mix only",
                 "The %s's own mixer is off: %s." % (m.title, lacks),
                 "Its own EQ, SOUND COLOR FX and BEAT FX are missing until you run this once",
                 "and answer yes to the DSP module (about 15 to 40 minutes):",
                 "",
                 "    " + dsp_module.build_command(lay, m))


def wanted(row, env):
    """Whether this start runs the DSP program behind the row's MCU."""
    return bool(mark(row, "dsp")) and env.get("CDJ_MIXER_DSP") == "1"


def runner_env(lay, m, env):
    """The environment of the DSP runner: `env` with the installed mixer module
    as C66X_JIT, unless the caller named one; CDJ_MIXER_DSP_PROFILE=<folder>
    runs it without a module and has it write its profile there when it
    exits, the input of build_mixer_dsp_module.sh."""
    out = dict(env)
    profile = env.get("CDJ_MIXER_DSP_PROFILE")
    if profile:
        out.pop("C66X_JIT", None)
        out["C66X_JIT_PROFILE"] = host.native(profile)
    elif not env.get("C66X_JIT"):
        path = dsp_module.mixer_module(lay, m)
        if path:
            out["C66X_JIT"] = host.native(path)
    return out


def who_mixes(lay, m, mcus, env):
    """The line that says whether the player's own mixer program runs in this
    start or the emulator's simple mix plays, by the programs it starts (`mcus`,
    as vm.mcu_links gave them), and how to have the player's own; "" for a
    player that has no such program, or when settle has said it."""
    if not dsp_module.mixer_image(lay, m) or env.get(TOLD):
        return ""
    module = env.get("CDJ_MIXER_DSP_PROFILE") or runner_env(lay, m, env).get("C66X_JIT")
    setting = "with CDJ_MIXER_DSP=1 in the environment"
    build = "%s %s builds" % (dsp_module.build_command(lay, m), setting)
    if any(name == "mixer-dsp" for name, _argv in mcus):
        return "the %s's own mixer program mixes the sound" % m.title + (
            "" if module else "; it has no DSP module yet, so the sound gaps: %s it" % build)
    line = "the emulator's simple mix plays, not the %s's own mixer program" % m.title
    if env.get("CDJ_MIXER_DSP") == "1":
        # Asked for, and what stands in its way has been said already.
        return line + ", which cannot run here (see above)"
    use = "./start.sh --model %s %s" % (m.id, setting)
    if not module:
        return line + "; %s its DSP module, then %s runs it" % (build, use)
    if not runner_path(env):
        return line + "; ./build.sh runner builds what it runs in, then %s runs it" % use
    return line + "; %s runs it" % use


def app_wait(m, mcus):
    """The virtual deck app's options that have it say the mixer is still
    starting: none unless this start runs the player's own mixer program and
    its panel layout names the lamp bits that show it runs."""
    if not any(name == "mixer-dsp" for name, _argv in mcus):
        return []
    ready = layout(m.id).get("lamps", {}).get("ready")
    return ["--mixer-wait", ",".join("%d:%d" % (at, mask) for at, mask in ready)] if ready else []


def sound_row(m):
    """The MODEL_DSPS row of the DSP that mixes, or None."""
    return next((row for row in m.dsps if row.pcmin), None)


def converted(row):
    """Whether a rate converter stands between the hub and that DSP."""
    return (row.fs or PLAYER_RATE) != PLAYER_RATE


def board_env(lay, m, name, env):
    """The environment of board_dsps' runner of that name: with the sound link
    (CDJ_BOOTH_DSP) a DSP gets its own compiled module; the one that mixes
    takes the one the caller named in C66X_JIT, writes its profile instead
    with CDJ_MIXER_DSP_PROFILE, as runner_env has it, and says so when it has
    no module it may load."""
    row = next((row for row in m.dsps if row.name == name), None)
    if not row or not env.get("CDJ_BOOTH_DSP"):
        return env
    if row == sound_row(m):
        if env.get("CDJ_MIXER_DSP_PROFILE"):
            return runner_env(lay, m, env)
        if env.get("C66X_JIT"):
            return env
    env = {k: v for k, v in env.items() if k != "C66X_JIT"}
    path = dsp_module.board_module(lay, m, row)
    if not path:
        if row == sound_row(m):
            say("%s: no compiled module of this version for the DSP that mixes, which runs far below real time" % m.title)
        return env
    return dict(env, C66X_JIT=host.native(path))


def panel_fed(m):
    """True for a unit whose own board takes its controls from programs of
    board_dsps: one with DSPs of its own, or with its DSP inside its main chip
    and a mixer_panel.json. A Linux player's panel is mcu_args' business."""
    return bool(m.dsps) or not m.is_linux and os.path.isfile(layout_path(m.id))


def board_dsps(m, folder, logs, env):
    """For a player whose own board boots its DSPs (MODEL_DSPS): the board's
    QEMU options, a socket on each DSP's boot wire and host port, and
    a c6747run for each as (name, argv), on the ports after the player's link
    base; and with a mixer_panel.json the links of its panel and
    the mixer_panel.py on them, which takes the controls from
    CDJ_MIXER_CONTROLS, the port of who sends them, or leaves them as the
    layout sets them. With CDJ_MIXER_APP=<tag>:<port>, where the virtual deck
    app sends its drawn controls, mixer_relay.py is who sends them. Without a built c6747run the board runs with no DSP.

    CDJ_BOOTH_DSP=<port>, where the booth's hub (booth_hub.py) connects, gives
    the DSP that mixes its sound link there; without it no
    DSP has any sound in or out. A DSP that runs at another rate than
    the players has pcm_rate, built beside c6747run, on that port: one for all channels, which ends with the DSP or the hub and
    does not notice a player that comes or goes, whose channel the hub fills with silence.
    CDJ_BOOTH_SPEAKERS=<port> is where the board then takes the master from the hub, to play it, and
    CDJ_BOOTH_PHONES=<port> the headphones, whose lanes then follow the master's."""
    if not panel_fed(m):
        return [], []
    args, runners = [], []
    port = host.port_base(env) + host.CHAIN_OFFSET

    def wire(name, options):
        nonlocal port
        taken = pick_tcp_port(port)
        port = taken + 1
        args.extend(["-chardev", "socket,id=%s,host=127.0.0.1,port=%d,%s,nodelay=on" % (name, taken, options)])
        return str(taken)

    sound = env.get("CDJ_BOOTH_DSP", "")
    for name, key in (("speakers", "CDJ_BOOTH_SPEAKERS"), ("phones", "CDJ_BOOTH_PHONES")):
        if sound and env.get(key):
            args += ["-chardev", "socket,id=%s,host=127.0.0.1,port=%s,server=on,wait=off,nodelay=on" % (name, env[key])]
    runner = runner_path(env)
    mixing = None       # the DSP with the sound link: its row and its runner's argv
    if runner or not m.dsps:
        for row in m.dsps:
            link = LINKS["ais"]
            argv = [runner, "-c", "1000000000000000", "-pollskip"]
            if row.ais:
                argv += [link.port, wire(row.ais, "reconnect-ms=200"),
                         "-aislog", host.native(os.path.join(logs, "%s-%s.ais.log" % (m.id, row.name))),
                         link.image, host.native(os.path.join(folder, row.image))]
            if row.hpi:
                argv += [LINKS["hpi"].port, wire(row.hpi, "reconnect-ms=200")]
            if not row.ais:
                argv += ["-hpiboot"]
            if row.hpiid:
                argv += ["-hpiid", row.hpiid]
            for key in DSP_NUMBERS:
                if getattr(row, key):
                    argv += ["-" + key, getattr(row, key)]
            horizon = env.get("CDJ_MIXER_DSP_HORIZON", m.mixer_dsp_horizon)
            if horizon:
                argv += ["-horizon", horizon]
            if sound and row.pcmin:
                mixing = row, argv
            runners.append((row.name, argv))
    else:
        say("the %s's DSPs need c6747run, which ./setup.sh --model %s builds; the mixer will not get past its start-up"
            % (m.title, m.id))
    if os.path.isfile(layout_path(m.id)):
        lay = layout(m.id)
        pins = lay.get("pins", {})
        ports = ["%s=%s" % (name, wire(pins.get(name, name), "server=on,wait=off")) for name in sorted(endpoints(lay)) + inputs(lay)]
        controls = env.get("CDJ_MIXER_CONTROLS", "0")
        if env.get("CDJ_MIXER_APP"):
            controls = str(pick_tcp_port(port))
            port = int(controls) + 1
            runners.append(("controls", [sys.executable, *host.module("launcher.mixer_relay"), m.id,
                                         *env["CDJ_MIXER_APP"].split(":"), controls]))
        runners.append(("panel", [sys.executable, *host.module("launcher.mixer_panel"), m.id, controls] + ports))
    if mixing:
        row, argv = mixing
        if converted(row):
            program = os.path.join(os.path.dirname(runner), "pcm_rate" + host.exe_suffix())
            if not os.path.isfile(program):
                say("%s: no pcm_rate beside %s, which brings the players' sound to the mixer's %s Hz: it stays silent"
                    % (m.title, runner, row.fs))
                return args, runners
            hub, sound = sound, str(pick_tcp_port(port))
            runners.append(("rate", [program, "-in", PLAYER_RATE, "-out", row.fs, "-lanes", str(len(row.pcmin.split(","))),
                                     "-listen", hub, "-connect", sound]))
        argv += ["-pcmlink", sound, "-pcmwait", BOOTH_WAIT_MS, "-pcmin", row.pcmin,
                 "-pcmout", row.pcmout + ("," + row.headphones if env.get("CDJ_BOOTH_PHONES") else "")]
        if row.inwire == "left":
            argv.append("-rxleft")
    return args, runners


def chain(row, image_path, env, player, horizon="", poll_sigs=()):
    """For the MCU of that row, on image_path, in that player (whose
    mixer_panel.json lays out its panel): (the player's QEMU options, the
    MCU's QEMU options, the other programs as (name, argv)), or None without
    a runner. The runner keeps time by `horizon` (c6747run's -horizon: off,
    shadow or on; the model's MODEL_MIXER_DSP_HORIZON) unless
    CDJ_MIXER_DSP_HORIZON says otherwise. poll_sigs are the idle loops of the
    DSP program (the model's MODEL_MIXER_DSP_POLL_SIGS), the runner's -pollsig
    values; without them the runner knows only its built-in ones."""
    links, pins = wiring(row, player)
    own_inputs = inputs(layout(player))
    alone = mark(row, "dsprom") and not wanted(row, env)
    runner = "" if alone else runner_path(env)
    if not runner and not alone:
        say("CDJ_MIXER_DSP=1 needs c6747run, which scripts/build/build_mixer_dsp_module.sh builds "
            "(or CDJ_MIXER_DSP_RUNNER, the path of one); the stand-in mixer plays")
        if not mark(row, "dsprom"):
            return None
    if not runner:
        links = []
        pins.pop("ready", None)
    # A port for each DSP link, the ready line and the audio, then one for each
    # endpoint of the layout and the stand-in's controls link, which comes
    # before the keys' as it always has.
    names = [kind for kind, _pin in links] + (["ready"] if "ready" in pins else []) + (["pcm"] if runner else [])
    names += [n for n in ENDPOINTS if n in pins and n in ("panel", "request", "faders")]
    names += ["controls"] + [n for n in ENDPOINTS if n in pins and n not in ("panel", "request", "faders")]
    names += own_inputs
    ports, port = {}, host.port_base(env) + host.CHAIN_OFFSET
    for name in names:
        port = pick_tcp_port(port)
        ports[name] = port
        port += 1
    client = "socket,id=%s,host=127.0.0.1,port=%d,reconnect-ms=200,nodelay=on"
    server = "socket,id=%s,host=127.0.0.1,port=%d,server=on,wait=off,nodelay=on"
    vm_args = ["-chardev", server % ("mixpanel", ports["controls"]),
               "-device", "virtserialport,chardev=mixpanel,name=cdj.mixpanel"]
    if runner:
        vm_args = ["-chardev", client % ("mixaudio", ports["pcm"]),
                   "-device", "virtserialport,chardev=mixaudio,name=cdj.audio"] + vm_args
    # The MCU's DSP link and ready line; the panel MCU's SPI and request line,
    # its own keys, the rotary push and the key matrix, as the layout has them;
    # a serial port for each endpoint that is one (the fader board), the
    # others unconnected.
    mcu_args = []
    for kind, pin in links:
        mcu_args += ["-chardev", client % (pin, ports[kind])]
    if "ready" in pins:
        mcu_args += ["-chardev", client % (pins["ready"], ports["ready"])]
    # A serial endpoint is one of the MCU's numbered serial ports (-serial), or
    # a port of a chip that names them as chardevs.
    numbered = {n for n in ENDPOINTS if n in pins and ENDPOINTS[n] == "serial" and re.fullmatch(r"serial\d+", pins[n])}
    for name in ("panel", "request", "push", "matrix", "panelm"):
        if name in pins:
            mcu_args += ["-chardev", server % (("matrix" if name == "matrix" else "") + pins[name], ports[name])]
    for pin in own_inputs:
        mcu_args += ["-chardev", server % (pin, ports[pin])]
    serials = {int(pins[n][len("serial"):]): ports[n] for n in numbered}
    for number in range(1, max(serials, default=0) + 1):
        mcu_args += ["-serial", "tcp:127.0.0.1:%d,server=on,wait=off,nodelay=on" % serials[number]
                     if number in serials else "null"]
    panel_source = [sys.executable, *host.module("launcher.mixer_panel"), player, str(ports["controls"])]
    panel_source += ["%s=%d" % (n, ports[n]) for n in ENDPOINTS if n in pins]
    panel_source += ["%s=%d" % (pin, ports[pin]) for pin in own_inputs]
    if not runner:
        return vm_args, mcu_args, [("mixer-panel", panel_source)]
    image = host.native(image_path)
    dsp = [runner, "-c", "1000000000000000", "-pollskip"]
    for sig in poll_sigs:
        dsp += ["-pollsig", sig]
    if env.get("CDJ_MIXER_DSP_HORIZON", horizon):
        dsp += ["-horizon", env.get("CDJ_MIXER_DSP_HORIZON", horizon)]
    for kind, _pin in links:
        link = LINKS[kind]
        dsp += list(link.flags) + [link.port, str(ports[kind])]
        if link.ready:
            dsp += [link.ready, str(ports["ready"])]
        if link.image:
            dsp += [link.image, image]
    dsp += ["-pcmlink", str(ports["pcm"]), "-pcmwait",
            str(HPI_PCM_WAIT_MS if any(kind == "hpi" for kind, _pin in links) else PCM_WAIT_MS)]
    lanes = mark(row, "pcmout") and ",".join(
        mark(row, key) for key in ["pcmout"] + outputs(row, env) + [CAPTURE] * bool(mark(row, CAPTURE)))
    for option, value in (("-pcmin", mark(row, "pcmin")), ("-pcmout", lanes), ("-gpiohigh", mark(row, "dsphigh"))):
        if value:
            dsp += [option, value]
    if not any(LINKS[kind].image for kind, _pin in links):
        dsp.append(image)
    return vm_args, mcu_args, [("mixer-dsp", dsp), ("mixer-panel", panel_source)]

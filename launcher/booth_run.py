# SPDX-License-Identifier: GPL-2.0-or-later
"""./start.sh --booth: the mixer first, then the players on its channels, one
status line each, until the mixer's window closes, Ctrl-C or ./start.sh stop.

Each machine is a start of its own (python -m launcher start --model <id>)
with its output in logs/booth-*.log, and booth_hub.py carries the players'
sound to the mixer. A machine is up once the hub has its sound connection. A
player that never comes up is named and left out; without the mixer there is
nothing to hear, so then nothing else starts.

One window shows them all (app/virtual_deck.py --booth): it opens first, and
each machine joins it when it has its ports (CDJ_APP_ATTACH). Closing it stops
the booth. With --no-app each machine has a window of its own.
"""

import glob
import json
import os
import re
import signal
import subprocess
import sys
import time

from . import booth, chain, conf, cores, deck, dsp_module, headphones, host, mixer_dsp, model, setup, units
from .chain import say
from .console import Console, _tail, shown_log

# The ports of the hub, the mixer's DSP and its board's speakers and headphones, or the next free ones.
HUB_PORT = 41900
DSP_PORT = 41870
SPEAKERS_PORT = 41860
PHONES_PORT = 41861
# Where the mixer takes its controls (launcher/mixer_relay.py), and where the
# booth's window and the controller's bridge meet (midi/booth.py), likewise.
PANEL_PORT = 7220
LINE_PORT = 7240
# How long a machine may take to connect its sound: a first boot takes a minute.
UP_S = 300
# How long the machines get to stop in order; `start.sh stop` waits as long.
STOP_S = 75
# The hub's samples a second, and the seconds its speed is taken over.
RATE, SPEED_OVER_S = 44100, 8.0


class Part:
    """One process of the booth: `up` is the hub's line that says it is there."""

    def __init__(self, title, argv, env, log, up, alone=""):
        self.title, self.argv, self.env, self.log, self.up, self.alone = title, argv, env, log, up, alone
        self.process = None

    def start(self):
        # In a session of its own, so that Ctrl-C reaches only this program,
        # which then stops the machines in order.
        own = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if host.is_windows()
               else {"start_new_session": True})
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(self.argv, env=chain.launcher_env(dict(os.environ, **self.env)),
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **own)

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def ask_stop(self):
        if self.env.get("LAUNCHER_STOP_FILE"):
            open(self.env["LAUNCHER_STOP_FILE"], "a").close()
        elif self.running:
            self.process.terminate()


def wires(b, relay_port):
    """{channel: the port of its relay}, 0 the mixer's: free ones, picked here
    once for the machines, the controller and the window."""
    out, port = {0: host.pick_tcp_port(PANEL_PORT)}, relay_port
    for n, _m in b.players:
        port = host.pick_tcp_port(max(port + 1, relay_port + n))
        if port == out[0]:
            port = host.pick_tcp_port(port + 1)
        out[n] = port
    return out


def tag(lay, n, m):
    """The word the player on channel `n`, or the mixer (0), goes by on its relay."""
    if n:
        return "booth%d1" % n
    with open(os.path.join(units.folder(m.app_face or m.id, lay.emu), "face.json"), encoding="utf-8") as f:
        return json.load(f)["tag"] + "1"


def player_settings(env, c):
    """What start changes in cdj.conf's settings `c` for a player of a booth
    (CDJ_BOOTH_PLAYER=<its channel>): one deck under its own name and relay
    port, silent but for the mixer, which has the controller too."""
    n = int(env["CDJ_BOOTH_PLAYER"])
    return {"CDJ_DECKS": "1", "CDJ_NAME": "booth%d" % n, "CDJ_AUDIO": "0", "CDJ_HEADPHONES": "off",
            "CDJ_CONTROLLER": "none", "CDJ_DJLINK": env.get("CDJ_BOOTH_LINK", "0"),
            "CDJ_RELAY_PORT": env.get("CDJ_BOOTH_RELAY") or str(int(c["CDJ_RELAY_PORT"]) + n)}


def hub_trims(lay, m, relay):
    """The hub's option for a mixer whose TRIM knobs are in front of its converters."""
    path = mixer_dsp.layout_path(m.id)
    if not os.path.isfile(path) or "line_trim" not in mixer_dsp.layout(m.id):
        return []
    return ["--trims", "%s:%d" % (path, relay), "--trim-image", dsp_module.mixer_image(lay, m)]


def hub_sound(m, phones=False):
    """The hub's options for the frames of the mixer's DSP: its lanes and,
    where that is not the players' (the profile's MODEL_DSPS), its rate, to
    which a converter in front of it brings them; and silence for as long as nobody plays."""
    row = mixer_dsp.sound_row(m)
    if not row:
        return []
    lanes = [str(len(lanes.split(","))) for lanes in (row.pcmin, row.pcmout + ("," + row.headphones if phones else ""))]
    rate = ["--rate", mixer_dsp.PLAYER_RATE] + (["--dsp-rate", row.fs] if mixer_dsp.converted(row) else [])
    return ["--silence"] + rate + ["--pairs", str(int(lanes[0]) // 2), "--lanes", lanes[1]]


def parts(lay, b, ports, group, relays):
    """(the mixer, the hub, the link's address server or None, {channel:
    player}) as Parts, on `ports` (hub, DSP, speakers, headphones), the Pro DJ Link
    `group` and the `relays` of wires()."""
    hub_port, dsp_port, speakers_port, phones_port = ports
    row = mixer_dsp.sound_row(b.mixer)
    phones = b.headphones != headphones.OFF and bool(row and row.headphones)
    start = chain.launcher_argv() + ["start", "--model"]

    def machine(name, title, m, up, env):
        env = dict(env, LAUNCHER_STOP_FILE="%s/cdj-booth-%d-%s" % (lay.tmp, os.getpid(), name),
                   CDJ_SERIAL_LOG=os.path.join(lay.logs, "booth-%s-serial.log" % name),
                   STALE_CHECK="0")    # main() has checked, once for all
        return Part(title, start + [m.id], env, os.path.join(lay.logs, "booth-%s.log" % name), up,
                    "./start.sh --model %s" % m.id)

    mixer = machine("mixer", b.mixer.title, b.mixer, "mixer connected",
                    {"CDJ_BOOTH_DSP": str(dsp_port), "CDJ_BOOTH_SPEAKERS": str(speakers_port), "CDJ_BOOTH_MASTER": b.master,
                     "CDJ_BOOTH_PHONES": str(phones_port) if phones else "",
                     "CDJ_BOOTH_HEADPHONES": b.headphones, "CDJ_BOOTH_PANEL": str(relays[0])})
    # One deck is enough to begin: the others join when they are up, and one
    # that never comes does not hold up the rest.
    hub = Part("the sound", [sys.executable, "-m", "launcher.booth_hub", "--listen", str(hub_port),
                             "--dsp", str(dsp_port), "--speakers", str(speakers_port), "--decks", "1", "--wait", str(UP_S),
                             "--progress", str(RATE)]
               + (["--phones", str(phones_port)] if phones else []) + hub_sound(b.mixer, phones) + hub_trims(lay, b.mixer, relays[0]),
               {}, os.path.join(lay.logs, "booth-hub.log"), "")
    # One address server for the whole link, so that no player's end takes it away.
    link = Part("Pro DJ Link", host.python_argv() + host.module("scripts.net.dhcp_server") + [group],
                {}, os.path.join(lay.logs, "booth-link.log"), "") if b.linked else None
    players = {}
    for n, m in b.players:
        linked = n in b.linked
        env = {"CDJ_BOOTH": "127.0.0.1:%d:%d" % (hub_port, n - 1), "CDJ_BOOTH_PLAYER": str(n),
               "CDJ_BOOTH_LINK": "1" if linked else "0", "CDJ_BOOTH_RELAY": str(relays[n])}
        if not m.is_rig:
            # Each its own: a start of its own looks for free ones only of the first kind.
            env.update(CDJ_PANEL_KEYSOCK=str(deck.free_udp_block(deck.PANEL_KEY_PORT + 20 * n)),
                       CDJ_PANEL_STATESOCK=str(deck.free_udp_block(deck.PANEL_STATE_PORT - 20 * n)))
        if linked:
            # Two players with one number or one address never settle on the
            # link, and a saved start would bring back another deck's.
            env.update(DJLINK_DHCP="0", PLAYERNO=str(n), CDJ_ETHER_MAC="02:00:00:00:00:%02d" % n, SNAPSHOT="none")
        players[n] = machine("ch%d" % n, "CH %d  %s" % (n, booth.label(n, m)), m, "deck %d connected" % (n - 1), env)
    return mixer, hub, link, players


class Told:
    """What the window is told of the machines: {"units": {channel: words},
    "speed": the booth's, 1.0 real time, or None}, in a file it reads."""

    def __init__(self, path=None):
        self.path, self.state = path, {"units": {}, "speed": None}

    def unit(self, n, words):
        self.state["units"][str(n)] = words
        self._write()

    def speed(self, value):
        if value != self.state["speed"]:
            self.state["speed"] = value
            self._write()

    def _write(self):
        if not self.path:
            return
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            json.dump(self.state, f)
        try:
            os.replace(self.path + ".new", self.path)
        except OSError:         # the window reads it at this moment; the next change tells it
            pass


def window(lay, b, mixer, players, python, base, line=0):
    """(the one window as a Part, what its file is to hold: the machines it
    draws and the file it is told their state in). Every one of those gets the
    file it joins the window by. `line`: the controller's bridge's port, 0 for none."""
    units = []
    for n, m, part in [(0, b.mixer, mixer)] + [(n, m, players[n]) for n, m in b.players]:
        if not (m.app_face or m.is_rig):
            continue                    # nothing to draw it with: it keeps a window of its own
        part.env["CDJ_APP_ATTACH"] = "%s-app%d" % (base, n)
        units.append({"channel": n, "model": m.app_face or m.id, "attach": part.env["CDJ_APP_ATTACH"]})
    return Part("the window", python + host.module("app.virtual_deck") + ["--booth", base + "-window",
                                                                      "--log", os.path.join(lay.logs, "app.log")]
                + (["--booth-line", str(line)] if line else []),
                {}, os.path.join(lay.logs, "booth-window.log"), ""), {
                    "title": "Booth: " + b.mixer.title, "state": base + "-state", "units": units,
                    "memory": os.path.join(os.path.dirname(lay.conf), "booth-window.json")}


def speed(log):
    """How fast the booth runs by the last lines of the hub's `log`, 1.0 real
    time and never more, or None before it knows. All of it runs at one speed:
    the hub lets nobody get ahead."""
    try:
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 2048))
            text = f.read().decode("ascii", "replace")
    except OSError:
        return None
    told = [(float(t), int(n)) for t, n in re.findall(r"^booth hub: ([\d.]+) s, (\d+) frames to the DSP", text, re.M)]
    told = [p for p in told if told[-1][0] - p[0] <= SPEED_OVER_S]
    if len(told) < 2 or told[-1][0] - told[0][0] < SPEED_OVER_S / 2:
        return None
    return round(min(1.0, (told[-1][1] - told[0][1]) / RATE / (told[-1][0] - told[0][0])), 2)


def controller(lay, b, relays, line, python):
    """The Part that plays the booth from its MIDI controller, on the Python
    that has mido; None when the booth has none. It waits for the controller
    and for each machine by itself. Port 0 is a player that supports none."""
    if b.controller == booth.NONE or not python:
        return None
    argv = python + ["-u"] + host.module("midi.bridge") + ["--controller", b.controller]
    for n, m in [(0, b.mixer)] + b.players:
        argv += ["--booth", "%d:%s:%s:%d" % (n, m.id, tag(lay, n, m), relays[n] if m.is_mixer or m.supports("midi") else 0)]
    return Part("Controller", argv + ["--booth-line", str(line)],
                {"LAUNCHER_STOP_FILE": "%s/cdj-booth-%d-controller" % (lay.tmp, os.getpid())},
                os.path.join(lay.logs, "booth-controller.log"), "")


class Runner:
    """Starts the parts, says how each does, and stops them all."""

    def __init__(self, con, mixer, hub, link, players, stop_file, rel="", up_s=UP_S, poll=0.5, window=None,
                 told=None, controller=None):
        self.window, self.told = window, told or Told()
        self.con, self.mixer, self.hub, self.link, self.players = con, mixer, hub, link, players
        self.controller = controller
        self.stop_file, self.rel, self.up_s, self.poll = stop_file, rel, up_s, poll
        self.width = max(len(p.title) for p in [mixer] + list(players.values()))

    def stopping(self):
        return os.path.exists(self.stop_file)

    def ended(self):
        return self.stopping() or not self.mixer.running or not self.hub.running or self.closed()

    def closed(self):
        return bool(self.window) and not self.window.running

    def is_up(self, part):
        return bool(re.search(r"^booth hub: %s$" % re.escape(part.up), host.read_text(self.hub.log), re.M))

    def wait_up(self, part):
        """True once the part's sound is connected; False when it ends first,
        or takes too long, or everything is to stop."""
        end = time.monotonic() + self.up_s
        while part.running and self.hub.running and not self.stopping() and not self.closed() and time.monotonic() < end:
            if self.is_up(part):
                return True
            time.sleep(self.poll)
        return part.running and self.is_up(part)

    def hub_ended(self):
        """Say that the program that carries everybody's sound is gone."""
        said = [line for line in _tail(self.hub.log, 25) if line.strip()]
        self.con.fail("the booth's sound program stopped by itself: %s" % (said[-1].strip() if said else "it said nothing"))
        self.con.info("     its log:  %s" % shown_log(self.hub.log, self.rel))

    def not_up(self, part):
        if not self.hub.running:
            self.hub_ended()
            return
        self.con.fail("%-*s   %s" % (self.width, part.title, booth.FAILED))
        self.told.unit(self.number(part), booth.FAILED)
        said = [line for line in _tail(part.log, 25) if line.strip()]
        if not part.running and said:
            self.con.info("     it said:  %s" % said[-1].strip())
        elif part.running:
            self.con.info("     it runs, but sent no sound in %d minutes" % (self.up_s // 60))
        self.con.info("     its log:  %s" % shown_log(part.log, self.rel))
        self.con.info("     alone:    %s" % part.alone)

    def up(self, part):
        self.con.good("%-*s   %s" % (self.width, part.title, booth.RUNNING))
        self.told.unit(self.number(part), booth.RUNNING)

    def number(self, part):
        """A machine's channel, 0 the mixer's."""
        return next((n for n, p in self.players.items() if p is part), 0)

    def start(self, part):
        part.start()
        self.told.unit(self.number(part), booth.STARTING)

    def run(self):
        """0 once the booth was stopped, 1 when the mixer did not come up."""
        con, left = self.con, {}
        try:
            if self.window:
                self.window.start()
            self.start(self.mixer)
            self.hub.start()
            if not self.wait_up(self.mixer):
                if not self.stopping() and not self.closed():
                    self.not_up(self.mixer)
                    con.info("No player was started: the sound comes from the mixer.")
                    return 1
                return 0
            self.up(self.mixer)
            if self.controller:
                self.controller.start()
                con.info("%-*s   its log:  %s" % (self.width, self.controller.title,
                                                  shown_log(self.controller.log, self.rel)))
            if self.link:
                self.link.start()
            for n, part in self.players.items():
                if self.ended():
                    break
                self.start(part)
                if self.wait_up(part):
                    self.up(part)
                    left[n] = part
                elif not self.ended():
                    self.not_up(part)
                    part.ask_stop()
                    con.info("The booth goes on without CH %d." % n)
            while not self.ended():
                if self.controller and not self.controller.running:
                    said = [line for line in _tail(self.controller.log, 25) if line.strip()]
                    con.warn("the controller does not play, the booth goes on: %s" % (said[-1].strip() if said else ""))
                    self.controller = None
                for n in [n for n, part in left.items() if not part.running]:
                    con.warn("%-*s   %s; the booth goes on" % (self.width, left.pop(n).title, booth.STOPPED))
                    self.told.unit(n, booth.STOPPED)
                self.told.speed(speed(self.hub.log))
                time.sleep(self.poll)
            if not self.stopping() and not self.closed():
                if not self.hub.running:
                    self.hub_ended()
                elif not self.mixer.running and self.mixer.process.returncode:
                    con.fail("%s   %s, and the booth with it: its log:  %s"
                             % (self.mixer.title, booth.STOPPED, shown_log(self.mixer.log, self.rel)))
            if self.closed() and self.window.process.returncode:
                con.fail("the window ended by itself, its log:  %s" % shown_log(self.window.log, self.rel))
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
        con.info("stopped.")
        return 0

    def stop(self):
        """Every part, the players before the mixer they play into."""
        started = [p for p in [self.window] + list(self.players.values()) + [self.controller, self.mixer, self.hub, self.link]
                   if p and p.process]
        for part in started:
            part.ask_stop()
        end = time.monotonic() + STOP_S
        while any(p.running for p in started) and time.monotonic() < end:
            time.sleep(min(self.poll, 0.2))
        for part in started:
            if part.running:
                part.process.terminate()
            part.process.wait()
            if part.env.get("LAUNCHER_STOP_FILE"):
                chain.remove(part.env["LAUNCHER_STOP_FILE"])


def leave_out(lay, b, env, con):
    """The booth without the players that are no longer set up, each named;
    None when the mixer is not, or nobody is left."""
    if setup.gaps(lay, b.mixer, env):
        con.fail("%s: is not set up any more" % b.mixer.title)
        con.info("     ./setup.sh --model %s sets it up again" % b.mixer.id)
        return None
    kept = list(b.channels)
    for n, m in b.players:
        if setup.gaps(lay, m, env):
            con.fail("CH %d  %s: is not set up any more" % (n, booth.label(n, m)))
            con.info("     ./setup.sh --model %s sets it up again" % m.id)
            kept[n - 1] = None
    out = booth.Booth(b.mixer, kept, b.master, b.headphones, b.controller)
    return out if out.players else None


def sound(b):
    """Where the booth is heard, for the start to say."""
    if os.environ.get("NOSOUND") == "1":
        return "sound: off, this booth is silent (NOSOUND=1)"
    return "sound: only from the %s" % b.mixer.title


def show(b, mixer, hub, link, players, bridge=None, win=None):
    """What a start would run, in its order."""
    for line in booth.drawing(b):
        say(line)
    say("would start, in this order:")
    for part in [p for p in (win, mixer, hub, bridge, link) if p] + list(players.values()):
        knobs = " ".join("%s=%s" % kv for kv in part.env.items() if kv[0].startswith(("CDJ_BOOTH", "PLAYERNO")))
        say("  %s" % part.title)
        say("    %s%s" % (knobs + " " if knobs else "", " ".join(part.argv)))
    say(sound(b))
    say("stop: Ctrl-C, ./start.sh stop,")
    say("or close %s" % ("the window" if win else "the mixer's window"))


def clear(base):
    """Removes the files the window and the machines met by."""
    for path in glob.glob(glob.escape(base) + "-*"):
        chain.remove(path)


def main(lay, values, dry, app=None):
    from . import start     # which imports this module

    con = Console(dry, False)
    mixers = [m for m in model.machines() if m.is_mixer]
    try:
        b = booth.saved(values)
    except model.ModelError as e:
        chain.err(str(e))
        return 2
    if not b and dry:
        b = booth.example(mixers)
        say("no booth is saved yet: this shows an example")
    if not b or not b.players:
        chain.err("no booth yet: ./setup.sh --booth makes one.")
        return 1
    ports = [host.pick_tcp_port(port) for port in (HUB_PORT, DSP_PORT, SPEAKERS_PORT, PHONES_PORT)]
    c = conf.with_start_defaults(values)
    base = "%s/cdj-booth-%d" % (lay.tmp, os.getpid())
    relays, line = wires(b, int(c["CDJ_RELAY_PORT"])), host.pick_tcp_port(LINE_PORT)
    if dry:
        got = parts(lay, b, ports, c["CDJ_GROUP"], relays)
        bridge = controller(lay, b, relays, line, ["python"])
        show(b, *got, bridge, None if app is False else window(lay, b, got[0], got[3], ["python"], base,
                                                               line if bridge else 0)[0])
        return 0
    if not b.mixer.mixes_a_booth:
        chain.err("the %s makes no sound here yet, so a booth cannot" % b.mixer.title)
        chain.err("start. ./start.sh --booth --dry-run shows what it will do.")
        return 1
    env = setup.start_env(values)
    b = leave_out(lay, b, env, con)
    if not b:
        chain.err("nothing to start: ./setup.sh --booth sets the booth up again.")
        return 1
    machines = {m.id: m for m in [b.mixer] + [m for _n, m in b.players]}.values()
    if not all([start.builds_current(lay, m, env) for m in machines]):  # a list: each one is named
        return 1
    python = None if app is False else start._app_python(lay, c)
    if python is None and app is not False:
        return 1
    os.makedirs(lay.logs, exist_ok=True)
    cores.reserve(os.environ, "auto")       # the parts take their environment from it
    count = len(b.players)
    say("%s with %d player%s. Ctrl-C stops all of it." % (b.mixer.title, count, "" if count == 1 else "s"))
    say(sound(b))
    stop_file = "%s/cdj-stop-%d" % (lay.tmp, os.getpid())
    chain.remove(stop_file)
    stop = lambda *_: open(stop_file, "a").close()  # noqa: E731
    # `start.sh stop` finds the booth by this file, as it does a rig.
    running = chain.RunFile("%s/cdj-run-%d" % (lay.tmp, os.getpid()), stop_file)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: chain.hangup(stop))
    try:
        got = parts(lay, b, ports, c["CDJ_GROUP"], relays)
        midi = [] if b.controller == booth.NONE else start._midi_python(lay, dict(c, CDJ_CONTROLLER=b.controller))
        bridge = controller(lay, b, relays, line, midi)
        win = None
        if python:
            win, drawn = window(lay, b, got[0], got[3], python, base, line if bridge else 0)
            with open(base + "-window", "w", encoding="utf-8") as f:
                json.dump(drawn, f)
        return Runner(con, *got, stop_file, lay.emu, window=win, told=Told(win and drawn["state"]),
                      controller=bridge).run()
    finally:
        clear(base)
        running.close()
        chain.remove(stop_file)

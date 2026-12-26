# SPDX-License-Identifier: GPL-2.0-or-later
"""./start.sh --booth: the mixer first, then the players on its channels, one
status line each, until the mixer's window closes, Ctrl-C or ./start.sh stop.

Each machine is a start of its own (python -m launcher start --model <id>)
with its output in logs/booth-*.log, and booth_hub.py carries the players'
sound to the mixer. A machine is up once the hub has its sound connection. A
player that never comes up is named and left out; without the mixer there is
nothing to hear, so then nothing else starts.
"""

import os
import re
import signal
import subprocess
import sys
import time

from . import booth, chain, conf, host, model, setup
from .chain import say
from .console import Console, _tail, shown_log

# The hub's and the mixer DSP's ports, or the next free ones.
HUB_PORT = 41900
DSP_PORT = 41870
# How long a machine may take to connect its sound: a first boot takes a minute.
UP_S = 300
# How long the machines get to stop in order; `start.sh stop` waits as long.
STOP_S = 75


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


def player_settings(env, c):
    """What start changes in cdj.conf's settings `c` for a player of a booth
    (CDJ_BOOTH_PLAYER=<its channel>): one deck under its own name and relay
    port, silent but for the mixer, which has the controller too."""
    n = int(env["CDJ_BOOTH_PLAYER"])
    return {"CDJ_DECKS": "1", "CDJ_NAME": "booth%d" % n, "CDJ_AUDIO": "0", "CDJ_HEADPHONES": "off",
            "CDJ_CONTROLLER": "none", "CDJ_DJLINK": env.get("CDJ_BOOTH_LINK", "0"),
            "CDJ_RELAY_PORT": str(int(c["CDJ_RELAY_PORT"]) + n)}


def parts(lay, b, ports, group):
    """(the mixer, the hub, the link's address server or None, {channel:
    player}) as Parts, on `ports` (hub, DSP) and the Pro DJ Link `group`."""
    hub_port, dsp_port = ports
    start = chain.launcher_argv() + ["start", "--model"]

    def machine(name, title, m, up, env):
        env = dict(env, LAUNCHER_STOP_FILE="%s/cdj-booth-%d-%s" % (lay.tmp, os.getpid(), name),
                   CDJ_SERIAL_LOG=os.path.join(lay.logs, "booth-%s-serial.log" % name),
                   STALE_CHECK="0")    # main() has checked, once for all
        return Part(title, start + [m.id], env, os.path.join(lay.logs, "booth-%s.log" % name), up,
                    "./start.sh --model %s" % m.id)

    mixer = machine("mixer", b.mixer.title, b.mixer, "mixer connected",
                    {"CDJ_BOOTH_DSP": str(dsp_port), "CDJ_BOOTH_MASTER": b.master,
                     "CDJ_BOOTH_HEADPHONES": b.headphones, "CDJ_BOOTH_CONTROLLER": b.controller})
    # One deck is enough to begin: the others join when they are up, and one
    # that never comes does not hold up the rest.
    hub = Part("the sound", [sys.executable, "-m", "launcher.booth_hub", "--listen", str(hub_port),
                             "--dsp", str(dsp_port), "--decks", "1", "--wait", str(UP_S)],
               {}, os.path.join(lay.logs, "booth-hub.log"), "")
    # One address server for the whole link, so that no player's end takes it away.
    link = Part("Pro DJ Link", host.python_argv() + [os.path.join(lay.scripts, "net", "dhcp_server.py"), group],
                {}, os.path.join(lay.logs, "booth-link.log"), "") if b.linked else None
    players = {}
    for n, m in b.players:
        linked = n in b.linked
        env = {"CDJ_BOOTH": "127.0.0.1:%d:%d" % (hub_port, n - 1), "CDJ_BOOTH_PLAYER": str(n),
               "CDJ_BOOTH_LINK": "1" if linked else "0"}
        if linked:
            # Two players with one number or one address never settle on the
            # link, and a saved start would bring back another deck's.
            env.update(DJLINK_DHCP="0", PLAYERNO=str(n), CDJ_ETHER_MAC="02:00:00:00:00:%02d" % n, SNAPSHOT="none")
        players[n] = machine("ch%d" % n, "CH %d  %s" % (n, booth.label(n, m)), m, "deck %d connected" % (n - 1), env)
    return mixer, hub, link, players


class Runner:
    """Starts the parts, says how each does, and stops them all."""

    def __init__(self, con, mixer, hub, link, players, stop_file, rel="", up_s=UP_S, poll=0.5):
        self.con, self.mixer, self.hub, self.link, self.players = con, mixer, hub, link, players
        self.stop_file, self.rel, self.up_s, self.poll = stop_file, rel, up_s, poll
        self.width = max(len(p.title) for p in [mixer] + list(players.values()))

    def stopping(self):
        return os.path.exists(self.stop_file)

    def ended(self):
        return self.stopping() or not self.mixer.running or not self.hub.running

    def is_up(self, part):
        return bool(re.search(r"^booth hub: %s$" % re.escape(part.up), host.read_text(self.hub.log), re.M))

    def wait_up(self, part):
        """True once the part's sound is connected; False when it ends first,
        or takes too long, or everything is to stop."""
        end = time.monotonic() + self.up_s
        while part.running and self.hub.running and not self.stopping() and time.monotonic() < end:
            if self.is_up(part):
                return True
            time.sleep(self.poll)
        return part.running and self.is_up(part)

    def not_up(self, part):
        self.con.fail("%-*s   did not come up" % (self.width, part.title))
        said = [line for line in _tail(part.log, 25) if line.strip()]
        if not part.running and said:
            self.con.info("     it said:  %s" % said[-1].strip())
        elif part.running:
            self.con.info("     it runs, but sent no sound in %d minutes" % (self.up_s // 60))
        self.con.info("     its log:  %s" % shown_log(part.log, self.rel))
        self.con.info("     alone:    %s" % part.alone)

    def up(self, part):
        self.con.good("%-*s   running" % (self.width, part.title))

    def run(self):
        """0 once the booth was stopped, 1 when the mixer did not come up."""
        con, left = self.con, {}
        try:
            self.mixer.start()
            self.hub.start()
            if not self.wait_up(self.mixer):
                if not self.stopping():
                    self.not_up(self.mixer)
                    con.info("No player was started: the sound comes from the mixer.")
                    return 1
                return 0
            self.up(self.mixer)
            if self.link:
                self.link.start()
            for n, part in self.players.items():
                if self.ended():
                    break
                part.start()
                if self.wait_up(part):
                    self.up(part)
                    left[n] = part
                elif not self.ended():
                    self.not_up(part)
                    part.ask_stop()
                    con.info("The booth goes on without CH %d." % n)
            while not self.ended():
                for n in [n for n, part in left.items() if not part.running]:
                    con.warn("%-*s   stopped; the booth goes on" % (self.width, left.pop(n).title))
                time.sleep(self.poll)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
        con.info("stopped.")
        return 0

    def stop(self):
        """Every part, the players before the mixer they play into."""
        started = [p for p in list(self.players.values()) + [self.mixer, self.hub, self.link]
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


def show(b, mixer, hub, link, players):
    """What a start would run, in its order."""
    for line in booth.drawing(b):
        say(line)
    say("would start, in this order:")
    for part in [mixer, hub] + ([link] if link else []) + list(players.values()):
        knobs = " ".join("%s=%s" % kv for kv in part.env.items() if kv[0].startswith(("CDJ_BOOTH", "PLAYERNO")))
        say("  %s" % part.title)
        say("    %s%s" % (knobs + " " if knobs else "", " ".join(part.argv)))
    say("sound: only from the %s; stop: Ctrl-C, ./start.sh stop," % b.mixer.title)
    say("or close the mixer's window")


def main(lay, values, dry):
    from . import start     # which imports this module

    con = Console(dry, False)
    mixers = [m for m in map(model.load, model.list_models()) if m.is_mixer]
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
    ports = host.pick_tcp_port(HUB_PORT), host.pick_tcp_port(DSP_PORT)
    c = conf.with_start_defaults(values)
    if dry:
        show(b, *parts(lay, b, ports, c["CDJ_GROUP"]))
        return 0
    if not b.mixer.listed:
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
    os.makedirs(lay.logs, exist_ok=True)
    count = len(b.players)
    say("%s with %d player%s. Ctrl-C stops all of it." % (b.mixer.title, count, "" if count == 1 else "s"))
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
        return Runner(con, *parts(lay, b, ports, c["CDJ_GROUP"]), stop_file, lay.emu).run()
    finally:
        running.close()
        chain.remove(stop_file)

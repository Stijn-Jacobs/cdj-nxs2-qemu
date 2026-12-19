# SPDX-License-Identifier: GPL-2.0-or-later
"""The app check: the virtual deck app on the deck the probe booted, its face
worked the way a user works it.

The probe's run (probe.one_run) boots the player with its screen on a
loopback VNC server, loads, films and runs the functions steps; then the
app starts beside the running deck (SDL's dummy video driver, so it runs
headless) and works the steps of the player's check.json "app" list through
its own window: a click on a key of the face, a drag of the tempo slider's
cap, a key typed on the keyboard. app/drive.py posts those as mouse and key
events, so each takes the path a user's does: the face's hit-test, its
control, the panel datagram, or the keyboard over VNC to the deck. One step
for each kind of control is enough; the functions steps have already
checked what the firmware does with each datagram.

Each step is judged as a functions step is (probe.condition: the screen's
playhead and regions), and on what the app draws: "lit:<key>" holds once
two looks in a row find the key drawn lit on the window (its lamp from the
deck's panel frame), "dark:<key>" once one look finds it drawn unlit. A
step passes the moment its conditions hold; within_s only bounds a FAIL,
and the first FAIL ends the list.
"""

import json
import os
import random
import subprocess
import time

from . import chain, host, probe

# A key is drawn lit when this share of its box differs from the unlit face.
# Measured on the faces with the panel frame's lamp bit set and clear: the
# CDJ-2000's PLAY 0.26 and 0, the XDJ-700's 0.04 and 0, the NXS2's 0.25.
LIT_SHARE = 0.02
CONTROLS = ("click", "key", "slide")
LAMP_CONDITIONS = ("lit", "dark")
# Seconds the app may take from its start to its first drawn window.
READY_S = 60
# Seconds a scripted control may take, past its hold, to be posted (a key waits for the screen).
ACT_S = 70


def check_app_steps(path, spec):
    """ValueError naming the first app step that cannot be run as written."""
    marks = set()
    for i, step in enumerate(spec.get("app", [])):
        where = "%s: app step %d (%s)" % (path, i + 1, step.get("name", "no name"))
        controls = [k for k in CONTROLS if k in step]
        unknown = set(step) - {"name", "expect", "mark"} - set(CONTROLS) - set(probe.STEP_DEFAULTS)
        if "name" not in step or len(controls) > 1 or not step.get("expect") or unknown:
            raise ValueError("%s: needs a name, at most one of click/key/slide and an expect list%s" % (
                where, "; unknown key %s" % ", ".join(sorted(unknown)) if unknown else ""))
        for cond in step["expect"]:
            kind, _, arg = cond.partition(":")
            region, _, mark = arg.partition("@")
            if kind in LAMP_CONDITIONS:
                if not arg:
                    raise ValueError("%s: %s needs a key name" % (where, cond))
                continue
            if kind not in probe.CONDITIONS:
                raise ValueError("%s: unknown condition %s" % (where, cond))
            if kind in ("changes", "restores") and region not in spec["regions"]:
                raise ValueError("%s: no region %s" % (where, region))
            needed = arg if kind == "returns" else mark if kind == "restores" else None
            if needed is not None and needed not in marks:
                raise ValueError("%s: no earlier app step marks %s" % (where, needed or "?"))
        if step.get("mark"):
            marks.add(step["mark"])


def lamp_keys(step):
    """The keys a step's lamp conditions name."""
    return [c.partition(":")[2] for c in step["expect"] if c.partition(":")[0] in LAMP_CONDITIONS]


def lamp_condition(cond, seen):
    """Whether the looks since the step's control (each with "lamps":
    {key: drive.py's look}) met a lit:/dark: condition."""
    kind, _, key = cond.partition(":")
    shares = [o["lamps"][key]["changed"] for o in seen if key in o.get("lamps", {})]
    if kind == "lit":
        return len(shares) >= 2 and min(shares[-2:]) >= LIT_SHARE
    return any(s < LIT_SHARE for s in shares)


def met(cond, before, seen, marks, q):
    if cond.partition(":")[0] in LAMP_CONDITIONS:
        return lamp_condition(cond, seen)
    screen = [o for o in seen if o.get("x") is not None]
    return bool(screen) and probe.condition(cond, before, screen, marks, q)


def run_steps(steps, look, act, knobs, now=time.time, nap=time.sleep):
    """Run the app steps on a loaded, playing deck: [{"step", "result", "s",
    "detail"}] as probe.run_functions gives. look(keys) is the screen now
    (probe.observe's dict, or None) with "lamps" {key: look} for `keys`;
    act(step) works the step's control through the app and raises
    RuntimeError when the app could not."""
    q0 = dict(probe.STEP_DEFAULTS, **{k: v for k, v in knobs.items() if k in probe.STEP_DEFAULTS})
    t0, first, o = now(), None, None
    while True:
        o = look([])
        if o and o["x"] >= 0:
            if first is None:
                first = o
            elif o["x"] >= first["x"] + q0["move_px"] and o["t"] > first["t"]:
                break
        if now() - t0 > q0["within_s"]:
            return [{"step": "playing", "result": "FAIL", "s": round(now() - t0, 1),
                     "detail": "the playhead did not move before the first step (x %s)" % (o["x"] if o else "none")}] + [
                {"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps]
        nap(q0["poll_s"])
    rate = (o["x"] - first["x"]) / (o["t"] - first["t"])
    before, marks, out = o, {}, []
    for n, step in enumerate(steps):
        q = dict(q0, **{k: v for k, v in step.items() if k in probe.STEP_DEFAULTS})
        q["window_s"] = max(q["still_s"], (q["tol_px"] + q["move_px"]) / rate)
        bound = max(q["within_s"], 3 * q["window_s"])
        keys = lamp_keys(step)
        t = now()
        seen, ok, why = [], False, ""
        try:
            act(step)
        except RuntimeError as e:
            why = str(e)
        while not why:
            nap(q["poll_s"])
            o = look(keys)
            if o:
                seen.append(o)
            if seen and all(met(c, before, seen, marks, q) for c in step["expect"]):
                ok = True
                break
            if now() - t > bound:
                break
        shown = [o for o in seen if o.get("x") is not None]
        lamps = " ".join("%s %s" % (k, ",".join("%.2f" % o["lamps"][k]["changed"] for o in seen[-6:]
                                                  if k in o.get("lamps", {}))) for k in keys)
        out.append({"step": step["name"], "result": "pass" if ok else "FAIL", "s": round(now() - t, 1),
                    "detail": why or ("x %s -> %s%s" % (before["x"], probe.track(shown), "; lamp " + lamps if keys else ""))})
        if not ok:
            out += [{"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps[n + 1:]]
            break
        if step.get("mark") and shown:
            marks[step["mark"]] = shown[-1]
        if shown:
            before = shown[-1]
    return out


def judge(run, spec):
    """(result, detail) of the app steps of one probe run."""
    steps = run.get("app")
    if not run.get("loaded"):
        return "n/a", "not loaded, so the app was not started"
    if steps is None:
        return "n/a", run.get("app_note") or "the app steps did not run"
    failed = [s for s in steps if s["result"] == "FAIL"]
    if failed:
        s = failed[0]
        return "FAIL", "%s after %g s (%s)" % (s["step"], s["s"], s["detail"])
    return "pass", "%d steps in %.0f s, app up in %.0f s" % (
        len(steps), sum(s["s"] for s in steps), run.get("app_start_s") or 0)


def same_boot(m, spec):
    """True when the app steps run in the probe's boot: a player with "app"
    steps that the probe boots itself (the NXS2 rig or a one-board deck)."""
    return bool(spec.get("app")) and (m.is_rig or (m.launch == "deck" and bool(m.app_face)))


class AppRun:
    """The app beside one probe run's deck. prepare() before the boot puts
    the deck's screen on VNC; start() after the load starts the app (and on
    the rig a relay for its panel); steps() works the list; stop() ends them."""

    def __init__(self, lay, m, spec, rundir, python):
        self.lay, self.m, self.spec, self.rundir, self.python = lay, m, spec, rundir, python
        self.procs = []
        self.drive = os.path.join(rundir, "app-drive.jsonl")
        self.n = 0
        self.at = 0
        self.replies = {}
        self.env = {}

    def budget(self):
        """Seconds the deck's film may run on for the app: its start and its
        steps' bounds, twice over for a deck far below real time."""
        each = self.spec.get("within_s", probe.STEP_DEFAULTS["within_s"])
        return READY_S + 2 * (each + sum(s.get("within_s", each) + 2 for s in self.spec["app"]))

    def prepare(self, env):
        """The deck's env before its boot: its screen on a free loopback VNC port."""
        base = host.pick_port_block(5920 + random.randrange(0, 400, 4), 2)
        self.vnc_base = base
        if self.m.is_rig:
            env["GUI_DISPLAY"] = "vnc"
            env["CDJ_APP_VNC_BASE"] = str(base)
            env.pop("CDJ_APP_FRAME_DIR", None)
        else:
            from . import deck as cdj_deck
            env["GUI_DISPLAY"] = "vnc=127.0.0.1:%d" % (base + 1 - 5900)
            env["CDJ_PANEL_STATESOCK"] = str(cdj_deck.free_udp_block(
                cdj_deck.PANEL_STATE_PORT - random.randrange(0, 1000, 8)))
        self.env = env

    def start(self, tag, keysock=None):
        """The app on deck `tag` (the rig's machine tag, or a one-board
        deck's panel key port in keysock)."""
        for p in (self.drive, self.drive + ".out"):
            chain.remove(p)
        open(self.drive, "w").close()
        argv = self.python + [os.path.join(self.lay.emu, "app", "virtual_deck.py"), "--decks", "1", "--hidden",
                              "--vnc-base", str(self.vnc_base)]
        if self.m.is_rig:
            relay = str(host.pick_tcp_port(7202 + random.randrange(0, 400)))
            prefix = tag[:-1]
            with open(os.path.join(self.rundir, "app-relay.log"), "wb") as log:
                self.procs.append(subprocess.Popen(host.python_argv() + [
                    os.path.join(self.lay.run, "midi_relay.py"), "--tags", tag, "--port", relay,
                    "--socket-pattern", "%s/cdj-panel-keys-<tag>.sock" % self.lay.tmp,
                    "--state-pattern", "%s/cdj-panel-state-<tag>.sock" % self.lay.tmp],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT))
            argv += ["--prefix", prefix, "--relay", "127.0.0.1:" + relay]
        else:
            argv += ["--model", self.m.app_face, "--panel-port", str(keysock),
                     "--state-port", self.env["CDJ_PANEL_STATESOCK"]]
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", CDJ_APP_DRIVE=self.drive,
                   CDJ_APP_LOG=host.native(os.path.join(self.rundir, "app.log")))
        self.t0 = time.time()
        with open(os.path.join(self.rundir, "app-start.log"), "wb") as log:
            self.procs.append(subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                               stderr=subprocess.STDOUT))

    # -- the drive file -----------------------------------------------------------

    def _poll(self):
        try:
            with open(self.drive + ".out", encoding="utf-8") as f:
                f.seek(self.at)
                data = f.read()
        except OSError:
            return
        end = data.rfind("\n") + 1
        self.at += len(data[:end].encode("utf-8"))
        for line in data[:end].splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            self.replies["ready" if d.get("ready") else d.get("id")] = d

    def _wait(self, key, bound):
        t = time.time()
        while time.time() - t < bound:
            self._poll()
            if key in self.replies:
                return self.replies.pop(key)
            if self.procs[-1].poll() is not None:
                raise RuntimeError("the app ended with code %s" % self.procs[-1].returncode)
            time.sleep(0.02)
        raise RuntimeError("the app did not answer in %g s" % bound)

    def command(self, cmd, bound=ACT_S):
        self.n += 1
        with open(self.drive, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(cmd, id=self.n)) + "\n")
        reply = self._wait(self.n, bound)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply

    def wait_ready(self):
        self._wait("ready", READY_S)
        return round(time.time() - self.t0, 1)

    # -- the steps ----------------------------------------------------------------

    def act(self, step):
        hold = step.get("hold_s", self.spec.get("hold_s", probe.STEP_DEFAULTS["hold_s"]))
        for k in CONTROLS:
            if k in step:
                self.command({k: step[k], "hold_s": hold})

    def steps(self, screen_look):
        """Start the app's steps once it is up: {"app": [...], "app_s",
        "app_start_s"} for the run's facts, or {"app_note"} when the app never
        came up. screen_look() is probe.observe's dict of the screen now, or None."""
        try:
            up = self.wait_ready()
        except RuntimeError as e:
            return {"app": [{"step": "app up", "result": "FAIL", "s": round(time.time() - self.t0, 1),
                             "detail": str(e)}]}

        def look(keys):
            o = screen_look()
            lamps = self.command({"look": keys}, 10)["lamps"] if keys else {}
            if o is None:
                return {"t": time.time(), "lamps": lamps} if keys else None
            return dict(o, lamps=lamps)
        t = time.time()
        steps = run_steps(self.spec["app"], look, self.act, self.spec)
        return {"app": steps, "app_s": round(time.time() - t, 1), "app_start_s": up}

    def stop(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
        self.procs = []

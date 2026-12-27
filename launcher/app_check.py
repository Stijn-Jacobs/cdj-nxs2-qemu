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

As a functions step, a step named in --without is run without its control and
passes when its conditions are never met.

Each step is judged as a functions step is (probe.condition: the screen's
playhead and regions), and on what the app draws: "lit:<key>" holds once
two looks in a row find the key drawn lit on the window (its lamp from the
deck's panel frame), "dark:<key>" once one look finds it drawn unlit. On a
display the app draws from the status frame, "unit:<id>" holds once two looks
in a row find that unit of it lit, and "digits:<prefix>" once the units whose
ids start with <prefix> show something else than before the step, the same in
two looks in a row. A
step passes the moment its conditions hold; within_s only bounds a FAIL,
and the first FAIL ends the list.

A click with its own "hold_s" is a long press. The player times it with its own
clock, which stands still while a slow machine catches up, so the key stays
down past hold_s until the step's conditions hold. It then stays up for
RELEASED_S before the next step, or the player would take two presses of one
key for one.
"""

import json
import os
import random
import subprocess
import time

from . import chain, host, probe

# A key is drawn lit when this share of its box ("lit_share" sets another)
# differs from the unlit face, and half of the most its own lamp has shown in
# the run: some faces draw a dark key a little apart from the body. Measured
# with the panel frame's lamp bit set and clear: the CDJ-2000's PLAY 0.26 and
# 0, the XDJ-700's 0.04 and 0, the NXS2's 0.29 and 0.07.
LIT_SHARE = probe.STEP_DEFAULTS["lit_share"]
CONTROLS = ("click", "key", "slide")
LAMP_CONDITIONS = ("lit", "dark")
DISPLAY_CONDITIONS = ("unit", "digits")
# Seconds the app may take from its start to its first drawn window.
READY_S = 60
# Seconds a scripted control may take, past its hold, to be posted (a key waits for the screen).
ACT_S = 70
# Seconds a held key stays up before the next step.
RELEASED_S = 2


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
            if kind in LAMP_CONDITIONS + DISPLAY_CONDITIONS:
                if not arg:
                    raise ValueError("%s: %s needs a %s name" % (where, cond, "key" if kind in LAMP_CONDITIONS else "unit"))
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


def lamp_condition(cond, seen, peaks=None, share=LIT_SHARE):
    """Whether the looks since the step's control (each with "lamps":
    {key: drive.py's look}) met a lit:/dark: condition. `peaks` is the largest
    share each key has shown in the steps before."""
    kind, _, key = cond.partition(":")
    shares = [o["lamps"][key]["changed"] for o in seen if key in o.get("lamps", {})]
    lit = max(share, max(shares + [(peaks or {}).get(key, 0)]) / 2)
    if kind == "lit":
        return len(shares) >= 2 and min(shares[-2:]) >= lit
    return any(s < lit for s in shares)


def display_condition(cond, before, seen):
    """Whether the looks since the step's control (each with "display":
    {unit: its lit parts}) met a unit:/digits: condition."""
    kind, _, name = cond.partition(":")
    shown = [o["display"] for o in seen if o.get("display")]
    if len(shown) < 2:
        return False
    if kind == "unit":
        return all(d.get(name) for d in shown[-2:])
    read = lambda d: {k: v for k, v in d.items() if k.startswith(name)}
    last = read(shown[-1])
    return any(last.values()) and last == read(shown[-2]) and last != read(before.get("display") or {})


def met(cond, before, seen, marks, q, peaks=None):
    if cond.partition(":")[0] in DISPLAY_CONDITIONS:
        return display_condition(cond, before, seen)
    if cond.partition(":")[0] in LAMP_CONDITIONS:
        return lamp_condition(cond, seen, peaks, q["lit_share"])
    screen = [o for o in seen if o.get("x") is not None]
    return bool(screen) and probe.condition(cond, before, screen, marks, q)


def run_steps(steps, look, act, knobs, now=time.time, nap=time.sleep):
    """Run the app steps on a loaded, playing deck: [{"step", "result", "s",
    "detail"}] as probe.run_functions gives. look(keys) is the screen now
    (probe.observe's dict, or None) with "lamps" {key: look} for `keys`;
    act(step) works the step's control through the app and raises
    RuntimeError when the app could not."""
    q0 = dict(probe.STEP_DEFAULTS, **{k: v for k, v in knobs.items() if k in probe.STEP_DEFAULTS or k == "counter"})
    t0 = now()
    first, o = probe.wait_playing(lambda: look([]), q0, now, nap)
    if first is None:
        return [{"step": "playing", "result": "FAIL", "s": round(now() - t0, 1),
                 "detail": probe.not_playing(q0, o)}] + [
            {"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps]
    rate = probe.play_rate(first, o, q0)
    before, marks, peaks, out = o, {}, {}, []
    for n, step in enumerate(steps):
        q = dict(q0, **{k: v for k, v in step.items() if k in probe.STEP_DEFAULTS})
        q["window_s"] = probe.hold_window(q, rate)
        bound = max(q["within_s"], 3 * q["window_s"])
        keys = lamp_keys(step)
        absent = step["name"] in knobs.get("without", ())
        t = now()
        seen, ok, why = [], False, ""
        release = None
        try:
            if not absent:
                release = act(step)
        except RuntimeError as e:
            why = str(e)
        while not why:
            nap(q["poll_s"])
            o = look(keys)
            if o:
                probe.add_look(seen, o)
            done = bool(seen) and all(met(c, before, seen, marks, q, peaks) for c in step["expect"])
            if done or now() - t > bound:
                ok = done != absent
                break
        if release:
            try:
                release()
            except RuntimeError as e:
                why, ok = why or str(e), False
        for o in seen:
            for k, v in o.get("lamps", {}).items():
                peaks[k] = max(peaks.get(k, 0), v["changed"])
        shown = [o for o in seen if o.get("x") is not None]
        lamps = " ".join("%s %s" % (k, ",".join("%.2f" % o["lamps"][k]["changed"] for o in seen[-6:]
                                                  if k in o.get("lamps", {}))) for k in keys)
        out.append({"step": step["name"], "result": ("control" if absent else "pass") if ok else "FAIL",
                    "s": round(now() - t, 1),
                    "detail": why or ("x %s -> %s%s%s" % (before["x"], probe.track(shown), "; lamp " + lamps if keys else "",
                                                          display_detail(step, seen)))})
        if not ok:
            out += [{"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps[n + 1:]]
            break
        if step.get("mark") and shown:
            marks[step["mark"]] = shown[-1]
        if shown:
            before = probe.shown([before] + shown, q)
    return out


def display_detail(step, seen):
    """What the display units a step names showed in its last look."""
    names = [c.partition(":")[2] for c in step["expect"] if c.partition(":")[0] in DISPLAY_CONDITIONS]
    last = next((o["display"] for o in reversed(seen) if o.get("display")), {})
    if not names:
        return ""
    return "; display " + " ".join("%s=%s" % (k, v or "-") for n in names
                                   for k, v in sorted(last.items()) if k.startswith(n))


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
        self.state_port = ""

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
            self.state_port = str(cdj_deck.free_udp_block(
                cdj_deck.PANEL_STATE_PORT - random.randrange(0, 1000, 8)))
            env["CDJ_PANEL_STATESOCK"] = self.state_port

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
                     "--state-port", self.state_port]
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
        if "click" in step and "hold_s" in step:
            self.command({"press": step["click"], "hold_s": hold})
            return lambda: self.command({"release": step["click"], "hold_s": RELEASED_S})
        for k in CONTROLS:
            if k in step:
                self.command({k: step[k], "hold_s": hold})

    def steps(self, screen_look, slow=1):
        """Start the app's steps once it is up: {"app": [...], "app_s",
        "app_start_s"} for the run's facts, or {"app_note"} when the app never
        came up. screen_look() is probe.observe's dict of the screen now, or None;
        `slow` is how many times longer than a real-time deck this one gets to
        show that it plays."""
        try:
            up = self.wait_ready()
        except RuntimeError as e:
            return {"app": [{"step": "app up", "result": "FAIL", "s": round(time.time() - self.t0, 1),
                             "detail": str(e)}]}

        display = any(c.partition(":")[0] in DISPLAY_CONDITIONS for s in self.spec["app"] for c in s["expect"])

        def look(keys):
            o = screen_look()
            app = self.command({"look": keys}, 10) if keys or display else {}
            drawn = {"lamps": app.get("lamps", {}), "display": app.get("display", {})}
            if o is None:
                return dict(drawn, t=time.time()) if app else None
            return dict(o, **drawn)
        t = time.time()
        steps = run_steps(self.spec["app"], look, self.act, dict(self.spec, slow=slow))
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

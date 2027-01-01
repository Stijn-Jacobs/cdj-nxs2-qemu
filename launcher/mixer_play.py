# SPDX-License-Identifier: GPL-2.0-or-later
"""One headless run of an all-in-one player with its mixer's own DSP
(CDJ_MIXER_DSP=1) that loads and plays tracks, works the mixer and stops by
itself: the recording and training runs of
scripts/build/build_mixer_dsp_module.sh.

A mixer whose own board boots its DSPs (MODEL_DSPS) gets four players' worth
of tones instead, and its controls are worked by the lines of the steps:
  <seconds of sound> [rest] <control>=<value> <control>=<from>..<to> <control>!
The controls are the fields of its mixer_panel.json, a * in a name for 1 to 4.
A value stays until a later line changes it, or `rest` sets every control as
the layout starts; .. moves it in the course of the line, and ! presses a key.

  usage: python -m launcher.mixer_play
  env:   CDJ_MODEL=<id>, MIXER_PLAY_STEPS=<the steps, as MODEL_LOAD_STEPS
         (vm_snapshot.parse_steps)>, CDJ_MIXER_DSP_RUNNER=<c6747run>, and
         CDJ_MIXER_DSP_PROFILE=<folder> or C66X_JIT=<m.so> (mixer_dsp.runner_env)

Ends with exit code 1 when a step failed (a 'runs' step does when its deck
does not play), an MCU's program stopped or no sound
came out of the mixer: a profile of a silent mixer leaves the playing one to
the interpreter.
"""
import _thread
import array
import os
import socket
import subprocess
import sys
import threading
import time

from . import booth_hub, chain, conf, deck, dsp_module, host, mcu_chips, mixer_dsp, model, vm, vm_snapshot, wavcheck
from .chain import err, remove, say
from .layout import Layout
from .qmp import Qmp

START_S = 120
BOOTH_PORT = 41880
# How long a mixer may take from its start to its first sound, without a module.
SOUND_S = 300
# The sound, in seconds, a key is held; and how often the controls go out.
PRESS_S, CONTROLS_S = 0.1, 0.02
# The mixer's DSP writes its profile, or its module the counts, when it ends.
STOP_S = 120
# The longest the player may take over one QMP command, and over its greeting,
# which it keeps from a second client while another is connected.
ANSWER_S = 60
GREETING_S = 5


class Play(vm_snapshot.Reach):
    """Reach's steps, on a player that runs from the start and saves nothing."""

    def __init__(self, folder, steps, port, screen):
        self.after_dir, self.steps, self.panel_port = folder, vm_snapshot.parse_steps(steps), port
        self.width, self.height = (int(v) for v in screen.split("x"))

    def play(self, qmp):
        self._load(qmp)


def connect(port):
    """QMP on the player's port, once it listens and greets. A play that waits
    without a limit for either would hold setup up for ever."""
    deadline = time.time() + START_S
    while True:
        try:
            qmp = Qmp.tcp(port, GREETING_S)
            qmp.sock.settimeout(ANSWER_S)
            return qmp
        except OSError as e:
            if time.time() >= deadline:
                raise OSError("no answer on the player's QMP port %d in %d s (%s)" % (port, START_S, e)) from e
            time.sleep(0.5)


def check_mcus(running):
    """Raises when a program of vm._start_mcus's has stopped: the stand-in
    would answer for that MCU, and the play would not be the player's."""
    gone = vm.stopped_mcus(running)
    if gone:
        raise RuntimeError("; ".join(message for _name, message in gone))


def end_with(parent):
    """Ends the play as Ctrl-C does once the build that runs it is stopped or
    gone, so that the player's programs end with it."""
    while not chain.stop_requested(parent):
        time.sleep(1)
    _thread.interrupt_main()


class Panel:
    """The user's hands on a mixer: its controls frame, sent to mixer_panel.py."""

    def __init__(self, lay):
        self.size, self.initial = lay["controls"], lay["initial"]
        self.fields = {f["name"]: f for f in lay["fields"]}
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.link = None
        self.state = {}
        self.trims = None       # booth_hub's LineTrims, of a mixer that has them

    def steps(self, text):
        """[(seconds, [(control, from, to, whether it is a press)], rest)]"""
        out = []
        for line in text.strip().splitlines():
            words = line.split()
            if not words:
                continue
            moves = []
            for word in words[1:]:
                if word == "rest":
                    continue
                press = word.endswith("!")
                name, _, value = word.rstrip("!").partition("=")
                ends = value.split("..") if value else []
                for n in "1234" if "*" in name else " ":
                    f = self.fields.get(name.replace("*", n))
                    if not f or press == bool(ends) or press and "mask" not in f:
                        raise ValueError("no such step for this mixer: %s" % word)
                    a, b = (f["mask"], 0) if press else (int(ends[0]), int(ends[-1]))
                    most = f.get("max", f.get("mask", (1 << f.get("bits", 16)) - 1))
                    if not 0 <= max(a, b) <= most:
                        raise ValueError("%s goes to %s" % (f["name"], most))
                    moves.append((f["name"], a, b, press))
            out.append((float(words[0]), moves, "rest" in words))
        return out

    def begin(self, moves, rest):
        if rest:
            self.state = {}
        self.moves = moves

    def at(self, second, length):
        """The controls frame at that second of a line."""
        for name, a, b, press in self.moves:
            self.state[name] = (a if second < PRESS_S else 0) if press else round(a + (b - a) * min(1, second / length))
        c = bytearray(self.size)
        for op in self.initial:
            data = bytes.fromhex(op["hex"])
            c[op["at"]:op["at"] + len(data)] = data
        for name, value in self.state.items():
            f = self.fields[name]
            if "mask" in f:
                c[f["at"]] = c[f["at"]] & ~f["mask"] & 0xFF | value
            else:
                size = (f.get("bits", 16) + 7) // 8
                c[f["at"]:f["at"] + size] = value.to_bytes(size, "little")
        return bytes(c)

    def send(self, frame):
        if self.trims:
            self.trims.turn(frame)
        if not self.link:
            self.listener.settimeout(START_S)
            self.link = self.listener.accept()[0]
        self.link.sendall(frame)


class Heard:
    """What booth_hub.read_out hands the master to: whether it sounds."""

    lane = 0        # of the DSP's lanes out, the master's

    def __init__(self):
        self.sounds = False

    def play(self, pcm):
        self.sounds = self.sounds or max(array.array("h", pcm)) > wavcheck.SILENT


def feed(m, port, panel, steps, running):
    """Plays the tones into the mixer and works its controls by the sound's own
    time. Returns the seconds of sound the steps took; raises when a program
    stopped or no sound came."""
    row = mixer_dsp.sound_row(m)
    pairs, lanes = (len(names.split(",")) for names in (row.pcmin, row.pcmout))
    rate = int(mixer_dsp.PLAYER_RATE)
    times = int(row.fs or rate) / rate
    bus = booth_hub.Lockstep(pairs // 2, pairs // 2, trims=panel.trims)
    for n in range(pairs // 2):
        bus.add(booth_hub.Tone(n, 110 * 3 ** n, -12, rate))
    dsp = booth_hub.connect(port, START_S, threading.Event())
    stats, heard = {"out": 0}, Heard()
    threading.Thread(target=booth_hub.read_out, args=(dsp, None, lanes, stats, heard), daemon=True).start()
    began, sent, done = time.monotonic(), 0, 0.0
    behind = seen = 0       # frames the DSP has yet to answer, as booth_hub.run counts them
    panel.begin([], True)
    panel.send(panel.at(0, 1))
    left = list(steps)
    line, line_at, told = None, 0, -1.0
    while line or left:
        dead = [name for name, proc in running if proc.poll() is not None]
        if dead:
            raise RuntimeError("%s stopped" % ", ".join(dead))
        out = stats["out"]
        behind, seen = max(0, behind - (out - seen)), out
        now = sent / rate
        if not heard.sounds:
            if time.monotonic() - began > SOUND_S:
                raise RuntimeError("no sound came out of the mixer in %d s" % SOUND_S)
        elif not line or now - line_at >= line[0]:
            if line:
                panel.send(panel.at(line[0], line[0]))
                done += line[0]
            line, line_at, told = left.pop(0) if left else None, now, -1.0
            if line:
                panel.begin(line[1], line[2])
        elif now - line_at - told >= CONTROLS_S:
            told = now - line_at
            panel.send(panel.at(told, line[0]))
        # Until the first sound at real time, as a booth without players feeds it: a compiled DSP
        # is faster than that, and the DJM-750MK2's waits 2 s of its own time for the board.
        if behind > 2 * booth_hub.STEP * times or not heard.sounds and now > time.monotonic() - began:
            time.sleep(0.001)
            continue
        dsp.sendall(bus.pull(booth_hub.STEP))
        sent += booth_hub.STEP
        behind += booth_hub.STEP * times
    dsp.close()
    return done


def play_board(lay, m, steps):
    """The run of a mixer whose own board boots its DSPs: "" or what went wrong."""
    layout = mixer_dsp.layout(m.id)
    panel = Panel(layout)
    panel.trims = booth_hub.line_trims(layout, dsp_module.mixer_image(lay, m))
    steps = panel.steps(steps)
    env = dict(os.environ, NOSOUND="1", GUI_DISPLAY="none", CDJ_MIXER_CONTROLS=str(panel.port),
               CDJ_BOOTH_DSP=str(host.pick_tcp_port(BOOTH_PORT)))
    for key in ("CDJ_MIXER_APP", "CDJ_BOOTH_SPEAKERS", "CDJ_BOOTH_PHONES"):
        env.pop(key, None)
    args, runners = mixer_dsp.board_dsps(m, model.extract_dir(lay, m), lay.logs, env)
    if not any("-pcmlink" in argv for _name, argv in runners):
        return "the mixer's DSP does not run here (see above)"
    mcu_args, chips = deck.board_mcus(lay, m, env)      # the board's further chips
    argv, board = deck.command(lay, m, env, 1, extra=mcu_args + args)
    os.makedirs(lay.logs, exist_ok=True)
    running, failed = [], ""
    threading.Thread(target=end_with, args=(None if host.is_windows() else os.getppid(),), daemon=True).start()
    try:
        for name, command in chips + runners + [("board", argv)]:
            with open(os.path.join(lay.logs, "%s-%s.log" % (m.id, name)), "wb") as log:
                running.append((name, subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    env=board if name == "board" else mcu_chips.own_env(m.mcus, name, mixer_dsp.board_env(lay, m, name, env)))))
        say("the mixer played %.0f seconds of sound" % feed(m, int(env["CDJ_BOOTH_DSP"]), panel, steps, running))
    except (OSError, RuntimeError, ValueError) as e:
        failed = str(e)
    finally:
        # The DSPs end, and write their profile, when their links to the board close.
        mixing = mixer_dsp.sound_row(m).name
        for name, proc in reversed(running):
            if name != mixing and proc.poll() is None:
                proc.terminate()
        for name, proc in running:
            try:
                proc.wait(STOP_S)
            except subprocess.TimeoutExpired:
                failed = failed or "%s did not end within %d s" % (name, STOP_S)
                proc.kill()
    return failed


def main():
    lay, m = Layout(), model.load()
    steps = os.environ.get("MIXER_PLAY_STEPS", "")
    if not steps:
        err("the %s has no steps that play its mixer (MODEL_MIXER_PLAY_STEPS)" % m.title)
        return 1
    if m.dsps:
        failed = play_board(lay, m, steps)
        if failed:
            err("the play ended: %s; the logs are %s-*.log" % (failed, os.path.join(lay.logs, m.id)))
        return 1 if failed else 0
    values = conf.load(lay.conf, warn=err) if os.path.isfile(lay.conf) else {}
    folder = os.path.join(lay.tmp, "cdj-mixer-play-%s" % m.id)
    os.makedirs(folder, exist_ok=True)
    wav = os.path.join(folder, "play.wav")
    env = dict(os.environ, GUI_DISPLAY="none", CDJ_MIXER_DSP="1", AUDIODEV="wav,path=" + host.native(wav))
    for key in ("QEMU_BUILD", "QEMU_VM_BUILD", "QEMU_EB_BUILD", "CDJ_CABINET"):
        if values.get(key) and not env.get(key):
            env[key] = values[key]
    argv, env = vm.command(lay, m, env)
    links, mcus = vm.mcu_links(lay, m, argv[0], env)
    if not any(name == "mixer-dsp" for name, _argv in mcus):
        err("the mixer's DSP does not run here (see above)")
        return 1
    controls, panels = vm.deck_controls(m, mcus, env)
    vm.prepare(lay, m, env)
    port = int(env["CDJ_VM_QMP_PORT"])
    failed = ""
    threading.Thread(target=end_with, args=(None if host.is_windows() else os.getppid(),), daemon=True).start()
    # As vm.start's: a busy disk must not hold up the play.
    console = vm.console_log(lay, m, argv)
    player = subprocess.Popen(argv + links + controls, env=env, stdin=subprocess.DEVNULL)
    running = vm._start_mcus(lay, m, mcus + panels, env)
    try:
        qmp = connect(port)
        check_mcus(running)
        Play(folder, steps, int(env["CDJ_VM_PANEL_PORT"]), m.screen).play(qmp)
        qmp.close()
        check_mcus(running)
    except (OSError, RuntimeError, ValueError) as e:
        failed = str(e)
    finally:
        player.terminate()
        try:
            player.wait(STOP_S)
        except subprocess.TimeoutExpired:
            failed = failed or "the player did not end within %d s" % STOP_S
            player.kill()
        console.close()
        for name, proc, _log in running:
            # Windows ends a process at once, with nothing written; the DSP's
            # runner ends by itself when its link to the MCU closes.
            if name != "mixer-dsp" or not host.is_windows():
                proc.terminate()
        for name, proc, _log in running:
            try:
                proc.wait(STOP_S)
            except subprocess.TimeoutExpired:
                failed = failed or "%s did not end within %d s" % (name, STOP_S)
                proc.kill()
    host.finish_wav(env["AUDIODEV"])
    heard = wavcheck.judge(wav)
    if not failed and not heard.get("rms"):
        failed = "no sound came out of the mixer (%s)" % heard.get("error", "%s s of silence" % heard.get("seconds"))
    remove(wav)
    if failed:
        # Not "FAILED ": setup reads that at the start of a line as the end of the
        # whole build (console.run_phase), which plays once more after this.
        err("the play ended: %s; the logs are %s-*.log" % (failed, os.path.join(lay.logs, m.id)))
        return 1
    say("the mixer played: sound from second %s of %s" % (heard["first_sound_s"], heard["seconds"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

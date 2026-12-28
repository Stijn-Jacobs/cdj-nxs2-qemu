# SPDX-License-Identifier: GPL-2.0-or-later
"""One headless run of an all-in-one player with its mixer's own DSP
(CDJ_MIXER_DSP=1) that loads and plays tracks, works the mixer and stops by
itself: the recording and training runs of
scripts/build/build_mixer_dsp_module.sh.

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
import os
import subprocess
import sys
import threading
import time

from . import chain, conf, host, model, vm, vm_snapshot, wavcheck
from .chain import err, remove, say
from .layout import Layout
from .qmp import Qmp

START_S = 120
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


def main():
    lay, m = Layout(), model.load()
    steps = os.environ.get("MIXER_PLAY_STEPS", "")
    if not steps:
        err("the %s has no steps that play its mixer (MODEL_MIXER_PLAY_STEPS)" % m.title)
        return 1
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

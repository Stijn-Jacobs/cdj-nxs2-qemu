# SPDX-License-Identifier: GPL-2.0-or-later
"""What a deck plays while a hand or a brake turns its platter: the track itself, read at the places the
log has, forwards and backwards. No clip of a DAW does that, so it becomes a sound file of its own."""
import contextlib
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile

import mp3

try:
    import numpy as np
except ImportError:
    np = None

RATE = 48000            # of what is rendered
TAPS = 32               # samples of the track that make one of ours, at its own speed or a slower one
WIDEST = 8              # times as many at most for a faster one, whose top would come back as other tones
EVEN_S = 0.015          # over about so long to both sides the log's places are averaged
STEP_S = 0.002
GRAIN_S = 0.06          # with key lock a track is put together from pieces this long
SEEK_S = 0.01           # each at most this far from its place

# In a Python of its own, as SDL's audio driver is chosen once in a process. "dummy" opens no sound device.
SDL = """
import sys
import pygame.mixer as mixer
mixer.init(int(sys.argv[2]), -16, 2, allowedchanges=0)
sys.stdout.buffer.write(mixer.Sound(sys.argv[1]).get_raw())
"""


class Unreadable(ValueError):
    """Why a track's sound is not to be had."""


def sound(path, rate):
    """(samples a second, float32 [frame, channel]) of a track, counted as the player does. `rate` is the file's."""
    if np is None:
        raise Unreadable("this Python has no numpy")
    if not path.lower().endswith(".mp3"):
        return _wav(path) or _decoded(path, rate)
    # Without its information frame a decoder gives all the other frames whole. The player plays that one as well,
    # as silence, when LAME signed it.
    samples, _, first = next(mp3.frames(path), (0, 0, b""))
    if b"Info" not in first[:44] and b"Xing" not in first[:44]:
        return _decoded(path, rate)
    with open(path, "rb") as f:
        whole = f.read()
    with tempfile.TemporaryDirectory(prefix="scratch-") as folder:
        rest = os.path.join(folder, "rest.mp3")
        with open(rest, "wb") as f:
            f.write(whole[whole.index(first) + len(first):])
        rate, out = _decoded(rest, rate)
    return rate, out if mp3.lead(path) else np.concatenate([np.zeros((samples, out.shape[1]), np.float32), out])


def part(path, rate, begin, end):
    """(samples a second, sound, the second it starts at) of a track, at least from `begin` to `end`: a recording
    of a whole set is too much to hold at once."""
    if np is not None and not path.lower().endswith(".mp3"):
        some = _wav(path, begin, end)
        if some:
            return some[0], some[1], math.floor(max(begin, 0.0) * some[0]) / some[0]
    return (*sound(path, rate), 0.0)


def _wav(path, begin=0.0, end=math.inf):
    """A WAV of 16 or 24 bits or of floats, from `begin` to `end` in seconds; None for any other file."""
    with open(path, "rb") as f:
        if f.read(12)[:4] != b"RIFF":
            return None
        kind = 0
        while len(head := f.read(8)) == 8:
            name, size = struct.unpack("<4sI", head)
            at = f.tell()
            if name == b"fmt ":
                raw = f.read(size)
                kind, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", raw)
                if kind == 0xFFFE:
                    kind = struct.unpack_from("<H", raw, 24)[0]
            elif name == b"data" and (kind, bits) in ((1, 16), (1, 24), (3, 32)):
                frame = channels * bits // 8
                first = math.floor(max(begin, 0.0) * rate) * frame
                f.seek(at + first)
                raw = f.read(max(min(size - first, math.ceil(min(end, size) * rate) * frame - first), 0))
                some = np.frombuffer(raw, np.uint8, len(raw) // frame * frame)
                if bits == 24:
                    wide = np.zeros((len(some) // 3, 4), np.uint8)
                    wide[:, 1:] = some.reshape(-1, 3)
                    out = wide.view("<i4").ravel() / np.float32(2 ** 31)
                else:
                    out = some.view("<f4") if kind == 3 else some.view("<i2") / np.float32(2 ** 15)
                return rate, out.astype(np.float32).reshape(-1, channels)
            f.seek(at + size + size % 2)
    return None


def _decoded(path, rate):
    """By what this computer has for it."""
    tried = False
    with tempfile.TemporaryDirectory(prefix="scratch-") as folder:
        out = os.path.join(folder, "out.wav")
        for program, command in (
                ("ffmpeg", ["-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "2", "-c:a", "pcm_f32le", out]),
                (sys.executable, ["-c", SDL, path, str(rate)]),
                ("afconvert", ["-f", "WAVE", "-d", "LEI24@%d" % rate, "-c", "2", path, out])):
            program = shutil.which(program)
            if not program:
                continue
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                done = subprocess.run([program] + command, capture_output=True, timeout=300,
                                      env=dict(os.environ, SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1"))
                tried = tried or program != shutil.which(sys.executable) or b"No module" not in done.stderr
                if os.path.isfile(out) and not done.returncode:
                    return _wav(out)
                if done.stdout and not done.returncode:
                    return rate, (np.frombuffer(done.stdout, "<i2") / np.float32(2 ** 15)).reshape(-1, 2)
    raise Unreadable("it could not be decoded" if tried else "nothing here can decode it (install ffmpeg)")


def places(points, begin, end):
    """Where in the track the deck is at each of our samples from `begin` to `end`, in seconds, of the log's (time, place).
    The log is a few ms off from one place to the next, which would be heard as a tremble: that is averaged out."""
    t, p = (np.array(column, float) for column in zip(*points))
    reach = np.arange(-4 * EVEN_S, 4 * EVEN_S + STEP_S / 2, STEP_S)
    fine = begin + reach[0] + np.arange(math.ceil((end - begin - 2 * reach[0]) / STEP_S) + 3) * STEP_S
    near = np.exp(-(reach / EVEN_S) ** 2 / 2)
    # The middle of the parabola that fits what is round it: a turn of the platter keeps its height.
    near *= 1 - (reach ** 2 - np.average(reach ** 2, weights=near)) * np.average(reach ** 2, weights=near) / (
        np.average(reach ** 4, weights=near) - np.average(reach ** 2, weights=near) ** 2)
    at = begin + np.arange(round((end - begin) * RATE)) / RATE
    even = np.convolve(_smooth(fine, t, p), near / near.sum(), "valid")
    return _smooth(at, fine[len(reach) // 2:][:len(even)], even)


def join(where, line, edge, over, most):
    """Lets places(), changed in place, begin on the line of the clip beside it: `line` is that at the beginning and `edge` seconds
    later, where the clip ends. What they differ there goes in the `over` seconds after it; nothing is done if it is over `most`."""
    first = round(edge * RATE)
    off = line[1] - where[first]
    if abs(off) > most:
        return
    where[:first] = line[0] + (line[1] - line[0]) * np.arange(first) / first
    u = np.minimum(np.arange(len(where) - first) / (over * RATE), 1)
    where[first:] += off * (1 - u) ** 2 * (1 + 2 * u)


def _smooth(at, t, p):
    """Through every point, with the speed going from each to the next without a step."""
    if len(t) < 3:
        return np.interp(at, t, p)
    steps = np.diff(t)
    slopes = np.diff(p) / steps
    speed = np.concatenate([slopes[:1], (slopes[:-1] * steps[1:] + slopes[1:] * steps[:-1]) / (steps[:-1] + steps[1:]), slopes[-1:]])
    i = np.clip(np.searchsorted(t, at, "right") - 1, 0, len(steps) - 1)
    h = steps[i]
    u = np.clip((at - t[i]) / h, 0, 1)
    return (p[i] * (1 + 2 * u) * (1 - u) ** 2 + p[i + 1] * u * u * (3 - 2 * u) +
            h * (speed[i] * u * (1 - u) ** 2 + speed[i + 1] * u * u * (u - 1)))


def turned(track, rate, where, slow=()):
    """The track read at `where`, places() of it. `slow` is [(speed, gain)] of the player at a platter that hardly turns."""
    out = np.zeros((len(where), track.shape[1]), np.float32)
    step = np.abs(np.gradient(where)) * rate if len(where) > 1 else np.zeros(len(where))
    for first in range(0, len(where), 2048):
        at, most = where[first:first + 2048] * rate, np.clip(step[first:first + 2048], 1, WIDEST)
        half = int(np.ceil(TAPS / 2 * most.max()))
        base = np.floor(at).astype(np.int64)[:, None] + np.arange(1 - half, half + 1)[None]
        off = (at[:, None] - base) / most[:, None]
        weight = np.sinc(off) * np.where(np.abs(off) < TAPS / 2, np.cos(np.pi * off / TAPS) ** 2, 0) / most[:, None]
        inside = (base >= 0) & (base < len(track))
        out[first:first + 2048] = np.einsum("ij,ijk->ik", weight * inside, track[np.clip(base, 0, len(track) - 1)])
    if len(slow):
        out *= np.interp(step * RATE / rate, *zip(*slow))[:, None].astype(np.float32)
    return out


def stretched(track, where):
    """A track of RATE read at `where`, places() of it, without a change of pitch: short pieces of it at its own speed,
    each from about where the deck is, moved a little to go on from the one before."""
    hop, seek = round(GRAIN_S / 2 * RATE), round(SEEK_S * RATE)
    window = 0.5 - 0.5 * np.cos(np.pi * np.arange(2 * hop) / hop)
    out = np.zeros((len(where) + 3 * hop, track.shape[1]), np.float32)
    mono, last = track.mean(1), None

    def take(sound, at, count):
        inside = np.arange(at, at + count)
        some = sound[np.clip(inside, 0, len(sound) - 1)]
        some[(inside < 0) | (inside >= len(sound))] = 0
        return some
    # A grain's middle is at its place, so the first one begins half a grain early.
    for begin in range(0, len(where) + hop, hop):
        at = round(where[min(begin, len(where) - 1)] * RATE) - hop
        if last is not None:
            goes_on, near = take(mono, last + hop, hop), take(mono, at - seek, hop + 2 * seek)
            loud = np.cumsum(np.concatenate([[0.0], near.astype(float) ** 2]))
            alike = np.correlate(near, goes_on, "valid") / np.sqrt(
                np.maximum((loud[hop:] - loud[:-hop]) * np.sum(goes_on.astype(float) ** 2), 1e-12))
            at += int(np.argmax(alike - 0.05 * np.abs(np.arange(-seek, seek + 1)) / seek)) - seek
        out[begin:begin + 2 * hop] += take(track, at, 2 * hop) * window[:, None].astype(np.float32)
        last = at
    return out[hop:hop + len(where)]


def write(path, sound):
    """A WAV of 32-bit floats."""
    data = sound.astype("<f4").tobytes()
    channels = sound.shape[1]
    with open(path, "wb") as f:
        f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, 3, channels, RATE,
                            RATE * channels * 4, channels * 4, 32, b"data", len(data)))
        f.write(data)

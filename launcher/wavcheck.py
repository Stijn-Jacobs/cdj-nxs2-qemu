# SPDX-License-Identifier: GPL-2.0-or-later
"""What a player played, read from the WAV QEMU's wav audio backend wrote.

The backend writes on the host's audio clock, so a deck that runs slower than
real time leaves silence between its blocks instead of writing fewer seconds.
Two numbers come out of that:

  rms    the level of the stretches that carry sound
  speed  the share of the file, from the first sound on, that carries sound
         (1.0 = unbroken sound; a deck producing 80 % of real time reads 0.8)

The silence is judged in 100 ms blocks whose peak is at most SILENT.
"""

import os
import struct
import wave
from array import array

BLOCK_S = 0.1
SILENT = 2


class Tail:
    """The WAV of a player that is still running, read as it grows."""

    def __init__(self, path):
        self.path = path
        self.at = None

    def peak(self):
        """The loudest 16-bit sample written since the last call; the first
        call only finds the end. 0 while there is no file."""
        try:
            with open(self.path, "rb") as f:
                end = f.seek(0, os.SEEK_END) & ~1       # its header is an even 44 bytes
                if self.at is None or end <= self.at:
                    self.at = end
                    return 0
                f.seek(self.at)
                raw = array("h", f.read(end - self.at))
        except OSError:
            return 0
        self.at = end
        return max(max(raw), -min(raw))


def written_s(path):
    """Seconds of sound in the WAV of a player that is still running; None before its header is there."""
    try:
        with open(path, "rb") as f:
            head = f.read(44)
            size = f.seek(0, os.SEEK_END)
    except OSError:
        return None
    if len(head) < 44:
        return None
    channels, rate = struct.unpack_from("<HI", head, 22)
    return round((size - 44) / (2 * channels * rate), 1)


def sounded_s(path):
    """Seconds the WAV of a player that is still running holds from its first sound on; None before its
    header is there. The header's data size is only filled in at exit, so the file's own length counts."""
    try:
        with open(path, "rb") as f:
            head, raw = f.read(44), f.read()
    except OSError:
        return None
    if len(head) < 44:
        return None
    channels, rate = struct.unpack_from("<HI", head, 22)
    samples = array("h", raw[:len(raw) & ~1])[0::channels]
    first = next((i for i, v in enumerate(samples) if abs(v) > SILENT), len(samples))
    return (len(samples) - first) / rate


def blocks(path, until_s=None, from_s=None):
    """(peak of each 100 ms block, rms-sum, sample count per block, wav seconds) of the first channel,
    from from_s and up to until_s seconds into the file when they are given."""
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("%s is not 16-bit audio" % path)
        raw = array("h")
        raw.frombytes(w.readframes(w.getnframes()))
        channels, rate = w.getnchannels(), w.getframerate()
    samples = raw[0::channels]
    if until_s is not None:
        samples = samples[:max(0, int(until_s * rate))]
    if from_s is not None:
        samples = samples[int(from_s * rate):]
    step = max(1, int(rate * BLOCK_S))
    peaks, energy = [], []
    for i in range(0, len(samples) - step + 1, step):
        chunk = samples[i:i + step]
        peaks.append(max(max(chunk), -min(chunk)))
        energy.append(sum(v * v for v in chunk))
    return peaks, energy, step, len(samples) / rate


def judge(path, until_s=None, from_s=None):
    """{"seconds", "first_sound_s", "rms", "speed"} of a WAV; "error" when it cannot be read.
    until_s judges only the file's start: a deck paused on purpose later on
    (the functions check) is silent by design. from_s leaves out what was heard
    before it (a sampler's browser plays the sample it is on)."""
    try:
        peaks, energy, step, seconds = blocks(path, until_s, from_s)
    except (OSError, ValueError, EOFError, wave.Error) as e:
        return {"error": str(e)}
    first = next((i for i, p in enumerate(peaks) if p > SILENT), None)
    if first is None:
        return {"seconds": round(seconds, 1), "first_sound_s": None, "rms": 0.0, "speed": 0.0}
    tail = list(zip(peaks[first:], energy[first:]))
    heard = [(p, e) for p, e in tail if p > SILENT]
    rms = (sum(e for _, e in heard) / (len(heard) * step)) ** 0.5
    return {"seconds": round(seconds, 1), "first_sound_s": round(first * BLOCK_S, 1),
            "rms": round(rms, 1), "speed": round(len(heard) / len(tail), 3)}

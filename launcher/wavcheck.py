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

import wave
from array import array

BLOCK_S = 0.1
SILENT = 2


def blocks(path, until_s=None):
    """(peak of each 100 ms block, rms-sum, sample count per block, wav seconds) of the first channel,
    up to until_s seconds into the file when it is given."""
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("%s is not 16-bit audio" % path)
        raw = array("h")
        raw.frombytes(w.readframes(w.getnframes()))
        channels, rate = w.getnchannels(), w.getframerate()
    samples = raw[0::channels]
    if until_s is not None:
        samples = samples[:max(0, int(until_s * rate))]
    step = max(1, int(rate * BLOCK_S))
    peaks, energy = [], []
    for i in range(0, len(samples) - step + 1, step):
        chunk = samples[i:i + step]
        peaks.append(max(max(chunk), -min(chunk)))
        energy.append(sum(v * v for v in chunk))
    return peaks, energy, step, len(samples) / rate


def judge(path, until_s=None):
    """{"seconds", "first_sound_s", "rms", "speed"} of a WAV; "error" when it cannot be read.
    until_s judges only the file's start: a deck paused on purpose later on
    (the functions check) is silent by design."""
    try:
        peaks, energy, step, seconds = blocks(path, until_s)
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

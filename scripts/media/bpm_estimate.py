#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure a track's BPM and first beat, for a straight 4/4 grid that stays on
the beat to its end, for a track collection_xml.py has no BPM tag for.

Decodes the file to mono PCM and finds the dominant beat period by
autocorrelating an onset-strength envelope -- the standard cheap tempo
estimate, good to a percent or two. A grid needs far better: 0.1 BPM off is a
quarter of a second after five minutes. So the tempo is then fitted to every
onset of the track at once, and the beat's phase read at that tempo. This
assumes one tempo for the whole track. One that changes tempo or drifts gets
the tempo of its longest part and steady=False. Half and double speed cannot
always be told apart, nor can which beat is the first of a bar: that one is
taken from where the track's first strong onset is.

Nothing is rounded to a whole BPM: the fit is fine enough to tell 127.5 or
127.98 from 128, so only the two decimals a grid is written with remain.

The decoder is the first of these that is there and reads the file's format:
  ffmpeg     every format collection_xml.py handles;
  SDL_mixer  MP3, FLAC, WAV and AIFF, on every system: pygame-ce, which the
             app needs anyway, carries it. It drops an MP3's encoder delay
             as ffmpeg does, also where afconvert is 12 to 26 ms off (a mono
             or 22 kHz file, or one with no Xing/LAME header), so it comes
             first of the two;
  afconvert  part of macOS, for the AAC and ALAC files SDL_mixer cannot read.

Needs numpy and one of those, all soft dependencies: available() says whether
they're there, estimate() returns None rather than raising when they are not,
so such a track just loads without a beat grid, and problem() says why.

Deliberately not librosa for this: librosa's own dependency closure (scipy,
numba, llvmlite, soundfile, audioread) is tens of megabytes of wheels beyond
numpy alone, and several of those formats still reach ffmpeg or gstreamer
through audioread -- so it would not even remove this module's one real
dependency, a decoder, only add to it, for a task that only needs a
whole-track BPM and one phase.

Prints "BPM OFFSET_SECONDS", and "unsteady" after them when the tempo is.

usage: python bpm_estimate.py <audio file>
"""
import collections
import importlib.util
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile

SR = 11025           # downsampled decode rate: ample for a 60-200 BPM range
MAX_SECONDS = 1200    # whole tracks; a longer mix has no one tempo anyway
MIN_BPM, MAX_BPM = 60.0, 200.0
TAG_BPM = 40.0, 250.0  # a tag outside this is no tempo to look for
HOP = 256             # frames of 23 ms to find the tempo roughly
FINE_HOP = 64         # and of 6 ms to measure it
HARMONICS = 16        # of the beat's rate: a pulse of 30 Hz at 120 BPM
PHASES = 960          # the points of a beat its phase is looked for at
PULSE = 6.0           # how far above chance's 1 a pulse must stand
CLARITY = 1.0        # min onset.max()/energy.mean(); see _onsets

# steady: the grid holds from start to end; False when the tempo changes or
# drifts, and bpm is then that of the longest part. octave: the audio itself
# gave this speed, not one a third or quarter off it, so it can tell a tag's
# octave.
Estimate = collections.namedtuple("Estimate", "bpm offset steady octave")


SDL_EXT = {".mp3", ".flac", ".wav", ".aiff", ".aif"}

# Run in a Python of its own: SDL's audio driver is chosen once per process,
# and a damaged file that crashes a decoder must not take the caller along.
# The "dummy" driver opens no sound device.
SDL_DECODE = """
import sys
import pygame.mixer as mixer
path, rate, seconds = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
mixer.init(rate, -16, 1, allowedchanges=0)
sys.stdout.buffer.write(mixer.Sound(path).get_raw()[:2 * rate * seconds])
"""


def _have(module):
    return importlib.util.find_spec(module) is not None


def _decoders(path=None):
    """The decoders here that read path's format (any format without a path),
    best first. With ffmpeg there is no second choice to fall back on: what
    it cannot decode is a damaged file."""
    if shutil.which("ffmpeg"):
        return [_decode_ffmpeg]
    ext = os.path.splitext(path)[1].lower() if path else None
    found = []
    if _have("pygame") and (ext is None or ext in SDL_EXT):
        found.append(_decode_sdl)
    if sys.platform == "darwin" and shutil.which("afconvert"):
        found.append(_decode_afconvert)
    return found


def available(path=None):
    """Whether an estimate can be made at all, or for path's format."""
    return _have("numpy") and bool(_decoders(path))


def problem(path):
    """Why estimate(path) gave None, in words for the user."""
    if not _have("numpy"):
        return "no numpy to estimate one (python -m pip install numpy)"
    if not _decoders(path):
        return ("nothing here can decode a %s file to estimate one (install ffmpeg, or give the track a BPM tag)"
                % (os.path.splitext(path)[1].lower() or "nameless"))
    if _decode_mono(path) is None:
        return "the file could not be decoded to estimate one (is it damaged?)"
    return "no clear beat found to estimate one (a BPM tag gives it a grid)"


def _run(argv, **kw):
    """The program's output, None when it failed."""
    try:
        out = subprocess.run(argv, capture_output=True, timeout=120, **kw)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def _decode_ffmpeg(path):
    out = _run(["ffmpeg", "-v", "error", "-i", path, "-t", str(MAX_SECONDS),
                "-f", "f32le", "-ar", str(SR), "-ac", "1", "-"])
    if not out:
        return None
    import numpy as np

    return np.frombuffer(out, dtype="<f4")


def _sample_rate(path):
    try:
        import mutagen
        return int(mutagen.File(path).info.sample_rate)
    except Exception:  # no mutagen, or a file it cannot read
        return 44100


def _decode_sdl(path):
    # Decoded at the file's own rate and resampled here: SDL_mixer resamples
    # an MP3 piece by piece, and the rounding of each piece made a 48 kHz one
    # 0.05% too long.
    rate = _sample_rate(path)
    out = _run([sys.executable, "-c", SDL_DECODE, path, str(rate), str(MAX_SECONDS)],
               env=dict(os.environ, SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1"))
    if not out:
        return None
    import numpy as np

    return _resample(np.frombuffer(out, dtype="<i2").astype("f4") / 32768, rate)


def _resample(samples, rate):
    """samples at SR, each the mean of the input it covers. Plain, but only
    levels over 6 ms are read from it, and the web page does the same."""
    import numpy as np

    n = len(samples) * SR // rate
    # numpy 1's own integer has 32 bits on Windows: too few after 4 s of a track.
    edges = -(-np.arange(n + 1, dtype="i8") * rate // SR)
    total = np.concatenate([[0.0], np.cumsum(samples, dtype="f8")])
    return (np.diff(total[edges]) / np.diff(edges)).astype("f4")


def _wav_pcm16(path, size):
    """The first `size` bytes of sound in a WAV of 16-bit PCM, None when it is
    none. afconvert writes the extensible header (65534, with the format after
    it), which the wave module reads from Python 3.12 on."""
    with open(path, "rb") as f:
        riff, bits = f.read(12), 0
        while riff[:4] == b"RIFF" and riff[8:] == b"WAVE" and len(head := f.read(8)) == 8:
            name, length = struct.unpack("<4sI", head)
            if name == b"data":
                return f.read(min(length, size)) if bits == 16 else None
            chunk = f.read(length + length % 2)
            if name == b"fmt " and length >= 16:
                kind = struct.unpack_from("<H", chunk, 24 if chunk[:2] == b"\xfe\xff" and length >= 40 else 0)[0]
                bits = struct.unpack_from("<H", chunk, 14)[0] if kind == 1 else 0
    return None


def _decode_afconvert(path):
    # It writes to a real file only, and always the whole track.
    with tempfile.TemporaryDirectory(prefix="cdj-bpm-") as tmp:
        wav = os.path.join(tmp, "mono.wav")
        if _run(["afconvert", "-f", "WAVE", "-d", "LEI16@%d" % SR, "-c", "1", "--mix", path, wav]) is None:
            return None
        pcm = _wav_pcm16(wav, 2 * MAX_SECONDS * SR)
    if not pcm:
        return None
    import numpy as np

    return np.frombuffer(pcm, dtype="<i2").astype("f4") / 32768


def _decode_mono(path):
    for decode in _decoders(path):
        samples = decode(path)
        if samples is not None:
            return samples
    return None


def _onsets(samples, hop):
    """(onset, energy): energy is each frame's mean absolute level, onset its
    half-wave rectified frame-to-frame rise. A steady tone's frame energy
    barely moves (a frame is rarely a whole number of its own cycles, so it
    still wobbles a little -- just not by much), so onset.max() relative to
    energy.mean() tells a real transient apart from that wobble; see the
    CLARITY gate in measure()."""
    import numpy as np

    n = len(samples) // hop
    energy = np.abs(samples[:n * hop]).reshape(n, hop).mean(axis=1)
    return np.maximum(np.diff(energy, prepend=energy[0]), 0.0), energy


def _coarse_bpm(onset, frame_hz):
    """The tempo to a few percent: the strongest repeat of the onsets."""
    import numpy as np

    lag_lo = int(frame_hz * 60.0 / MAX_BPM)
    lag_hi = int(frame_hz * 60.0 / MIN_BPM)
    if lag_hi >= len(onset) - 1:
        return None
    autocorr = np.array([onset[:len(onset) - lag] @ onset[lag:] for lag in range(lag_hi + 2)])
    # A period that is not a whole number of frames splits its correlation
    # peak over two adjacent lags (the frame grid falls sometimes short,
    # sometimes long of it), which a raw argmax reads as a weaker fundamental
    # than its clean, unsplit 2x/3x harmonic -- the classic octave error.
    # Smoothing over 3 lags recombines the split; picking the smallest lag
    # within 15% of the smoothed peak, rather than the biggest, then prefers
    # the fundamental over a harmonic that only ties it.
    smoothed = np.convolve(autocorr, np.ones(3), mode="same")
    window = smoothed[lag_lo:lag_hi + 1]
    if not window.any():
        return None
    threshold = 0.85 * window.max()
    period = next(lag_lo + i for i, v in enumerate(window) if v >= threshold)
    # Parabolic interpolation across the peak's immediate neighbours: a
    # whole-frame lag alone is only good to a few BPM.
    return 60.0 * frame_hz / (period + _vertex(smoothed[period - 1:period + 2]))


def _vertex(y):
    """Where the parabola through three points peaks, in steps from the middle one."""
    denom = y[0] - 2 * y[1] + y[2]
    return max(-0.5, min(0.5, 0.5 * (y[0] - y[2]) / denom)) if denom else 0.0


def _waves(onset, hz, block):
    """The onsets' Fourier sums at hz and its multiples (one row each), in
    blocks of frames: a small change of hz then needs only the blocks."""
    import numpy as np

    n = len(onset) // block * block
    turn = np.exp(-2j * np.pi * hz * FINE_HOP / SR * np.arange(n))
    wave_k = onset[:n].astype(complex)
    rows = []
    for _k in range(HARMONICS):
        wave_k = wave_k * turn
        rows.append(wave_k.reshape(-1, block).sum(axis=1))
    return np.array(rows)


def _strength(waves, shifts, block):
    """How much of the onsets repeats at hz + each shift: the power summed
    over the rows of waves."""
    import numpy as np

    at = np.arange(waves.shape[1]) * block * FINE_HOP / SR
    return sum(np.abs(np.exp(-2j * np.pi * (k + 1) * np.outer(shifts, at)) @ row) ** 2
               for k, row in enumerate(waves))


def _fit(onset, hz, block):
    """(hz, strength) of the strongest pulse within 4.5% of hz. A pulse stays
    in step with the whole track only at its exact tempo, so the longer the
    track, the finer this is: 0.001 BPM over four minutes of clear beats."""
    import numpy as np

    seconds = len(onset) * FINE_HOP / SR
    waves = _waves(onset, hz, block)[:4]
    step = 1 / (16 * seconds)
    shifts = np.arange(-int(0.045 * hz / step), int(0.045 * hz / step) + 1) * step
    strength = _strength(waves, shifts, block)
    hz += shifts[strength.argmax()]
    # Again with the high harmonics, whose sharper peak is the finer ruler.
    step = 1 / (8 * HARMONICS * seconds)
    shifts = np.arange(-12, 13) * step
    fine = _strength(_waves(onset, hz, block), shifts, block)
    best = min(max(int(fine.argmax()), 1), 23)
    return hz + shifts[best] + step * _vertex(fine[best - 1:best + 2]), strength.max()


def _profile(onset, hz, block):
    """The onsets of every beat laid over each other: PHASES points of one beat."""
    import numpy as np

    turns = np.outer(np.arange(PHASES) / PHASES, np.arange(1, HARMONICS + 1))
    return (np.exp(2j * np.pi * turns) @ _waves(onset, hz, block).sum(axis=1)).real


def _beat_phase(profile, first_beat):
    """The point of the profile that is the beat: its peak, or the point half
    a beat away when that is at least half as strong (loud off-beat hats or
    bass) and the track's first strong onset, at first_beat, sits there."""
    import numpy as np

    peak = int(profile.argmax())
    reach = PHASES // 20
    around = (peak + PHASES // 2 + np.arange(-reach, reach + 1)) % PHASES
    other = int(around[profile[around].argmax()])

    def far(point):
        return abs((first_beat * PHASES - point + PHASES / 2) % PHASES - PHASES / 2)

    if profile[other] >= 0.5 * profile[peak] and far(other) < far(peak):
        peak = other
    return peak / PHASES


def _steady(onset, hz, block):
    """Whether the pulse at hz holds through the track, looked at in pieces of
    16 s. A piece speaks against it when a slightly other tempo fits it
    better, when it has the track's own rhythm but 15 ms out of step, or when
    it has another rhythm at another speed. A quiet piece, such as a
    breakdown, or one with no pulse says nothing; some piece must have one."""
    import numpy as np

    waves = _waves(onset, hz, block)
    whole = waves.sum(axis=1)
    turns = np.exp(2j * np.pi * np.outer(np.arange(PHASES) / PHASES, np.arange(1, HARMONICS + 1)))
    size = int(16 * SR / FINE_HOP) // block * block or block
    steps = np.arange(-76, 108)    # in 256ths of hz: 30% slower to 42% faster
    level = (onset ** 2).mean()
    pieces = off = 0
    for at in range(0, max(len(onset) - size // 2, 1), size):
        piece = onset[at:at + size]
        power = (piece ** 2).sum()
        strength = _strength(_waves(piece, hz, 43)[:4], steps * hz / 256, 43)
        if power < 0.25 * level * len(piece) or strength.max() < 4 * PULSE * power:
            continue
        pieces += 1
        here = waves[:, at // block:(at + size) // block].sum(axis=1)
        match = (turns @ (here * whole.conj())).real
        late = (int(match.argmax()) + PHASES // 2) % PHASES - PHASES // 2
        alike = match.max() > 0.7 * np.linalg.norm(here) * np.linalg.norm(whole)
        now = strength[76]
        if (strength[np.abs(steps) <= 12].max() > 1.2 * now
                or (abs(late) > 0.015 * hz * PHASES if alike else strength.max() > 2 * now)):
            off += 1
    return 0 < pieces and off <= 0.1 * pieces


def _rhythm(samples):
    """(onset, fine onset, block, first strong onset in seconds) of mono
    samples at SR, or None when nothing in them stands out as a hit."""
    import numpy as np

    if len(samples) < SR:
        return None
    samples = np.asarray(samples, dtype="f8")
    onset, energy = _onsets(samples, HOP)
    if not onset.any() or onset.max() < CLARITY * energy.mean():
        return None  # no transient stands out from a steady tone's own wobble
    # Over two frames, as the rise of one hit may be split between them, and
    # from silence, as a track may well start on its first beat.
    rise = energy - np.concatenate([[0.0, 0.0], energy[:-2]])
    first = int(np.argmax(rise > 0.5 * rise.max())) * HOP / SR
    fine, _energy = _onsets(samples, FINE_HOP)
    return onset, fine, min(int(SR / FINE_HOP), len(fine) // 64 + 1), first


def _is_pulse(strength, onset):
    """Whether a _fit() is more in step than chance has it."""
    return strength >= 4 * PULSE * (onset ** 2).sum()


def _first_beat(onset, bpm, block, first):
    """Where the grid of this tempo starts, in seconds. The phase is taken
    over the whole track, so what rounding the tempo to two decimals costs
    (7 ms at 128 BPM over six minutes) is split between its start and end."""
    period = 60 / bpm
    phase = _beat_phase(_profile(onset, bpm / 60, block), first / period % 1)
    # The first strong onset is the best guess at a downbeat there is. The
    # grid starts whole bars before it, to cover a quiet intro as well.
    beat = round(first / period - phase)
    beat -= 4 * math.floor((beat + phase + 0.003 / period) / 4)
    return round(max(float(beat + phase) * period, 0.0), 3)


def measure(samples):
    """estimate() for mono samples at SR."""
    rhythm = _rhythm(samples)
    coarse = _coarse_bpm(rhythm[0], SR / HOP) if rhythm else None
    if coarse is None:
        return None
    _onset, onset, block, first = rhythm

    # A broken beat repeats best after one and a half beats or the like, and
    # the coarse tempo is then a third or a quarter off. No pulse is in step
    # with the track at such a speed, so a related one is far stronger.
    fits = [(ratio, _fit(onset, coarse * ratio / 60, block)) for ratio in (1, 2 / 3, 3 / 4, 4 / 3, 3 / 2)
            if ratio == 1 or MIN_BPM <= coarse * ratio <= MAX_BPM]
    ratio, (hz, strength) = max(fits, key=lambda f: f[1][1])
    if strength < 1.5 * fits[0][1][1]:
        ratio, (hz, strength) = fits[0]
    if not _is_pulse(strength, onset):
        return None
    bpm = round(float(60 * hz), 2)     # the decimals a grid is written with
    return Estimate(bpm, _first_beat(onset, bpm, block, first), bool(_steady(onset, bpm / 60, block)), ratio == 1)


def measure_tagged(samples, tag, rounding):
    """(bpm, offset_seconds) of a grid for a track whose tag gives the tempo
    to within rounding BPM, or None without a clear pulse that keeps to it.

    A tag is often rounded: 128 for 127.98 puts the last beat of six minutes
    56 ms off. So a measured tempo that would round to the tag is used in its
    place. One that would not is no better reading of the same tempo but a
    disagreement, and the tag, which someone or something chose, stands; it
    still only gets a first beat when the track keeps in step with it."""
    rhythm = _rhythm(samples) if TAG_BPM[0] <= tag <= TAG_BPM[1] else None
    if rhythm is None:
        return None
    _onset, onset, block, first = rhythm
    hz, strength = _fit(onset, tag / 60, block)
    if not _is_pulse(strength, onset):
        return None
    tag, measured = round(tag, 2), round(float(60 * hz), 2)
    explained = abs(measured - tag) <= rounding + 0.005     # measured is rounded too
    for bpm in (measured, tag) if explained else (tag,):
        if _steady(onset, bpm / 60, block):
            return bpm, _first_beat(onset, bpm, block, first)
    return None


def decode(path):
    """The track as mono samples at SR, or None: no numpy or decoder, or
    nothing decoded."""
    return _decode_mono(path) if available(path) else None


def estimate(path):
    """An Estimate, or None: no numpy or decoder, nothing decoded, or no
    pulse in the 60-200 BPM range (problem() says which)."""
    samples = decode(path)
    return None if samples is None else measure(samples)


def main(argv):
    if len(argv) != 1:
        sys.exit(__doc__.splitlines()[-1])
    result = estimate(argv[0])
    if result is None:
        sys.exit("%s: no BPM: %s" % (argv[0], problem(argv[0])))
    print("%.2f %.3f%s" % (result.bpm, result.offset, "" if result.steady else " unsteady"))


if __name__ == "__main__":
    main(sys.argv[1:])

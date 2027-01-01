# SPDX-License-Identifier: GPL-2.0-or-later
"""How much later than in the log everything sounds in the recording. A player whose
mixer is a chip of its own records what comes back from it, so its WAV is behind
the decks. That is measured from the sound: where a deck plays without effects
and at one speed, best alone, its track is looked for in the recording.

It needs numpy and, for a track that is not a WAV, ffmpeg. Without them, or when
the places do not agree, the recording stays where the log puts it.
"""
import bisect
import os
import shutil
import statistics
import subprocess
import wave

from daw import mp3

from . import setfolder

PIECE_S = 2.0               # what is looked for
REACH_S = 0.1, 0.25         # how far before and after its place: less than a beat
SPACE_S = 0.5               # from a piece to anything that changes
PIECES = 16                 # of a set
FEW = 6                     # with fewer from one deck alone, those with another beside it count too
ENOUGH = 3                  # that were found
CLEAR = 0.5                 # the likeness of a piece that is found, 1 is the same
ONLY = 0.8                  # and that of any other place, as a part of it
PEAK_S = 0.002              # what is still the same place
AGREE_S = 0.003             # the decks' own positions are up to two blocks apart
AGREE = 0.75                # the part of the pieces that has to
LEAST_S = 0.005             # nearer than this is in its place
STRAIGHT_S = 0.003          # a position's distance from the line through its piece
COLOR_REST = 0.02           # the COLOR knob in the middle
EXACT = (".mp3", ".wav", ".aif", ".aiff", ".flac")      # where a position is the same sample in the player and in ffmpeg


def shift(lines, folder):
    """Puts the recording's lines where they are heard, and says so."""
    recorded = [line["value"] for line in lines if line["event"] == "audio" and line["value"]["file"] == setfolder.MASTER]
    if not recorded:
        return
    seconds, why = measure(lines, folder)
    if seconds is None:
        print("the recording is where the log has it; whether it is late was not measured: %s" % why)
    elif abs(seconds) >= LEAST_S:
        for value in recorded:
            value["start"] = round(value["start"] - seconds, 6)
        print("the recording is %.1f ms behind the decks (%s), and was moved by that" % (1000 * seconds, why))


def measure(lines, folder):
    """(how many seconds the recording is late, by what), or (None, why not)."""
    try:
        import numpy
    except ImportError:
        return None, "numpy is not installed"
    pieces = straight(lines, folder)
    single = [piece for piece in pieces if piece["alone"]]
    pieces = single if len(single) >= FEW else pieces
    if not shutil.which("ffmpeg") and any(not piece["file"].lower().endswith(".wav") for piece in pieces):
        return None, "ffmpeg is not installed"
    if len(pieces) > PIECES:
        pieces = [pieces[n * len(pieces) // PIECES] for n in range(PIECES)]
    found, sounds = [], {}
    with wave.open(os.path.join(folder, setfolder.MASTER)) as master:
        for piece in pieces:
            if piece["file"] not in sounds:
                sounds.clear()      # one track in memory
                sounds[piece["file"]] = track(numpy, os.path.join(folder, piece["file"]), master.getframerate())
            late = look(numpy, master, piece, *sounds[piece["file"]])
            if late is not None:
                found.append(late)
    if len(found) < ENOUGH:
        return None, "a track was found in it at %d of %d places" % (len(found), len(pieces))
    middle = statistics.median(found)
    near = sum(abs(late - middle) <= AGREE_S for late in found)
    if near < AGREE * len(found):
        return None, "only %d of %d places agree" % (near, len(found))
    return middle, "%d of %d places agree" % (near, len(found))


def straight(lines, folder):
    """[{"t", "file", "at": [(t, seconds in the track)], "alone"}] of the pieces in which a deck
    plays its track as it is; `alone` when no other deck plays."""
    end = max(line["t"] for line in lines)
    own, busy, effects, decks = {}, [], {}, {}     # own: when something changed on a deck
    for line in sorted(lines, key=lambda line: line["t"]):
        t, n, event, value = line["t"], line["deck"], line["event"], line["value"]
        deck = decks.setdefault(n, {"file": None, "rate": 1.0, "keylock": False, "since": None, "at": [], "runs": [],
                                    "color": 0.0, "color_fx": None})
        if event == "audio" and value["role"] == "effects":
            busy.append((value["begin"], value["end"]))
        elif event in ("color", "color_fx"):
            deck[event] = value
            _effect(effects, busy, ("color", n), t, deck["color_fx"] and abs(deck["color"] or 0) >= COLOR_REST)
        elif event == "beatfx":
            _effect(effects, busy, "beat", t, value["on"])
        elif event in ("load", "unload", "rate", "keylock", "play", "stop", "jump"):
            own.setdefault(n, []).append(t)
            if deck["at"]:
                deck["runs"].append((deck["file"], deck["at"]))
            deck["at"] = []
            if event in ("rate", "keylock"):
                deck[event] = value
            elif event in ("load", "unload"):
                deck["file"] = value and value["file"]
            if event == "play":
                deck["since"] = t
            elif event == "stop" and deck["since"] is not None:
                deck["runs"].append((None, [(deck["since"], 0), (t, 0)]))
                deck["since"] = None
            if event == "play":
                deck["at"] = [(t, value)]
            elif event == "jump":
                deck["at"] = [(t, value["to"])]
        elif event == "pos" and deck["since"] is not None and not (deck["keylock"] and deck["rate"] != 1.0):
            deck["at"].append((t, value))
    for of in list(effects):
        _effect(effects, busy, of, end, False)
    plays = {}
    for n, deck in decks.items():
        plays[n] = [(at[0][0], at[-1][0]) for file, at in deck["runs"] if file is None]
        if deck["since"] is not None:
            plays[n].append((deck["since"], end))
        deck["runs"].append((deck["file"], deck["at"]))
    own = {n: sorted(own.get(n, [])) for n in decks}
    pieces = []
    for n, deck in decks.items():
        others = [span for other, spans in plays.items() if other != n for span in spans]
        for file, at in deck["runs"]:
            if not file or not file.lower().endswith(EXACT) or not os.path.isfile(os.path.join(folder, file)):
                continue
            t = at[0][0] + SPACE_S if at else end
            while at and t + PIECE_S + SPACE_S <= at[-1][0]:
                a, b = t - SPACE_S, t + PIECE_S + SPACE_S
                if bisect.bisect(own[n], b) == bisect.bisect(own[n], a) and not _in(busy, a, b):
                    pieces.append({"t": t, "file": file, "at": at, "alone": not _in(others, a, b)})
                t += PIECE_S
    return sorted(pieces, key=lambda piece: piece["t"])


def _in(spans, begin, end):
    return any(a < end and begin < b for a, b in spans)


def _effect(effects, busy, of, t, on):
    """Keeps in `busy` when an effect was on."""
    if on:
        effects.setdefault(of, t)
    elif of in effects:
        busy.append((effects.pop(of), t))


def track(numpy, path, rate):
    """(its samples, mono, and the player's seconds at the first of them)."""
    try:
        with wave.open(path) as f:
            if f.getframerate() == rate and f.getsampwidth() > 1:
                return pcm(numpy, f.readframes(f.getnframes()), f.getsampwidth(), f.getnchannels()), 0.0
    except (wave.Error, EOFError):
        pass
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-flags2", "+skip_manual", "-i", path, "-f", "f32le",
                           "-ac", "1", "-ar", str(rate), "-"], capture_output=True)
    first = 0.0
    if path.lower().endswith(".mp3"):
        # ffmpeg leaves the information frame out, and so does the player when
        # mp3.lead says that it is ahead by it.
        samples, frames_rate, frame = next(mp3.frames(path), (0, 1, b""))
        if b"Info" in frame[4:44] or b"Xing" in frame[4:44]:
            first = samples / frames_rate - mp3.lead(path)
    return numpy.frombuffer(done.stdout, "<f4").astype("f8"), first


def look(numpy, master, piece, sound, first):
    """How much later than in the log the piece is in the recording, or None."""
    rate = master.getframerate()
    times, places = zip(*piece["at"])
    want = piece["t"] + numpy.arange(int(PIECE_S * rate)) / rate
    near = [(t, at) for t, at in piece["at"] if piece["t"] <= t <= piece["t"] + PIECE_S]
    if len(near) > 2:
        line = numpy.polyfit(*zip(*near), 1)
        if max(abs(numpy.polyval(line, t) - at) for t, at in near) > STRAIGHT_S:
            return None
    at = (numpy.interp(want, times, places) - first) * rate
    start = int((piece["t"] - REACH_S[0]) * rate)
    count = len(want) + int(sum(REACH_S) * rate)
    if start < 0 or start + count > master.getnframes() or at[0] < 0 or at[-1] > len(sound) - 1:
        return None
    master.setpos(start)
    heard = pcm(numpy, master.readframes(count), master.getsampwidth(), master.getnchannels())
    # The steps between samples: the bass alone is alike everywhere.
    y, x = numpy.diff(heard), numpy.diff(numpy.interp(at, numpy.arange(len(sound)), sound))
    size = 1 << (len(y) + len(x)).bit_length()
    alike = numpy.fft.irfft(numpy.fft.rfft(y, size) * numpy.conj(numpy.fft.rfft(x, size)), size)[:len(y) - len(x) + 1]
    power = numpy.concatenate([[0.0], numpy.cumsum(y * y)])
    level = numpy.sqrt((power[len(x):] - power[:-len(x)]) * (x @ x))
    if not level.max() > 0:
        return None
    level = numpy.maximum(level, level.max() / 100)     # next to silence nothing is alike
    alike = abs(alike / level)
    best = int(alike.argmax())
    peak = int(PEAK_S * rate)
    others = numpy.concatenate([alike[:max(best - peak, 0)], alike[best + peak:]])
    if alike[best] < CLEAR or others.max() > ONLY * alike[best]:
        return None
    return (start + best) / rate - piece["t"]


def pcm(numpy, data, width, channels):
    """A WAV's samples as one channel."""
    raw = numpy.frombuffer(data, "u1").reshape(-1, width)
    whole = numpy.zeros((len(raw), 4), "u1")
    whole[:, 4 - width:] = raw
    return whole.reshape(-1).view("<i4").reshape(-1, channels).mean(axis=1)

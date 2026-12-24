# SPDX-License-Identifier: GPL-2.0-or-later
"""The stick the release check gives a sampler: one tone in the folder where
the DJS-1000 and the TORAIZ SP-16 look for samples. It holds nothing of the
user's, so their saved starts load the same first row on every machine."""

import array
import math
import os
import shutil
import sys
import tempfile
import threading
import wave

from . import probe

FOLDER = os.path.join("PIONEER DJ SAMPLER", "Samples")
RATE = 44100
HZ = 440
SECONDS = 2         # one bar of 120 BPM: played once a bar it is one unbroken tone
LEVEL = 16384       # half of full scale

_making = threading.Lock()


def write_tone(path):
    """The tone as a 16-bit stereo WAV."""
    tone = array.array("h")
    for i in range(SECONDS * RATE):
        tone.extend([round(LEVEL * math.sin(2 * math.pi * HZ * i / RATE))] * 2)
    if sys.byteorder == "big":
        tone.byteswap()
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(tone.tobytes())


def image(lay):
    """The stick's image, made at its first use and then kept: a saved start
    is keyed by its stick's size and time."""
    img = os.path.join(lay.extract, "samplestick.img")
    with _making:
        if not os.path.isfile(img):
            os.makedirs(lay.extract, exist_ok=True)
            work = tempfile.mkdtemp(prefix="samplestick-", dir=lay.extract)
            try:
                folder = os.path.join(work, "stick")
                os.makedirs(os.path.join(folder, FOLDER))
                write_tone(os.path.join(folder, FOLDER, "TONE440.wav"))
                os.replace(probe.stick_image(folder, work), img)
            finally:
                shutil.rmtree(work, ignore_errors=True)
    return img

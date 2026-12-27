# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/sample_stick.py: the samplers' tone and the image kept of it."""
import os
import types
import wave

from launcher import probe, sample_stick


def test_the_tone_is_one_bar_of_120_bpm(tmp_path):
    path = str(tmp_path / "tone.wav")
    sample_stick.write_tone(path)
    with wave.open(path, "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (2, 2, 44100, 88200)


def test_the_image_is_made_once_and_kept(tmp_path, monkeypatch):
    made = []

    def build(folder, out):
        made.append([os.path.relpath(os.path.join(d, f), folder) for d, _dirs, files in os.walk(folder) for f in files])
        img = os.path.join(out, "stick.img")
        with open(img, "wb") as f:
            f.write(b"image")
        return img

    monkeypatch.setattr(probe, "stick_image", build)
    lay = types.SimpleNamespace(extract=str(tmp_path / "extract"))
    img = sample_stick.image(lay)
    assert sample_stick.image(lay) == img
    assert made == [[os.path.join(sample_stick.FOLDER, "TONE440.wav")]]
    assert os.listdir(lay.extract) == ["samplestick.img"]

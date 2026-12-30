# SPDX-License-Identifier: GPL-2.0-or-later
"""scripts/media/collection_xml.py and bpm_estimate.py: the rekordbox XML
generator baken's expressport reads, and the BPM fallback for a track it has
no tag for. Some of the synthetic audio needs ffmpeg, which is not guaranteed
on every machine running the tests, so those cases are skipped without it."""
import shutil
import struct
import subprocess
import sys
import types
import wave

import pytest

from scripts.media import bpm_estimate, collection_xml

mutagen = pytest.importorskip("mutagen")

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="no ffmpeg on PATH")


def test_encode_location_matches_bakens_own_decoder():
    # crates/baken-core/src/cdjsafe/location.rs: file://localhost, POSIX
    # slashes, ':' and '/' left bare, everything else percent-encoded.
    assert (collection_xml.encode_location("/Users/dj/M\u00fcsic/track one.mp3")
            == "file://localhost/Users/dj/M%C3%BCsic/track%20one.mp3")
    assert collection_xml.encode_location("C:/Music/track.flac") == "file://localhost/C:/Music/track.flac"


def test_kind_for_resolves_by_extension():
    assert collection_xml.kind_for("t.mp3", ".mp3", None) == "MP3 File"
    assert collection_xml.kind_for("t.flac", ".flac", None) == "FLAC File"
    assert collection_xml.kind_for("t.wav", ".wav", None) == "WAV File"
    assert collection_xml.kind_for("t.aiff", ".aiff", None) == "AIFF File"


def test_kind_for_tells_alac_from_aac_by_codec():
    # .m4a is ambiguous by extension alone; baken's own file_type_for keys
    # off Kind == "ALAC File" specifically, so this has to get it right.
    aac = types.SimpleNamespace(info=types.SimpleNamespace(codec="mp4a.40.2"))
    alac = types.SimpleNamespace(info=types.SimpleNamespace(codec="alac"))
    assert collection_xml.kind_for("t.m4a", ".m4a", aac) == "M4A File"
    assert collection_xml.kind_for("t.m4a", ".m4a", alac) == "ALAC File"
    assert collection_xml.kind_for("t.m4a", ".m4a", None) == "M4A File"


@pytest.fixture(scope="module")
def click_track(tmp_path_factory):
    """A short, exactly-timed click track: a 1 kHz burst at the start of every
    beat, silence between -- real transients, not just a modulated tone (an
    earlier attempt using ffmpeg's apulsator filter turned out not to gate
    the signal at all on the ffmpeg build this was written against)."""
    if not FFMPEG:
        pytest.skip("no ffmpeg on PATH")
    path = tmp_path_factory.mktemp("audio") / "click_150bpm.mp3"
    period = 60.0 / 150
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "aevalsrc=exprs=sin(2*PI*1000*t)*lt(mod(t\\,%.6f)\\,0.04):s=44100:d=8" % period,
         "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", str(path)],
        check=True)
    return path, 150.0


@needs_ffmpeg
def test_bpm_estimate_recovers_a_known_bpm_and_first_beat(click_track):
    path, true_bpm = click_track
    if not bpm_estimate.available():
        pytest.skip("no numpy")
    result = bpm_estimate.estimate(str(path))
    assert result is not None
    bpm, offset = result[:2]
    assert bpm == pytest.approx(true_bpm, rel=0.02)
    assert offset < 60.0 / true_bpm  # the very first beat, not some later one


@needs_ffmpeg
def test_bpm_estimate_returns_none_for_a_steady_tone(tmp_path):
    path = tmp_path / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "sine=frequency=220:sample_rate=44100:duration=3", "-ac", "1", str(path)],
        check=True)
    if not bpm_estimate.available():
        pytest.skip("no numpy")
    assert bpm_estimate.estimate(str(path)) is None


@needs_ffmpeg
def test_build_uses_the_bpm_tag_when_present_and_estimates_otherwise(tmp_path, click_track):
    click_path, true_bpm = click_track
    tagged = tmp_path / "tagged.mp3"
    untagged = tmp_path / "untagged.mp3"
    shutil.copyfile(click_path, tagged)
    shutil.copyfile(click_path, untagged)
    audio = mutagen.File(str(tagged), easy=True)
    audio.tags["bpm"] = "%.2f" % true_bpm
    audio.save()

    xml_path = tmp_path / "collection.xml"
    xml_text, notes, n = collection_xml.build(str(tmp_path), "All Tracks")
    assert n == 2
    assert "<TEMPO Inizio=\"0.000\" Bpm=\"%.2f\"" % true_bpm in xml_text
    if bpm_estimate.available():
        assert notes == []
        estimated = float(xml_text.split("untagged.mp3")[1].split('Bpm="')[1].split('"')[0])
        assert estimated == pytest.approx(true_bpm, rel=0.02)
    else:
        assert any("untagged.mp3" in n for n in notes)
    xml_path.write_text(xml_text, encoding="utf-8")
    assert '<DJ_PLAYLISTS Version="1.0.0">' in xml_text
    assert 'Entries="2"' in xml_text


def _click_wav(path, rate=44100, period=0.4, seconds=8):
    """The click track above, written without ffmpeg: 150 BPM as it stands."""
    np = pytest.importorskip("numpy")
    t = np.arange(rate * seconds) / rate
    pcm = (np.sin(2 * np.pi * 1000 * t) * (t % period < 0.04) * 20000).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm.tobytes())
    return path


@pytest.fixture
def no_ffmpeg(monkeypatch):
    which = shutil.which
    monkeypatch.setattr(bpm_estimate.shutil, "which", lambda name: None if name == "ffmpeg" else which(name))


@pytest.mark.parametrize("rate", [44100, 48000])
def test_a_track_gets_its_grid_from_sdl_mixer_without_ffmpeg(tmp_path, no_ffmpeg, rate):
    pytest.importorskip("pygame")
    path = _click_wav(tmp_path / "it's a tr\u00e4ck.wav", rate)
    assert bpm_estimate._decoders(str(path))[0] is bpm_estimate._decode_sdl
    samples = bpm_estimate._decode_mono(str(path))
    assert len(samples) == 8 * bpm_estimate.SR
    # The last click starts where it was written: nothing shifted or stretched.
    start = int(7.6 * bpm_estimate.SR)
    assert abs(samples[start - 200:start - 5]).max() < 0.05 < abs(samples[start:start + 20]).max()
    xml, notes, _n = collection_xml.build(str(tmp_path), "All Tracks")
    assert notes == []
    assert float(xml.split('Bpm="')[1].split('"')[0]) == pytest.approx(150, rel=0.02)


@needs_ffmpeg
def test_an_mp3_decodes_the_same_without_ffmpeg(tmp_path, monkeypatch):
    # The encoder delay is the risk: left in, it moves the grid by 25 ms.
    np = pytest.importorskip("numpy")
    pytest.importorskip("pygame")
    path = str(tmp_path / "t.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(_click_wav(tmp_path / "t.wav", 48000)), path], check=True)
    # As levels over 6 ms, which is what the estimate reads.
    want, got = (bpm_estimate._onsets(decode(path), bpm_estimate.FINE_HOP)[1]
                 for decode in (bpm_estimate._decode_ffmpeg, bpm_estimate._decode_sdl))
    n = min(len(want), len(got))
    assert n > 7 * bpm_estimate.SR // bpm_estimate.FINE_HOP
    assert np.corrcoef(want[:n], got[:n])[0, 1] > 0.99
    assert np.corrcoef(want[2:n], got[:n - 2])[0, 1] < 0.95   # 12 ms would show


def test_a_wav_with_the_extensible_header_is_read(tmp_path):
    """What macOS's afconvert writes: format 65534, a filler chunk before the sound."""
    path, sound = tmp_path / "t.wav", bytes(range(200))

    def wav(fmt):
        chunks = b"".join(name + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)
                          for name, data in ((b"fmt ", fmt), (b"FLLR", b"\0" * 7), (b"data", sound)))
        path.write_bytes(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)
        return bpm_estimate._wav_pcm16(str(path), 100)
    guid = b"\0\0\0\0\x10\0\x80\0\0\xaa\0\x38\x9b\x71"
    sizes = struct.pack("<HIIHH", 1, 11025, 22050, 2, 16)
    assert wav(struct.pack("<H", 1) + sizes) == sound[:100]
    assert wav(struct.pack("<H", 65534) + sizes + struct.pack("<HHIH", 22, 16, 4, 1) + guid) == sound[:100]
    assert wav(struct.pack("<H", 65534) + sizes + struct.pack("<HHIH", 22, 16, 4, 3) + guid) is None    # floats
    path.write_bytes(b"RIFF")
    assert bpm_estimate._wav_pcm16(str(path), 100) is None


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("afconvert"), reason="afconvert is part of macOS")
def test_macos_decodes_an_m4a_without_ffmpeg(tmp_path, no_ffmpeg):
    path = tmp_path / "t.m4a"
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(_click_wav(tmp_path / "t.wav")), str(path)], check=True)
    assert bpm_estimate._decoders(str(path)) == [bpm_estimate._decode_afconvert]
    bpm = bpm_estimate.estimate(str(path)).bpm
    assert bpm == pytest.approx(150, rel=0.02)


def test_the_note_names_what_is_missing(tmp_path, no_ffmpeg, monkeypatch):
    monkeypatch.setattr(bpm_estimate.sys, "platform", "linux")
    path = tmp_path / "t.m4a"
    path.write_bytes(b"x")

    def note(have):
        monkeypatch.setattr(bpm_estimate, "_have", lambda module: module in have)
        notes = []
        assert collection_xml.resolve_tempo(str(path), _tags(), notes) is None
        return notes[0]

    # pygame is there but reads no M4A: ffmpeg is what is missing, not numpy.
    text = note({"numpy", "pygame"})
    assert ".m4a" in text and "install ffmpeg" in text and "numpy" not in text
    text = note({"pygame"})
    assert "numpy" in text and "ffmpeg" not in text


def test_the_note_tells_a_damaged_file_from_one_without_a_beat(tmp_path, no_ffmpeg):
    pytest.importorskip("pygame")
    damaged = tmp_path / "damaged.flac"
    damaged.write_bytes(b"not audio")
    silent = _click_wav(tmp_path / "silent.wav", period=100)
    assert "could not be decoded" in bpm_estimate.problem(str(damaged))
    assert "no clear beat" in bpm_estimate.problem(str(silent))


def _drums(beats, off_beat=0.35, seconds=None):
    """Samples at bpm_estimate's rate: a kick on each beat, a tick after half
    of it, over a pad and some noise."""
    np = pytest.importorskip("numpy")
    rate = bpm_estimate.SR
    rng = np.random.default_rng(1)
    x = np.zeros(int((seconds or beats[-1] + 1) * rate))
    t = np.arange(rate // 5) / rate
    kick = np.sin(2 * np.pi * 60 * t + 3 * (1 - np.exp(-30 * t))) * np.exp(-14 * t)
    tick = rng.standard_normal(len(t)) * np.exp(-60 * t)

    def add(time, sound):
        # Between two samples: to the nearest would be a jitter of its own.
        first, part = divmod(time * rate, 1)
        first = int(first)
        x[first:first + len(t)] += (1 - part) * sound
        x[first + 1:first + 1 + len(t)] += part * sound

    for i, beat in enumerate(beats[:-1]):
        add(beat, 0.8 * kick)
        add((beat + beats[i + 1]) / 2, off_beat * tick)
    return x + 0.05 * np.sin(2 * np.pi * 220 * np.arange(len(x)) / rate) + 0.003 * rng.standard_normal(len(x))


def _worst_ms(estimate, beats):
    """How far a grid line gets from the beat it stands for, start to end."""
    np = pytest.importorskip("numpy")
    late = (np.asarray(beats) - estimate.offset) * estimate.bpm / 60
    return abs(late - np.round(late)).max() * 60000 / estimate.bpm


@pytest.mark.parametrize("bpm, first", [(70, 0), (87.25, 0.733), (98.7, 1.9), (127.5, 0.013), (128, 0.25),
                                        (140, 0.4), (174.3, 0), (124.567, 0.3)])
def test_the_grid_is_on_the_beat_from_start_to_end(bpm, first):
    beats = [first + i * 60 / bpm for i in range(int(5 * bpm))]
    found = bpm_estimate.measure(_drums(beats))
    assert found.bpm == pytest.approx(bpm, abs=0.0051)
    assert _worst_ms(found, beats) < 10
    assert found.steady and found.octave
    assert found.offset < beats[4]


def test_loud_off_beat_hats_do_not_move_the_grid_half_a_beat():
    # The ticks are the stronger onsets here; the track starts on a kick.
    beats = [i * 60 / 126 for i in range(400)]
    assert _worst_ms(bpm_estimate.measure(_drums(beats, off_beat=0.8)), beats) < 10


def test_a_tempo_that_changes_or_drifts_is_not_called_steady():
    jump, drift = [0.3], [0.3]
    while jump[-1] < 240:
        jump.append(jump[-1] + 60 / (128 if jump[-1] < 120 else 128.5))
    while drift[-1] < 240:
        drift.append(drift[-1] + 60 / (120 + drift[-1] / 200))
    assert not bpm_estimate.measure(_drums(jump)).steady
    assert not bpm_estimate.measure(_drums(drift)).steady


def test_hits_at_random_get_no_steady_grid():
    np = pytest.importorskip("numpy")
    for seed in range(5):
        times = np.sort(np.random.default_rng(seed).uniform(0, 120, 240))
        found = bpm_estimate.measure(_drums(list(times), seconds=122))
        assert found is None or not found.steady


def test_an_unsteady_track_gets_a_note_with_its_grid(monkeypatch):
    monkeypatch.setattr(bpm_estimate, "estimate", lambda path: bpm_estimate.Estimate(126.0, 0.3, False, True))
    notes = []
    assert collection_xml.resolve_tempo("t.mp3", _tags(), notes) == (126.0, 0.3)
    assert len(notes) == 1 and "changes or drifts" in notes[0]


def test_a_tag_is_only_doubled_by_an_estimate_sure_of_its_octave():
    for sure, bpm in ((True, 206.0), (False, 103.0)):
        estimated = bpm_estimate.Estimate(205.0, 0.0, True, sure)
        assert collection_xml.tag_octave("t.mp3", 103.0, estimated, []) == bpm


def _tagged(monkeypatch, samples, tag):
    monkeypatch.setattr(bpm_estimate, "available", lambda path=None: True)
    monkeypatch.setattr(bpm_estimate, "_decode_mono", lambda path: samples)
    bpm, offset = collection_xml.resolve_tempo("t.mp3", _tags(bpm=tag), [])
    return bpm_estimate.Estimate(bpm, offset, True, True)


@pytest.mark.parametrize("tag, bpm, first", [
    (128.0, 128, 1.3), (97.5, 97.5, 0.4), (174.0, 174, 0.05),
    (128.0, 127.98, 1.3), (174.0, 173.9, 0.7),     # rounded to a whole BPM
    (87.0, 173.9, 0.7),                            # and half time as well
])
def test_a_tagged_track_is_on_the_beat_from_start_to_end(monkeypatch, tag, bpm, first):
    beats = [first + i * 60 / bpm for i in range(int(5 * bpm))]
    found = _tagged(monkeypatch, _drums(beats), tag)
    assert found.bpm == bpm
    assert _worst_ms(found, beats) < 10


def test_a_tag_the_audio_does_not_follow_is_kept_as_it_is(monkeypatch):
    beats = [1.3 + i * 60 / 128 for i in range(500)]
    # Plainly wrong, and further off than its one decimal allows.
    for tag in (122.0, 127.5):
        assert _tagged(monkeypatch, _drums(beats), tag)[:2] == (tag, 0.0)
    jump = [0.3]
    while jump[-1] < 240:
        jump.append(jump[-1] + 60 / (126 if jump[-1] < 120 else 128))
    assert _tagged(monkeypatch, _drums(jump), 126.0)[:2] == (126.0, 0.0)


def test_a_tagged_track_without_a_beat_starts_its_grid_at_zero(monkeypatch):
    np = pytest.importorskip("numpy")
    pad = 0.2 * np.sin(2 * np.pi * 220 * np.arange(120 * bpm_estimate.SR) / bpm_estimate.SR)
    assert _tagged(monkeypatch, pad, 124.0)[:2] == (124.0, 0.0)
    assert _tagged(monkeypatch, None, 124.0)[:2] == (124.0, 0.0)
    for nonsense in (1.0, 12800.0, float("inf")):
        assert _tagged(monkeypatch, pad, nonsense)[:2] == (nonsense, 0.0)


def test_a_tags_rounding_is_half_its_last_decimal():
    assert [collection_xml.tag_rounding(b) for b in (128.0, 127.5, 127.98, 127.984)] == [0.5, 0.05, 0.005, 0.005]


def test_build_dies_on_an_empty_folder(tmp_path):
    with pytest.raises(SystemExit):
        collection_xml.build(str(tmp_path), "All Tracks")


def _tags(**kw):
    tags = {"title": "", "artist": "", "album": "", "genre": "", "bpm": 0.0,
            "duration": 0, "bitrate": 0, "sample_rate": 0}
    tags.update(kw)
    return tags


def test_track_xml_writes_a_known_grid_key_and_cues_as_given(tmp_path, monkeypatch):
    # make_test_stick.py's path: nothing is read from the audio or estimated.
    def no(*_a, **_k):
        raise AssertionError("a known grid must not be estimated")
    monkeypatch.setattr(bpm_estimate, "estimate", no)
    path = tmp_path / "t.mp3"
    path.write_bytes(b"x" * 10)
    notes = []
    xml = collection_xml.track_xml(
        7, str(path), _tags(title="T & U"), None, notes, tempo=(128.0, 0.5), key="F#m",
        marks=[(8.703125, collection_xml.MEMORY_CUE), (15.5, 0)])
    assert notes == []
    assert xml.startswith('    <TRACK TrackID="7" Name="T &amp; U" ')
    assert 'AverageBpm="128.00"' in xml and 'Tonality="F#m"' in xml
    assert xml.endswith(
        '>\n      <TEMPO Inizio="0.500" Bpm="128.00" Metro="4/4" Battito="1"/>\n'
        '      <POSITION_MARK Name="" Type="0" Start="8.703" Num="-1"/>\n'
        '      <POSITION_MARK Name="" Type="0" Start="15.500" Num="0"/>\n'
        '    </TRACK>\n')


def test_track_xml_without_a_grid_or_cues_is_one_empty_element(tmp_path, monkeypatch):
    monkeypatch.setattr(bpm_estimate, "available", lambda path=None: False)
    path = tmp_path / "t.wav"
    path.write_bytes(b"x")
    notes = []
    xml = collection_xml.track_xml(1, str(path), _tags(), None, notes)
    assert xml.endswith('Tonality=""/>\n')
    assert notes and "no beat grid" in notes[0]


def test_cues_without_a_grid_still_make_a_track_with_children(tmp_path, monkeypatch):
    monkeypatch.setattr(bpm_estimate, "available", lambda path=None: False)
    path = tmp_path / "t.wav"
    path.write_bytes(b"x")
    xml = collection_xml.track_xml(1, str(path), _tags(), None, [], marks=[(1.0, 2)])
    assert "<TEMPO" not in xml
    assert '<POSITION_MARK Name="" Type="0" Start="1.000" Num="2"/>' in xml
    assert xml.endswith("    </TRACK>\n")


def test_document_wraps_the_tracks_in_one_playlist():
    doc = collection_xml.document(["    <TRACK TrackID=\"1\"/>\n", "    <TRACK TrackID=\"2\"/>\n"],
                                  "A & B", product="x.py")
    assert '<PRODUCT Name="cdj-nxs2-re x.py"' in doc
    assert '<COLLECTION Entries="2">' in doc
    assert '<NODE Name="A &amp; B" Type="1" KeyType="0" Entries="2">' in doc
    assert doc.index('<TRACK Key="1"/>') < doc.index('<TRACK Key="2"/>')
    assert collection_xml.document([], "x").count("<TRACK") == 0

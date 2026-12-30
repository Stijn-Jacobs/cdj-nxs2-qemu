# SPDX-License-Identifier: GPL-2.0-or-later
"""read_fields.py on drawn films of each player whose screen.json maps its
fields: a track with everything, one that lacks each thing, and the moments
of a load that must not read as a fault of the stick."""
import json
import sys

import pytest

from scripts.run import read_fields
from launcher import screen

Image = pytest.importorskip("PIL.Image")

MAPPED = sorted(screen.players("fields"))
WITH_DETAIL = [m for m in MAPPED if "detail" in screen.load(m)["fields"]]
WITHOUT_DETAIL = [m for m in MAPPED if "detail" not in screen.load(m)["fields"]]
BLUE = (40, 90, 230)


def ground(ink):
    """What a field's text stands on: nothing, a dark blue bar under white
    text, or a bright row under dark or green text."""
    if not ink:
        return (0, 0, 0)
    return (16, 48, 130) if min(ink[0]) > 150 else (235, 235, 235)


def frame(model, n, title="ab", key="ab", bpm="ab", detail=1.0, overview=1.0, wave=BLUE, clock=True, row=0):
    """The player's n-th film frame. Text is a bar a letter, a wave is drawn
    over that share of its region."""
    view = screen.load(model)
    img = Image.new("RGB", tuple(view["size"]))
    x0, y0, _, _ = view["remain"]
    img.paste((255, 255, 255), (x0, y0, x0 + 10 + (n if clock else 0), y0 + 20))
    for f, box in view["fields"].items():
        x0, y0, x1, y1 = box
        if f in ("detail", "overview"):
            share = {"detail": detail, "overview": overview}[f]
            img.paste(wave, (x0, y1 - 6, x0 + round((x1 - x0) * share), y1 - 2))
            continue
        ink = view.get("ink", {}).get(f)
        img.paste(ground(ink), box)
        colour = tuple((a + b) // 2 for a, b in zip(*ink)) if ink else (255, 255, 255)
        for i, c in enumerate({"title": title, "key": key, "bpm": bpm}[f]):
            h = 4 + ord(c) % 7
            img.paste(colour, (x0 + 2 + 6 * i, y0 + 1 + row, x0 + 5 + 6 * i, y0 + 1 + row + h))
    return img


@pytest.fixture
def read(tmp_path, monkeypatch, capsys):
    def run(model, images):
        paths = []
        for i, img in enumerate(images):
            paths.append(str(tmp_path / ("f%04d.png" % i)))
            img.save(paths[-1])
        monkeypatch.setattr(sys, "argv", ["read_fields.py", "--model", model] + paths)
        read_fields.main()
        return json.loads(capsys.readouterr().out)
    return run


def film(model, n=8, **what):
    return [frame(model, i, **what) for i in range(n)]


@pytest.mark.parametrize("model", MAPPED)
def test_the_map_is_whole(model):
    view = screen.load(model)
    w, h = view["size"]
    for x0, y0, x1, y1 in view["fields"].values():
        assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h
    text = {f for f in read_fields.TEXT_FIELDS if f in view["fields"]}
    assert set(view.get("ink", {})) <= text
    # a text field is read, or the report can say why not
    assert text ^ set(view.get("unread", {})) == set(read_fields.TEXT_FIELDS)
    assert "overview" in view["fields"] or view.get("text")


@pytest.mark.parametrize("model", MAPPED)
def test_everything_there(read, model):
    out = read(model, film(model))
    fields = screen.load(model)["fields"]
    assert {f for f in fields if f in out} == {f for f in fields if f in read_fields.TEXT_FIELDS}
    for f in read_fields.TEXT_FIELDS:
        if f in fields:
            assert out[f]["shown"] and out[f]["first_frame"] == 0 and out[f]["sig"]
    for f in read_fields.WAVE_FIELDS:
        assert out.get("wave_" + f) == ("blue" if f in fields else None)
    assert not out.get("wave_overview_fills_while_playing")


@pytest.mark.parametrize("model", MAPPED)
@pytest.mark.parametrize("lacks", read_fields.TEXT_FIELDS)
def test_a_field_the_stick_lacks_is_not_shown(read, model, lacks):
    if lacks not in screen.load(model)["fields"]:
        pytest.skip("not read on this player")
    out = read(model, film(model, **{lacks: ""}))
    assert out[lacks]["shown"] is False and out[lacks]["first_frame"] is None
    assert all(out[f]["shown"] for f in read_fields.TEXT_FIELDS if f in out and f != lacks)


@pytest.mark.parametrize("model", [m for m in MAPPED if "overview" in screen.load(m)["fields"]])
def test_no_analysis(read, model):
    # the deck draws the overview itself, up to the playhead
    out = read(model, [frame(model, i, detail=0.01, overview=0.02 * i, bpm="") for i in range(10)])
    assert out["wave_overview"] == "none" and out.get("wave_detail") in (None, "none")
    assert out["wave_overview_fills_while_playing"]


def test_colour():
    img = frame("cdj2000nxs2", 0, wave=(230, 90, 40))
    box = screen.load("cdj2000nxs2")["fields"]["overview"]
    assert read_fields.classify(img, box)[0] == "colour"


@pytest.mark.parametrize("model", WITH_DETAIL)
def test_bpm_that_comes_with_the_zoomed_waveform_was_there_at_load(read, model):
    waits = film(model, 5, bpm="", detail=0)
    out = read(model, waits + [frame(model, 5 + i) for i in range(4)])
    assert out["bpm"]["first_frame"] == 0
    # ... and one that comes after it was not
    out = read(model, film(model, 5, bpm="") + [frame(model, 5 + i) for i in range(4)])
    assert out["bpm"]["first_frame"] == 5


@pytest.mark.parametrize("model", [m for m in WITHOUT_DETAIL if "bpm" in screen.load(m)["fields"]])
def test_late_bpm_without_a_zoomed_waveform(read, model):
    out = read(model, film(model, 2, bpm="") + [frame(model, 2 + i) for i in range(4)])
    assert out["bpm"]["first_frame"] == 2


def test_bpm_that_comes_with_the_clock_was_there_at_load(read):
    blank = frame("cdj2000", 0, bpm="")
    blank.paste((0, 0, 0), tuple(screen.load("cdj2000")["remain"]))
    out = read("cdj2000", [blank] + [frame("cdj2000", 1 + i) for i in range(4)])
    assert out["bpm"]["first_frame"] == 0


def test_the_darkest_blue_is_a_waveform():
    assert read_fields.classify(frame("xdj700", 0, wave=(0, 24, 98)),
                                screen.load("xdj700")["fields"]["overview"])[0] == "blue"
    # an unlit glass is not one
    img = Image.new("RGB", (1280, 480), (35, 66, 81))
    assert read_fields.classify(img, screen.load("cdj850")["fields"]["overview"])[0] == "none"


def test_a_scrolling_title_is_shown_but_has_no_signature(read):
    out = read("cdj350", [frame("cdj350", i, title="abcdef"[i % 6:] + "abcdef"[:i % 6]) for i in range(8)])
    assert out["title"]["shown"] and out["title"]["sig"] is None
    assert out["bpm"]["sig"]


def test_the_same_title_on_another_row_of_the_list_is_the_same(read):
    first, third = (read("cdj2000", film("cdj2000", row=r))["title"]["sig"] for r in (0, 38))
    assert first == third != read("cdj2000", film("cdj2000", title="ac"))["title"]["sig"]


def test_a_film_that_ends_before_the_track_plays_reads_nothing(read):
    out = read("cdj2000nxs", film("cdj2000nxs", clock=False, bpm="", detail=0))
    assert out["regions"] is None and "not playing" in out["note"]


def test_a_player_without_a_map(read):
    assert read("xdjxz", [Image.new("RGB", (8, 8))])["regions"] is None

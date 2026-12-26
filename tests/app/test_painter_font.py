"""The panel's print: a font that opens but cannot draw at a size is passed over (macOS's Helvetica below 8 px)."""
import pytest

pytest.importorskip("PIL")
from PIL import ImageFont

from app import painter


@pytest.fixture(autouse=True)
def fresh():
    painter.font.cache_clear()
    yield
    painter.font.cache_clear()


@pytest.mark.parametrize("bold", [False, True])
@pytest.mark.parametrize("px", [4, 5, 6, 7, 8, 12])
def test_the_print_draws_at_every_size(px, bold):
    for ch in "0AZaz9-+/%":
        painter.font(px, bold).getmask(ch)


def test_a_font_that_cannot_draw_gives_way_to_the_next(monkeypatch):
    real = ImageFont.truetype
    heros = painter._HEROS_FILES[False][0][0]

    class Broken:
        def getmask(self, text):
            raise OSError("division by zero")

    monkeypatch.setitem(painter._FONT_FILES, False, [("broken.ttf", None), (heros, None)])
    monkeypatch.setattr(ImageFont, "truetype", lambda name, *a, **k: Broken() if name == "broken.ttf" else real(name, *a, **k))
    assert painter.font(6).path == heros

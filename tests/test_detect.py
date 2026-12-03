import numpy as np
import pytest

from tcgscanner import ocr
from tcgscanner.detect import find_cards
from tcgscanner.games import GAMES
from tcgscanner.pipeline import identify
from tests.synthetic import fake_scan

YGO = GAMES["yugioh"]

LAYOUT = [
    ("LOB-DE001", (40, 55), 0),
    ("SDK-G004", (110, 55), 3),
    ("MP19-EN123", (180, 60), -4),
    ("RA01-DE042", (50, 160), 180),  # upside down
    ("DUNE-FR007", (150, 160), 90),  # sideways
]


@pytest.mark.parametrize("background", [(15, 15, 15), (245, 245, 245)])
def test_finds_every_card(background):
    scan = fake_scan(LAYOUT, background=background)
    result = find_cards(scan, YGO.aspect)
    assert len(result.cards) == len(LAYOUT)
    for card in result.cards:
        h, w = card.image.shape[:2]
        assert h > w
        assert h / w == pytest.approx(YGO.aspect, rel=0.01)
        # 59 mm at 300 dpi is ~697 px; allow a few percent for anti-aliasing.
        assert w == pytest.approx(697, rel=0.04)


def test_reading_order():
    scan = fake_scan(LAYOUT)
    centers = [c.corners.mean(axis=0) for c in find_cards(scan, YGO.aspect).cards]
    xs = [c[0] for c in centers]
    assert xs[0] < xs[1] < xs[2] and xs[3] < xs[4]
    assert max(c[1] for c in centers[:3]) < min(c[1] for c in centers[3:])


def test_empty_scan():
    scan = np.full((1000, 800, 3), 20, np.uint8)
    assert find_cards(scan, YGO.aspect).cards == []


@pytest.mark.skipif(not ocr.available(), reason="tesseract not installed")
def test_reads_set_codes_in_any_orientation(monkeypatch):
    monkeypatch.setattr(YGO, "lookup", lambda code: None)
    scan = fake_scan(LAYOUT)
    cards = find_cards(scan, YGO.aspect).cards
    codes = [identify(YGO, card.image, i).code for i, card in enumerate(cards)]
    assert codes == [code for code, _, _ in LAYOUT]

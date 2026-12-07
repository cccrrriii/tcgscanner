from pathlib import Path

import cv2
import numpy as np
import pytest

from tcgscanner import ocr
from tcgscanner.detect import find_cards
from tcgscanner.games import GAMES
from tcgscanner.games.yugioh import prefix_variants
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


SEVEN = [
    ("A-1", (45, 55), 2), ("A-2", (150, 57), -28),
    ("A-3", (40, 152), 0), ("A-4", (125, 150), 35),
    ("A-5", (35, 246), 0), ("A-6", (107, 248), 1), ("A-7", (180, 246), -1),
]


def test_uneven_background_and_dark_cards():
    # Lid open: the background gets lighter towards the bottom and reaches the
    # brightness of the dark (Xyz-like) card frames.
    scan = fake_scan(SEVEN, background=(30, 20, 30), gradient=70, frame=(60, 70, 55))
    assert len(find_cards(scan, YGO.aspect).cards) == 7


def test_close_cards_with_shadows_on_white():
    # Lid closed: white background, shadows, cards only ~2 mm apart and one
    # card almost touching the edge of the scan.
    close = [
        ("B-1", (31, 46), 1), ("B-2", (93, 45), -1), ("B-3", (155, 46), 0),
        ("B-4", (32, 135), -2), ("B-5", (95, 136), 0),
    ]
    scan = fake_scan(close, background=(232, 232, 232), frame=(70, 75, 60), shadow=4)
    assert len(find_cards(scan, YGO.aspect).cards) == 5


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
    monkeypatch.setattr(YGO, "identify_by_name", lambda card, hints: None)
    scan = fake_scan(LAYOUT)
    cards = find_cards(scan, YGO.aspect).cards
    codes = [identify(YGO, card.image, i).code for i, card in enumerate(cards)]
    for read, (expected, _, _) in zip(codes, LAYOUT, strict=True):
        # O and 0 look alike; the database lookup tries both spellings.
        prefix, rest = read.split("-", 1)
        assert expected in [f"{p}-{rest}" for p in prefix_variants(prefix)]


def test_reads_set_code_on_foil_frame():
    """The holo texture of a foil frame must not hide the set code.

    tests/data/foil_code.png is the set code area of a real 600 dpi scan; it is
    put back at its place on an otherwise empty card.
    """
    crop = cv2.imread(str(Path(__file__).parent / "data" / "foil_code.png"))
    card = np.full((2054, 1409, 3), 128, np.uint8)
    y0, x0 = int(0.69 * 2054) + 20, int(0.45 * 1409) + 150
    card[y0:y0 + crop.shape[0], x0:x0 + crop.shape[1]] = crop
    assert GAMES["yugioh"].read_codes(card)[:1] == ["AMDE-DE022"]


def test_refine_corners_finds_the_real_edges():
    """A coarse box that is a few pixels off (and slightly turned) is pulled
    onto the card's real edges."""
    from tcgscanner.detect import refine_corners
    from tests.synthetic import fake_card

    card = fake_card("LOB-DE001", dpi=300)
    h, w = card.shape[:2]
    canvas = np.full((h + 200, w + 200, 3), 240, np.uint8)
    canvas[100:100 + h, 100:100 + w] = card
    truth = np.array([[100, 100], [99 + w, 100], [99 + w, 99 + h], [100, 99 + h]], np.float32)
    coarse = truth + np.array([[-7, -9], [-5, -6], [-3, 4], [-6, 3]], np.float32)
    refined = refine_corners(canvas, coarse, 86 / 59)
    assert np.abs(refined - truth).max() < 1.5


def test_cards_touching_in_a_column():
    # Cards laid edge to edge: the mask sees one long blob, which eroding
    # cannot part. The second column is shifted a little, as by hand.
    touching = [
        ("C-1", (40, 50), 0), ("C-2", (41, 136), 0),
        ("C-3", (110, 52), 1), ("C-4", (112, 138), 1),
    ]
    scan = fake_scan(touching, background=(240, 240, 240), frame=(60, 140, 110))
    cards = find_cards(scan, YGO.aspect).cards
    assert len(cards) == 4
    for card in cards:
        h, w = card.image.shape[:2]
        assert w == pytest.approx(697, rel=0.04)
        assert h / w == pytest.approx(YGO.aspect, rel=0.02)


def test_warns_about_a_card_past_the_edge_of_the_scan():
    scan = fake_scan(LAYOUT)
    assert not any("outside" in w for w in find_cards(scan, YGO.aspect).warnings)
    # The third card (MP19, right edge at ~212 mm) loses 3 mm on the right.
    cut = scan[:, :round(209 / 25.4 * 300)]
    result = find_cards(cut, YGO.aspect)
    assert len(result.cards) == len(LAYOUT)
    assert any(w.startswith("Card 3 lies partly outside") for w in result.warnings)

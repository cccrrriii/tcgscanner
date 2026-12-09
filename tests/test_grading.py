import cv2
import numpy as np

from tcgscanner import grading
from tcgscanner.games import GAMES

GAME = GAMES["yugioh"]
MM = 20  # px per mm of the synthetic cards


def card(left=2.0, right=2.0, top=2.0, bottom=2.0) -> np.ndarray:
    """A card with a dark grey border of the given widths (mm) around a pink frame."""
    w, h = (round(v * MM) for v in GAME.card_size_mm)
    image = np.full((h, w, 3), (70, 70, 75), np.uint8)
    image[round(top * MM):h - round(bottom * MM), round(left * MM):w - round(right * MM)] = \
        (150, 90, 200)
    rng = np.random.default_rng(1)
    return np.clip(image + rng.normal(0, 3, image.shape), 0, 255).astype(np.uint8)


def white(image, x_mm, y_mm, size_mm):
    x, y, s = (round(v * MM) for v in (x_mm, y_mm, size_mm))
    image[y:y + s, x:x + s] = (235, 235, 230)


def test_clean_card_is_near_mint():
    result = grading.assess(card(), GAME)
    assert result.condition == "Near Mint"
    assert result.front.spots == [] and result.front.unclear == []
    assert "Front: no white wear found" in result.findings()


def test_white_corners_make_it_worse():
    image = card()
    w, h = image.shape[1], image.shape[0]
    white(image, 0.8, 0.3, 0.6)  # a small patch at the top left
    light = grading.assess(image, GAME)
    assert light.condition in ("Excellent", "Good")
    assert light.front.corners[0] > 0 and sum(light.front.corners[1:]) == 0
    for x, y in ((w / MM - 1.6, 0.2), (0.2, h / MM - 1.6), (w / MM - 1.6, h / MM - 1.6)):
        white(image, x, y, 1.4)
    worn = grading.assess(image, GAME)
    assert worn.score > light.score
    order = [name for _, name in grading.LIMITS] + [grading.WORST]
    assert order.index(worn.condition) > order.index(light.condition)
    assert any("all 4 corners" in line for line in worn.findings())


def test_a_worn_back_counts():
    back = card()
    white(back, 20, 0.3, 0.7)
    white(back, 35, 0.3, 0.7)
    result = grading.assess(card(), GAME, back)
    assert result.front.score == 0 and result.back.edges[2] > 0
    assert result.condition != "Near Mint"


def test_scanner_background_along_an_edge_is_not_wear():
    image = card()
    image[:, -round(0.6 * MM):] = (235, 235, 235)  # cut out a little too wide
    result = grading.assess(image, GAME)
    assert result.condition == "Near Mint"
    assert result.front.unclear == ["right"]


def test_centring():
    assert grading.centring(card(), GAME) == (50, 50)
    left, top = grading.centring(card(left=1.5, right=2.5, top=2.4, bottom=1.6), GAME)
    assert abs(left - 37.5) <= 1 and abs(top - 60) <= 1
    # No border where one should be: not measured.
    assert grading.centring(card(left=0.3), GAME) is None


def test_marked_circles_the_wear():
    image = card()
    white(image, 0.8, 0.3, 0.6)
    side = grading.assess(image, GAME).front
    marked = grading.marked(image, side)
    assert marked.shape == image.shape and (marked != image).any()

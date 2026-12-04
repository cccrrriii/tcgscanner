import numpy as np

from tcgscanner.enhance import LEVELS, enhance
from tests.synthetic import fake_card


def _saturation(image):
    import cv2

    return cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[:, :, 1].mean()


def test_off_returns_same_picture():
    card = fake_card("LOB-DE001")
    assert np.array_equal(enhance(card, 0.0), card)


def test_more_colour_and_contrast():
    # A washed out card, like a flatbed scan.
    card = (fake_card("LOB-DE001").astype(np.float32) * 0.7 + 50).astype(np.uint8)
    for _label, strength in LEVELS[1:]:
        out = enhance(card, strength)
        assert out.shape == card.shape and out.dtype == np.uint8
        assert _saturation(out) > _saturation(card)
        assert out.std() > card.std()

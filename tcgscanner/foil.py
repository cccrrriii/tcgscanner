"""Where a card shines: masks for the foil effect of the lifted card in the binder.

A game says where its rarities are foil (`CardGame.foil`); this turns that into
a mask for one card image. Foil lettering is found by its difference from the
frame colour: on a scan, silver letters often come out dark, because the foil
reflects the scanner light away from the sensor.
"""

from __future__ import annotations

import cv2
import numpy as np

from .games.base import Foil
from .ocr import letters_mask

MASK_HEIGHT = 600
def mask(image: np.ndarray, areas: list[Foil]) -> np.ndarray | None:
    """An 8-bit mask, 255 where the card in `image` (BGR or BGRA) is foil."""
    if not areas:
        return None
    full = image
    h, w = image.shape[:2]
    if h > MASK_HEIGHT:
        image = cv2.resize(image, (round(w * MASK_HEIGHT / h), MASK_HEIGHT),
                           interpolation=cv2.INTER_AREA)
        h, w = image.shape[:2]
    colour = image[..., :3]
    result = np.zeros((h, w), np.uint8)
    for area in areas:
        x0, y0, x1, y1 = (round(area.box[0] * w), round(area.box[1] * h),
                          round(area.box[2] * w), round(area.box[3] * h))
        part = np.zeros_like(result)
        if area.letters:
            # Letter strokes are thin: find them at full size, then scale down.
            fh, fw = full.shape[:2]
            fx0, fy0, fx1, fy1 = (round(area.box[0] * fw), round(area.box[1] * fh),
                                  round(area.box[2] * fw), round(area.box[3] * fh))
            letters = letters_mask(full[fy0:fy1, fx0:fx1, :3])
            part[y0:y1, x0:x1] = cv2.resize(letters, (x1 - x0, y1 - y0),
                                            interpolation=cv2.INTER_AREA)
        else:
            part[y0:y1, x0:x1] = 255
        if area.outside:
            part = 255 - part
        result = np.maximum(result, part)
    if image.shape[2] == 4:  # rounded corners
        result = np.minimum(result, image[..., 3])
    return cv2.GaussianBlur(result, (3, 3), 0)

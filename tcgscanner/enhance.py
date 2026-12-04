"""Optional colour enhancement for cut-out cards.

A flatbed scanner lights the card evenly and straight on, so scans look flat
and slightly washed out next to a photo. This brings back contrast and colour
without inventing anything: levels, a little local contrast, saturation and
sharpening. Foil shine needs light from the side and cannot be restored.
"""

from __future__ import annotations

import cv2
import numpy as np

# Choices shown in the window: (label, strength).
LEVELS = [("Off", 0.0), ("Light", 0.6), ("Strong", 1.0)]


def enhance(image: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Return an enhanced copy of a BGR card image. `strength` 0..1.5."""
    if strength <= 0:
        return image.copy()
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    lightness, a, b = cv2.split(lab)

    # Levels: stretch lightness between its 0.5 % and 99.5 % percentiles.
    # Plain floats: NumPy 2 would turn the float32 channels into float64.
    low, high = (float(v) for v in np.percentile(lightness, (0.5, 99.5)))
    if high - low > 20:
        stretched = (lightness - low) * (255.0 / (high - low))
        lightness = lightness + strength * (stretched - lightness)

    # Local contrast: brings out the structure of holo and foil patterns.
    l8 = np.clip(lightness, 0, 255).astype(np.uint8)
    tiles = max(2, round(image.shape[1] / 180))
    clahe = cv2.createCLAHE(clipLimit=1.0 + 0.8 * strength, tileGridSize=(tiles, tiles))
    lightness = lightness + 0.5 * strength * (clahe.apply(l8).astype(np.float32) - lightness)

    # Saturation: scale the colour axes around neutral grey.
    factor = 1.0 + 0.25 * strength
    a = 128 + (a - 128) * factor
    b = 128 + (b - 128) * factor

    channels = [np.clip(c, 0, 255).astype(np.uint8) for c in (lightness, a, b)]
    out = cv2.cvtColor(cv2.merge(channels), cv2.COLOR_LAB2BGR)

    # Unsharp mask, scaled to the resolution (cards are ~700 px wide at 300 dpi).
    sigma = max(0.6, image.shape[1] / 1400)
    blurred = cv2.GaussianBlur(out, (0, 0), sigma)
    return cv2.addWeighted(out, 1 + 0.6 * strength, blurred, -0.6 * strength, 0)

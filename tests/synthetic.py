"""Generate fake scans for tests (no real card artwork involved)."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]


def _font(size: int):
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def fake_card(code: str, dpi: int = 300, frame=(40, 120, 200)) -> np.ndarray:
    """A 59 x 86 mm card with a coloured frame, an 'artwork' and a set code."""
    w, h = round(59 / 25.4 * dpi), round(86 / 25.4 * dpi)
    img = Image.new("RGB", (w, h), frame)
    draw = ImageDraw.Draw(img)
    mm = dpi / 25.4
    draw.rectangle([3 * mm, 3 * mm, w - 3 * mm, 10 * mm], fill=(235, 225, 200))
    draw.text((5 * mm, 4.2 * mm), "Test Dragon", fill=(0, 0, 0), font=_font(int(4 * mm)))
    draw.rectangle([7 * mm, 15 * mm, w - 7 * mm, 60 * mm], fill=(90, 30, 120))
    draw.ellipse([15 * mm, 22 * mm, w - 15 * mm, 52 * mm], fill=(250, 200, 40))
    draw.rectangle([4 * mm, 66 * mm, w - 4 * mm, h - 4 * mm], fill=(235, 225, 200))
    font = _font(int(1.9 * mm))
    tw = draw.textlength(code, font=font)
    draw.text((w - 7 * mm - tw, 61.5 * mm), code, fill=(0, 0, 0), font=font)
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def place(canvas: np.ndarray, card: np.ndarray, center, angle: float, shadow: int = 0) -> None:
    """Paste `card` rotated by `angle` degrees with its centre at `center`.

    `shadow` draws a grey shadow of that many pixels below and right of the card,
    like a flatbed scanner with the lid closed.
    """
    h, w = card.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    matrix[0, 2] += nw / 2 - w / 2
    matrix[1, 2] += nh / 2 - h / 2
    rotated = cv2.warpAffine(card, matrix, (nw, nh))
    mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), matrix, (nw, nh))
    x0, y0 = int(center[0] - nw / 2), int(center[1] - nh / 2)
    if shadow:
        shade = canvas[y0 + shadow:y0 + nh + shadow, x0 + shadow:x0 + nw + shadow]
        m = mask[:shade.shape[0], :shade.shape[1]] > 127
        shade[m] = (shade[m] * 0.55).astype(np.uint8)
    region = canvas[y0:y0 + nh, x0:x0 + nw]
    region[mask > 127] = rotated[mask > 127]


def fake_scan(cards, background=(18, 18, 18), dpi: int = 300, noise: bool = True,
              gradient: float = 0.0, frame=(40, 120, 200), shadow: int = 0):
    """`cards`: list of (code, (cx_mm, cy_mm), angle). Returns an A4 BGR image.

    `gradient` brightens the background towards the bottom right, like room
    light falling onto the glass when the lid is open.
    """
    w, h = round(216 / 25.4 * dpi), round(297 / 25.4 * dpi)
    ramp = (np.linspace(0, 1, h)[:, None] * 0.7 + np.linspace(0, 1, w)[None, :] * 0.3)
    canvas = (np.array(background, np.float32) + gradient * ramp[:, :, None])
    canvas = canvas.clip(0, 255).astype(np.uint8)
    mm = dpi / 25.4
    for code, (cx, cy), angle in cards:
        place(canvas, fake_card(code, dpi, frame=frame), (cx * mm, cy * mm), angle, shadow)
    if noise:
        rng = np.random.default_rng(1)
        canvas = np.clip(canvas + rng.normal(0, 4, canvas.shape), 0, 255).astype(np.uint8)
    return canvas

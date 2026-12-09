"""Minimal Tesseract wrapper (calls the `tesseract` binary)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess

import cv2
import numpy as np

TESSERACT = shutil.which("tesseract")
logger = logging.getLogger(__name__)


def available() -> bool:
    return TESSERACT is not None


# One thread per Tesseract run: these images are small, and several runs at
# once (the app reads cards in threads) with OpenMP threads each slow down to
# a crawl as the threads wait on each other.
ENVIRONMENT = {**os.environ, "OMP_THREAD_LIMIT": "1"}


def _prepare(image: np.ndarray, target_height: int, text: str) -> np.ndarray:
    """Binarise `image` to black text on white.

    text="dark" or "light" isolates thin strokes darker / lighter than their
    surroundings (works on coloured card frames); text="ink" keeps what is
    near black (bold print on a textured colour); text="any" uses a plain
    Otsu threshold.
    """
    if text == "ink":
        # Brightest channel: coloured backgrounds are bright in one, black ink in none.
        value = (image.max(axis=2) if image.ndim == 3 else image).astype(np.float32)
        low, middle = np.percentile(value, 5), np.median(value)
        binary = np.where(value < low + 0.4 * (middle - low), 0, 255).astype(np.uint8)
        scale = max(1.0, target_height / max(1, binary.shape[0]))
        if scale > 1.0:
            binary = cv2.resize(binary, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            binary = np.where(binary < 128, 0, 255).astype(np.uint8)
        # Specks of dark texture (grain, foil) confuse Tesseract: keep only
        # blobs the size of a stroke or more.
        count, labels, stats, _ = cv2.connectedComponentsWithStats(255 - binary, connectivity=8)
        smallest = (binary.shape[0] * 0.08) ** 2
        keep = np.zeros(count, bool)
        keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= smallest
        binary = np.where(keep[labels], 0, 255).astype(np.uint8)
        return cv2.copyMakeBorder(binary, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    scale = max(1.0, target_height / max(1, gray.shape[0]))
    if scale > 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if text in ("dark", "light"):
        size = max(9, int(gray.shape[0] * 0.3)) | 1
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
        op = cv2.MORPH_BLACKHAT if text == "dark" else cv2.MORPH_TOPHAT
        gray = 255 - cv2.morphologyEx(gray, op, kernel)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Tesseract wants dark text on a light background.
    if np.mean(binary) < 127:
        binary = 255 - binary
    return cv2.copyMakeBorder(binary, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)


def find_text_lines(
    image: np.ndarray, text_height: float, text: str = "dark",
    thresholds: tuple[int, ...] = (30, 45, 60),
) -> list[tuple[int, int, int, int]]:
    """Find lines of small text (dark or light) and return their boxes, top to bottom.

    `text_height` is the expected height of capital letters in pixels. Long
    horizontal lines (card frames) and large shapes are ignored. Frames differ
    in colour and texture, so several contrast thresholds are tried and their
    results merged.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    h, w = gray.shape
    size = max(3, int(text_height * 1.3)) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
    op = cv2.MORPH_BLACKHAT if text == "dark" else cv2.MORPH_TOPHAT
    # Foil and holo frames have a fine texture that looks like ink to the
    # filter below; a median filter removes it but can also break thin
    # letters, so both versions are searched.
    smooth = cv2.medianBlur(gray, max(3, int(text_height * 0.17)) | 1)
    boxes: list[tuple[int, int, int, int]] = []
    for source in (gray, smooth):
        response = cv2.morphologyEx(source, op, kernel)
        otsu, _ = cv2.threshold(response, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        for threshold in sorted({max(int(otsu), thresholds[0]), *thresholds}, reverse=True):
            _, binary = cv2.threshold(response, threshold, 255, cv2.THRESH_BINARY)
            binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
            # Drop frame borders: long thin horizontal structures.
            long_line = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, w // 4), 1))
            binary = cv2.subtract(binary, cv2.morphologyEx(binary, cv2.MORPH_OPEN, long_line))
            # Join the letters of a line into one blob.
            gap = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(text_height * 0.9)), 1))
            joined = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, gap)
            count, _, stats, _ = cv2.connectedComponentsWithStats(joined)
            for x, y, bw, bh, _area in stats[1:count]:
                box = (int(x), int(y), int(x + bw), int(y + bh))
                if bh > 1.8 * text_height:
                    # Text touching a dark edge or arrow (Link monsters): look for
                    # bands of rows inside the blob that are dense like a line.
                    candidates = _bands(binary, box, text_height)
                else:
                    candidates = [box]
                for box in candidates:
                    bw, bh = box[2] - box[0], box[3] - box[1]
                    if (0.6 * text_height <= bh <= 1.8 * text_height and bw >= 2.5 * text_height
                            and not any(_overlap(box, other) > 0.7 for other in boxes)):
                        boxes.append(box)
    return sorted(_merge_lines(boxes, text_height), key=lambda b: b[1])


def _bands(binary: np.ndarray, box, text_height: float) -> list[tuple[int, int, int, int]]:
    """Lines of letters inside a larger blob: letter-sized parts grouped by height."""
    x0, y0, x1, y1 = box
    if y1 - y0 > 6 * text_height:
        return []  # artwork, not text with a stray edge
    count, _, stats, _ = cv2.connectedComponentsWithStats(binary[y0:y1, x0:x1])
    letters = sorted((y + h / 2, x, y, w, h) for x, y, w, h, _area in stats[1:count]
                     if 0.5 * text_height <= h <= 1.4 * text_height and w <= 2.5 * text_height)
    lines: list[list] = []
    for letter in letters:
        if lines and letter[0] - lines[-1][-1][0] < 0.35 * text_height:
            lines[-1].append(letter)
        else:
            lines.append([letter])
    bands = []
    for line in lines:
        if len(line) >= 4:
            bands.append((x0 + min(l[1] for l in line), y0 + min(l[2] for l in line),
                          x0 + max(l[1] + l[3] for l in line), y0 + max(l[2] + l[4] for l in line)))
    return bands


def _merge_lines(boxes, text_height: float):
    """Join boxes on the same line separated by a small gap (e.g. at a hyphen)."""
    boxes = sorted(boxes)
    merged: list[tuple[int, int, int, int]] = []
    for box in boxes:
        for i, other in enumerate(merged):
            overlap = min(box[3], other[3]) - max(box[1], other[1])
            gap = box[0] - other[2]
            if overlap > 0.5 * min(box[3] - box[1], other[3] - other[1]) and gap < 1.5 * text_height:
                merged[i] = (min(box[0], other[0]), min(box[1], other[1]),
                             max(box[2], other[2]), max(box[3], other[3]))
                break
        else:
            merged.append(box)
    return merged


def _overlap(a, b) -> float:
    """Intersection over union of two boxes."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


# Colour distance (Lab) from the frame that makes a letter: chosen per card
# (Otsu) within these limits, as foil letters stand out more on some frames.
LETTER_DISTANCE = (15, 45)


def letters_mask(strip: np.ndarray) -> np.ndarray:
    """Pixels of `strip` (BGR) that differ from its most common colour: the
    letters of a name, whatever their colour (black, white, gold or silver foil)."""
    blurred = cv2.GaussianBlur(strip, (5, 5), 0)
    lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB).astype(np.float32)
    frame = np.median(lab.reshape(-1, 3), axis=0)
    distance = np.clip(np.linalg.norm(lab - frame, axis=2), 0, 255).astype(np.uint8)
    otsu, _ = cv2.threshold(distance, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    low, high = LETTER_DISTANCE
    mask = (distance > min(high, max(low, otsu))).astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    # Keep the letters only: not slivers of the frame above and below the name
    # (flat, at the box's edge), nor long thin lines.
    height = mask.shape[0]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    keep = np.zeros(count, bool)
    for index in range(1, count):
        _, y, w, h, _ = stats[index]
        edge = (y == 0 or y + h >= height) and h < 0.35 * height
        line = h < 0.2 * height and w > 4 * h
        keep[index] = not edge and not line
    mask = np.where(keep[labels], 255, 0).astype(np.uint8)
    return cv2.dilate(mask, kernel)


def read_text(
    image: np.ndarray,
    psm: int = 7,
    whitelist: str | None = None,
    target_height: int = 80,
    lang: str = "eng",
    text: str = "any",
) -> str:
    """Run OCR on `image` and return the recognised text ('' on failure)."""
    if TESSERACT is None or image.size == 0:
        return ""
    ok, png = cv2.imencode(".png", _prepare(image, target_height, text))
    if not ok:
        return ""
    cmd = [TESSERACT, "stdin", "stdout", "--psm", str(psm), "-l", lang]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    try:
        proc = subprocess.run(cmd, input=png.tobytes(), capture_output=True, timeout=30,
                              env=ENVIRONMENT)
    except (OSError, subprocess.TimeoutExpired) as err:
        _report(f"could not run tesseract: {err}")
        return ""
    message = proc.stderr.decode("utf-8", "replace").strip()
    if proc.returncode != 0 and message:
        _report(message)
    return proc.stdout.decode("utf-8", "replace").strip()


_reported: set[str] = set()


def _report(message: str) -> None:
    """Log an OCR problem once."""
    if message not in _reported:
        _reported.add(message)
        logger.warning("OCR error: %s", message)


def version() -> str:
    if TESSERACT is None:
        return ""
    proc = subprocess.run([TESSERACT, "--version"], capture_output=True, text=True)
    return (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""

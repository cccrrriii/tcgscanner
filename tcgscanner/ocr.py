"""Minimal Tesseract wrapper (calls the `tesseract` binary)."""

from __future__ import annotations

import shutil
import subprocess
import sys

import cv2
import numpy as np

TESSERACT = shutil.which("tesseract")


def available() -> bool:
    return TESSERACT is not None


def _prepare(image: np.ndarray, target_height: int, text: str) -> np.ndarray:
    """Binarise `image` to black text on white.

    text="dark" or "light" isolates thin strokes darker / lighter than their
    surroundings (works on coloured card frames); text="any" uses a plain
    Otsu threshold.
    """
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
        proc = subprocess.run(cmd, input=png.tobytes(), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as err:
        _report(f"could not run tesseract: {err}")
        return ""
    if proc.returncode != 0:
        _report(proc.stderr.decode("utf-8", "replace").strip())
    return proc.stdout.decode("utf-8", "replace").strip()


_reported: set[str] = set()


def _report(message: str) -> None:
    """Print an OCR problem once to stderr (visible when started from a terminal)."""
    if message not in _reported:
        _reported.add(message)
        print(f"tcgscanner: OCR error: {message}", file=sys.stderr)


def version() -> str:
    if TESSERACT is None:
        return ""
    proc = subprocess.run([TESSERACT, "--version"], capture_output=True, text=True)
    return (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""

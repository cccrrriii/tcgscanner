"""Scan -> detect -> identify, independent of the user interface."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .detect import find_cards
from .enhance import enhance
from .games import CardGame, CardInfo

logger = logging.getLogger(__name__)


@dataclass
class CardResult:
    image: np.ndarray  # BGR, upright when the code could be read
    code: str | None = None
    info: CardInfo | None = None
    filename: str = ""
    message: str = ""
    game: CardGame | None = None
    _enhanced: dict = field(default_factory=dict, repr=False, compare=False)

    def enhanced(self, strength: float) -> np.ndarray:
        """The image with `enhance.enhance` applied; cached per strength."""
        if not strength:
            return self.image
        if strength not in self._enhanced:
            self._enhanced[strength] = enhance(self.image, strength)
        return self._enhanced[strength]

    def name_as(self, parts: list[str]) -> str:
        """Suggested file name from the given parts (see FILENAME_PARTS)."""
        if self.info and self.game:
            return self.game.filename(self.info, parts)
        return self.filename

    def rotate(self) -> None:
        self.image = cv2.rotate(self.image, cv2.ROTATE_180)
        self._enhanced.clear()


@dataclass
class ScanResult:
    cards: list[CardResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def identify(game: CardGame, image: np.ndarray, index: int) -> CardResult:
    result = CardResult(image=image, game=game)
    candidates: list[str] = []
    for candidate in (image, cv2.rotate(image, cv2.ROTATE_180)):
        candidates = game.read_codes(candidate)
        if candidates:
            result.image, result.code = candidate, candidates[0]
            break
    logger.debug("Card %d: OCR candidates %s", index, candidates)
    if not candidates:
        logger.info("Card %d: no set code read", index)
        result.filename = f"card-{index:02d}"
        result.message = "Set code not readable: enter the name yourself."
        return result
    try:
        # OCR can misread a character: the database decides between readings.
        for code in candidates[:3]:
            result.info = game.lookup(code)
            if result.info:
                result.code = code
                break
    except OSError as err:
        logger.warning("Card %d: card database not reachable: %s", index, err)
        result.message = f"Card database not reachable ({err})."
    logger.info("Card %d: code %s -> %s", index, result.code,
                result.info.name if result.info else "not found")
    if result.info:
        result.filename = game.filename(result.info)
        result.message = " · ".join(
            part for part in (result.info.set_name, result.info.rarity) if part
        )
    else:
        result.filename = result.code
        if not result.message:
            result.message = f"{result.code} not found in the card database: check the name."
    return result


def process(
    image: np.ndarray,
    game: CardGame,
    on_card: Callable[[int, int, CardResult], None] | None = None,
) -> ScanResult:
    start = time.monotonic()
    detection = find_cards(image, game.aspect)
    logger.info("%s: %d card(s) found in %d x %d px image (%.1f s)%s", game.display_name,
                len(detection.cards), image.shape[1], image.shape[0], time.monotonic() - start,
                "; " + " ".join(detection.warnings) if detection.warnings else "")
    scan = ScanResult(warnings=list(detection.warnings))
    total = len(detection.cards)
    for index, card in enumerate(detection.cards, start=1):
        result = identify(game, card.image, index)
        scan.cards.append(result)
        if on_card:
            on_card(index, total, result)
    return scan


def unique_path(folder: Path, stem: str, suffix: str = ".png") -> Path:
    path = folder / f"{stem}{suffix}"
    counter = 2
    while path.exists():
        path = folder / f"{stem}_{counter}{suffix}"
        counter += 1
    return path


RECENT_SCANS = 3


def recent_scans_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / "tcgscanner" / "recent-scans"


def keep_recent_scan(image: np.ndarray, stem: str) -> Path:
    """Store a raw scan in the cache and keep only the newest RECENT_SCANS.

    They are there for bug reports: a problem can only be fixed with the scan
    that caused it. JPEG at quality 95 keeps a 600 dpi scan at 5 to 15 MB, small
    enough to attach to a GitHub issue, and gives the same detection results.
    """
    folder = recent_scans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem, ".jpg")
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise OSError(f"Could not encode {path.name}")
    path.write_bytes(data.tobytes())
    old = sorted((f for f in folder.iterdir() if f.suffix in (".jpg", ".png")),
                 key=lambda f: (f.stat().st_mtime, f.name), reverse=True)
    for stale in old[RECENT_SCANS:]:
        stale.unlink(missing_ok=True)
    return path


def save_card(image: np.ndarray, folder: Path, stem: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem)
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"Could not encode {path.name}")
    path.write_bytes(data.tobytes())  # handles non-ASCII paths, unlike cv2.imwrite
    return path

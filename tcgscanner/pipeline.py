"""Scan -> detect -> identify, independent of the user interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .detect import find_cards
from .games import CardGame, CardInfo


@dataclass
class CardResult:
    image: np.ndarray  # BGR, upright when the code could be read
    code: str | None = None
    info: CardInfo | None = None
    filename: str = ""
    message: str = ""


@dataclass
class ScanResult:
    cards: list[CardResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def identify(game: CardGame, image: np.ndarray, index: int) -> CardResult:
    result = CardResult(image=image)
    candidates: list[str] = []
    for candidate in (image, cv2.rotate(image, cv2.ROTATE_180)):
        candidates = game.read_codes(candidate)
        if candidates:
            result.image, result.code = candidate, candidates[0]
            break
    if not candidates:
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
        result.message = f"Card database not reachable ({err})."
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
    detection = find_cards(image, game.aspect)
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


def save_card(image: np.ndarray, folder: Path, stem: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem)
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"Could not encode {path.name}")
    path.write_bytes(data.tobytes())  # handles non-ASCII paths, unlike cv2.imwrite
    return path

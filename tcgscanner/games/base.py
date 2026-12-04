"""Base class for card games.

Each supported game (Yu-Gi-Oh!, later Magic, Pokémon, ...) is a subclass of
`CardGame` and is registered in `tcgscanner.games.GAMES`.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np


@dataclass
class CardInfo:
    name: str
    code: str  # identifier as printed on the card, e.g. "LOB-DE001"
    set_name: str = ""
    rarity: str = ""
    language: str = ""
    english_name: str = ""
    # Every rarity this card was printed in under this code, most likely first.
    rarities: list[str] = field(default_factory=list)


# File name patterns the user can choose from: (id, label).
FILENAME_FORMATS = [
    ("code", "Set Number"),
    ("name", "Set Number + Name"),
    ("rarity", "Set Number + Name + Rarity"),
]


class CardGame(ABC):
    id: str
    display_name: str
    # Physical card size in millimetres, portrait (width, height).
    card_size_mm: tuple[float, float]
    # Rarities the user can pick from when the database is unsure.
    rarities: list[str] = []

    @property
    def aspect(self) -> float:
        w, h = self.card_size_mm
        return h / w

    @abstractmethod
    def read_codes(self, card: np.ndarray) -> list[str]:
        """Read the card's identifier (set code, collector number...) from its image.

        `card` is assumed upright. Returns candidate readings, most likely
        first; an empty list if nothing could be read.
        """

    @abstractmethod
    def lookup(self, code: str) -> CardInfo | None:
        """Find the card in an online database. None if unknown."""

    def filename(self, info: CardInfo, fmt: str = "name") -> str:
        """File name without extension; `fmt` is an id from FILENAME_FORMATS."""
        parts = [info.code]
        if fmt in ("name", "rarity"):
            parts.append(info.name)
        if fmt == "rarity" and info.rarity:
            parts.append(info.rarity)
        return sanitize_filename("_".join(part for part in parts if part))


_UNSAFE = re.compile(r"[^\w\-.]+", re.UNICODE)


def sanitize_filename(text: str) -> str:
    text = text.replace("/", "-").replace(" ", "-")
    text = _UNSAFE.sub("", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    return text[:180] or "card"

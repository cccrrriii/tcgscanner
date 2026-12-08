"""Base class for card games.

Each supported game (Yu-Gi-Oh!, later Magic, Pokémon, ...) is a subclass of
`CardGame` and is registered in `tcgscanner.games.GAMES`.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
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
    # The card's id in the game's database, for later queries (e.g. prices).
    card_id: str = ""


@dataclass(frozen=True)
class Foil:
    """Where a card is foil, as fractions of the card (x0, y0, x1, y1).

    `letters`: only the lettering in the box (a foil name).
    `outside`: everywhere except the box (a reverse holo).
    `sparkle`: glittering points as well as the rainbow (secret rares and up).
    `metal`: "gold" or "silver" lettering, drawn as polished metal instead of a
    rainbow (foil letters often scan dark: the foil reflects the light away).
    """

    box: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    letters: bool = False
    outside: bool = False
    sparkle: bool = False
    metal: str = ""


@dataclass
class SetCard:
    """One card of a set's list, for showing the cards a collection lacks."""

    number: str  # as printed, e.g. "041" or "TG05"
    code: str  # the full set code, e.g. "AMDE-DE041" or "OBF 094/197"
    name: str
    rarity: str = ""
    image: str = ""  # URL of a picture of the card, if there is one
    main: bool = True  # counts towards completing the set (not a secret rare)


SET_LIST_AGE = 7 * 24 * 3600  # new cards are added to a set's list for a while


def number_key(number: str) -> str:
    """"094" and "94" are the same card number."""
    number = number.strip().upper()
    return number.lstrip("0") or "0" if number.isdigit() else number


@dataclass
class Price:
    """A market price in euros."""

    value: float
    date: str  # ISO date the price is from
    source: str  # e.g. "Cardmarket via TCGdex"


# Market prices change daily; cards scanned on the same day share a lookup.
PRICE_AGE = 12 * 3600


# Parts a file name can be built from: (id, label). The user picks which ones
# and their order; the default is set number, then name.
FILENAME_PARTS = [("code", "Set Number"), ("name", "Name"), ("rarity", "Rarity")]
DEFAULT_FILENAME = ["code", "name"]


class CardGame(ABC):
    id: str
    display_name: str
    # Physical card size in millimetres, portrait (width, height).
    card_size_mm: tuple[float, float]
    # Radius of the card's rounded corners in millimetres, measured on real
    # scans and rounded up a little: a sliver less card looks better than a
    # speck of scanner lid in the corner.
    corner_radius_mm: float = 0.0
    # Width of the printed border around the card's frame in millimetres
    # (narrowest, widest when well printed), to measure centring; None: unknown.
    border_mm: tuple[float, float] | None = None
    # Rarities the user can pick from when the database is unsure.
    rarities: list[str] = []
    # Printings the scan cannot tell apart (e.g. holo), offered in the collection.
    variants: list[str] = []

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

    def identify_by_name(self, card: np.ndarray, hints: list[str]) -> CardInfo | None:
        """Fallback when the code could not be read or was not found: recognise
        the upright card by the name printed on it. `hints` are the codes read,
        possibly wrong, which can still tell the set or language. None if the
        game cannot do this or the name was not found."""
        return None

    def read_first_edition(self, card: np.ndarray) -> bool | None:
        """Whether the upright card is marked as 1st edition; None if the game
        has no such mark or it could not be read."""
        return None

    # Shown next to looked-up prices when they are not for the exact printing.
    price_note = ""

    def price(self, info: CardInfo, variant: str = "",
              max_age: float | None = PRICE_AGE) -> Price | None:
        """The card's current market price, or None if unknown. Raises OSError
        when the price source cannot be reached."""
        return None

    def market_url(self, info: CardInfo) -> str:
        """A web page where the card can be bought or sold."""
        return ""

    def number(self, code: str) -> str:
        """The card's number within its set, from its code ("" if unknown)."""
        return ""

    def picture_url(self, info: CardInfo) -> str:
        """An official picture of the card ("" if unknown; the set list's
        pictures are tried too). Raises OSError when the database is not
        reachable."""
        return ""

    def set_list(self, code: str, language: str, card_id: str = "", set_name: str = "",
                 max_age: float | None = SET_LIST_AGE) -> list[SetCard]:
        """Every card of the set that the card with `code` belongs to, in order
        (empty if unknown). `set_name` is the set as the collection names it,
        which can tell its language. Raises OSError when offline with nothing
        cached."""
        return []

    def foil(self, rarity: str, variant: str = "") -> list[Foil]:
        """The foil parts of a card with this rarity (none by default)."""
        return []

    def filename(self, info: CardInfo, parts=DEFAULT_FILENAME) -> str:
        """File name without extension, from the FILENAME_PARTS ids in `parts`."""
        values = {"code": info.code, "name": info.name, "rarity": info.rarity}
        text = "_".join(values[part] for part in parts if values.get(part))
        return sanitize_filename(text or info.code)


def normalize_name(name: str) -> str:
    """Lower case letters and digits only, accents dropped: as OCR reads a name."""
    text = unicodedata.normalize("NFKD", name.lower())
    return "".join(c for c in text if c.isalnum())


def name_similarity(read: str, name: str) -> float:
    a, b = normalize_name(read), normalize_name(name)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


_UNSAFE = re.compile(r"[^\w\-.]+", re.UNICODE)


def sanitize_filename(text: str) -> str:
    text = text.replace("/", "-").replace(" ", "-")
    text = _UNSAFE.sub("", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    return text[:180] or "card"

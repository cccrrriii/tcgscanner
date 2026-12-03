"""Yu-Gi-Oh! TCG support.

Cards are identified by the set code printed below the artwork (for example
"LOB-DE001"). Names, sets and rarities come from the YGOPRODeck API
(https://ygoprodeck.com/api-guide/).
"""

from __future__ import annotations

import re
from collections import Counter

import numpy as np

from .. import ocr
from . import http
from .base import CardGame, CardInfo

API = "https://db.ygoprodeck.com/api/v7"

# Regions (x0, y0, x1, y1, as fractions of the card) where the set code is printed.
CODE_REGIONS = [
    (0.50, 0.700, 0.97, 0.790),  # most cards: right, below the artwork
    (0.03, 0.700, 0.55, 0.790),  # left, below the artwork
    (0.03, 0.915, 0.60, 0.985),  # Pendulum monsters: bottom left
]
WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"

CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z0-9]{2,5})-([A-Z]{0,2})([0-9OILSB]{3,5})(?![0-9A-Z])")

# Printed language marker -> YGOPRODeck language parameter.
LANGUAGES = {
    "DE": "de", "G": "de",
    "FR": "fr", "F": "fr",
    "IT": "it", "I": "it",
    "PT": "pt", "P": "pt",
}
KNOWN_MARKERS = {"", "EN", "E", "DE", "G", "FR", "F", "IT", "I", "PT", "P", "SP", "S",
                 "JP", "JA", "J", "KR", "K", "AE", "A"}
_DIGIT_FIX = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"})


def parse_code(text: str) -> tuple[str, str, str] | None:
    """Find a set code in OCR output. Returns (prefix, language marker, number)."""
    cleaned = text.upper().replace("—", "-").replace("–", "-")
    cleaned = re.sub(r"\s*-\s*", "-", cleaned)
    for match in CODE_RE.finditer(cleaned):
        prefix, marker, number = match.groups()
        if marker not in KNOWN_MARKERS:
            continue
        if not any(c.isalpha() for c in prefix):
            continue
        number = number.translate(_DIGIT_FIX)
        if len(number) > 3:
            # OCR sometimes doubles a zero ("DEOO01"): card numbers have 3 digits.
            if not number[: len(number) - 3].strip("0") == "":
                continue
            number = number[-3:]
        return prefix, marker, number
    return None


def prefix_variants(prefix: str, limit: int = 8) -> list[str]:
    """Spellings of a set prefix that OCR may have confused (O/0/Q, I/1)."""
    options = {"O": "O0", "0": "0O", "Q": ("O", "0", ""), "I": "I1", "1": "1I"}
    variants = [""]
    for char in prefix:
        variants = [v + alt for v in variants for alt in options.get(char, char)][:64]
    valid = [v for v in dict.fromkeys(variants) if 2 <= len(v) <= 4]
    return valid[:limit] or [prefix]


def format_code(parts: tuple[str, str, str]) -> str:
    prefix, marker, number = parts
    return f"{prefix}-{marker}{number}"


class YuGiOh(CardGame):
    id = "yugioh"
    display_name = "Yu-Gi-Oh!"
    card_size_mm = (59.0, 86.0)

    def read_codes(self, card: np.ndarray) -> list[str]:
        h, w = card.shape[:2]
        votes: Counter[str] = Counter()
        for x0, y0, x1, y1 in CODE_REGIONS:
            crop = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            for text in ("dark", "light"):  # XYZ cards print the code in white
                for psm, height in ((11, 150), (7, 150), (11, 300), (7, 300)):
                    parts = parse_code(ocr.read_text(
                        crop, psm=psm, whitelist=WHITELIST, text=text,
                        target_height=max(height, crop.shape[0]),
                    ))
                    if parts:
                        votes[format_code(parts)] += 1
                    if votes and votes.most_common(1)[0][1] >= 3:
                        return [code for code, _ in votes.most_common()]
            if votes:
                break
        if not votes:
            # Last resort: search the whole lower half of the card.
            lower = card[int(0.5 * h):, :]
            parts = parse_code(ocr.read_text(lower, psm=11, target_height=lower.shape[0]))
            if parts:
                votes[format_code(parts)] += 1
        return [code for code, _ in votes.most_common()]

    def lookup(self, code: str) -> CardInfo | None:
        parts = parse_code(code)
        if not parts:
            return None
        _, marker, number = parts
        entry = None
        for prefix in prefix_variants(parts[0]):
            for english in (f"{prefix}-EN{number}", f"{prefix}-E{number}", f"{prefix}-{number}"):
                try:
                    entry = http.get_json(f"{API}/cardsetsinfo.php", {"setcode": english})
                    break
                except http.NotFound:
                    continue
            if entry:
                break
        if not entry or "name" not in entry:
            return None

        language = LANGUAGES.get(marker, "")
        name = entry["name"]
        if language:
            try:
                data = http.get_json(f"{API}/cardinfo.php",
                                     {"id": str(entry["id"]), "language": language})
                name = data["data"][0]["name"]
            except (http.NotFound, KeyError, IndexError):
                language = ""  # no translation known: keep the English name
        return CardInfo(
            name=name,
            code=format_code((prefix, marker, number)),
            set_name=entry.get("set_name", ""),
            rarity=entry.get("set_rarity", ""),
            language=language or "en",
            english_name=entry["name"],
        )

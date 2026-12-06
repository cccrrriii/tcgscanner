"""Yu-Gi-Oh! TCG support.

Cards are identified by the set code printed below the artwork (for example
"LOB-DE001"). Names, sets and rarities come from Yugipedia
(https://yugipedia.com), which lists every printing with its own number,
name and rarities in each language. The YGOPRODeck API
(https://ygoprodeck.com/api-guide/) is the fallback.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import urllib.parse
from collections import Counter

import cv2
import numpy as np

from .. import ocr
from . import http
from .base import PRICE_AGE, SET_LIST_AGE, CardGame, CardInfo, Foil, Price, SetCard

API = "https://db.ygoprodeck.com/api/v7"
logger = logging.getLogger(__name__)
WIKI = "https://yugipedia.com/api.php"
# Language -> Yugipedia property with the card's name in that language.
WIKI_NAMES = {"de": "German name", "fr": "French name", "it": "Italian name",
              "pt": "Portuguese name", "es": "Spanish name"}

# Regions (x0, y0, x1, y1, as fractions of the card) where the set code is printed.
CODE_REGIONS = [
    (0.45, 0.690, 0.98, 0.790),  # most cards: right, below the artwork
    (0.02, 0.690, 0.55, 0.790),  # left, below the artwork
    (0.02, 0.900, 0.60, 0.990),  # Pendulum monsters: bottom left
]
# Height of the set code's capital letters as a fraction of the card height.
CODE_TEXT_HEIGHT = 0.0135
# Width of a set code such as "AMDE-DE022" in letter heights.
CODE_WIDTH = 10
# Bottom left, below the text box: passcode, then "1st Edition" in the card's
# language ("1. Auflage", "1ère Édition", "1a Edizione", "1a Edición"...).
EDITION_REGION = (0.02, 0.940, 0.55, 0.990)
EDITION_RE = re.compile(r"AUFLAGE|EDITION|EDIZIONE|EDICI|EDIC|DITION|AUFL")
PASSCODE_RE = re.compile(r"\d{7,8}")
WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"

CODE_RE = re.compile(r"(?<![A-Z0-9])([A-Z0-9]{2,5})-([A-Z]{0,2})([0-9OILSB]{3,5})(?![0-9A-Z])")

# Printed language marker -> YGOPRODeck language parameter.
LANGUAGES = {
    "DE": "de", "G": "de",
    "FR": "fr", "F": "fr",
    "IT": "it", "I": "it",
    "PT": "pt", "P": "pt",
    "SP": "es", "S": "es",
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
    if not valid and len(prefix) == 5:
        # Set prefixes have at most 4 characters: OCR added one, usually a bit
        # of the frame pattern in front of the code.
        valid = prefix_variants(prefix[1:], limit) + prefix_variants(prefix[:-1], limit)
    return valid[:limit] or [prefix]


def format_code(parts: tuple[str, str, str]) -> str:
    prefix, marker, number = parts
    return f"{prefix}-{marker}{number}"


# Offered in the rarity menu after the rarities known for the card.
RARITIES = [
    "Common", "Rare", "Super Rare", "Ultra Rare", "Secret Rare", "Ultimate Rare",
    "Ghost Rare", "Gold Rare", "Collector's Rare", "Starlight Rare",
    "Quarter Century Secret Rare", "Platinum Secret Rare", "Prismatic Secret Rare",
]


# Foil parts by rarity (boxes measured on real cards)
NAME_BOX = (0.06, 0.045, 0.82, 0.102)
ART_BOX = (0.12, 0.18, 0.885, 0.706)
GOLD_NAME = Foil(NAME_BOX, letters=True, metal="gold")
SILVER_NAME = Foil(NAME_BOX, letters=True, metal="silver")
FOIL_ART = Foil(ART_BOX)
FOILS = {
    "Common": [],
    "Short Print": [],
    "Rare": [SILVER_NAME],
    "Super Rare": [FOIL_ART],
    "Ultra Rare": [GOLD_NAME, FOIL_ART],
    "Ultimate Rare": [GOLD_NAME, FOIL_ART],
    "Gold Rare": [GOLD_NAME, FOIL_ART],
    "Ghost Rare": [SILVER_NAME, FOIL_ART],
    "Collector's Rare": [Foil(sparkle=True)],
    "Starlight Rare": [Foil(sparkle=True)],
}
FOIL_SECRET = [SILVER_NAME, Foil(ART_BOX, sparkle=True)]


class YuGiOh(CardGame):
    id = "yugioh"
    display_name = "Yu-Gi-Oh!"
    card_size_mm = (59.0, 86.0)
    corner_radius_mm = 1.5
    rarities = RARITIES

    def read_codes(self, card: np.ndarray) -> list[str]:
        h, w = card.shape[:2]
        text_height = CODE_TEXT_HEIGHT * h
        pad = max(2, int(text_height * 0.25))
        votes: Counter[str] = Counter()
        for x0, y0, x1, y1 in CODE_REGIONS:
            region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            for text in ("dark", "light"):  # XYZ cards print the code in white
                # Read each line of small text on its own, so the effect text
                # below the code cannot confuse the OCR.
                for lx0, ly0, lx1, ly1 in ocr.find_text_lines(region, text_height, text):
                    windows = [(lx0, lx1)]
                    if lx1 - lx0 > CODE_WIDTH * 1.2 * text_height:
                        # Shading next to the code (the artwork's lower edge) can
                        # join its line: also read just the line's ends.
                        width = int(CODE_WIDTH * text_height)
                        windows += [(lx1 - width, lx1), (lx0, lx0 + width)]
                    for wx0, wx1 in windows:
                        line = region[max(0, ly0 - pad):ly1 + pad, max(0, wx0 - pad):wx1 + pad]
                        self._vote_line(line, text, votes)
                # One reading alone can be a misread (dark shadows of white
                # XYZ letters): then the other text colour votes too.
                if votes and votes.most_common(1)[0][1] >= 2:
                    return [code for code, _ in votes.most_common()]
            if votes:
                return [code for code, _ in votes.most_common()]
        # Fallback: OCR whole regions.
        for x0, y0, x1, y1 in CODE_REGIONS:
            region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            for text in ("dark", "light"):
                parts = parse_code(ocr.read_text(region, psm=11, whitelist=WHITELIST, text=text,
                                                 target_height=max(300, region.shape[0])))
                if parts:
                    votes[format_code(parts)] += 1
            if votes:
                break
        return [code for code, _ in votes.most_common()]

    @staticmethod
    def _vote_line(line: np.ndarray, text: str, votes: Counter[str]) -> None:
        """Add the set codes read in one line of text to `votes`."""
        # A light median filter removes the fine texture of foil and holo
        # frames that otherwise ends up in the letters. Every attempt votes: a
        # single reading can mistake one letter for two ("BLCR" as "BUECR").
        attempts = [(line, 7), (line, 8),
                    (cv2.medianBlur(line, 3), 7), (cv2.medianBlur(line, 3), 8)]
        for image, psm in attempts:
            parts = parse_code(ocr.read_text(
                image, psm=psm, whitelist=WHITELIST, text=text, target_height=110,
            ))
            if parts:
                votes[format_code(parts)] += 1

    def read_first_edition(self, card: np.ndarray) -> bool | None:
        h, w = card.shape[:2]
        x0, y0, x1, y1 = EDITION_REGION
        region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        text_height = CODE_TEXT_HEIGHT * h
        pad = max(2, int(text_height * 0.3))
        passcode_seen = False
        for text in ("dark", "light"):  # light: XYZ cards
            for lx0, ly0, lx1, ly1 in ocr.find_text_lines(region, text_height, text):
                line = region[max(0, ly0 - pad):ly1 + pad, max(0, lx0 - pad):lx1 + pad]
                # Coloured stripes behind the text need different filters.
                for image, mode in ((line, text), (line, "any"), (cv2.medianBlur(line, 3), "any")):
                    read = ocr.read_text(image, psm=7, text=mode, target_height=90).upper()
                    read = read.replace("É", "E").replace("Ó", "O")
                    if EDITION_RE.search(read) and "LIMITED" not in read:
                        return True
                    passcode_seen = passcode_seen or bool(PASSCODE_RE.search(read))
        # The passcode line was read but says nothing about the edition:
        # an unlimited (or limited) print.
        return False if passcode_seen else None

    def lookup(self, code: str) -> CardInfo | None:
        parts = parse_code(code)
        if not parts:
            return None
        _, marker, number = parts
        language = LANGUAGES.get(marker, "")
        wiki_error: OSError | None = None
        for prefix in prefix_variants(parts[0]):
            try:
                info = self._lookup_wiki(format_code((prefix, marker, number)), language)
            except OSError as err:  # Yugipedia down: YGOPRODeck can still answer
                wiki_error = err
                break
            if info:
                return info
        info = self._lookup_ygoprodeck(parts, language)
        if info and language and info.language == "en" and not wiki_error:
            # YGOPRODeck lacks many translations; Yugipedia has them by card name.
            try:
                name = self._wiki_name(info.english_name, language)
            except OSError:
                name = ""
            if name:
                info.name, info.language = name, language
        return info

    price_note = "lowest of all printings"

    def price(self, info: CardInfo, variant: str = "",
              max_age: float | None = PRICE_AGE) -> Price | None:
        """Cardmarket price from YGOPRODeck. It is the same for every printing
        of the card, so only a rough guide for rare printings."""
        if not info.english_name:
            return None
        try:
            data = http.get_json(f"{API}/cardinfo.php", {"name": info.english_name},
                                 max_age=max_age)
            prices = data["data"][0]["card_prices"][0]
            value = float(prices.get("cardmarket_price") or 0)
        except (http.NotFound, KeyError, IndexError, TypeError, ValueError):
            return None
        if value <= 0:
            return None
        return Price(value, dt.date.today().isoformat(), "Cardmarket via YGOPRODeck")

    def number(self, code: str) -> str:
        parts = parse_code(code)
        return parts[2] if parts else ""

    def set_list(self, code: str, language: str, card_id: str = "", set_name: str = "",
                 max_age: float | None = SET_LIST_AGE) -> list[SetCard]:
        parts = parse_code(code)
        if not parts:
            return []
        prefix, marker, _ = parts
        exact = re.compile(rf"{re.escape(prefix)}-{re.escape(marker)}(\d{{3}})")
        name_property = WIKI_NAMES.get(language)
        query = f"[[Card number::~{prefix}-{marker}*]]|?Card number|?Set contains|?Rarity"
        if name_property:
            query += f"|?Set contains.{name_property}=Name"
        found: dict[str, SetCard] = {}
        offset = 0
        while True:
            results = self._wiki_ask(f"{query}|limit=500|offset={offset}", max_age)
            for result in results.values():
                out = result.get("printouts", {})
                for printed in out.get("Card number", []):
                    match = exact.fullmatch(str(printed).upper())
                    if not match or match.group(1) in found:
                        continue
                    english = next((c.get("fulltext", "") for c in out.get("Set contains", [])
                                    if c.get("fulltext")), "")
                    english = re.sub(r" \(card\)$", "", english)  # wiki page name
                    name = next((n for n in out.get("Name", []) if n), "") or english
                    rarity = next((r.get("fulltext", "") for r in out.get("Rarity", [])
                                   if r.get("fulltext")), "")
                    found[match.group(1)] = SetCard(match.group(1), printed.upper(), name, rarity)
            if len(results) < 500 or offset >= 2000:
                break
            offset += 500
        return [found[number] for number in sorted(found)]

    def search(self, query: str, language: str, limit: int = 60) -> list:
        from ..deck import DeckCard

        found: dict[str, DeckCard] = {}
        # YGOPRODeck has German, French, Italian and Portuguese names, but not
        # yet for the newest cards: search those languages and English.
        languages = ([language] if language in ("de", "fr", "it", "pt") else []) + ["en"]
        for lang in languages:
            params = {"fname": query, "num": str(limit), "offset": "0"}
            if lang != "en":
                params["language"] = lang
            try:
                data = http.get_json(f"{API}/cardinfo.php", params, max_age=SET_LIST_AGE)
            except http.NotFound:
                continue
            for card in data.get("data", []):
                key = str(card.get("id", ""))
                if not key or key in found:
                    continue
                images = card.get("card_images") or [{}]
                ban = (card.get("banlist_info") or {}).get("ban_tcg", "")
                found[key] = DeckCard(
                    id=key, name=card.get("name", ""), kind=card.get("frameType", ""),
                    image=images[0].get("image_url_small", ""),
                    english_name=card.get("name", "") if lang == "en" else "",
                    limit={"Forbidden": 0, "Banned": 0, "Limited": 1,
                           "Semi-Limited": 2}.get(ban))
        needle = query.lower()
        cards = sorted(found.values(), key=lambda c: (not c.name.lower().startswith(needle),
                                                      c.name.lower()))
        return cards[:limit]

    def foil(self, rarity: str, variant: str = "") -> list[Foil]:
        if rarity in FOILS:
            return FOILS[rarity]
        if "Secret" in rarity:
            return FOIL_SECRET
        return [GOLD_NAME, FOIL_ART] if "Rare" in rarity else []

    def market_url(self, info: CardInfo) -> str:
        query = urllib.parse.quote_plus(info.english_name or info.name)
        return f"https://www.cardmarket.com/en/YuGiOh/Products/Search?searchString={query}"

    def _wiki_ask(self, query: str, max_age: float | None = None) -> dict:
        try:
            data = http.get_json(WIKI, {"action": "ask", "format": "json", "query": query},
                                 min_interval=0.5, max_age=max_age)
        except http.NotFound:
            return {}
        results = data.get("query", {}).get("results") or {}
        return results if isinstance(results, dict) else {}

    def _lookup_wiki(self, printed: str, language: str) -> CardInfo | None:
        name_property = WIKI_NAMES.get(language)
        query = f"[[Card number::{printed}]]|?Set contains|?Rarity|limit=5"
        if name_property:
            query += f"|?Set contains.{name_property}=Name"
        name = english = set_name = ""
        rarities: list[str] = []
        for subject, result in self._wiki_ask(query).items():
            out = result.get("printouts", {})
            cards = [c.get("fulltext", "") for c in out.get("Set contains", [])]
            english = english or next((c for c in cards if c), "")
            name = name or next((n for n in out.get("Name", []) if n), "")
            rarities += [r.get("fulltext", "") for r in out.get("Rarity", [])]
            if not set_name:
                set_name = subject.split("#")[0].removeprefix("Set Card Lists:")
                set_name = re.sub(r"\s*\((?:TCG|OCG)[^)]*\)$", "", set_name)
        if not english:
            return None
        rarities = list(dict.fromkeys(r for r in rarities if r))
        logger.debug("Yugipedia: %s -> %s / %s %s", printed, english, name, rarities)
        return CardInfo(
            name=name or english,
            code=printed,
            set_name=set_name,
            rarity=rarities[0] if rarities else "",
            language=language if name else "en",
            english_name=english,
            rarities=rarities,
        )

    def _wiki_name(self, english: str, language: str) -> str:
        prop = WIKI_NAMES.get(language)
        if not prop or not english or any(c in english for c in "[]|"):
            return ""
        for result in self._wiki_ask(f"[[{english}]]|?{prop}").values():
            names = result.get("printouts", {}).get(prop, [])
            if names:
                return names[0]
        return ""

    def _lookup_ygoprodeck(self, parts: tuple[str, str, str], language: str) -> CardInfo | None:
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

        name, card = entry["name"], None
        if language:
            try:
                card = http.get_json(f"{API}/cardinfo.php",
                                     {"id": str(entry["id"]), "language": language})["data"][0]
                name = card["name"]
            except (http.NotFound, KeyError, IndexError):
                language = ""  # no translation known: keep the English name
        rarity = entry.get("set_rarity", "")
        return CardInfo(
            name=name,
            code=format_code((prefix, marker, number)),
            set_name=entry.get("set_name", ""),
            rarity=rarity,
            language=language or "en",
            english_name=entry["name"],
            rarities=self._rarities(entry, card, rarity),
        )

    def _rarities(self, entry: dict, card: dict | None, rarity: str) -> list[str]:
        """All rarities of the printing: the same code can exist as e.g. Ultra
        Rare and Collector's Rare, and the scan cannot tell them apart."""
        if not card or "card_sets" not in card:
            try:
                card = http.get_json(f"{API}/cardinfo.php", {"id": str(entry["id"])})["data"][0]
            except (http.NotFound, KeyError, IndexError, OSError):
                card = {}
        code = entry.get("set_code", "").upper()
        found = [s.get("set_rarity", "") for s in card.get("card_sets", [])
                 if s.get("set_code", "").upper() == code]
        return list(dict.fromkeys(r for r in [rarity, *found] if r))

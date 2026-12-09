"""Pokémon TCG support.

Cards are identified by the collector number printed at the bottom (for example
"094/197"). Since 2023 the set's abbreviation ("OBF") is printed in a small dark
box next to it; older cards only have the number, so the card's name, read from
the top of the card, decides between sets with the same number of cards and
between languages. Card data comes from TCGdex (https://tcgdex.dev).
"""

from __future__ import annotations

import locale
import logging
import re
import urllib.parse
from collections import Counter

import cv2
import numpy as np

from .. import ocr
from . import http
from .base import (PRICE_AGE, CardGame, CardInfo, Foil, Price, SetCard, name_similarity,
                   normalize_name)

API = "https://api.tcgdex.net/v2"
logger = logging.getLogger(__name__)

# Languages TCGdex has translated names for, as printed on European cards.
LANGUAGES = ["en", "de", "fr", "it", "es"]
SET_LIST_AGE = 7 * 24 * 3600  # new sets come out every few months

# Regions (x0, y0, x1, y1, as fractions of the card) with the collector number:
# bottom left since 2020, bottom right before, and higher up on the e-Reader
# cards of 2002-2004, above their strip of dots.
NUMBER_REGIONS = [(0.0, 0.915, 0.55, 0.985), (0.45, 0.915, 1.0, 0.985),
                  (0.45, 0.84, 1.0, 0.93)]
NUMBER_TEXT_HEIGHT = 0.015
NUMBER_CARD_HEIGHT = 2000  # card height in pixels at 600 dpi
# Region with the card's name, and the height of its letters.
TITLE_REGION = (0.08, 0.015, 0.95, 0.11)
# Old Trainers (2003-2006) have the name right-aligned below the TRAINER band.
TITLE_REGIONS = (TITLE_REGION, (0.45, 0.095, 0.96, 0.16))
TITLE_TEXT_HEIGHT = 0.028

NUMBER_WHITELIST = "0123456789/ABCDEFGHIJKLMNOPQRSTUVWXYZ"
NUMBER_RE = re.compile(
    r"(?<![A-Z0-9])([A-Z]{0,3}[0-9OIS]{1,3})\s*/\s*([A-Z]{0,3}[0-9OIS]{2,3})(?![0-9])")
SET_RE = re.compile(r"^[A-Z]{2,4}$")
CODE_RE = re.compile(r"^(?:([A-Z]{2,4}) )?([A-Z]{0,3}\d{1,3})/([A-Z]{0,3}\d{2,3})$")
# Plain digits right after other text ("ID: I-45-# 45/100" on e-Reader cards
# reads as "SH45/100"): tried when nothing else matches.
PLAIN_NUMBER_RE = re.compile(r"([0-9]{1,3})/([0-9]{2,3})(?![0-9])")
_DIGIT_FIX = str.maketrans({"O": "0", "I": "1", "S": "5"})

# Offered in the rarity menu after the rarity known for the card.
RARITIES = [
    "Common", "Uncommon", "Rare", "Rare Holo", "Double rare", "Ultra Rare",
    "Illustration rare", "Special illustration rare", "Hyper rare", "ACE SPEC Rare",
    "Shiny rare", "Shiny Ultra Rare", "Secret Rare", "Promo",
]

ART_BOX = (0.068, 0.11, 0.925, 0.47)  # the picture of a normal card
FULL_ART = {"Ultra Rare", "Illustration rare", "Special illustration rare", "Hyper rare",
            "Shiny rare", "Shiny Ultra Rare", "Secret Rare", "ACE SPEC Rare"}


def parse_number(text: str) -> tuple[str, str] | None:
    """Find a collector number like "094/197" or "TG05/TG30" in OCR output."""
    for match in NUMBER_RE.finditer(text.upper().replace(" ", "")):
        raw_number, raw_total = match.groups()
        total = _fix_digits(raw_total)
        prefix = re.match(r"[A-Z]*", total).group()
        if prefix:
            number = _fix_digits(raw_number)
            if not number.startswith(prefix):
                continue
        else:
            # A letter in front of a plain number is the regulation mark ("G");
            # O, I and S are misread digits.
            number = re.sub(r"^[A-HJ-NP-RT-Z]+", "", raw_number).translate(_DIGIT_FIX)
            if not number.isdigit():
                continue
        if not number[len(prefix):] or int(number[len(prefix):]) == 0:
            continue
        return number, total
    for match in PLAIN_NUMBER_RE.finditer(text.replace(" ", "")):
        if int(match.group(1)) > 0:
            return match.group(1), match.group(2)
    return None


def _fix_digits(part: str) -> str:
    """OCR reads 0 as O and 1 as I: fix that in the digits after any letters."""
    letters = re.match(r"[A-Z]*", part).group()
    digits = part[len(letters):]
    if not digits:  # all letters: the leading ones were digits
        letters, digits = "", part
    return letters + digits.translate(_DIGIT_FIX)


def parse_code(code: str) -> tuple[str, str, str] | None:
    """Split a code from read_codes into (set abbreviation, number, total)."""
    match = CODE_RE.match(code.strip())
    return (match.group(1) or "", match.group(2), match.group(3)) if match else None


def format_code(abbreviation: str, number: str, total: str) -> str:
    return f"{abbreviation} {number}/{total}" if abbreviation else f"{number}/{total}"


def _same_number(local_id: str, number: str) -> bool:
    if local_id == number:
        return True
    return local_id.isdigit() and number.isdigit() and int(local_id) == int(number)


# Language printed after the set abbreviation ("OBF DE"), as OCR may read it.
LANGUAGE_MARKERS = {"D": "de", "DE": "de", "F": "fr", "FR": "fr", "I": "it", "IT": "it",
                    "EN": "en", "ES": "es", "SP": "es"}


# Words common on cards of each language (as English OCR reads them: no
# accents or umlauts), to tell the language of a card from its text.
LANGUAGE_WORDS = {
    "en": {"the", "your", "of", "and", "this", "damage", "card", "each", "opponent",
           "opponents", "active", "attack", "to", "from", "weakness", "retreat", "cost",
           "pokemon", "if", "it", "flip", "coin", "heads", "tails", "put", "discard"},
    "de": {"der", "die", "das", "und", "deine", "deinem", "deinen", "deines", "dein", "karte",
           "schaden", "gegner", "gegners", "aktive", "aktiven", "auf", "ein", "eine", "von",
           "wenn", "schwache", "resistenz", "ruckzugskosten", "zu", "mit", "dieser", "diese",
           "wirf", "munze", "kopf", "zahl", "lege", "ist", "nicht", "jede", "jeden"},
    "fr": {"le", "la", "les", "des", "du", "votre", "vos", "carte", "degats", "adversaire",
           "faiblesse", "cout", "retraite", "ce", "cette", "sur", "et", "lancez", "piece",
           "face", "pile", "chaque", "est", "pas", "au", "aux"},
    "it": {"il", "di", "del", "della", "tuo", "tua", "tuoi", "carta", "danni", "avversario",
           "debolezza", "resistenza", "costo", "ritirata", "questa", "questo", "lancia",
           "moneta", "testa", "croce", "ogni", "che", "per", "non", "nel", "alla"},
    "es": {"el", "los", "las", "del", "tu", "tus", "carta", "dano", "rival", "debilidad",
           "resistencia", "coste", "retirada", "esta", "este", "lanza", "moneda", "cara",
           "cruz", "cada", "que", "por", "con", "una", "un"},
}
TEXT_REGION = (0.04, 0.5, 0.96, 0.97)  # attacks, rules and the stats line


def language_of(text: str) -> str:
    """The language whose common words the text has most of ("" if unclear)."""
    words = re.findall(r"[a-z]+", text.lower())
    counts = {language: sum(word in common for word in words)
              for language, common in LANGUAGE_WORDS.items()}
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    (best, most), (_, second) = ranked[0], ranked[1]
    return best if most >= 3 and most >= 2 * second else ""


def _preferred_languages(marker: str = "", read: str = "") -> list[str]:
    """The printed language first, then the user's own: the most likely ones."""
    try:
        own = (locale.getlocale()[0] or "")[:2]
    except ValueError:
        own = ""
    printed = LANGUAGE_MARKERS.get(marker, "") or read
    return sorted(LANGUAGES, key=lambda lang: (lang != printed, lang != own, lang != "en"))


class Pokemon(CardGame):
    id = "pokemon"
    display_name = "Pokémon"
    card_size_mm = (63.0, 88.0)
    corner_radius_mm = 3.2  # 1/8 inch
    border_mm = (1.6, 4.0)
    rarities = RARITIES
    variants = ["Normal", "Holo", "Reverse Holo"]

    def __init__(self):
        # Card name and the language of its text, read by read_codes, by
        # code: lookup uses them to pick the set and language.
        self._titles: dict[str, list[str]] = {}  # every reading of the name
        self._languages: dict[str, str] = {}

    # Reading the card ---------------------------------------------------

    def read_codes(self, card: np.ndarray) -> list[str]:
        h, w = card.shape[:2]
        # The number is tiny: below 600 dpi, enlarge it so the line finder and
        # OCR see enough detail.
        scale = max(1.0, NUMBER_CARD_HEIGHT / h)
        text_height = NUMBER_TEXT_HEIGHT * h * scale
        pad = max(2, int(text_height * 0.3))
        votes: Counter[str] = Counter()
        for x0, y0, x1, y1 in NUMBER_REGIONS:
            region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            if scale > 1.0:
                region = cv2.resize(region, None, fx=scale, fy=scale,
                                    interpolation=cv2.INTER_CUBIC)
            for text in ("dark", "light"):
                for lx0, ly0, lx1, ly1 in ocr.find_text_lines(region, text_height, text):
                    # Wider than found: a thin first digit may have been left out.
                    side = int(text_height)
                    line = region[max(0, ly0 - pad):ly1 + pad,
                                  max(0, lx0 - side):lx1 + side]
                    for image, mode in ((line, text), (cv2.medianBlur(line, 3), text),
                                        (line, "ink")):
                        parts = parse_number(ocr.read_text(
                            image, psm=7, whitelist=NUMBER_WHITELIST, text=mode,
                            target_height=110))
                        if parts:
                            abbreviation = self._read_set(region, (lx0, ly0, lx1, ly1))
                            votes[format_code(abbreviation, *parts)] += 1
                            break
                if votes:
                    break
            if votes:
                break
        codes = [code for code, _ in votes.most_common()]
        if codes:
            titles = self._read_titles(card)
            language = self._read_language(card)
            if not language and any("ENERGY" in t.upper() for t in titles):  # "ENERGIE" elsewhere
                language = "en"
            for code in codes:
                self._titles[code] = titles
                self._languages[code] = language
            logger.debug("Pokémon: read %s, name %r, language %r", codes, titles, language)
        return codes

    def _read_language(self, card: np.ndarray) -> str:
        h, w = card.shape[:2]
        x0, y0, x1, y1 = TEXT_REGION
        region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
        return language_of(ocr.read_text(region, psm=6, text="dark", target_height=0))

    def _read_set(self, region: np.ndarray, line: tuple[int, int, int, int]) -> str:
        """Read the set abbreviation from the dark box left of the number."""
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        _, dark = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY_INV)
        line_height = line[3] - line[1]
        close = max(3, line_height // 6) | 1
        dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((close, close), np.uint8))
        count, _, stats, _ = cv2.connectedComponentsWithStats(dark)
        boxes = []
        for x, y, bw, bh, area in stats[1:count]:
            if (0.5 * line_height <= bh <= 1.6 * line_height and 1.3 <= bw / bh <= 4.5
                    and area > 0.6 * bw * bh and x < line[2]):
                boxes.append((x, y, bw, bh))
        for x, y, bw, bh in sorted(boxes, key=lambda b: -b[2]):
            inset = max(2, bh // 12)
            inner = region[y + inset:y + bh - inset, x + inset:x + bw - inset]
            for psm in (8, 7):
                text = ocr.read_text(inner, psm=psm, text="any", target_height=120,
                                     whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                if SET_RE.match(text):
                    return text
        return ""

    def _read_titles(self, card: np.ndarray) -> list[str]:
        """Every line read where the name is: which is the name shows when
        they are compared with the card names of the set."""
        h, w = card.shape[:2]
        text_height = TITLE_TEXT_HEIGHT * h
        pad = max(2, int(text_height * 0.2))
        readings: list[str] = []
        for x0, y0, x1, y1 in TITLE_REGIONS:
            region = card[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
            for text in ("dark", "light"):
                for lx0, ly0, lx1, ly1 in ocr.find_text_lines(region, text_height, text):
                    line = region[max(0, ly0 - pad):ly1 + pad,
                                  max(0, lx0 - pad):lx1 + pad]
                    read = ocr.read_text(line, psm=7, text="any", target_height=100)
                    read = re.sub(r"[^\w\s'.:-]", "", read).strip()
                    if normalize_name(read) and read not in readings:
                        readings.append(read)
            # The second region is only for cards whose first gave nothing
            # but the TRAINER band.
            if any(normalize_name(r) and "TRAIN" not in r.upper() for r in readings):
                break
        return readings

    # Looking it up ------------------------------------------------------

    def lookup(self, code: str) -> CardInfo | None:
        parts = parse_code(code)
        if not parts:
            return None
        abbreviation, number, total = parts
        titles = self._titles.get(code, [])
        read_language = self._languages.get(code, "")
        sets = self._candidate_sets(abbreviation, total)
        # A number beyond the set's size is likely a misread first digit
        # ("116/25" for "16/25"): try without it too.
        numbers = [number]
        if number.isdigit() and total.isdigit() and len(number) > 1 \
                and int(number) > int(total):
            numbers.append(number[1:])
        best: tuple[float, str, dict, dict] | None = None  # score, language, set, card
        # Abbreviations since 2023 have three letters; anything after them is
        # the language. Else the language of the card's text, if it was read.
        for language in _preferred_languages(abbreviation[3:], read_language):
            for set_brief in sets:
                detail = self._set(set_brief["id"], language)
                card = next((c for c in detail.get("cards", []) for n in numbers
                             if _same_number(c.get("localId", ""), n)), None)
                if not card:
                    continue
                score = max((name_similarity(t, card.get("name", "")) for t in titles),
                            default=0.0)
                if language == read_language:
                    score += 0.25  # the same name in several languages: this one
                # Another language only for a clearly better name: a name
                # misread matches them all a little.
                margin = 0.1 if best and language != best[1] else 0.0
                if best is None or score > best[0] + margin:
                    best = (score, language, detail, card)
            if best and best[0] >= 0.8:
                break
        if not best:
            return None
        score, language, detail, card = best
        logger.debug("TCGdex: %s (%r) -> %s %s (%.2f)", code, titles, language,
                     card.get("id"), score)
        english = self._card(card["id"], "en")
        rarity = english.get("rarity", "") if english.get("rarity") != "None" else ""
        set_abbreviation = (self._set(detail["id"], "en").get("abbreviation") or {}).get(
            "official", "") or abbreviation
        official = (detail.get("cardCount") or {}).get("official") or total
        return CardInfo(
            name=card.get("name", ""),
            code=format_code(set_abbreviation, card.get("localId", number), str(official)),
            set_name=detail.get("name", ""),
            rarity=rarity,
            language=language,
            english_name=english.get("name", card.get("name", "")),
            rarities=[rarity] if rarity else [],
            card_id=card["id"],
        )

    def price(self, info: CardInfo, variant: str = "",
              max_age: float | None = PRICE_AGE) -> Price | None:
        """Cardmarket trend price from TCGdex. Cardmarket lists foil prices
        separately ("holo"); they apply to holo and reverse holo cards."""
        card_id = info.card_id
        if not card_id:  # e.g. a row typed into the workbook: find the card first
            self._titles.setdefault(info.code, [info.name])
            found = self.lookup(info.code)
            card_id = found.card_id if found else ""
        if not card_id:
            return None
        try:
            card = http.get_json(f"{API}/en/cards/{card_id}", {}, max_age=max_age)
        except http.NotFound:
            return None
        market = (card.get("pricing") or {}).get("cardmarket") or {}
        foil = variant.lower() in ("holo", "reverse holo")
        keys = ["trend-holo", "avg30-holo", "trend", "avg30"] if foil else \
            ["trend", "avg30", "trend-holo", "avg30-holo"]
        for key in keys:
            value = market.get(key)
            if isinstance(value, (int, float)) and value > 0:
                return Price(float(value), str(market.get("updated", ""))[:10],
                             "Cardmarket via TCGdex")
        return None

    def number(self, code: str) -> str:
        parts = parse_code(code)
        return parts[1] if parts else ""

    def set_list(self, code: str, language: str, card_id: str = "", set_name: str = "",
                 max_age: float | None = SET_LIST_AGE) -> list[SetCard]:
        if not card_id:  # e.g. a row typed into the workbook: find the card first
            found = self.lookup(code)
            card_id = found.card_id if found else ""
            language = language or (found.language if found else "")
        if "-" not in card_id:
            return []
        set_id = card_id.rsplit("-", 1)[0]
        language = self._set_language(set_id, language, set_name, max_age)
        english = self._set(set_id, "en", max_age)
        detail = self._set(set_id, language, max_age) if language != "en" else english
        detail = detail or english
        if not detail:
            return []
        abbreviation = (english.get("abbreviation") or {}).get("official", "")
        official = (detail.get("cardCount") or {}).get("official") or 0
        # TCGdex lacks some translated pictures: the English one stands in.
        english_images = {str(card.get("localId", "")): card.get("image") or ""
                          for card in english.get("cards", [])}
        cards = []
        for card in detail.get("cards", []):
            number = str(card.get("localId", ""))
            if not number:
                continue
            image = card.get("image") or english_images.get(number, "")
            cards.append(SetCard(
                number=number,
                code=format_code(abbreviation, number, str(official or "?")),
                name=card.get("name", ""),
                image=f"{image}/low.png" if image else "",
                main=not official or (number.isdigit() and int(number) <= official)))
        return cards

    def foil(self, rarity: str, variant: str = "") -> list[Foil]:
        if rarity in FULL_ART:
            return [Foil(sparkle=True)]
        if variant == "Reverse Holo":
            return [Foil(ART_BOX, outside=True)]
        if rarity == "Double rare":
            return [Foil()]
        if variant == "Holo" or "Holo" in rarity:
            return [Foil(ART_BOX)]
        return []

    def market_url(self, info: CardInfo) -> str:
        query = urllib.parse.quote_plus(info.english_name or info.name)
        return f"https://www.cardmarket.com/en/Pokemon/Products/Search?searchString={query}"

    def _candidate_sets(self, abbreviation: str, total: str) -> list[dict]:
        """Sets the number can belong to: same official card count, and the
        printed abbreviation if it was read and is known."""
        if not total.isdigit():
            return []  # subsets like "TG05/TG30": not supported yet
        sets = [s for s in http.get_json(f"{API}/en/sets", {}, max_age=SET_LIST_AGE)
                if (s.get("cardCount") or {}).get("official") == int(total)]
        if abbreviation:
            # The box also holds the language ("OBF DE"), which OCR may read
            # as part of the abbreviation.
            matching = [s for s in sets
                        if (known := (self._set(s["id"], "en").get("abbreviation") or {})
                            .get("official")) and abbreviation.startswith(known)]
            if matching:
                return matching
        return sets

    def _set_language(self, set_id: str, language: str, set_name: str,
                      max_age: float | None) -> str:
        """The language of the set's card list: the one whose set name is the
        name in the collection (a row may lack its language or have the wrong
        one), else `language`, else English."""
        language = language if language in LANGUAGES else ""
        if set_name:
            for candidate in dict.fromkeys([language or "en", *LANGUAGES]):
                if (self._set(set_id, candidate, max_age).get("name") or "") == set_name:
                    return candidate
        return language or "en"

    def _set(self, set_id: str, language: str, max_age: float | None = SET_LIST_AGE) -> dict:
        try:
            return http.get_json(f"{API}/{language}/sets/{set_id}", {}, max_age=max_age)
        except http.NotFound:
            return {}

    def _card(self, card_id: str, language: str) -> dict:
        try:
            return http.get_json(f"{API}/{language}/cards/{card_id}", {})
        except http.NotFound:
            return {}

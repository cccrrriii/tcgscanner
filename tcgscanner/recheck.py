"""Recognise the cards of the collection again from their saved images.

A card read wrongly when it was scanned (another set number, another
printing) keeps its wrong row until it is corrected. `check` reads the saved
images with the current recognition and lists the cards it now sees as other
cards; `apply` corrects the chosen ones: the workbook row, the image's file
name and the card information inside it (see pngmeta).
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import collection, pipeline, pngmeta
from .games import http
from .games.base import CardGame, CardInfo, name_similarity, number_key

logger = logging.getLogger(__name__)


@dataclass
class Change:
    card: collection.Card  # as in the collection
    new: collection.Card  # what the image shows
    name_only: bool = False  # recognised by its name: the printing may be another
    scan: bytes = b""  # the saved image, small (PNG)
    picture: bytes = b""  # the new card's official picture, if there is one (see add_pictures)


def read_image(path: str | Path) -> np.ndarray | None:
    """A saved card image as BGR; None if it cannot be read."""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)  # non-ASCII paths, unlike imread
    except OSError:
        return None
    if not data.size:
        return None
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:  # rounded corners: put them on white, like the scanner lid
        alpha = image[..., 3:].astype(np.float32) / 255
        return (image[..., :3] * alpha + 255 * (1 - alpha)).round().astype(np.uint8)
    return image


def check(game: CardGame, cards: list[collection.Card],
          progress: Callable[[int, int], None] | None = None,
          cancelled: Callable[[], bool] | None = None,
          collection_cards: list[collection.Card] | None = None) -> tuple[list[Change], int]:
    """Read the saved images of `cards` again. Returns the cards now
    recognised as other cards, and how many could not be checked (no image,
    nothing recognised). The codes of `collection_cards` (default: `cards`)
    tell which sets a card recognised by its name is likely from. Raises
    OSError (http.Offline in offline mode) when the card database cannot be
    asked."""
    changes, unchecked = [], 0
    for number, card in enumerate(cards, start=1):
        if cancelled and cancelled():
            break
        if progress:
            progress(number, len(cards))
        image = read_image(card.image) if card.image else None
        if image is None:
            unchecked += 1
            continue
        # Saved images are upright: read upside down, a card's text gives
        # chance matches.
        result = pipeline.identify(game, image, number, upright=True)
        if result.message.startswith("Offline mode"):
            raise http.Offline("offline mode")
        if result.message.startswith("Card database not reachable"):
            raise OSError("the card database is not reachable")
        if not result.info and _same_name(game, image, card):
            continue  # code not readable, but the name says it is the card saved
        if not result.info:
            pipeline.identify_by_name(result, _hints(card, collection_cards or cards),
                                      upright=True)
        if not result.info:
            unchecked += 1
            continue
        if result.info.code.upper() == card.code.upper():
            continue
        changes.append(Change(card, _new_card(game, card, result.info), result.name_only,
                              _thumbnail(image)))
        logger.info("%s (%s) is %s (%s)", card.code, card.name, result.info.code,
                    result.info.name)
    return changes, unchecked


SAME_NAME = 0.72  # similarity of the name read to the card's own: it is that card


def _same_name(game: CardGame, image: np.ndarray, card: collection.Card) -> bool:
    read_name = getattr(game, "read_name", None)
    if not read_name:
        return False
    read = read_name(image)
    score = max(name_similarity(read, name) for name in (card.name, card.english))
    logger.debug("%s: name read %r (%.2f)", card.code, read, score)
    return score >= SAME_NAME


def _hints(card: collection.Card, cards: list[collection.Card]) -> list[str]:
    """Codes pointing to the sets a card is likely from: its own, then the
    collection's, the most common sets first."""
    sets = Counter(other.code.rsplit("-", 1)[0] for other in cards if "-" in other.code)
    codes = sorted(dict.fromkeys(other.code for other in cards if other.code and other is not card),
                   key=lambda code: -sets[code.rsplit("-", 1)[0]])
    return list(dict.fromkeys([card.code, *codes]))


PREVIEW_HEIGHT = 720  # px: shown up to 360 px high, sharp on HiDPI screens


def _thumbnail(image: np.ndarray) -> bytes:
    height, width = image.shape[:2]
    if height > PREVIEW_HEIGHT:
        image = cv2.resize(image, (round(width * PREVIEW_HEIGHT / height), PREVIEW_HEIGHT),
                           interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".png", image)
    return data.tobytes() if ok else b""


def add_pictures(game: CardGame, changes: list[Change]) -> None:
    """Fetch an official picture of each new card, to compare with the scan."""
    for change in changes:
        info = info_of(change.new)
        try:
            url = game.picture_url(info)
            number = number_key(game.number(info.code))
            if not url and number:
                entries = game.set_list(info.code, info.language, info.card_id, info.set_name)
                url = next((entry.image for entry in entries
                            if number_key(entry.number) == number and entry.image), "")
            if url.startswith("https://"):
                change.picture = http.get_bytes(url) or b""
        except OSError as err:
            logger.info("No picture of %s: %s", info.code, err)


def _new_card(game: CardGame, card: collection.Card, info: CardInfo) -> collection.Card:
    rarities = info.rarities or ([info.rarity] if info.rarity else [])
    if card.rarity in rarities:  # chosen by the user, and printed under this code too
        rarity = card.rarity
    else:
        rarity = info.rarity or (rarities[0] if rarities else "")
    info = replace(info, rarity=rarity)
    return replace(card, code=info.code, name=info.name, english=info.english_name,
                   set=info.set_name, rarity=rarity,
                   language=(info.language or card.language).upper(),
                   market=game.market_url(info), card_id=info.card_id, price=None,
                   price_date="")


def info_of(card: collection.Card) -> CardInfo:
    return CardInfo(card.name, card.code, set_name=card.set, rarity=card.rarity,
                    language=card.language.lower(), english_name=card.english,
                    card_id=card.card_id)


def add_prices(game: CardGame, changes: list[Change]) -> None:
    """Look up the price of each new card (the old one's does not apply)."""
    for change in changes:
        try:
            price = game.price(info_of(change.new), change.card.variant, max_age=3600)
        except OSError:
            continue
        if price:
            change.new.price, change.new.price_date = price.value, price.date


def apply(path: Path, game: CardGame, changes: list[Change],
          name_parts: list[str] | None = None) -> list[collection.Card]:
    """Correct the cards of `changes` in the workbook at `path`, renaming
    their images and rewriting the card information in them. Returns the
    collection after the change; raises collection.Busy like collection.add."""
    if collection.lock_file(path):
        raise collection.Busy(f"{path.name} is open in another program")
    renamed: list[tuple[Path, Path, bytes]] = []
    try:
        for change in changes:
            change.new.image = str(_rename_image(game, change, name_parts, renamed))
        return collection.reassign(path, [(change.card, change.new) for change in changes])
    except Exception:
        for old, new, data in reversed(renamed):  # the workbook still names the old files
            try:
                old.write_bytes(data)
                if new != old:
                    new.unlink(missing_ok=True)
            except OSError as err:
                logger.error("Could not restore %s: %s", old, err)
        raise


def _rename_image(game: CardGame, change: Change, name_parts: list[str] | None,
                  renamed: list) -> Path | str:
    if not change.card.image:
        return ""
    old = Path(change.card.image)
    try:
        data = old.read_bytes()
    except OSError as err:
        logger.warning("Image %s not renamed: %s", old, err)
        return old
    info = info_of(change.new)
    stem = game.filename(info, name_parts) if name_parts else game.filename(info)
    new = old if old.stem == stem else pipeline.unique_path(old.parent, stem, old.suffix)
    meta = pngmeta.card_info(data) or {}
    meta.update({"game": game.id, "code": info.code, "name": info.name,
                 "english_name": info.english_name, "set": info.set_name,
                 "rarity": info.rarity, "language": info.language, "card_id": info.card_id})
    meta.pop("format", None)
    meta.pop("saved", None)
    try:
        updated = pngmeta.replace_card_info(data, meta)
    except ValueError:  # not a PNG or JPEG written by us: only the name changes
        updated = data
    new.write_bytes(updated)
    renamed.append((old, new, data))
    if new != old:
        old.unlink()
    return new

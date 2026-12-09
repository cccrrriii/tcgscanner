"""Getting cards ready to sell on Cardmarket.

`offers` picks the cards worth selling from the collection (doubles, cards
marked for trade, or all) with a price suggested for their condition;
`export` writes one JPEG per card, front and back side by side as
Cardmarket shows a seller's photo, and a list of the cards to enter there.
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import collection
from .pipeline import read_image
from .games.base import sanitize_filename

logger = logging.getLogger(__name__)

# Cardmarket's conditions and their abbreviations, best first.
CONDITIONS = {
    "Mint": "MT", "Near Mint": "NM", "Excellent": "EX", "Good": "GD",
    "Light Played": "LP", "Played": "PL", "Poor": "PO",
}
DEFAULT_CONDITION = "Near Mint"
# What a card in this condition fetches, as a share of the market price (of
# near mint cards). A rule of thumb, not a market figure.
CONDITION_SHARE = {
    "Mint": 1.0, "Near Mint": 1.0, "Excellent": 0.85, "Good": 0.7,
    "Light Played": 0.6, "Played": 0.45, "Poor": 0.3,
}
MIN_PRICE = 0.02  # Cardmarket's lowest price

DOUBLES, FOR_TRADE, ALL = "doubles", "trade", "all"

IMAGE_HEIGHT = 1200  # px of each side in the exported JPEG
GAP = 24  # px between front and back
JPEG_QUALITY = 90


@dataclass
class Offer:
    card: collection.Card
    quantity: int  # copies to sell
    condition: str
    price: float | None  # per copy

    @property
    def total(self) -> float | None:
        return None if self.price is None else self.price * self.quantity


def is_for_trade(card: collection.Card) -> bool:
    return card.trade.strip().lower() in ("yes", "ja", "true", "1", "x")


def suggested_price(card: collection.Card, condition: str) -> float | None:
    """The market price, less for a worn card; the user's own price as it is
    (entered for this very card)."""
    if card.price is None:
        return None
    if card.own_price:
        return round(card.price, 2)
    share = CONDITION_SHARE.get(condition, 1.0)
    return max(MIN_PRICE, round(card.price * share, 2))


def offers(cards: list[collection.Card], which: str = DOUBLES, keep: int = 1,
           min_price: float = 0.0) -> list[Offer]:
    """The cards to sell: `which` is DOUBLES (all copies beyond `keep`),
    FOR_TRADE (the cards marked “For Trade”) or ALL. Only cards whose
    suggested price is at least `min_price` (any, unknown prices included,
    when it is 0). Dearest first."""
    found = []
    for card in cards:
        if which == DOUBLES:
            quantity = card.quantity - keep
        elif which == FOR_TRADE:
            quantity = card.quantity if is_for_trade(card) else 0
        else:
            quantity = card.quantity
        if quantity <= 0:
            continue
        condition = card.condition if card.condition in CONDITIONS else DEFAULT_CONDITION
        price = suggested_price(card, condition)
        if min_price > 0 and (price is None or price < min_price):
            continue
        found.append(Offer(card, quantity, condition, price))
    found.sort(key=lambda offer: (-(offer.price or 0), offer.card.name.lower()))
    return found


# Exporting ---------------------------------------------------------------------


def export_folder(game_folder: Path, day: dt.date | None = None) -> Path:
    return game_folder / "Sell" / (day or dt.date.today()).isoformat()


def export(chosen: list[Offer], folder: Path) -> tuple[list[Path], list[Offer]]:
    """Write a JPEG per offer (front and back side by side) and the list
    `sell-list.csv` into `folder`. Returns the images written and the offers
    without a back (exported with the front only) or without any image."""
    folder.mkdir(parents=True, exist_ok=True)
    images, incomplete = [], []
    rows = []
    for offer in chosen:
        card = offer.card
        front = read_image(card.image)
        back = read_image(card.back)
        if front is None or back is None:
            incomplete.append(offer)
        path = None
        if front is not None:
            sides = [front] + ([back] if back is not None else [])
            stem = sanitize_filename(f"{card.code}_{card.name}_{CONDITIONS[offer.condition]}")
            path = _unique(folder, stem)
            ok, data = cv2.imencode(".jpg", side_by_side(sides),
                                    [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if not ok:
                raise OSError(f"Could not encode {path.name}")
            path.write_bytes(data.tobytes())
            images.append(path)
        rows.append([
            card.code, card.name, card.english, card.set, card.rarity, card.language,
            offer.condition, CONDITIONS[offer.condition], "Yes" if card.edition else "",
            offer.quantity, "" if offer.price is None else f"{offer.price:.2f}".replace(".", ","),
            path.name if path else "",
        ])
    with open(folder / "sell-list.csv", "w", newline="", encoding="utf-8-sig") as file:
        # Semicolons and decimal commas: what Excel and LibreOffice expect in Germany.
        writer = csv.writer(file, delimiter=";")
        writer.writerow(["Set Number", "Name", "English Name", "Set", "Rarity", "Language",
                         "Condition", "Cardmarket", "1st Edition", "Quantity", "Price (€)",
                         "Image"])
        writer.writerows(rows)
    logger.info("%d card(s) exported to %s, %d incomplete", len(rows), folder,
                len(incomplete))
    return images, incomplete


def side_by_side(images: list[np.ndarray]) -> np.ndarray:
    """The images at IMAGE_HEIGHT, left to right on white."""
    scaled = []
    for image in images:
        h, w = image.shape[:2]
        width = round(w * IMAGE_HEIGHT / h)
        interpolation = cv2.INTER_AREA if h > IMAGE_HEIGHT else cv2.INTER_CUBIC
        scaled.append(cv2.resize(image, (width, IMAGE_HEIGHT), interpolation=interpolation))
    width = sum(image.shape[1] for image in scaled) + GAP * (len(scaled) + 1)
    canvas = np.full((IMAGE_HEIGHT + 2 * GAP, width, 3), 255, np.uint8)
    x = GAP
    for image in scaled:
        canvas[GAP:GAP + IMAGE_HEIGHT, x:x + image.shape[1]] = image
        x += image.shape[1] + GAP
    return canvas


def _unique(folder: Path, stem: str) -> Path:
    path, counter = folder / f"{stem}.jpg", 2
    while path.exists():
        path, counter = folder / f"{stem}_{counter}.jpg", counter + 1
    return path

import csv

import cv2
import numpy as np
import pytest

from tcgscanner import selling
from tcgscanner.collection import Card


def card(code, quantity=1, price=1.0, **kwargs):
    kwargs.setdefault("name", f"Card {code}")
    return Card(code=code, quantity=quantity, price=price, **kwargs)


def test_doubles_keep_copies():
    cards = [card("A-1", 3), card("A-2", 1), card("A-3", 2, price=5.0)]
    found = selling.offers(cards, selling.DOUBLES, keep=1)
    assert [(o.card.code, o.quantity) for o in found] == [("A-3", 1), ("A-1", 2)]
    assert selling.offers(cards, selling.DOUBLES, keep=2)[0].card.code == "A-1"


def test_for_trade_and_all():
    cards = [card("A-1", 2, trade="Yes"), card("A-2", 1)]
    assert [(o.card.code, o.quantity) for o in selling.offers(cards, selling.FOR_TRADE)] == [
        ("A-1", 2)]
    assert len(selling.offers(cards, selling.ALL)) == 2


def test_minimum_value_and_unknown_prices():
    cards = [card("A-1", price=0.10), card("A-2", price=None), card("A-3", price=2.0)]
    assert len(selling.offers(cards, selling.ALL)) == 3  # no minimum: unknown prices too
    assert [o.card.code for o in selling.offers(cards, selling.ALL, min_price=1)] == ["A-3"]


def test_price_follows_the_condition():
    assert selling.suggested_price(card("A-1", price=10.0), "Near Mint") == 10.0
    assert selling.suggested_price(card("A-1", price=10.0), "Played") == 4.5
    assert selling.suggested_price(card("A-1", price=0.01), "Poor") == selling.MIN_PRICE
    own = card("A-1", price=7.0, price_date="2026-12-01 (own)")
    assert selling.suggested_price(own, "Poor") == 7.0  # entered for this very card
    offer = selling.offers([card("A-1", price=10.0, condition="Excellent")], selling.ALL)[0]
    assert offer.condition == "Excellent" and offer.price == 8.5
    # Unknown conditions count as near mint.
    assert selling.offers([card("A-1", condition="?")], selling.ALL)[0].condition == "Near Mint"


def save(path, color, alpha=False):
    image = np.full((860, 590, 4 if alpha else 3), color, np.uint8)
    if alpha:
        image[:20, :20, 3] = 0  # a rounded corner
    cv2.imwrite(str(path), image)
    return str(path)


def test_export_front_and_back(tmp_path):
    front = save(tmp_path / "front.png", 60, alpha=True)
    back = save(tmp_path / "back.png", 120)
    offers = [
        selling.Offer(card("SDJ-G046", 2, image=front, back=back, edition=True,
                           name="Waboku"), 2, "Excellent", 0.85),
        selling.Offer(card("SDJ-G043", image=front, name="Fallgrube"), 1, "Near Mint", None),
        selling.Offer(card("SDJ-G001", image=str(tmp_path / "gone.png")), 1, "Poor", 0.02),
    ]
    folder = selling.export_folder(tmp_path / "yugioh")
    images, incomplete = selling.export(offers, folder)
    assert folder.parent.name == "Sell"
    assert [p.name for p in images] == ["SDJ-G046_Waboku_EX.jpg", "SDJ-G043_Fallgrube_NM.jpg"]
    both = cv2.imread(str(images[0]))
    h = selling.IMAGE_HEIGHT + 2 * selling.GAP
    assert both.shape[0] == h and both.shape[1] > 2 * 590 * selling.IMAGE_HEIGHT / 860
    assert both[selling.GAP + 1, selling.GAP + 1].min() > 240  # the corner is white
    assert abs(int(both[h // 2, both.shape[1] - selling.GAP - 50, 0]) - 120) < 4  # the back
    front_only = cv2.imread(str(images[1]))
    assert front_only.shape[1] < both.shape[1] * 0.6
    assert [o.card.code for o in incomplete] == ["SDJ-G043", "SDJ-G001"]

    with open(folder / "sell-list.csv", encoding="utf-8-sig") as file:
        rows = list(csv.reader(file, delimiter=";"))
    assert rows[0][:2] == ["Set Number", "Name"]
    assert rows[1] == ["SDJ-G046", "Waboku", "", "", "", "", "Excellent", "EX", "Yes", "2",
                       "0,85", "SDJ-G046_Waboku_EX.jpg"]
    assert rows[2][10] == "" and rows[3][11] == ""


def test_export_keeps_earlier_files(tmp_path):
    front = save(tmp_path / "front.png", 60)
    offer = selling.Offer(card("A-1", image=front, name="X"), 1, "Near Mint", 1.0)
    first, _ = selling.export([offer], tmp_path / "out")
    second, _ = selling.export([offer], tmp_path / "out")
    assert first[0] != second[0] and first[0].exists()


@pytest.mark.parametrize("condition", list(selling.CONDITIONS))
def test_every_condition_has_a_share(condition):
    assert condition in selling.CONDITION_SHARE

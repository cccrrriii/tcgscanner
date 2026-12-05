import pytest

from tcgscanner import trade
from tcgscanner.collection import Card
from tcgscanner.games import GAMES
from tcgscanner.games.base import SetCard

YGO = GAMES["yugioh"]


def card(code, quantity=1, tradeable="", **kw):
    return Card(code=code, name=f"Card {code}", set="Amazing Defenders",
                quantity=quantity, trade=tradeable, **kw)


def test_offers_marked_and_doubles():
    cards = [card("AMDE-DE001", 1, "Yes"), card("AMDE-DE002", 3),
             card("AMDE-DE003", 1), card("AMDE-DE004", 2, "ja", condition="Near Mint")]
    assert [(o["code"], o["quantity"]) for o in trade.offers(cards)] == [
        ("AMDE-DE001", 1), ("AMDE-DE004", 2)]
    with_doubles = trade.offers(cards, doubles=True)
    assert [(o["code"], o["quantity"]) for o in with_doubles] == [
        ("AMDE-DE001", 1), ("AMDE-DE002", 2), ("AMDE-DE004", 2)]
    assert with_doubles[2]["condition"] == "Near Mint"


def test_wants_are_the_missing_cards():
    set_list = [SetCard("001", "AMDE-DE001", "One"), SetCard("002", "AMDE-DE002", "Two"),
                SetCard("003", "AMDE-DE003", "Three")]
    wants = trade.wants(YGO, [card("AMDE-DE002")], {"Amazing Defenders": set_list})
    assert [w["code"] for w in wants] == ["AMDE-DE001", "AMDE-DE003"]


def test_file_round_trip_and_compare():
    mine = trade.TradeList("yugioh", offers=[{"code": "AMDE-DE010", "name": "Ten"}],
                           wants=[{"code": "AMDE-DE001", "name": "One"},
                                  {"code": "OBF 094/197", "name": "Puppance"}])
    theirs = trade.from_json(trade.to_json(trade.TradeList(
        "yugioh", offers=[{"code": "amde-de001", "name": "One", "quantity": 2},
                          {"code": "AMDE-EN001", "name": "One (English)"}],
        wants=[{"code": "AMDE-DE010"}])))
    for_me, for_them = trade.compare(mine, theirs)
    # Case does not matter; another language is another card.
    assert [i["code"] for i in for_me] == ["amde-de001"]
    assert [i["code"] for i in for_them] == ["AMDE-DE010"]
    assert trade.describe(for_me[0]) == "2× One (amde-de001)"


@pytest.mark.parametrize("text", ["", "[]", '{"format": "other"}', "not json"])
def test_not_a_trade_list(text):
    with pytest.raises(ValueError):
        trade.from_json(text)


def test_text_for_a_chat():
    text = trade.to_text(trade.TradeList(
        "yugioh", created="2026-12-05",
        offers=[{"code": "AMDE-DE001", "name": "One", "set": "Amazing Defenders",
                 "rarity": "Rare", "first_edition": True}],
        wants=[{"code": "AMDE-DE002", "name": "Two", "set": "Amazing Defenders"}]),
        "Yu-Gi-Oh!")
    assert text.splitlines() == [
        "Yu-Gi-Oh!: trade list (2026-12-05)", "", "Offering (1):", "[Amazing Defenders]",
        "- One (AMDE-DE001, Rare, 1st Edition)", "", "Looking for (1):",
        "[Amazing Defenders]", "- Two (AMDE-DE002)"]

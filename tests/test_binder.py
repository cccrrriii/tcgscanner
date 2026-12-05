import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from tcgscanner import binder
except (ImportError, ValueError):
    pytest.skip("GTK 4 / libadwaita not installed", allow_module_level=True)

from tcgscanner.collection import Card


def card(code, name="Card", price=None, quantity=1, set_name="Set"):
    return Card(code=code, name=name, set=set_name, price=price, quantity=quantity)


@pytest.mark.parametrize("code,number", [
    ("AMDE-DE018", 18), ("OBF 094/197", 94), ("25/185", 25), ("TG05/TG30", 5),
    ("LOB-E001", 1),
])
def test_card_number(code, number):
    assert binder.card_number(code)[0] == number


def test_card_number_without_digits_sorts_last():
    assert binder.card_number("???") > binder.card_number("X-999")


def test_sort_cards():
    cards = [card("S-003", "Gamma", 0.5), card("S-001", "beta", None),
             card("S-002", "Alpha", 2.0), card("S-010", "Delta", 0.5)]
    codes = lambda how: [c.code for c in binder.sort_cards(cards, how)]
    assert codes("number") == ["S-001", "S-002", "S-003", "S-010"]
    # Equal prices by number; cards without a price at the end
    assert codes("price-desc") == ["S-002", "S-003", "S-010", "S-001"]
    assert codes("price-asc") == ["S-003", "S-010", "S-002", "S-001"]
    assert codes("name") == ["S-002", "S-001", "S-010", "S-003"]


def test_sort_by_number_groups_sets():
    cards = [card("B-001", set_name="Beta"), card("A-002", set_name="Alpha"),
             card("A-001", set_name="alpha")]
    assert [c.code for c in binder.sort_cards(cards, "number")] == ["A-001", "A-002", "B-001"]


def test_money_and_summary():
    assert binder.money(None) == "–"
    assert binder.money(0.1) == "0,10 €"
    assert binder.money(1234.5) == "1 234,50 €"
    cards = [card("S-1", price=0.5, quantity=2), card("S-2"), card("S-3", price=0.25)]
    assert binder.summary(cards) == "4 cards · 1,25 €"
    assert binder.summary([card("S-1")]) == "1 card"


def test_card_rect_keeps_the_aspect():
    rect = binder._card_rect(100, 200, 88 / 63, 5)
    assert rect.get_width() == pytest.approx(90)
    assert rect.get_height() == pytest.approx(90 * 88 / 63)
    assert rect.get_x() == pytest.approx(5)

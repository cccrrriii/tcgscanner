import pytest

openpyxl = pytest.importorskip("openpyxl")

from tcgscanner import collection
from tcgscanner.collection import Card


@pytest.fixture(autouse=True)
def data_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


def card(code="AMDE-DE018", **kwargs):
    defaults = {"name": "Expurrely Noir", "english": "Expurrely Noir",
                "set": "Amazing Defenders", "rarity": "Super Rare", "language": "de",
                "edition": True, "price": 0.15, "price_date": "2026-12-05",
                "market": "https://example.org/card",
                "image": "/home/me/Pictures/TCGScanner/AMDE-DE018_Expurrely-Noir.png"}
    defaults.update(kwargs)
    return Card(code=code, **defaults)


def test_new_workbook_has_all_columns(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    cards = collection.add(path, [card()], variants=["Normal", "Holo"])
    assert path.name == "collection-yugioh.xlsx"
    assert len(cards) == 1 and cards[0].quantity == 1 and cards[0].edition
    assert cards[0].market == "https://example.org/card"
    assert cards[0].image.endswith("AMDE-DE018_Expurrely-Noir.png")
    workbook = openpyxl.load_workbook(path)
    assert workbook.sheetnames == ["Overview", "Cards"]
    headers = [c.value for c in workbook["Cards"][1]]
    assert headers == [column.header for column in collection.COLUMNS]
    value = workbook["Cards"].cell(2, headers.index("Value (€)") + 1).value
    assert value.startswith("=IF(")
    assert workbook["Overview"]["A2"].value == "Amazing Defenders"
    assert workbook["Overview"]["C2"].value.startswith("=SUMIF(")


def test_same_card_raises_quantity(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [card(quantity=2)])
    cards = collection.add(path, [card(price=0.20), card("AMDE-DE060", name="Xyz-Wiedergeburt")])
    assert [(c.code, c.quantity) for c in cards] == [("AMDE-DE018", 3), ("AMDE-DE060", 1)]
    assert cards[0].price == pytest.approx(0.20)
    # Other rarity or no 1st edition: another printing, another row.
    cards = collection.add(path, [card(rarity="Collector's Rare"), card(edition=False)])
    assert len(cards) == 4
    assert collection.quantities(cards)[card().key] == 3


def test_user_edits_are_kept(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [card()])
    workbook = openpyxl.load_workbook(path)
    sheet = workbook["Cards"]
    headers = [c.value for c in sheet[1]]
    sheet.cell(2, headers.index("Condition") + 1, "Near Mint")
    sheet.cell(2, headers.index("Name") + 1, "Expurrely Noir (mine)")
    sheet.cell(1, len(headers) + 1, "My Column")
    sheet.cell(2, len(headers) + 1, "keep me")
    sheet.move_range("A1:A2", cols=len(headers) + 1)  # the user moved Set Number to the end
    workbook.save(path)

    cards = collection.add(path, [card(), card("AMDE-DE060")])
    first = next(c for c in cards if c.code == "AMDE-DE018")
    assert first.quantity == 2 and first.condition == "Near Mint"
    assert first.name == "Expurrely Noir (mine)"
    sheet = openpyxl.load_workbook(path)["Cards"]
    headers = [c.value for c in sheet[1]]
    assert headers.count("Set Number") == 1 and headers[-1] == "Set Number"
    assert sheet.cell(2, headers.index("My Column") + 1).value == "keep me"


def test_busy_workbook_keeps_cards_for_later(tmp_path):
    path = collection.path_for(tmp_path, "pokemon")
    collection.add(path, [card("OBF 094/197", name="Puppance", edition=False)])
    lock = tmp_path / ".~lock.collection-pokemon.xlsx#"
    lock.write_text("me")
    with pytest.raises(collection.Busy):
        collection.add(path, [card("OBF 095/197", name="Lepumentas", edition=False)])
    assert collection.pending_count(path) == 1
    assert len(collection.load(path)) == 1
    lock.unlink()
    cards = collection.add(path, [])
    assert [c.name for c in cards] == ["Puppance", "Lepumentas"]
    assert collection.pending_count(path) == 0


def test_load_missing_file(tmp_path):
    assert collection.load(tmp_path / "nothing.xlsx") == []


def test_update_user_fields_and_price(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    cards = collection.add(path, [card(), card("AMDE-DE060", name="Xyz-Wiedergeburt")])
    cards = collection.update(path, [
        (cards[0], {"condition": "Near Mint", "location": "Binder 1", "quantity": 4}),
        (cards[1], {"price": 0.5, "price_date": "2026-12-06", "notes": ""}),
    ])
    assert (cards[0].condition, cards[0].location, cards[0].quantity) == ("Near Mint", "Binder 1", 4)
    assert cards[1].price == pytest.approx(0.5) and cards[1].price_date == "2026-12-06"


def test_update_finds_moved_rows(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    cards = collection.add(path, [card(), card("AMDE-DE060")])
    workbook = openpyxl.load_workbook(path)
    workbook["Cards"].insert_rows(2)  # the user added a row above
    workbook.save(path)
    cards = collection.update(path, [(cards[1], {"notes": "found"})])
    assert next(c for c in cards if c.code == "AMDE-DE060").notes == "found"


def test_remove_moves_rows_up(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    cards = collection.add(path, [card(), card("AMDE-DE060", price=0.5, quantity=2),
                                  card("AMDE-DE036", price=0.25)])
    cards = collection.remove(path, cards[0])
    assert [c.code for c in cards] == ["AMDE-DE060", "AMDE-DE036"]
    assert cards[0].market == "https://example.org/card" and cards[0].row == 2
    sheet = openpyxl.load_workbook(path)["Cards"]
    headers = [c.value for c in sheet[1]]
    value = sheet.cell(2, headers.index("Value (€)") + 1).value
    assert "H2*I2" in value
    assert sheet.cell(4, 1).value is None


def test_card_id_column(tmp_path):
    path = collection.path_for(tmp_path, "pokemon")
    cards = collection.add(path, [card("OBF 094/197", card_id="sv03-094", edition=False)])
    assert cards[0].card_id == "sv03-094"


def test_own_price_is_kept(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    [saved] = collection.add(path, [card(rarity="Collector's Rare")])
    own = "2026-12-06" + collection.OWN_PRICE
    [saved] = collection.update(path, [(saved, {"price": 12.5, "price_date": own})])
    assert saved.price == 12.5 and saved.own_price and saved.price_date == own

    # A price update or scanning the card again does not overwrite it …
    [saved] = collection.update(path, [(saved, {"price": 0.29, "price_date": "2026-12-07"})])
    assert saved.price == 12.5 and saved.own_price
    [saved] = collection.add(path, [card(rarity="Collector's Rare", price=0.29)])
    assert saved.quantity == 2 and saved.price == 12.5 and saved.own_price

    # … but emptying it brings the looked-up price back with the next update.
    [saved] = collection.update(path, [(saved, {"price": None, "price_date": ""})])
    assert saved.price is None and not saved.own_price
    [saved] = collection.update(path, [(saved, {"price": 0.29, "price_date": "2026-12-07"})])
    assert saved.price == 0.29 and saved.price_date == "2026-12-07"


def test_back_image_is_kept_and_removed(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [card()])
    back = str(tmp_path / "Rückseite AMDE-DE018.png")
    cards = collection.update(path, [(collection.load(path)[0], {"back": back})])
    assert cards[0].back == back
    headers = [c.value for c in openpyxl.load_workbook(path)["Cards"][1]]
    assert headers[-1] == "Back Image"
    cards = collection.update(path, [(cards[0], {"back": ""})])
    assert cards[0].back == ""


def test_added_card_brings_its_back(tmp_path):
    path = collection.path_for(tmp_path, "yugioh")
    first = str(tmp_path / "first_back.png")
    [saved] = collection.add(path, [card(back=first)])
    assert saved.back == first
    # Adding it again without a back keeps the one there; a new back replaces it.
    [saved] = collection.add(path, [card()])
    assert saved.back == first and saved.quantity == 2
    second = str(tmp_path / "second_back.png")
    [saved] = collection.add(path, [card(back=second)])
    assert saved.back == second

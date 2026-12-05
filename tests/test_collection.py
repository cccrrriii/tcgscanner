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

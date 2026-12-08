from dataclasses import replace

import numpy as np
import pytest

openpyxl = pytest.importorskip("openpyxl")

from tcgscanner import collection, pipeline, pngmeta, recheck
from tcgscanner.collection import Card
from tcgscanner.games import GAMES, CardInfo
from tcgscanner.pipeline import CardResult, save_card


@pytest.fixture(autouse=True)
def data_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


@pytest.fixture
def game(monkeypatch):
    game = GAMES["yugioh"]
    monkeypatch.setattr(game, "read_first_edition", lambda image: None)
    monkeypatch.setattr(game, "price", lambda info, variant="", max_age=0: None)
    return game


CARDS = {
    "OP20-DE019": CardInfo("Falsche Karte", "OP20-DE019", set_name="OTS Tournament Pack 20",
                           rarity="Common", language="de", english_name="Wrong Card",
                           card_id="1"),
    "RATE-DESE1": CardInfo("Richtige Karte", "RATE-DESE1", set_name="Raging Tempest SE",
                           rarity="Super Rare", language="de", english_name="Right Card",
                           card_id="2", rarities=["Super Rare"]),
    "AMDE-DE018": CardInfo("Expurrely Noir", "AMDE-DE018", set_name="Amazing Defenders",
                           rarity="Super Rare", language="de", card_id="3"),
}


def saved(tmp_path, game, code, reads):
    """A saved card whose image the (faked) OCR reads as `reads`."""
    image = np.full((86, 59, 4), 255, np.uint8)
    image[40, 30, :3] = len(reads)  # tell the images apart
    info = CardResult(image=image[:, :, :3], info=CARDS[code], game=game).png_info()
    path = save_card(image, tmp_path / "pictures", game.filename(CARDS[code]), info)
    return path, reads


def collection_card(code, image, **kwargs):
    info = CARDS[code]
    values = {"name": info.name, "english": info.english_name, "set": info.set_name,
              "rarity": info.rarity, "language": "DE", "price": 1.0,
              "price_date": "2026-12-01", "image": str(image), "card_id": info.card_id}
    return Card(code=code, **{**values, **kwargs})


def fake_reading(monkeypatch, game, reads: dict):
    """OCR returns reads[marker] for the image marked by `saved`."""
    monkeypatch.setattr(game, "read_codes", lambda image: reads.get(int(image[40, 30, 0]), []))
    monkeypatch.setattr(game, "lookup", lambda code: CARDS.get(code))
    monkeypatch.setattr(game, "identify_by_name", lambda image, hints: None)


def test_check_finds_cards_read_wrongly(tmp_path, monkeypatch, game):
    wrong, _ = saved(tmp_path, game, "OP20-DE019", "RATE-DESE1")
    right, _ = saved(tmp_path, game, "AMDE-DE018", "AMDE-DE018x")
    fake_reading(monkeypatch, game, {len("RATE-DESE1"): ["RATE-DESE1"],
                                     len("AMDE-DE018x"): ["AMDE-DE018"]})
    cards = [collection_card("OP20-DE019", wrong), collection_card("AMDE-DE018", right),
             collection_card("AMDE-DE018", tmp_path / "missing.png", rarity="Rare")]
    seen = []
    changes, unchecked = recheck.check(game, cards, progress=lambda n, total: seen.append(n))
    assert seen == [1, 2, 3] and unchecked == 1
    assert len(changes) == 1
    change = changes[0]
    assert change.card is cards[0] and not change.name_only
    assert (change.new.code, change.new.name, change.new.set) == (
        "RATE-DESE1", "Richtige Karte", "Raging Tempest SE")
    assert change.new.rarity == "Super Rare" and change.new.card_id == "2"
    assert change.new.price is None


def test_apply_corrects_row_file_and_image_info(tmp_path, monkeypatch, game):
    wrong, _ = saved(tmp_path, game, "OP20-DE019", "x")
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [collection_card("AMDE-DE018", tmp_path / "other.png"),
                          collection_card("OP20-DE019", wrong, quantity=2)])
    cards = collection.load(path)
    collection.update(path, [(cards[1], {"notes": "from the box"})])
    cards = collection.load(path)
    change = recheck.Change(cards[1], recheck._new_card(game, cards[1], CARDS["RATE-DESE1"]))
    change.new.price, change.new.price_date = 4.5, "2026-12-08"

    cards = recheck.apply(path, game, [change])
    assert [c.code for c in cards] == ["AMDE-DE018", "RATE-DESE1"]
    new = cards[1]
    assert new.name == "Richtige Karte" and new.set == "Raging Tempest SE"
    assert new.quantity == 2 and new.notes == "from the box"
    assert new.price == pytest.approx(4.5)
    assert not wrong.exists()
    image = tmp_path / "pictures" / f"{game.filename(CARDS['RATE-DESE1'])}.png"
    assert new.image == str(image)
    info = pngmeta.card_info(image.read_bytes())
    assert info["code"] == "RATE-DESE1" and info["name"] == "Richtige Karte"
    assert image.read_bytes().count(pngmeta.KEYWORD.encode()) == 1


def test_apply_merges_with_the_card_already_there(tmp_path, game):
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [collection_card("RATE-DESE1", ""),
                          collection_card("OP20-DE019", "", quantity=2),
                          collection_card("AMDE-DE018", "")])
    cards = collection.load(path)
    change = recheck.Change(cards[1], recheck._new_card(game, cards[1], CARDS["RATE-DESE1"]))
    cards = recheck.apply(path, game, [change])
    assert [(c.code, c.quantity) for c in cards] == [("RATE-DESE1", 3), ("AMDE-DE018", 1)]
    sheet = openpyxl.load_workbook(path)["Cards"]
    headers = [c.value for c in sheet[1]]
    formula = sheet.cell(3, headers.index("Value (€)") + 1).value
    assert formula.startswith("=IF(") and formula.endswith('3,"")')  # names its own row


def test_apply_on_busy_workbook_changes_nothing(tmp_path, game):
    wrong, _ = saved(tmp_path, game, "OP20-DE019", "x")
    path = collection.path_for(tmp_path, "yugioh")
    collection.add(path, [collection_card("OP20-DE019", wrong)])
    card = collection.load(path)[0]
    path.with_name(f".~lock.{path.name}#").write_text("")
    with pytest.raises(collection.Busy):
        recheck.apply(path, game, [recheck.Change(card, recheck._new_card(
            game, card, CARDS["RATE-DESE1"]))])
    assert wrong.exists()


def test_replace_card_info_jpeg(tmp_path):
    image = np.full((40, 30, 3), 128, np.uint8)
    path = save_card(image, tmp_path, "card", {"code": "A-1", "name": "Old"}, "jpg")
    data = pngmeta.replace_card_info(path.read_bytes(), {"code": "B-2", "name": "New"})
    assert pngmeta.card_info(data)["code"] == "B-2"
    assert data.count(pngmeta.KEYWORD.encode()) == 1
    path.write_bytes(data)
    assert pipeline.read_image(path).shape == (40, 30, 3)


def test_changes_carry_scan_and_official_picture(tmp_path, monkeypatch, game):
    from tcgscanner.games import http

    wrong, _ = saved(tmp_path, game, "OP20-DE019", "RATE-DESE1")
    fake_reading(monkeypatch, game, {len("RATE-DESE1"): ["RATE-DESE1"]})
    changes, _ = recheck.check(game, [collection_card("OP20-DE019", wrong)])
    assert changes[0].scan.startswith(b"\x89PNG")
    monkeypatch.setattr(game, "picture_url",
                        lambda info: f"https://example.org/{info.card_id}.jpg")
    monkeypatch.setattr(http, "get_bytes", lambda url: url.encode())
    recheck.add_pictures(game, changes)
    assert changes[0].picture == b"https://example.org/2.jpg"


def test_yugioh_picture_url(monkeypatch):
    from tcgscanner.games import http

    game = GAMES["yugioh"]
    monkeypatch.setattr(http, "get_json", lambda url, params, max_age=None: {"data": [
        {"card_images": [{"image_url_small": "https://images.example/1_small.jpg"}]}]})
    assert game.picture_url(CARDS["RATE-DESE1"]) == "https://images.example/1_small.jpg"
    assert game.picture_url(CARDS["AMDE-DE018"]) == ""  # no English name


def test_name_hints_come_from_the_whole_collection(tmp_path, monkeypatch, game):
    wrong, _ = saved(tmp_path, game, "OP20-DE019", "x")
    fake_reading(monkeypatch, game, {})
    seen = []

    def by_name(image, hints):
        seen.append(hints)
        return CARDS["RATE-DESE1"]

    monkeypatch.setattr(game, "identify_by_name", by_name)
    card = collection_card("OP20-DE019", wrong)
    others = [card, collection_card("RATE-DESE1", ""), collection_card("AMDE-DE018", ""),
              replace(collection_card("AMDE-DE018", ""), code="AMDE-DE020")]
    changes, _ = recheck.check(game, [card], collection_cards=others)
    # Its own set first, then the collection's most common sets; read upright only.
    assert seen == [["OP20-DE019", "AMDE-DE018", "AMDE-DE020", "RATE-DESE1"]]
    assert changes[0].name_only and changes[0].new.code == "RATE-DESE1"


def test_card_whose_name_is_read_stays(tmp_path, monkeypatch, game):
    wrong, _ = saved(tmp_path, game, "OP20-DE019", "x")
    fake_reading(monkeypatch, game, {})
    monkeypatch.setattr(game, "read_name", lambda image: "Falsche Karfe", raising=False)
    monkeypatch.setattr(game, "identify_by_name", lambda image, hints: CARDS["RATE-DESE1"])
    changes, unchecked = recheck.check(game, [collection_card("OP20-DE019", wrong)])
    assert changes == [] and unchecked == 0

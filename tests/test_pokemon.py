from pathlib import Path

import cv2
import numpy as np
import pytest

from tcgscanner import ocr
from tcgscanner.games import GAMES, http
from tcgscanner.games.pokemon import name_similarity, parse_code, parse_number

POKEMON = GAMES["pokemon"]
DATA = Path(__file__).parent / "data"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("094/197", ("094", "197")),
        ("(c} 094/197 >", ("094", "197")),
        ("G094/197", ("094", "197")),  # regulation mark in front
        ("O95 / 197", ("095", "197")),
        ("TG05/TG30", ("TG05", "TG30")),
        ("SV001/SV122", ("SV001", "SV122")),
        ("000/197", None),
        ("Gewicht: 21,5 kg", None),
    ],
)
def test_parse_number(text, expected):
    assert parse_number(text) == expected


def test_parse_code():
    assert parse_code("OBF 094/197") == ("OBF", "094", "197")
    assert parse_code("25/185") == ("", "25", "185")
    assert parse_code("nonsense") is None


def test_name_similarity():
    assert name_similarity("2Lepumentas 1", "Lepumentas") > 0.8
    assert name_similarity("Puppance", "Baltoy") < 0.5


def card_from_strips(name: str, height: int) -> np.ndarray:
    """A card image with only the real name and number strips of a 300 dpi scan."""
    top = cv2.imread(str(DATA / f"pokemon_{name}_top.png"))
    bottom = cv2.imread(str(DATA / f"pokemon_{name}_bottom.png"))
    middle = np.full((height - len(top) - len(bottom), top.shape[1], 3), 200, np.uint8)
    return np.vstack([top, middle, bottom])


@pytest.mark.skipif(not ocr.available(), reason="tesseract not installed")
@pytest.mark.parametrize("name,height,codes", [
    ("puppance", 1040, ["OBF 094/197"]),
    ("lepumentas", 1042, ["095/197", "OBF 095/197"]),
])
def test_read_codes(name, height, codes):
    read = POKEMON.read_codes(card_from_strips(name, height))
    assert read and read[0] in codes
    assert max(name_similarity(t, name) for t in POKEMON._titles[read[0]]) > 0.8


SETS = [
    {"id": "sv03", "name": "Obsidian Flames", "cardCount": {"total": 230, "official": 197}},
    {"id": "xy7", "name": "Ancient Origins", "cardCount": {"total": 100, "official": 98}},
    {"id": "other", "name": "Same size", "cardCount": {"total": 197, "official": 197}},
]


def set_detail(language, names):
    return {"id": "sv03", "name": {"en": "Obsidian Flames", "de": "Obsidian Flammen"}.get(
                language, "Obsidian Flames"),
            "abbreviation": {"official": "OBF"}, "cardCount": {"official": 197},
            "cards": [{"id": f"sv03-{n}", "localId": n, "name": name}
                      for n, name in names.items()]}


@pytest.fixture
def fake_tcgdex(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    english = {"094": "Baltoy", "095": "Claydol"}
    german = {"094": "Puppance", "095": "Lepumentas"}
    responses = {
        "/en/sets": SETS,
        "/en/sets/sv03": set_detail("en", english),
        "/de/sets/sv03": set_detail("de", german),
        "/en/sets/other": {"id": "other", "name": "Same size", "cardCount": {"official": 197},
                           "cards": [{"id": "other-094", "localId": "94", "name": "Pikachu"}]},
        "/en/cards/sv03-094": {"name": "Baltoy", "rarity": "Common"},
        "/en/cards/sv03-095": {"name": "Claydol", "rarity": "Rare", "pricing": {"cardmarket": {
            "updated": "2026-12-04T15:42:06.753Z", "trend": 0.04, "avg30": 0.05,
            "trend-holo": 0.19}}},
    }

    def get_json(url, params, min_interval=0.1, max_age=None):
        key = url.split("/v2", 1)[1]
        if key not in responses:
            raise http.NotFound(url)
        return responses[key]

    monkeypatch.setattr(http, "get_json", get_json)
    POKEMON._titles.clear()


def test_lookup_by_abbreviation_and_title(fake_tcgdex):
    POKEMON._titles["OBFD 094/197"] = ["Puppance"]
    info = POKEMON.lookup("OBFD 094/197")
    assert info.name == "Puppance" and info.language == "de"
    assert info.code == "OBF 094/197" and info.english_name == "Baltoy"
    assert info.set_name == "Obsidian Flammen" and info.rarity == "Common"
    assert POKEMON.filename(info) == "OBF-094-197_Puppance"


def test_lookup_without_abbreviation_uses_the_title(fake_tcgdex):
    # Two sets have 197 cards: the name read from the card decides.
    POKEMON._titles["94/197"] = ["Pikachu"]
    assert POKEMON.lookup("94/197").name == "Pikachu"
    POKEMON._titles["094/197"] = ["Puppanse"]
    assert POKEMON.lookup("094/197").name == "Puppance"


def test_lookup_unknown(fake_tcgdex):
    assert POKEMON.lookup("OBF 250/197") is None
    assert POKEMON.lookup("TG05/TG30") is None


def test_price_by_variant(fake_tcgdex):
    POKEMON._titles["OBF 095/197"] = ["Lepumentas"]
    info = POKEMON.lookup("OBF 095/197")
    assert info.card_id == "sv03-095"
    assert POKEMON.price(info).value == pytest.approx(0.04)
    assert POKEMON.price(info, "Reverse Holo").value == pytest.approx(0.19)
    assert POKEMON.price(info).date == "2026-12-04"
    assert POKEMON.market_url(info).endswith("searchString=Claydol")
    no_prices = POKEMON.lookup("OBF 094/197")
    assert POKEMON.price(no_prices) is None


def test_price_without_card_id_looks_the_card_up(fake_tcgdex):
    from tcgscanner.games import CardInfo

    info = CardInfo("Lepumentas", "OBF 095/197")
    assert POKEMON.price(info).value == pytest.approx(0.04)


def test_set_list(fake_tcgdex):
    cards = POKEMON.set_list("OBF 094/197", "de", "sv03-094")
    assert [(c.number, c.name, c.code) for c in cards] == [
        ("094", "Puppance", "OBF 094/197"), ("095", "Lepumentas", "OBF 095/197")]
    assert all(c.main for c in cards)
    assert POKEMON.number("OBF 094/197") == "094"


def test_set_list_marks_secret_rares(fake_tcgdex, monkeypatch):
    detail = set_detail("en", {"094": "Baltoy", "230": "Energy"})
    detail["cards"][0]["image"] = "https://assets.tcgdex.net/en/sv/sv03/094"
    monkeypatch.setattr(http, "get_json", lambda url, params, min_interval=0.1,
                        max_age=None: detail)
    cards = POKEMON.set_list("OBF 094/197", "en", "sv03-094")
    assert [c.main for c in cards] == [True, False]
    assert cards[0].image.endswith("/094/low.png") and cards[1].image == ""


def test_set_list_language_from_the_set_name(fake_tcgdex):
    # A row without its language (or card id) still gets the German list:
    # its set name is German.
    for card_id in ("sv03-094", ""):
        cards = POKEMON.set_list("OBF 094/197", "", card_id, set_name="Obsidian Flammen")
        assert [c.name for c in cards] == ["Puppance", "Lepumentas"]
    cards = POKEMON.set_list("OBF 094/197", "de", "sv03-094", set_name="Obsidian Flames")
    assert [c.name for c in cards] == ["Baltoy", "Claydol"]


def test_set_list_english_picture_stands_in(fake_tcgdex, monkeypatch):
    english = set_detail("en", {"094": "Baltoy", "095": "Claydol"})
    german = set_detail("de", {"094": "Puppance", "095": "Lepumentas"})
    for card in english["cards"]:
        card["image"] = f"https://assets.tcgdex.net/en/sv/sv03/{card['localId']}"
    german["cards"][0]["image"] = "https://assets.tcgdex.net/de/sv/sv03/094"
    details = {"en": english, "de": german}
    monkeypatch.setattr(POKEMON, "_set", lambda set_id, language, max_age=None:
                        details.get(language, {}))
    cards = POKEMON.set_list("OBF 094/197", "de", "sv03-094")
    assert [c.image for c in cards] == ["https://assets.tcgdex.net/de/sv/sv03/094/low.png",
                                        "https://assets.tcgdex.net/en/sv/sv03/095/low.png"]

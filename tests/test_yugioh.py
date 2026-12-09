from pathlib import Path

import cv2
import numpy as np
import pytest

from tcgscanner import ocr
from tcgscanner.games import GAMES, CardInfo, http, sanitize_filename
from tcgscanner.games.yugioh import parse_code, prefix_variants

YGO = GAMES["yugioh"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("LOB-DE001", ("LOB", "DE", "001")),
        ("xx LOB-EN0O1 yy", ("LOB", "EN", "001")),
        ("SDK-G004", ("SDK", "G", "004")),
        ("MP19-EN123", ("MP19", "EN", "123")),
        ("SDY - 006", ("SDY", "", "006")),
        ("RA01-DE042\n", ("RA01", "DE", "042")),
        ("LOB-DEOO01", ("LOB", "DE", "001")),
        ("-7AMDE-DE052", ("AMDE", "DE", "052")),
        ("RATE-DESE1", ("RATE", "DE", "SE1")),  # Special Edition
        ("RATE-ENSP4", ("RATE", "EN", "SP4")),
        ("LOB-DE1001", None),
        ("1234-5678", None),
        ("ATK/2500 DEF/2100", None),
    ],
)
def test_parse_code(text, expected):
    assert parse_code(text) == expected


def test_sanitize_filename():
    assert sanitize_filename("LOB-DE001_Blauäugiger w. Drache") == "LOB-DE001_Blauäugiger-w.-Drache"
    assert sanitize_filename('a/b:c*?"<>|') == "a-bc"
    assert sanitize_filename("///") == "card"


def fake_api(responses):
    def get_json(url, params, min_interval=0.1, max_age=None):
        key = (url.rsplit("/", 1)[1], tuple(sorted(params.items())))
        if key not in responses:
            raise http.NotFound(url)
        return responses[key]
    return get_json


BEWD = {"id": 89631139, "name": "Blue-Eyes White Dragon", "set_name": "Legend of Blue Eyes White Dragon",
        "set_code": "LOB-EN001", "set_rarity": "Ultra Rare"}


def test_lookup_german_name(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardsetsinfo.php", (("setcode", "LOB-EN001"),)): BEWD,
        ("cardinfo.php", (("id", "89631139"), ("language", "de"))): {"data": [{"name": "Blauäugiger w. Drache"}]},
    }))
    info = YGO.lookup("LOB-DE001")
    assert info.name == "Blauäugiger w. Drache"
    assert info.english_name == "Blue-Eyes White Dragon"
    assert info.code == "LOB-DE001" and info.language == "de"
    assert info.rarity == "Ultra Rare"
    assert YGO.filename(info) == "LOB-DE001_Blauäugiger-w.-Drache"
    assert YGO.filename(info, ["code"]) == "LOB-DE001"
    assert YGO.filename(info, ["code", "name", "rarity"]) == "LOB-DE001_Blauäugiger-w.-Drache_Ultra-Rare"
    assert YGO.filename(info, ["name", "code"]) == "Blauäugiger-w.-Drache_LOB-DE001"
    assert YGO.filename(info, []) == "LOB-DE001"


def test_lookup_falls_back_to_english(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardsetsinfo.php", (("setcode", "LOB-EN001"),)): BEWD,
    }))
    info = YGO.lookup("LOB-G001")
    assert info.name == "Blue-Eyes White Dragon" and info.language == "en"


def test_lookup_old_code_without_language(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardsetsinfo.php", (("setcode", "SDY-006"),)): dict(BEWD, set_code="SDY-006"),
    }))
    assert YGO.lookup("SDY-006").name == "Blue-Eyes White Dragon"


def test_lookup_unknown(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({}))
    assert YGO.lookup("XXX-DE999") is None


def test_prefix_variants():
    assert prefix_variants("LOB")[0] == "LOB"
    assert set(prefix_variants("RAO1")) >= {"RA01", "RAO1"}
    assert "RA01" in prefix_variants("RAOQ1")
    assert prefix_variants("PAMDE")[0] == "AMDE"
    assert "SDJ" in prefix_variants("SDI")  # an old German Starter Deck: Joey card


def test_lookup_corrects_ocr_confusion(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardsetsinfo.php", (("setcode", "RA01-EN042"),)): dict(BEWD, set_code="RA01-EN042"),
    }))
    assert YGO.lookup("RAO1-DE042").code == "RA01-DE042"


def test_lookup_lists_every_rarity_of_the_code(monkeypatch):
    memory = {"id": 29599813, "name": "Purrely Pretty Memory", "set_name": "Amazing Defenders",
              "set_code": "AMDE-EN022", "set_rarity": "Ultra Rare"}
    card = {"data": [{"name": "Purrely Pretty Memory", "card_sets": [
        {"set_code": "AMDE-EN022", "set_rarity": "Collector's Rare"},
        {"set_code": "AMDE-EN022", "set_rarity": "Ultra Rare"},
        {"set_code": "RA03-EN001", "set_rarity": "Secret Rare"},
    ]}]}
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardsetsinfo.php", (("setcode", "AMDE-EN022"),)): memory,
        ("cardinfo.php", (("id", "29599813"),)): card,
    }))
    info = YGO.lookup("AMDE-DE022")
    assert info.name == "Purrely Pretty Memory"  # no German name in the database
    assert info.rarities == ["Ultra Rare", "Collector's Rare"]


def wiki_query(code, prop="German name"):
    query = f"[[Card number::{code}]]|?Set contains|?Rarity|limit=5"
    if prop:
        query += f"|?Set contains.{prop}=Name"
    return ("api.php", (("action", "ask"), ("format", "json"), ("query", query)))


def test_lookup_from_yugipedia(monkeypatch):
    monkeypatch.setattr(http, "get_json", fake_api({
        wiki_query("AMDE-DE022"): {"query": {"results": {
            "Set Card Lists:Amazing Defenders (TCG-DE)# 9c4a": {"printouts": {
                "Set contains": [{"fulltext": "Purrely Pretty Memory"}],
                "Rarity": [{"fulltext": "Ultra Rare"}, {"fulltext": "Collector's Rare"}],
                "Name": ["Schöne Purrely-Erinnerung"],
            }}}}},
    }))
    info = YGO.lookup("AMDE-DE022")
    assert info.name == "Schöne Purrely-Erinnerung" and info.language == "de"
    assert info.english_name == "Purrely Pretty Memory"
    assert info.set_name == "Amazing Defenders"
    assert info.rarities == ["Ultra Rare", "Collector's Rare"]


def test_german_name_from_yugipedia_when_ygoprodeck_has_none(monkeypatch):
    memory = {"id": 29599813, "name": "Purrely Pretty Memory", "set_name": "Amazing Defenders",
              "set_code": "AMDE-EN022", "set_rarity": "Ultra Rare"}
    monkeypatch.setattr(http, "get_json", fake_api({
        wiki_query("AMDE-DE022"): {"query": {"results": []}},  # number not on the wiki
        ("cardsetsinfo.php", (("setcode", "AMDE-EN022"),)): memory,
        ("api.php", (("action", "ask"), ("format", "json"),
                     ("query", "[[Purrely Pretty Memory]]|?German name"))): {"query": {"results": {
            "Purrely Pretty Memory": {"printouts": {"German name": ["Schöne Purrely-Erinnerung"]}}}}},
    }))
    info = YGO.lookup("AMDE-DE022")
    assert info.name == "Schöne Purrely-Erinnerung" and info.language == "de"
    assert info.rarity == "Ultra Rare"


def test_lookup_without_yugipedia(monkeypatch):
    def offline_wiki(url, params, min_interval=0.1, max_age=None):
        if "yugipedia" in url:
            raise OSError("network down")
        return fake_api({("cardsetsinfo.php", (("setcode", "LOB-EN001"),)): BEWD})(url, params)
    monkeypatch.setattr(http, "get_json", offline_wiki)
    info = YGO.lookup("LOB-DE001")
    assert info.english_name == "Blue-Eyes White Dragon"


DATA = Path(__file__).parent / "data"


def edition_card(strip):
    """A 600 dpi card with only the real passcode / edition strip of a scan."""
    card = np.full((2041, 1400, 3), 120, np.uint8)
    card[1918:1918 + strip.shape[0], 28:28 + strip.shape[1]] = strip
    return card


@pytest.mark.skipif(not ocr.available(), reason="tesseract not installed")
def test_read_first_edition():
    strip = cv2.imread(str(DATA / "yugioh_edition.png"))  # "26708437 1. Auflage" on magenta
    assert YGO.read_first_edition(edition_card(strip)) is True
    plain = strip.copy()  # the same card without "1. Auflage": an unlimited print
    plain[:, 235:475] = cv2.resize(strip[:, 480:560], (240, strip.shape[0]))
    assert YGO.read_first_edition(edition_card(plain)) is False


def test_price_and_market_url(monkeypatch):
    prices = {"cardmarket_price": "0.15", "tcgplayer_price": "0.34"}
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardinfo.php", (("name", "Expurrely Noir"),)): {"data": [{"card_prices": [prices]}]},
    }))
    info = CardInfo("Expurrely Noir", "AMDE-DE018", english_name="Expurrely Noir")
    assert YGO.price(info).value == pytest.approx(0.15)
    assert YGO.market_url(info).endswith("YuGiOh/Products/Search?searchString=Expurrely+Noir")
    assert YGO.price(CardInfo("Unknown", "X-001", english_name="Unknown")) is None


def wiki_row(number, english, german, rarity):
    return {"printouts": {"Card number": [number],
                          "Set contains": [{"fulltext": english}],
                          "Name": [german] if german else [],
                          "Rarity": [{"fulltext": rarity}]}}


def test_set_list(monkeypatch):
    rows = {
        "a": wiki_row("AMDE-DE002", "Purrely (card)", "", "Common"),
        "b": wiki_row("AMDE-DE001", "Rescue-ACE Impulse", "Rettungs-ASS Impuls", "Super Rare"),
        "c": wiki_row("AMDE-DE001", "Rescue-ACE Impulse", "Rettungs-ASS Impuls", "Super Rare"),
        "d": wiki_row("AMDE-DE0010", "Not a card number", "", ""),
    }

    def get_json(url, params, min_interval=0.1, max_age=None):
        assert "[[Card number::~AMDE-DE*]]" in params["query"]
        assert "German name" in params["query"] and max_age
        return {"query": {"results": rows}}

    monkeypatch.setattr(http, "get_json", get_json)
    cards = YGO.set_list("AMDE-DE041", "de")
    assert [(c.number, c.name, c.rarity) for c in cards] == [
        ("001", "Rettungs-ASS Impuls", "Super Rare"), ("002", "Purrely", "Common")]
    assert cards[0].code == "AMDE-DE001" and all(c.main for c in cards)
    assert YGO.number("AMDE-DE041") == "041"


def test_read_code_whose_last_digit_touches_a_link_arrow():
    """The "2" of AMDE-DE052 (Isolde) touches the Link arrow beside it and dropped
    out of the line: it was read as AMDE-DE005."""
    region = cv2.imread(str(Path(__file__).parent / "data" / "link-code-tail.png"))
    card = np.full((2035, 1396, 3), 90, np.uint8)
    h, w = card.shape[:2]
    y0, x0 = int(0.69 * h), int(0.45 * w)
    card[y0:y0 + region.shape[0], x0:x0 + region.shape[1]] = region
    assert GAMES["yugioh"].read_codes(card)[0] == "AMDE-DE052"


# --- recognising a card by its name ------------------------------------------

def _by_name(monkeypatch, read: str, lookup=None):
    monkeypatch.setattr(YGO, "read_name", lambda card: read)
    looked_up = []

    def fake_lookup(code):
        looked_up.append(code)
        return lookup(code) if lookup else None
    monkeypatch.setattr(YGO, "lookup", fake_lookup)
    return looked_up


def test_name_picks_the_card_of_the_set_read(monkeypatch):
    """The code was misread (AMDE-DE005), the name badly: the set's card list
    still has one card clearly closest to it."""
    from tcgscanner.games.base import SetCard

    looked_up = _by_name(monkeypatch, "ISOLDE HELDIN TWEIER EDLER RITTERGESCHICHTEN",
                         lambda code: CardInfo(name="Isolde", code=code))
    monkeypatch.setattr(YGO, "set_list", lambda code, language: [
        SetCard("005", "AMDE-DE005", "Rettungs-ASS Feuerangreifer"),
        SetCard("052", "AMDE-DE052", "Isolde, Heldin zweier Edler Rittergeschichten"),
    ] if code.startswith("AMDE-DE") and language == "de" else [])
    info = YGO.identify_by_name(np.zeros((10, 10, 3), np.uint8), ["AMDE-DE005"])
    assert info.code == "AMDE-DE052" and looked_up == ["AMDE-DE052"]


def test_name_found_on_yugipedia(monkeypatch):
    """YGOPRODeck lacks many German names: Yugipedia has them. The printing
    is the one in the set the other cards on the scan are from."""
    _by_name(monkeypatch, "SCHONE PURRELY-ERINNERUNG")
    monkeypatch.setattr(YGO, "set_list", lambda code, language: [])
    monkeypatch.setattr(YGO, "_wiki_ask", lambda query, max_age=None: {
        "Purrely Pretty Memory": {"printouts": {"German name": ["Schöne Purrely-Erinnerung"]}},
        "Purrely Pretty Memory (Master Duel)": {
            "printouts": {"German name": ["Schöne Purrely-Erinnerung"]}},
    } if "Purrely" in query else {})
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardinfo.php", (("name", "Purrely Pretty Memory"),)): {"data": [{"card_sets": [
            {"set_code": "MP24-EN100", "set_name": "Tin", "set_rarity": "Prismatic Secret Rare"},
            {"set_code": "AMDE-EN022", "set_name": "Amazing Defenders",
             "set_rarity": "Ultra Rare"},
        ]}]},
    }))
    info = YGO.identify_by_name(np.zeros((10, 10, 3), np.uint8), ["AMDE-DE028"])
    assert info.code == "AMDE-DE022"
    assert info.name == "Schöne Purrely-Erinnerung"
    assert info.english_name == "Purrely Pretty Memory"
    assert info.set_name == "Amazing Defenders" and info.rarity == "Ultra Rare"


def test_name_alike_is_not_taken(monkeypatch):
    _by_name(monkeypatch, "Test Dragon")
    monkeypatch.setattr(YGO, "set_list", lambda code, language: [])
    monkeypatch.setattr(YGO, "_wiki_ask", lambda query, max_age=None: {})
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardinfo.php", (("fname", "Dragon"),)): {"data": [{"name": "Tête de Dragon Y"}]},
        ("cardinfo.php", (("name", "Tête de Dragon Y"),)): {"data": [{"card_sets": [
            {"set_code": "KC01-EN028", "set_name": "Kaiba", "set_rarity": "Common"}]}]},
    }))
    assert YGO.identify_by_name(np.zeros((10, 10, 3), np.uint8), ["LOB-DE001"]) is None


def test_read_name_of_a_real_card():
    """Silver foil letters on a scan: found by their difference from the frame."""
    strip = cv2.imread(str(Path(__file__).parent / "data" / "name-strip.png"))
    card = np.full((2035, 1396, 3), 128, np.uint8)
    from tcgscanner.games.yugioh import NAME_BOX
    y0, x0 = int(NAME_BOX[1] * 2035), int(NAME_BOX[0] * 1396)
    card[y0:y0 + strip.shape[0], x0:x0 + strip.shape[1]] = strip
    assert YGO.read_name(card).upper().startswith("ISOLDE")


def test_special_edition_set_list(monkeypatch):
    """Cards numbered SE1, SE2... are their own set, not part of the main set."""
    asked = []

    def wiki_ask(query, max_age=None):
        asked.append(query)
        return {"a": {"printouts": {"Card number": ["RATE-DESE1"], "Set contains": [
                    {"fulltext": "Number 22: Zombiestein"}], "Name": ["Nummer 22: Zombiestein"]}},
                "b": {"printouts": {"Card number": ["RATE-DE045"], "Set contains": [
                    {"fulltext": "Lightflare Kartian"}], "Name": ["Blumen-Kartian"]}}}

    monkeypatch.setattr(YGO, "_wiki_ask", wiki_ask)
    assert [c.code for c in YGO.set_list("RATE-DESE4", "de")] == ["RATE-DESE1"]
    assert [c.code for c in YGO.set_list("RATE-DE001", "de")] == ["RATE-DE045"]


def test_name_picks_a_special_edition_printing(monkeypatch):
    _by_name(monkeypatch, "PAVIANBROTBAUM")
    monkeypatch.setattr(YGO, "set_list", lambda code, language: [])
    monkeypatch.setattr(YGO, "_wiki_ask", lambda query, max_age=None: {
        "Baobaboon": {"printouts": {"German name": ["Pavianbrotbaum"]}}})
    monkeypatch.setattr(http, "get_json", fake_api({
        ("cardinfo.php", (("name", "Baobaboon"),)): {"data": [{"card_sets": [
            {"set_code": "MP18-EN009", "set_name": "Tin", "set_rarity": "Common"},
            {"set_code": "RATE-ENSE4", "set_name": "Raging Tempest: Special Edition",
             "set_rarity": "Super Rare"}]}]},
    }))
    info = YGO.identify_by_name(np.zeros((10, 10, 3), np.uint8), ["RATE-DE045"])
    assert info.code == "RATE-DESE4"


@pytest.mark.skipif(not ocr.available(), reason="tesseract not installed")
def test_name_of_a_worn_card_sitting_lower():
    # An old, worn card: its crop puts the name below the usual box.
    card = cv2.imread(str(DATA / "worn-card.jpg"))
    assert "WABOKU" in GAMES["yugioh"].read_name(card).upper()

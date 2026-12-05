from tcgscanner import deck
from tcgscanner.collection import Card
from tcgscanner.deck import Deck, DeckCard


def ygo(id, name, kind="effect", limit=None):
    return DeckCard(id=id, name=name, kind=kind, limit=limit)


def test_yugioh_sections_and_rules():
    d = Deck("Test", "yugioh")
    for _ in range(4):
        d.add(ygo("1", "Monster"))
    d.add(ygo("2", "Dragon", kind="xyz"))
    d.add(ygo("3", "Pot", kind="spell", limit=0))
    assert [c.section for c in d.cards] == ["main", "extra", "main"]
    assert d.count("main") == 5 and d.count("extra") == 1
    problems = deck.problems(d)
    assert "The Main Deck needs 40 to 60 cards (5 now)." in problems
    assert "Monster: 4 copies, but it is allowed 3 times." in problems
    assert "Pot: 1 copies, but it is forbidden." in problems
    d.remove(d.cards[0])
    assert d.cards[0].quantity == 3


def test_legal_yugioh_deck_and_ydk():
    d = Deck("Legal", "yugioh")
    for index in range(40):
        d.add(ygo(str(index // 3), f"Card {index // 3}"))
    d.add(ygo("99", "Link", kind="link"))
    d.add(ygo("50", "Side", kind="trap"), "side")
    assert deck.problems(d) == []
    ydk = deck.to_ydk(d).splitlines()
    assert ydk[:3] == ["#created by TCG Scanner", "#main", "0"]
    assert ydk[ydk.index("#extra") + 1] == "99"
    assert ydk[-2:] == ["!side", "50"]


def test_pokemon_rules_and_export():
    d = Deck("Fire", "pokemon")
    pika = DeckCard("sv3-1", "Glurak", kind="Pokemon-basic", english_name="Charizard",
                    set_code="OBF", number="006")
    other_print = DeckCard("sv3-2", "Glurak", kind="Pokemon-basic", english_name="Charizard",
                           set_code="OBF", number="223")
    energy = DeckCard("e-1", "Feuer-Energie", kind="Energy", basic_energy=True,
                      english_name="Fire Energy", set_code="SVE", number="002")
    for _ in range(3):
        d.add(pika)
    for _ in range(2):
        d.add(other_print)
    for _ in range(55):
        d.add(energy)
    problems = deck.problems(d)
    # Five Charizard in two printings break the 4-copy rule; energy may repeat.
    assert problems == ["Glurak: 5 copies, at most 4 are allowed."]
    text = deck.to_text(d)
    assert "Pokémon: 5" in text and "3 Charizard OBF 6" in text and "55 Fire Energy SVE 2" in text
    assert text.endswith("Total Cards: 60\n")


def test_owned_and_missing():
    collection = [Card(code="AMDE-DE022", name="Schöne Purrely-Erinnerung",
                       english="Purrely Pretty Memory", quantity=2),
                  Card(code="X", name="Other", quantity=1)]
    d = Deck("Purrely", "yugioh")
    pretty = DeckCard("29599813", "Purrely Pretty Memory", kind="spell",
                      english_name="Purrely Pretty Memory")
    for _ in range(3):
        d.add(pretty)
    d.add(ygo("5", "Unknown"))
    assert deck.owned(d.cards[0], collection) == 2
    assert [(c.name, n) for c, n in deck.missing(d, collection)] == [
        ("Purrely Pretty Memory", 1), ("Unknown", 1)]


def test_save_and_load(tmp_path):
    d = Deck("Purrely / Test", "yugioh", [DeckCard("1", "One", quantity=2, limit=1)])
    path = deck.save(d, tmp_path / "decks")
    assert path.name == "Purrely  Test.json"
    (tmp_path / "decks" / "broken.json").write_text("{")
    [(loaded_path, loaded)] = deck.load_all(tmp_path / "decks")
    assert loaded_path == path and loaded.name == "Purrely / Test"
    assert loaded.cards[0].quantity == 2 and loaded.cards[0].limit == 1


def test_printings_share_your_copies():
    collection = [Card(code="OBF 094/197", name="Puppance", english="Baltoy", quantity=2)]
    d = Deck("Ground", "pokemon")
    d.add(DeckCard("xy7-31", "Puppance", english_name="Baltoy"))
    d.add(DeckCard("xy7-31", "Puppance", english_name="Baltoy"))
    d.add(DeckCard("xy7-32", "Puppance", english_name="Baltoy"))
    assert deck.needed(d, d.cards[1]) == 3
    assert [(c.id, n) for c, n in deck.missing(d, collection)] == [("xy7-31", 1)]


def test_pokemon_details(monkeypatch):
    from tcgscanner.games import GAMES

    pokemon = GAMES["pokemon"]
    details = {"g1-76": {"name": "Fire Energy", "category": "Energy", "energyType": "Normal",
                         "localId": "76", "set": {"id": "g1"}},
               "sv03-094": {"name": "Baltoy", "category": "Pokemon", "stage": "Basic",
                            "localId": "094", "set": {"id": "sv03"}}}
    monkeypatch.setattr(pokemon, "_card", lambda card_id, language: details[card_id])
    monkeypatch.setattr(pokemon, "_set", lambda set_id, language, max_age=None: {
        "abbreviation": {"official": {"g1": "GEN", "sv03": "OBF"}[set_id]}})
    energy = pokemon.deck_details(DeckCard("g1-76", "Feuer-Energie"))
    assert energy.basic_energy and energy.kind == "Energy" and energy.set_code == "GEN"
    baltoy = pokemon.deck_details(DeckCard("sv03-094", "Puppance"))
    assert baltoy.kind == "Pokemon-basic" and baltoy.english_name == "Baltoy"
    assert (baltoy.set_code, baltoy.number) == ("OBF", "094")


def test_yugioh_search(monkeypatch):
    from tcgscanner.games import GAMES, http

    calls = []

    def get_json(url, params, min_interval=0.1, max_age=None):
        calls.append(params.get("language", "en"))
        if params.get("language") == "de":
            return {"data": [{"id": 55144522, "name": "Topf der Gier", "frameType": "spell",
                              "banlist_info": {"ban_tcg": "Forbidden"},
                              "card_images": [{"image_url_small": "https://x/s.jpg"}]}]}
        return {"data": [{"id": 55144522, "name": "Pot of Greed", "frameType": "spell"},
                         {"id": 1, "name": "A Topf der Gier fan", "frameType": "xyz"}]}

    monkeypatch.setattr(http, "get_json", get_json)
    cards = GAMES["yugioh"].search("Topf der Gier", "de")
    assert calls == ["de", "en"]
    # The German name wins for the same card; names starting with the query first.
    assert [(c.id, c.name, c.limit) for c in cards] == [
        ("55144522", "Topf der Gier", 0), ("1", "A Topf der Gier fan", None)]
    assert cards[1].extra and cards[0].image == "https://x/s.jpg"

"""Decks: the cards, the deck rules of each game, saving and export.

A deck is saved as JSON in the game's folder, ``decks/<name>.json``::

    {"format": "tcgscanner-deck", "version": 1, "name": "Purrely", "game": "yugioh",
     "cards": [{"id": "6983839", "name": "…", "section": "main", "quantity": 3,
                "kind": "spell", "image": "https://…"}, …]}

`id` is the card in the game's database (Yu-Gi-Oh!: the passcode; Pokémon: the
TCGdex id such as "sv03-094"). Pokémon cards also carry `english_name`, `set_code`
("OBF") and `number` for the export to Pokémon TCG Live, and `basic_energy`.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import collection

FORMAT = "tcgscanner-deck"
SECTIONS = {"yugioh": ["main", "extra", "side"], "pokemon": ["main"]}
SECTION_TITLES = {"main": "Main Deck", "extra": "Extra Deck", "side": "Side Deck"}
# Yu-Gi-Oh! frame types that belong in the Extra Deck.
EXTRA_KINDS = ("fusion", "synchro", "xyz", "link")


@dataclass
class DeckCard:
    id: str
    name: str
    section: str = "main"
    quantity: int = 1
    kind: str = ""  # Yu-Gi-Oh! frame type ("effect", "xyz", "spell", …); Pokémon category
    image: str = ""  # picture URL
    english_name: str = ""
    set_code: str = ""  # Pokémon: set abbreviation, e.g. "OBF"
    number: str = ""  # Pokémon: collector number
    basic_energy: bool = False
    limit: int | None = None  # Yu-Gi-Oh! banlist: 0 forbidden, 1 limited, 2 semi-limited

    @property
    def extra(self) -> bool:
        """A Yu-Gi-Oh! card that goes into the Extra Deck."""
        return any(self.kind.startswith(kind) for kind in EXTRA_KINDS)


@dataclass
class Deck:
    name: str
    game: str
    cards: list[DeckCard] = field(default_factory=list)

    def section(self, name: str) -> list[DeckCard]:
        return [card for card in self.cards if card.section == name]

    def count(self, section: str | None = None) -> int:
        return sum(card.quantity for card in self.cards
                   if section is None or card.section == section)

    def add(self, card: DeckCard, section: str | None = None) -> DeckCard:
        """One more copy of `card`; Yu-Gi-Oh! Extra Deck monsters go to the Extra Deck."""
        if section is None:
            section = "extra" if self.game == "yugioh" and card.extra else "main"
        for existing in self.cards:
            if existing.id == card.id and existing.section == section:
                existing.quantity += 1
                return existing
        added = DeckCard(**{**asdict(card), "section": section, "quantity": 1})
        self.cards.append(added)
        return added

    def remove(self, card: DeckCard) -> None:
        """One copy less."""
        card.quantity -= 1
        if card.quantity <= 0:
            self.cards.remove(card)


def to_json(deck: Deck) -> str:
    cards = [{key: value for key, value in asdict(card).items()
              if value not in ("", None, False)} for card in deck.cards]
    return json.dumps({"format": FORMAT, "version": 1, "name": deck.name, "game": deck.game,
                       "cards": cards}, ensure_ascii=False, indent=1)


def from_json(text: str) -> Deck:
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("not a TCG Scanner deck")
    names = {f.name for f in fields(DeckCard)}
    cards = []
    for item in data.get("cards") or []:
        if isinstance(item, dict) and item.get("id") and item.get("name"):
            cards.append(DeckCard(**{k: v for k, v in item.items() if k in names}))
    return Deck(name=str(data.get("name", "Deck")), game=str(data.get("game", "")), cards=cards)


def file_name(name: str) -> str:
    return (re.sub(r"[^\w\- ]+", "", name).strip() or "Deck") + ".json"


def save(deck: Deck, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name(deck.name)
    path.write_text(to_json(deck), "utf-8")
    return path


def load_all(folder: Path) -> list[tuple[Path, Deck]]:
    decks = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            decks.append((path, from_json(path.read_text("utf-8"))))
        except (OSError, ValueError, TypeError):
            continue  # not a deck, or broken: leave it alone
    return decks


# --- rules ---------------------------------------------------------------------


def problems(deck: Deck) -> list[str]:
    """What breaks the game's deck rules (empty if the deck is legal)."""
    if deck.game == "yugioh":
        return _yugioh_problems(deck)
    if deck.game == "pokemon":
        return _pokemon_problems(deck)
    return []


def _copies(deck: Deck, key) -> dict:
    counts: dict = {}
    for card in deck.cards:
        counts.setdefault(key(card), [card, 0])[1] += card.quantity
    return counts


def _yugioh_problems(deck: Deck) -> list[str]:
    found = []
    main, extra, side = deck.count("main"), deck.count("extra"), deck.count("side")
    if not 40 <= main <= 60:
        found.append(f"The Main Deck needs 40 to 60 cards ({main} now).")
    if extra > 15:
        found.append(f"The Extra Deck holds at most 15 cards ({extra} now).")
    if side > 15:
        found.append(f"The Side Deck holds at most 15 cards ({side} now).")
    for card in deck.cards:
        if card.section == "extra" and not card.extra:
            found.append(f"{card.name} does not belong in the Extra Deck.")
        if card.section == "main" and card.extra:
            found.append(f"{card.name} belongs in the Extra Deck.")
    for card, count in _copies(deck, lambda c: c.id).values():
        allowed = 3 if card.limit is None else card.limit
        if count > allowed:
            reason = {0: "forbidden", 1: "limited to 1", 2: "semi-limited to 2"}.get(
                card.limit, "allowed 3 times")
            found.append(f"{card.name}: {count} copies, but it is {reason}.")
    return found


def _pokemon_problems(deck: Deck) -> list[str]:
    found = []
    total = deck.count()
    if total != 60:
        found.append(f"A deck has exactly 60 cards ({total} now).")
    # The rule counts cards of the same name, whatever the printing.
    for card, count in _copies(deck, lambda c: (c.english_name or c.name).lower()).values():
        if count > 4 and not card.basic_energy:
            found.append(f"{card.name}: {count} copies, at most 4 are allowed.")
    if total and not any(card.kind == "Pokemon-basic" for card in deck.cards):
        found.append("The deck needs at least one Basic Pokémon.")
    return found


# --- your collection ----------------------------------------------------------


def owned(card: DeckCard, cards: list[collection.Card]) -> int:
    """How many copies of `card` the collection holds, in any printing."""
    names = {name.lower() for name in (card.name, card.english_name) if name}
    return sum(c.quantity for c in cards if c.quantity > 0
               and (c.name.lower() in names or c.english.lower() in names))


def same_card(card: DeckCard) -> str:
    """Printings of one card share this key (your copies count for all of them)."""
    return (card.english_name or card.name).lower()


def needed(deck: Deck, card: DeckCard) -> int:
    """Copies of `card` in the deck, in any printing and section."""
    key = same_card(card)
    return sum(c.quantity for c in deck.cards if same_card(c) == key)


def missing(deck: Deck, cards: list[collection.Card]) -> list[tuple[DeckCard, int]]:
    """Cards of the deck you lack, with how many: a shopping or trade list."""
    lacking, done = [], set()
    for card in deck.cards:
        key = same_card(card)
        if key in done:
            continue
        done.add(key)
        short = needed(deck, card) - owned(card, cards)
        if short > 0:
            lacking.append((card, short))
    return lacking


# --- export -----------------------------------------------------------------------


def to_ydk(deck: Deck) -> str:
    """The deck as .ydk, read by Yu-Gi-Oh! simulators and deck sites."""
    lines = ["#created by TCG Scanner"]
    for section, header in (("main", "#main"), ("extra", "#extra"), ("side", "!side")):
        lines.append(header)
        for card in deck.section(section):
            lines += [card.id] * card.quantity
    return "\n".join(lines) + "\n"


def to_text(deck: Deck) -> str:
    """A readable list; for Pokémon in the form Pokémon TCG Live imports."""
    if deck.game == "pokemon":
        groups = (("Pokémon", lambda c: c.kind.startswith("Pokemon")),
                  ("Trainer", lambda c: c.kind == "Trainer"),
                  ("Energy", lambda c: c.kind == "Energy"))
        lines = []
        for title, test in groups:
            cards = [c for c in deck.cards if test(c)]
            if not cards:
                continue
            lines.append(f"{title}: {sum(c.quantity for c in cards)}")
            for card in cards:
                name = card.english_name or card.name
                lines.append(f"{card.quantity} {name} {card.set_code} {card.number.lstrip('0')}"
                             .rstrip())
            lines.append("")
        rest = [c for c in deck.cards if not any(test(c) for _, test in groups)]
        lines += [f"{c.quantity} {c.english_name or c.name}" for c in rest]
        return "\n".join(lines).strip() + f"\n\nTotal Cards: {deck.count()}\n"
    lines = []
    for section in SECTIONS.get(deck.game, ["main"]):
        cards = deck.section(section)
        if cards:
            lines.append(f"{SECTION_TITLES[section]} ({sum(c.quantity for c in cards)})")
            lines += [f"{card.quantity}x {card.name}" for card in cards]
            lines.append("")
    return "\n".join(lines).strip() + "\n"

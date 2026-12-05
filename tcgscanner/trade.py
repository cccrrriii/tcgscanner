"""Trade lists: what you offer and what you are looking for, as a file to
share (Discord, chat, mail) and to compare with someone else's list.

The file is JSON::

    {
      "format": "tcgscanner-trade", "version": 1,
      "game": "yugioh", "created": "2026-12-05", "app": "0.8.0",
      "offers": [{"code": "AMDE-DE022", "name": "…", "set": "…", "rarity": "…",
                  "language": "DE", "first_edition": true, "quantity": 1,
                  "condition": "Near Mint"}, …],
      "wants": [{"code": "AMDE-DE023", "name": "…", "set": "…"}, …]
    }

Cards match by their printed code (set number with language, e.g.
"AMDE-DE022" or "OBF 094/197"), so a German card does not match an English one.
Nothing is sent anywhere: the file is shared by whoever made it.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from . import VERSION, collection
from .games.base import SetCard, number_key

FORMAT = "tcgscanner-trade"
TRUE = ("yes", "ja", "true", "1", "x")


@dataclass
class TradeList:
    game: str
    offers: list[dict] = field(default_factory=list)
    wants: list[dict] = field(default_factory=list)
    created: str = ""


def code_key(code: str) -> str:
    """Codes compare without case and spacing ("obf 094/197" = "OBF 094/197")."""
    return re.sub(r"\s+", " ", code.strip().upper())


def marked_for_trade(card: collection.Card) -> bool:
    return card.trade.strip().lower() in TRUE


def offers(cards: list[collection.Card], doubles: bool = False) -> list[dict]:
    """Cards marked For Trade (every copy) and, with `doubles`, the copies
    beyond the first of all other cards."""
    found = []
    for card in cards:
        if card.quantity <= 0:
            continue
        quantity = card.quantity if marked_for_trade(card) else (
            card.quantity - 1 if doubles else 0)
        if quantity > 0:
            found.append(_entry(card, quantity))
    return sorted(found, key=lambda entry: (entry["set"].lower(), entry["code"]))


def _entry(card: collection.Card, quantity: int) -> dict:
    entry = {"code": card.code, "name": card.name, "set": card.set, "rarity": card.rarity,
             "language": card.language, "first_edition": card.edition,
             "quantity": quantity, "condition": card.condition}
    return {key: value for key, value in entry.items() if value not in ("", None)}


def wants(game, cards: list[collection.Card],
          set_lists: dict[str, list[SetCard]]) -> list[dict]:
    """The cards missing from the sets you collect (`set_lists` by set name)."""
    found = []
    for set_name, set_list in sorted(set_lists.items()):
        owned = {number_key(game.number(card.code)) for card in cards
                 if card.set == set_name and card.quantity > 0}
        for entry in set_list or []:
            if number_key(entry.number) not in owned:
                found.append({"code": entry.code, "name": entry.name, "set": set_name})
    return found


def to_json(trade: TradeList) -> str:
    return json.dumps({"format": FORMAT, "version": 1, "game": trade.game,
                       "created": trade.created or time.strftime("%Y-%m-%d"),
                       "app": VERSION, "offers": trade.offers, "wants": trade.wants},
                      ensure_ascii=False, indent=1)


def from_json(text: str) -> TradeList:
    """Read a trade list; ValueError if the text is not one."""
    try:
        data = json.loads(text)
    except ValueError as err:
        raise ValueError("This is not a trade list (no JSON).") from err
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("This is not a TCG Scanner trade list.")

    def cards(key):
        items = data.get(key) or []
        if not isinstance(items, list):
            raise ValueError(f"The trade list's {key} are broken.")
        return [item for item in items if isinstance(item, dict) and item.get("code")]

    return TradeList(game=str(data.get("game", "")), offers=cards("offers"),
                     wants=cards("wants"), created=str(data.get("created", "")))


def compare(mine: TradeList, theirs: TradeList) -> tuple[list[dict], list[dict]]:
    """(what they offer that you want, what you offer that they want)."""
    def matches(offered, wanted):
        keys = {code_key(item["code"]) for item in wanted}
        return [item for item in offered if code_key(item["code"]) in keys]

    return matches(theirs.offers, mine.wants), matches(mine.offers, theirs.wants)


def describe(item: dict) -> str:
    """One line for a card: "2× Name (CODE, Rarity, 1st Edition)"."""
    details = ", ".join(part for part in (
        item.get("code", ""), item.get("rarity", ""),
        "1st Edition" if item.get("first_edition") else "", item.get("condition", ""))
        if part)
    quantity = item.get("quantity", 1)
    prefix = f"{quantity}× " if quantity and quantity != 1 else ""
    return f"{prefix}{item.get('name') or item.get('code')} ({details})"


def to_text(trade: TradeList, game_name: str) -> str:
    """The list as plain text to paste into a chat."""
    lines = [f"{game_name}: trade list ({trade.created or time.strftime('%Y-%m-%d')})"]
    for title, items in (("Offering", trade.offers), ("Looking for", trade.wants)):
        if not items:
            continue
        lines += ["", f"{title} ({len(items)}):"]
        current = None
        for item in items:
            if item.get("set") != current:
                current = item.get("set")
                if current:
                    lines.append(f"[{current}]")
            lines.append(f"- {describe(item)}")
    return "\n".join(lines)

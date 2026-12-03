"""Registry of supported card games."""

from __future__ import annotations

from .base import CardGame, CardInfo, sanitize_filename
from .yugioh import YuGiOh

# To add a game (e.g. Magic: The Gathering or Pokémon), implement CardGame in a
# new module and add an instance here.
GAMES: dict[str, CardGame] = {game.id: game for game in (YuGiOh(),)}

__all__ = ["GAMES", "CardGame", "CardInfo", "sanitize_filename"]

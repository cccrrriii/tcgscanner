"""Persistent user settings, stored as JSON in the user's config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from gi.repository import GLib


def _config_file() -> Path:
    return Path(GLib.get_user_config_dir()) / "tcgscanner" / "settings.json"


def default_folder() -> str:
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return os.path.join(pictures or GLib.get_home_dir(), "TCGScanner")


def _clean_parts(parts) -> list:
    """Repair a stored file name pattern: every part once, at least one used."""
    from .games.base import FILENAME_PARTS

    ids = [part for part, _ in FILENAME_PARTS]
    clean = []
    for item in parts if isinstance(parts, list) else []:
        if (isinstance(item, list) and len(item) == 2 and item[0] in ids
                and item[0] not in [c[0] for c in clean]):
            clean.append([item[0], bool(item[1])])
    clean += [[part, False] for part in ids if part not in [c[0] for c in clean]]
    if not any(used for _, used in clean):
        clean[0][1] = True
    return clean


def base_folder(folder: str) -> str:
    """Cards go into a folder per game below the chosen folder. A chosen
    folder that is itself a game's folder ("…/TCGScanner/yugioh") means its
    parent: that is where the game folders are."""
    from .games import GAMES

    path = Path(folder)
    if path.name.lower() in GAMES and path.parent != path:
        return str(path.parent)
    return folder


def game_folder(folder: str, game_id: str) -> Path:
    """Where a game's cards, raw scans and collection go. Created only when
    something is saved there, so choosing a game by mistake leaves nothing behind."""
    return Path(folder) / game_id


@dataclass
class Settings:
    scanner: str = ""
    game: str = "yugioh"
    dpi: int = 600
    folder: str = ""
    keep_raw: bool = False
    round_corners: bool = True
    image_format: str = "png"  # saved cards: "png" (lossless) or "jpg" (smaller)
    add_to_collection: bool = True
    show_missing: bool = False  # Cards tab: missing cards of a set in grey
    # Every FILENAME_PARTS id in the user's order, with whether it is used.
    filename_parts: list = field(default_factory=lambda: [["code", True], ["name", True],
                                                          ["rarity", False]])
    check_updates: bool = True
    # Online: prices and set lists can be turned off; offline sends nothing at all.
    prices: bool = True
    valuable: float = 1.0  # € from which the Scan tab marks a card (0: never)
    set_lists: bool = True  # Cards tab: missing cards, progress and the star
    offline: bool = False
    # Trade list export: offer doubles, and the missing cards as wants.
    trade_doubles: bool = True
    trade_wants: bool = True
    # Sell tab: which cards are offered, copies kept of each, the lowest price.
    sell_which: str = "doubles"
    sell_keep: int = 1
    sell_min_price: float = 0.5
    last_update_check: float = 0.0
    enhance: int = 0  # index into enhance.LEVELS

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(_config_file().read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        names = {f.name for f in fields(cls)}
        settings = cls(**{k: v for k, v in data.items() if k in names})
        settings.folder = base_folder(settings.folder or default_folder())
        settings.filename_parts = _clean_parts(settings.filename_parts)
        return settings

    def save(self) -> None:
        path = _config_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), "utf-8")

"""Persistent user settings, stored as JSON in the user's config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from gi.repository import GLib


def _config_file() -> Path:
    return Path(GLib.get_user_config_dir()) / "tcgscanner" / "settings.json"


def default_folder() -> str:
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return os.path.join(pictures or GLib.get_home_dir(), "TCGScanner")


@dataclass
class Settings:
    scanner: str = ""
    game: str = "yugioh"
    dpi: int = 600
    folder: str = ""
    keep_raw: bool = False
    filename_format: str = "name"  # id from games.base.FILENAME_FORMATS
    enhance: int = 0  # index into enhance.LEVELS

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(_config_file().read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        names = {f.name for f in fields(cls)}
        settings = cls(**{k: v for k, v in data.items() if k in names})
        settings.folder = settings.folder or default_folder()
        return settings

    def save(self) -> None:
        path = _config_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), "utf-8")

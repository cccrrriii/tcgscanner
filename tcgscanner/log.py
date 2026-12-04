"""Logging to stderr and to a log file, plus the debug report for bug reports.

The log file lives in the user's state directory:
  Flatpak: ~/.var/app/io.github.cccrrriii.tcgscanner/.local/state/tcgscanner/tcgscanner.log
  otherwise: ~/.local/state/tcgscanner/tcgscanner.log
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import sys
from collections import deque
from pathlib import Path

from gi.repository import GLib

from . import APP_ID, VERSION

logger = logging.getLogger("tcgscanner")
_log_file: Path | None = None
# Extra lines for the debug report, filled in by other modules (e.g. SANE version).
facts: dict[str, str] = {}


def log_dir() -> Path:
    base = GLib.get_user_state_dir() if hasattr(GLib, "get_user_state_dir") else None
    return Path(base or os.path.expanduser("~/.local/state")) / "tcgscanner"


def setup() -> None:
    """Configure logging once, at application start."""
    global _log_file
    if logger.handlers:
        return
    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if os.environ.get("TCGSCANNER_DEBUG") else logging.INFO)
    console.setFormatter(fmt)
    logger.addHandler(console)

    try:
        log_dir().mkdir(parents=True, exist_ok=True)
        _log_file = log_dir() / "tcgscanner.log"
        handler = logging.handlers.RotatingFileHandler(
            _log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except OSError as err:
        logger.warning("Cannot write the log file: %s", err)
        _log_file = None

    def excepthook(exc_type, exc, tb):
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = excepthook
    logger.info("TCG Scanner %s started", VERSION)


def recent_lines(count: int = 150) -> list[str]:
    if not _log_file or not _log_file.exists():
        return []
    with open(_log_file, encoding="utf-8", errors="replace") as f:
        return [line.rstrip("\n") for line in deque(f, maxlen=count)]


def _flatpak_info() -> str:
    try:
        text = Path("/.flatpak-info").read_text()
    except OSError:
        return "no"
    runtime = next((line.split("=", 1)[1] for line in text.splitlines()
                    if line.startswith("runtime=")), "?")
    return f"yes ({runtime})"


def debug_info() -> str:
    """Text for the About dialog's Troubleshooting page and for bug reports."""
    import cv2
    import numpy

    from . import ocr

    lines = [
        f"{APP_ID} {VERSION}",
        f"Flatpak: {_flatpak_info()}",
        f"System: {platform.platform()}",
        f"Desktop: {os.environ.get('XDG_CURRENT_DESKTOP', '?')}, "
        f"session: {os.environ.get('XDG_SESSION_TYPE', '?')}",
        f"Python: {platform.python_version()}",
        f"OpenCV: {cv2.__version__}, numpy: {numpy.__version__}",
        f"Tesseract: {ocr.version() or 'not found'}",
    ]
    lines += [f"{key}: {value}" for key, value in facts.items()]
    lines += ["", f"Log file: {_log_file or 'none'}", "--- last log lines ---"]
    lines += recent_lines()
    return "\n".join(lines)

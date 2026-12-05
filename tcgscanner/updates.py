"""Check GitHub for a newer release.

Only for installs from the releases page: they do not update themselves. A
package that updates through its store (e.g. Flathub) sets
TCGSCANNER_UPDATE_CHECK=0, which also hides the setting.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.request

from . import VERSION
from .games import http
from .games.http import USER_AGENT

logger = logging.getLogger(__name__)
LATEST_API = "https://api.github.com/repos/cccrrriii/tcgscanner/releases/latest"
RELEASES_PAGE = "https://github.com/cccrrriii/tcgscanner/releases/latest"
CHECK_INTERVAL = 24 * 3600  # seconds


def allowed() -> bool:
    """False when the packager turned update checks off."""
    return os.environ.get("TCGSCANNER_UPDATE_CHECK", "1") != "0"


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3); anything after the numbers is ignored."""
    match = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def newer_release(current: str = VERSION, timeout: float = 10) -> tuple[str, str] | None:
    """(version, page URL) of the latest release if it is newer than `current`.

    Raises OSError when GitHub cannot be reached or offline mode is on.
    """
    if http.offline:
        raise http.Offline(LATEST_API)
    request = urllib.request.Request(
        LATEST_API, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    tag = data.get("tag_name", "")
    latest = parse_version(tag)
    logger.info("Latest release: %s (this is %s)", tag or "none", current)
    if latest and latest > parse_version(current):
        return tag.lstrip("v"), data.get("html_url") or RELEASES_PAGE
    return None

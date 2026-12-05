"""Small JSON-over-HTTP helper with an on-disk cache."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .. import VERSION

USER_AGENT = f"TCGScanner/{VERSION} (+https://github.com/cccrrriii/tcgscanner)"
logger = logging.getLogger(__name__)
_lock = threading.Lock()
_last_request = 0.0


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = Path(base) / "tcgscanner" / "http"
    path.mkdir(parents=True, exist_ok=True)
    return path


class NotFound(Exception):
    pass


class Offline(OSError):
    """Offline mode is on and the answer is not cached."""

    def __init__(self, url: str = ""):
        super().__init__("offline mode is on")
        self.url = url


# Offline mode: nothing is sent; cached answers (of any age) are still used.
offline = False


def get_json(url: str, params: dict[str, str], min_interval: float = 0.1,
             max_age: float | None = None):
    """GET `url` with `params`, returning parsed JSON.

    Raises NotFound for HTTP 400/404, OSError for network problems.
    Successful answers and "not found" answers are cached; with `max_age`
    (seconds) older answers are fetched again, or still used when offline.
    """
    full = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    key = hashlib.sha256(full.encode()).hexdigest()
    cached = cache_dir() / f"{key}.json"
    stale = None
    if cached.exists():
        data = json.loads(cached.read_text("utf-8"))
        if offline or max_age is None or time.time() - cached.stat().st_mtime < max_age:
            if data.get("not_found"):
                raise NotFound(full)
            return data["body"]
        stale = data
    if offline:
        raise Offline(full)
    try:
        return _fetch(full, cached, min_interval)
    except OSError:
        if stale and not stale.get("not_found"):
            logger.info("Using an older cached answer for %s", full)
            return stale["body"]
        raise


def _fetch(full: str, cached: Path, min_interval: float):
    global _last_request
    with _lock:  # be polite to the API: requests are spaced out
        wait = _last_request + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()

    request = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = json.load(response)
    except urllib.error.HTTPError as err:
        logger.debug("GET %s -> HTTP %s", full, err.code)
        if err.code in (400, 404):
            cached.write_text(json.dumps({"not_found": True}), "utf-8")
            raise NotFound(full) from err
        logger.warning("GET %s failed: HTTP %s", full, err.code)
        raise
    except OSError as err:
        logger.warning("GET %s failed: %s", full, err)
        raise
    logger.debug("GET %s -> OK", full)
    cached.write_text(json.dumps({"body": body}), "utf-8")
    return body


# How long a file the server did not have counts as missing.
MISSING_FILE_AGE = 7 * 24 * 3600


def get_bytes(url: str) -> bytes | None:
    """GET a file such as a card picture, cached on disk for good.

    Returns None if the server does not have it; raises OSError when offline.
    """
    folder = cache_dir().parent / "files"
    folder.mkdir(parents=True, exist_ok=True)
    cached = folder / hashlib.sha256(url.encode()).hexdigest()
    if cached.exists():
        body = cached.read_bytes()
        if body:
            return body
        # Empty: the server did not have it. Ask again after a week.
        if offline or time.time() - cached.stat().st_mtime < MISSING_FILE_AGE:
            return None
    if offline:
        raise Offline(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read()
    except urllib.error.HTTPError as err:
        if err.code in (400, 403, 404):
            cached.touch()  # do not ask again for every look at the page
            return None
        raise
    temporary = cached.with_suffix(".part")
    temporary.write_bytes(body)
    temporary.replace(cached)
    return body

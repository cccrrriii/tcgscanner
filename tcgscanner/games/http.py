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


def get_json(url: str, params: dict[str, str], min_interval: float = 0.1):
    """GET `url` with `params`, returning parsed JSON.

    Raises NotFound for HTTP 400/404, OSError for network problems.
    Successful answers and "not found" answers are cached.
    """
    full = f"{url}?{urllib.parse.urlencode(params)}"
    key = hashlib.sha256(full.encode()).hexdigest()
    cached = cache_dir() / f"{key}.json"
    if cached.exists():
        data = json.loads(cached.read_text("utf-8"))
        if data.get("not_found"):
            raise NotFound(full)
        return data["body"]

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

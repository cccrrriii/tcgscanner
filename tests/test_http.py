import io
import os
import time
import urllib.error

from tcgscanner.games import http


def test_get_bytes_caches_files_and_misses(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    calls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(request, timeout):
        calls.append(request.full_url)
        if request.full_url.endswith("missing.png"):
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
        return Response(b"picture")

    monkeypatch.setattr(http.urllib.request, "urlopen", urlopen)
    for _ in range(2):
        assert http.get_bytes("https://example.org/card.png") == b"picture"
        assert http.get_bytes("https://example.org/missing.png") is None
    assert len(calls) == 2  # each asked for once

    # A week later a missing file is asked for again.
    for cached in (http.cache_dir().parent / "files").iterdir():
        if not cached.read_bytes():
            old = time.time() - http.MISSING_FILE_AGE - 1
            os.utime(cached, (old, old))
    assert http.get_bytes("https://example.org/missing.png") is None
    assert len(calls) == 3

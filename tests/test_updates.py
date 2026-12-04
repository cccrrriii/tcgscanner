import io
import json

from tcgscanner import updates


def fake_urlopen(tag):
    def urlopen(request, timeout=0):
        return io.BytesIO(json.dumps({"tag_name": tag, "html_url": "https://example/r"}).encode())
    return urlopen


def test_parse_version():
    assert updates.parse_version("v1.10.2") == (1, 10, 2)
    assert updates.parse_version("0.6.0") == (0, 6, 0)
    assert updates.parse_version("nonsense") == ()


def test_newer_release(monkeypatch):
    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen("v0.10.0"))
    assert updates.newer_release("0.9.1") == ("0.10.0", "https://example/r")
    assert updates.newer_release("0.10.0") is None
    assert updates.newer_release("1.0.0") is None


def test_packager_can_turn_it_off(monkeypatch):
    monkeypatch.setenv("TCGSCANNER_UPDATE_CHECK", "0")
    assert not updates.allowed()

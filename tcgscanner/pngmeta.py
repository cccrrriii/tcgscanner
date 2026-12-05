"""Card information stored inside the saved PNG files.

A PNG can carry text chunks next to the picture. TCG Scanner writes:

- ``Title``: the card's name, shown by many image viewers;
- ``Software``: "TCG Scanner <version>";
- ``TCGScanner``: JSON with what the app knows about the card (format below).

The JSON object (``"format": 1``) has the keys ``game`` (e.g. "yugioh"),
``code``, ``name``, ``english_name``, ``set``, ``rarity``, ``language``,
``first_edition`` (true/false), ``variant``, ``card_id`` and ``saved``
(ISO date). Missing values are left out. Opening such a PNG in the app names
the card without reading it again.

This is information, not proof: anyone can write these chunks.
"""

from __future__ import annotations

import json
import struct
import time
import zlib

from . import VERSION

KEYWORD = "TCGScanner"
FORMAT = 1
_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _itxt(keyword: str, text: str) -> bytes:
    # keyword, NUL, compression flag 0, method 0, no language tag, no
    # translated keyword, then the UTF-8 text.
    return _chunk(b"iTXt", keyword.encode("latin-1") + b"\0\0\0\0\0" + text.encode("utf-8"))


def _chunks(png: bytes):
    """(kind, data, start, end) of every chunk."""
    if not png.startswith(_SIGNATURE):
        raise ValueError("not a PNG file")
    position = len(_SIGNATURE)
    while position + 8 <= len(png):
        length, kind = struct.unpack(">I4s", png[position:position + 8])
        end = position + 12 + length
        if end > len(png):
            break
        yield kind, png[position + 8:position + 8 + length], position, end
        position = end
        if kind == b"IEND":
            break


def add_card_info(png: bytes, info: dict) -> bytes:
    """The PNG with the card information added (right after the header, so
    programs that read only the start of the file see it too)."""
    values = {key: value for key, value in info.items() if value not in ("", None)}
    values = {"format": FORMAT, **values, "saved": time.strftime("%Y-%m-%d")}
    extra = b"".join((
        _itxt("Title", str(info.get("name", ""))) if info.get("name") else b"",
        _itxt("Software", f"TCG Scanner {VERSION}"),
        _itxt(KEYWORD, json.dumps(values, ensure_ascii=False)),
    ))
    for kind, _data, _start, end in _chunks(png):
        if kind == b"IHDR":
            return png[:end] + extra + png[end:]
    raise ValueError("PNG without header")


def card_info(png: bytes) -> dict | None:
    """The card information written by `add_card_info`, or None."""
    try:
        for kind, data, _start, _end in _chunks(png):
            if kind == b"iTXt" and data.startswith(KEYWORD.encode() + b"\0"):
                text = data[len(KEYWORD) + 1:]
                compressed, _method = text[0], text[1]
                text = text[2:]
                _language, text = text.split(b"\0", 1)
                _translated, text = text.split(b"\0", 1)
                if compressed:
                    text = zlib.decompress(text)
                info = json.loads(text.decode("utf-8"))
                return info if isinstance(info, dict) and info.get("code") else None
    except (ValueError, IndexError, zlib.error, UnicodeDecodeError):
        return None
    return None

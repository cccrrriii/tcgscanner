"""Card information stored inside the saved card files (PNG or JPEG).

A PNG can carry text chunks next to the picture. TCG Scanner writes:

- ``Title``: the card's name, shown by many image viewers;
- ``Software``: "TCG Scanner <version>";
- ``TCGScanner``: JSON with what the app knows about the card (format below).

The JSON object (``"format": 1``) has the keys ``game`` (e.g. "yugioh"),
``code``, ``name``, ``english_name``, ``set``, ``rarity``, ``language``,
``first_edition`` (true/false), ``variant``, ``card_id`` and ``saved``
(ISO date). Missing values are left out. Opening such a file in the app names
the card without reading it again.

A JPEG gets the same JSON in a comment segment (COM), after ``TCGScanner`` and
a NUL byte.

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
_JPEG = b"\xff\xd8"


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


def _json(info: dict) -> str:
    values = {key: value for key, value in info.items() if value not in ("", None)}
    return json.dumps({"format": FORMAT, **values, "saved": time.strftime("%Y-%m-%d")},
                      ensure_ascii=False)


def add_card_info(png: bytes, info: dict) -> bytes:
    """The PNG (or JPEG) with the card information added (right after the
    header, so programs that read only the start of the file see it too)."""
    if png.startswith(_JPEG):
        return _add_jpeg(png, info)
    extra = b"".join((
        _itxt("Title", str(info.get("name", ""))) if info.get("name") else b"",
        _itxt("Software", f"TCG Scanner {VERSION}"),
        _itxt(KEYWORD, _json(info)),
    ))
    for kind, _data, _start, end in _chunks(png):
        if kind == b"IHDR":
            return png[:end] + extra + png[end:]
    raise ValueError("PNG without header")


def replace_card_info(data: bytes, info: dict) -> bytes:
    """The PNG (or JPEG) with its card information (if any) replaced by `info`."""
    if data.startswith(_JPEG):
        prefix = KEYWORD.encode() + b"\0"
        for marker, segment, start, end in _segments(data):
            if marker == 0xFE and segment.startswith(prefix):
                data = data[:start] + data[end:]
                break
        return _add_jpeg(data, info)
    ours = tuple(keyword.encode("latin-1") + b"\0" for keyword in ("Title", "Software", KEYWORD))
    kept = [data[:len(_SIGNATURE)]]
    for kind, chunk, start, end in _chunks(data):
        if not (kind == b"iTXt" and chunk.startswith(ours)):
            kept.append(data[start:end])
    return add_card_info(b"".join(kept), info)


def card_info(png: bytes) -> dict | None:
    """The card information written by `add_card_info`, or None."""
    if png.startswith(_JPEG):
        return _jpeg_info(png)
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


# --- JPEG ---------------------------------------------------------------------


def _segments(jpeg: bytes):
    """(marker, data, start, end) of the segments before the image data."""
    position = 2
    while position + 4 <= len(jpeg) and jpeg[position] == 0xFF:
        marker = jpeg[position + 1]
        if marker == 0xDA:  # start of scan: the picture follows
            break
        length = struct.unpack(">H", jpeg[position + 2:position + 4])[0]
        end = position + 2 + length
        yield marker, jpeg[position + 4:end], position, end
        position = end


def _add_jpeg(jpeg: bytes, info: dict) -> bytes:
    payload = KEYWORD.encode() + b"\0" + _json(info).encode("utf-8")
    if len(payload) > 65533:
        raise ValueError("card information too long")
    comment = b"\xff\xfe" + struct.pack(">H", len(payload) + 2) + payload
    # After the JFIF or Exif header, which must come first.
    at = 2
    for marker, _data, _start, end in _segments(jpeg):
        if marker in (0xE0, 0xE1):
            at = end
        else:
            break
    return jpeg[:at] + comment + jpeg[at:]


def _jpeg_info(jpeg: bytes) -> dict | None:
    prefix = KEYWORD.encode() + b"\0"
    try:
        for marker, data, _start, _end in _segments(jpeg):
            if marker == 0xFE and data.startswith(prefix):
                info = json.loads(data[len(prefix):].decode("utf-8"))
                return info if isinstance(info, dict) and info.get("code") else None
    except (ValueError, struct.error, UnicodeDecodeError):
        return None
    return None

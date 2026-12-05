"""Check that scanning, OCR and card detection work in this installation.

Run it with:
    flatpak run --command=python3 io.github.cccrrriii.tcgscanner -m tcgscanner.selftest
"""

from __future__ import annotations

import sys
import tempfile

import cv2
import numpy as np

from . import VERSION, collection, ocr, scanner
from .detect import find_cards
from .enhance import LEVELS, enhance
from .games import GAMES


def _test_card(code: str, dpi: int = 600) -> np.ndarray:
    """A plain card with the set code where Yu-Gi-Oh! prints it (OpenCV only)."""
    mm = dpi / 25.4
    w, h = round(59 * mm), round(86 * mm)
    card = np.full((h, w, 3), (60, 70, 55), np.uint8)
    cv2.rectangle(card, (int(7 * mm), int(15 * mm)), (int(w - 7 * mm), int(60 * mm)), (140, 90, 40), -1)
    cv2.rectangle(card, (int(4 * mm), int(66 * mm)), (int(w - 4 * mm), int(h - 4 * mm)), (210, 225, 235), -1)
    scale = 1.9 * mm / 22
    (tw, _), _ = cv2.getTextSize(code, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
    cv2.putText(card, code, (int(w - 7 * mm - tw), int(63.4 * mm)),
                cv2.FONT_HERSHEY_SIMPLEX, scale, (235, 235, 235), 2, cv2.LINE_AA)
    return card


def main() -> int:
    ok = True
    print(f"TCG Scanner {VERSION}")
    print(f"OpenCV {cv2.__version__}, numpy {np.__version__}")

    print(f"Tesseract: {ocr.version() or 'NOT FOUND'}")
    ok &= ocr.available()

    try:
        found = scanner.list_scanners()
        print(f"Scanners: {[s.label + ' (' + s.name + ')' for s in found] or 'none found'}")
    except scanner.ScanError as err:
        print(f"Scanners: error: {err}")
        ok = False

    mm = 600 / 25.4
    scan = np.full((int(150 * mm), int(150 * mm), 3), (35, 25, 35), np.uint8)
    card = _test_card("LOB-DE001")
    y0, x0 = int(20 * mm), int(30 * mm)
    scan[y0:y0 + card.shape[0], x0:x0 + card.shape[1]] = card
    game = GAMES["yugioh"]
    cards = find_cards(scan, game.aspect).cards
    print(f"Card detection: {len(cards)} of 1 card found")
    ok &= len(cards) == 1
    if cards:
        codes = game.read_codes(cards[0].image)
        print(f"Set code OCR: {codes[:1] or 'nothing read'} (expected LOB-DE001)")
        ok &= bool(codes) and codes[0] == "LOB-DE001"
        try:
            for _label, strength in LEVELS:
                enhance(cards[0].image, strength)
            print("Colour enhancement: OK")
        except Exception as err:  # noqa: BLE001 - report every failure
            print(f"Colour enhancement: FAILED: {err}")
            ok = False

    try:
        with tempfile.TemporaryDirectory() as folder:
            path = collection.path_for(folder, "selftest")
            collection.add(path, [collection.Card("LOB-DE001", name="Test", quantity=2)])
            collection.add(path, [collection.Card("LOB-DE001", name="Test")])
            cards = collection.load(path)
        ok &= len(cards) == 1 and cards[0].quantity == 3
        print(f"Collection (Excel): {'OK' if ok else 'wrong content'}")
    except Exception as err:  # noqa: BLE001 - report every failure
        print(f"Collection (Excel): FAILED: {err}")
        ok = False

    print("Result:", "OK" if ok else "PROBLEMS FOUND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

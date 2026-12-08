"""Scan -> detect -> identify, independent of the user interface."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .detect import find_cards
from .enhance import enhance
from . import collection, pngmeta
from .games import CardGame, CardInfo, http

logger = logging.getLogger(__name__)
# With rounded corners, this much of the card's edge is cut off too: the outer
# pixels mix card and scanner background (up to 3 px at 600 dpi).
EDGE_INSET_MM = 0.12


@dataclass
class CardResult:
    image: np.ndarray  # BGR, upright when the code could be read
    code: str | None = None
    info: CardInfo | None = None
    filename: str = ""
    message: str = ""
    game: CardGame | None = None
    first_edition: bool | None = None
    index: int = 0  # the card's number on its scan, in reading order (0: not from a scan)
    name_only: bool = False  # recognised by its name: the printing may be another
    readings: list[str] = field(default_factory=list)  # the codes read, most likely first
    corners: np.ndarray | None = None  # where it lay on the scan (see detect.DetectedCard)
    turned: bool = False  # upside down on the scan: the image is rotated by 180°
    scan: int = 0  # which scan of the session it is from (backs pair with the last one)
    _enhanced: dict = field(default_factory=dict, repr=False, compare=False)

    def enhanced(self, strength: float, rounded: bool = False) -> np.ndarray:
        """The image with `enhance.enhance` applied and, if `rounded`, with
        transparent rounded corners (BGRA); cached."""
        key = (strength, rounded)
        if key not in self._enhanced:
            image = enhance(self.image, strength) if strength else self.image
            radius = self.game.corner_radius_mm if self.game else 0.0
            if rounded and radius:
                px_per_mm = image.shape[0] / self.game.card_size_mm[1]
                image = round_corners(image, radius * px_per_mm, EDGE_INSET_MM * px_per_mm)
            self._enhanced[key] = image
        return self._enhanced[key]

    def name_as(self, parts: list[str]) -> str:
        """Suggested file name from the given parts (see FILENAME_PARTS)."""
        if self.info and self.game:
            return self.game.filename(self.info, parts)
        return self.filename

    def collection_card(self, quantity: int, image: Path | None,
                        back: Path | None = None) -> collection.Card | None:
        """This card as a row of the collection; None if it was not identified."""
        if not self.info:
            return None
        info = self.info
        return collection.Card(
            code=info.code, name=info.name, english=info.english_name, set=info.set_name,
            rarity=info.rarity, language=info.language.upper(),
            edition=bool(self.first_edition), quantity=quantity,
            market=self.game.market_url(info) if self.game else "",
            image=str(image) if image else "", card_id=info.card_id,
            back=str(back) if back else "",
        )

    def png_info(self) -> dict | None:
        """What is known about the card, for the saved PNG (see pngmeta)."""
        if not self.info or not self.game:
            return None
        info = self.info
        return {"game": self.game.id, "code": info.code, "name": info.name,
                "english_name": info.english_name, "set": info.set_name,
                "rarity": info.rarity, "language": info.language,
                "first_edition": self.first_edition, "card_id": info.card_id}

    @classmethod
    def from_png_info(cls, image: np.ndarray, info: dict) -> "CardResult | None":
        """A card saved by TCG Scanner before: named from its file, no OCR."""
        from .games import GAMES

        game = GAMES.get(str(info.get("game", "")))
        if not game:
            return None
        card = CardInfo(name=str(info.get("name", "")), code=str(info["code"]),
                        set_name=str(info.get("set", "")), rarity=str(info.get("rarity", "")),
                        language=str(info.get("language", "")),
                        english_name=str(info.get("english_name", "")),
                        card_id=str(info.get("card_id", "")))
        if card.rarity:
            card.rarities = [card.rarity]
        edition = info.get("first_edition")
        result = cls(image=image, code=card.code, info=card, game=game,
                     first_edition=edition if isinstance(edition, bool) else None)
        result.filename = game.filename(card)
        result.message = " · ".join(p for p in (card.set_name, card.rarity) if p)
        return result

    def rotate(self) -> None:
        self.image = cv2.rotate(self.image, cv2.ROTATE_180)
        self.turned = not self.turned
        self._enhanced.clear()


@dataclass
class ScanResult:
    cards: list[CardResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def round_corners(image: np.ndarray, radius: float, inset: float = 0.0) -> np.ndarray:
    """Return `image` as BGRA, transparent outside a rounded rectangle.

    The rectangle has corners of `radius` pixels and lies `inset` pixels inside
    the image border: the outermost pixels of a cut-out card are partly
    scanner background, which shows as a light rim. Edges are anti-aliased.
    """
    h, w = image.shape[:2]
    half_w, half_h = w / 2 - inset, h / 2 - inset
    radius = max(0.0, min(radius, half_w, half_h))
    # Signed distance of every pixel centre to the rounded rectangle (negative
    # inside), see https://iquilezles.org/articles/distfunctions2d/.
    y, x = np.ogrid[0:h, 0:w]
    qx = np.abs(x + 0.5 - w / 2).astype(np.float32) - (half_w - radius)
    qy = np.abs(y + 0.5 - h / 2).astype(np.float32) - (half_h - radius)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    distance = outside + np.minimum(np.maximum(qx, qy), 0) - radius
    alpha = np.clip(0.5 - distance, 0.0, 1.0)
    bgra = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    bgra[:, :, 3] = (alpha * 255).round().astype(np.uint8)
    return bgra


def identify(game: CardGame, image: np.ndarray, index: int,
             upright: bool = False) -> CardResult:
    """Read the card's code and look it up (see also `identify_by_name`).
    Unless the card is known to be `upright`, it is read upside down too."""
    result = CardResult(image=image, game=game, index=index)
    candidates: list[str] = []
    turned = [] if upright else [cv2.rotate(image, cv2.ROTATE_180)]
    for candidate in (image, *turned):
        candidates = game.read_codes(candidate)
        if candidates:
            result.image, result.code = candidate, candidates[0]
            result.turned = candidate is not image
            break
    logger.debug("Card %d: OCR candidates %s", index, candidates)
    result.readings = candidates
    if candidates:
        result.first_edition = game.read_first_edition(result.image)
    try:
        # OCR can misread a character: the database decides between readings.
        for code in candidates[:3]:
            result.info = game.lookup(code)
            if result.info:
                result.code = result.info.code  # as printed: OCR may have misread it
                break
    except http.Offline:
        logger.info("Card %d: offline, %s not looked up", index, result.code)
        result.message = "Offline mode: enter the name yourself."
    except OSError as err:
        logger.warning("Card %d: card database not reachable: %s", index, err)
        result.message = f"Card database not reachable ({err})."
    if not candidates:
        logger.info("Card %d: no set code read", index)
        result.filename = f"card-{index:02d}"
        result.message = result.message or "Set code not readable: enter the name yourself."
        return result
    logger.info("Card %d: code %s -> %s", index, result.code,
                result.info.name if result.info else "not found")
    if result.info:
        result.filename = game.filename(result.info)
        result.message = " · ".join(
            part for part in (result.info.set_name, result.info.rarity) if part
        )
    else:
        result.filename = result.code
        if not result.message:
            result.message = f"{result.code} not found in the card database: check the name."
    return result


def identify_by_name(result: CardResult, hints: list[str], upright: bool = False) -> bool:
    """Recognise a card whose code was not readable or not found by its name.
    `hints` are the codes of the other cards on the scan: they are often from
    the same set and tell which printing it is. Without a code read the card
    may be upside down: both ways are tried, unless it is known to be
    `upright`. Returns whether it was found."""
    game = result.game
    if not game or result.info:
        return False
    images = [result.image] if result.readings or upright else [
        result.image, cv2.rotate(result.image, cv2.ROTATE_180)]
    try:
        for image in images:
            info = game.identify_by_name(image, result.readings + hints)
            if info:
                break
        else:
            return False
    except OSError as err:  # offline, or the database is not reachable
        logger.info("Card %d: not looked up by its name: %s", result.index, err)
        return False
    logger.info("Card %d: recognised by its name as %s (%s)", result.index, info.name,
                info.code)
    if image is not result.image or result.first_edition is None:
        if image is not result.image:
            result.turned = not result.turned
        result.image = image
        result.first_edition = game.read_first_edition(image)
    result.info, result.code, result.name_only = info, info.code, True
    result.filename = game.filename(info)
    result.message = " · ".join(part for part in (
        info.set_name, info.rarity,
        "set code not readable, recognised by the name: check the set") if part)
    result._enhanced.clear()
    return True


def process(
    image: np.ndarray,
    game: CardGame,
    on_card: Callable[[int, int, CardResult], None] | None = None,
    on_detect: Callable[[list[np.ndarray]], None] | None = None,
) -> ScanResult:
    """Find the cards in `image` and identify them. `on_detect` gets the
    corners of the cards found (in reading order) before they are read;
    `on_card(index, total, result)` is called for each card read."""
    start = time.monotonic()
    detection = find_cards(image, game.aspect)
    if on_detect:
        on_detect([card.corners for card in detection.cards])
    logger.info("%s: %d card(s) found in %d x %d px image (%.1f s)%s", game.display_name,
                len(detection.cards), image.shape[1], image.shape[0], time.monotonic() - start,
                "; " + " ".join(detection.warnings) if detection.warnings else "")
    scan = ScanResult(warnings=list(detection.warnings))
    total = len(detection.cards)
    results: dict[int, CardResult] = {}
    unknown = []
    for index, card in enumerate(detection.cards, start=1):
        result = identify(game, card.image, index)
        result.corners = card.corners
        results[index] = result
        if result.info:
            if on_card:
                on_card(index, total, result)
        else:
            unknown.append(result)
    # Then the cards not found by their code, by their name: the cards found
    # tell which sets (and language) the scan holds.
    hints = [result.info.code for result in results.values() if result.info]
    for result in unknown:
        identify_by_name(result, hints)
        if on_card:
            on_card(result.index, total, result)
    scan.cards = [results[index] for index in sorted(results)]
    return scan


# Backs ----------------------------------------------------------------------------

BACK_DISTANCE = 0.5  # of a card's width: how far a back may lie from where its front was


def match_backs(fronts: list[np.ndarray], backs: list[np.ndarray],
                width: int) -> dict[int, int]:
    """Pair the cards of a scan of backs with those of the fronts, by where
    they lie: `fronts` and `backs` are the corners of each card (see
    detect.DetectedCard), `width` that of the scan. Each card turned over
    where it lay keeps its place; a page turned over as a whole mirrors
    them left to right: whichever fits better. Returns {front: back}
    (indexes into the lists); cards without a partner close by are left out."""
    if not fronts or not backs:
        return {}
    front_centres = np.array([corners.mean(axis=0) for corners in fronts])
    back_centres = np.array([corners.mean(axis=0) for corners in backs])
    card_width = float(np.mean([np.linalg.norm(c[1] - c[0]) for c in fronts]))
    best: dict[int, int] = {}
    best_cost = None
    for mirrored in (False, True):
        centres = back_centres.copy()
        if mirrored:
            centres[:, 0] = width - centres[:, 0]
        distance = np.linalg.norm(front_centres[:, None] - centres[None], axis=2)
        pairs, used, cost = {}, set(), 0.0
        # Closest pairs first, each card once.
        for flat in np.argsort(distance, axis=None):
            front, back = divmod(int(flat), len(backs))
            if front in pairs or back in used:
                continue
            if distance[front, back] > BACK_DISTANCE * card_width:
                break
            pairs[front] = back
            used.add(back)
            cost += distance[front, back]
        # More pairs win; among as many, the closer ones.
        key = (-len(pairs), cost)
        if best_cost is None or key < best_cost:
            best, best_cost = pairs, key
    return best


def unique_path(folder: Path, stem: str, suffix: str = ".png") -> Path:
    path = folder / f"{stem}{suffix}"
    counter = 2
    while path.exists():
        path = folder / f"{stem}_{counter}{suffix}"
        counter += 1
    return path


RECENT_SCANS = 3


def recent_scans_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / "tcgscanner" / "recent-scans"


def keep_recent_scan(image: np.ndarray, stem: str) -> Path:
    """Store a raw scan in the cache and keep only the newest RECENT_SCANS.

    They are there for bug reports: a problem can only be fixed with the scan
    that caused it. JPEG at quality 95 keeps a 600 dpi scan at 5 to 15 MB, small
    enough to attach to a GitHub issue, and gives the same detection results.
    """
    folder = recent_scans_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem, ".jpg")
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise OSError(f"Could not encode {path.name}")
    path.write_bytes(data.tobytes())
    old = sorted((f for f in folder.iterdir() if f.suffix in (".jpg", ".png")),
                 key=lambda f: (f.stat().st_mtime, f.name), reverse=True)
    for stale in old[RECENT_SCANS:]:
        stale.unlink(missing_ok=True)
    return path


def read_image(path: str | Path) -> np.ndarray | None:
    """A saved card image as BGR; None if it cannot be read."""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)  # non-ASCII paths, unlike imread
    except OSError:
        return None
    if not data.size:
        return None
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:  # rounded corners: on white, like the scanner lid
        alpha = image[..., 3:].astype(np.float32) / 255
        return (image[..., :3] * alpha + 255 * (1 - alpha)).round().astype(np.uint8)
    return image


IMAGE_FORMATS = {"png": ".png", "jpg": ".jpg"}
JPEG_QUALITY = 95


def save_card(image: np.ndarray, folder: Path, stem: str, info: dict | None = None,
              image_format: str = "png") -> Path:
    """Save as PNG (lossless) or JPEG (smaller; what Cardmarket takes); `info`
    (see pngmeta) is written into the file."""
    folder.mkdir(parents=True, exist_ok=True)
    suffix = IMAGE_FORMATS.get(image_format, ".png")
    path = unique_path(folder, stem, suffix)
    if suffix == ".jpg":
        if image.ndim == 3 and image.shape[2] == 4:
            # JPEG has no transparency: round corners go on white.
            alpha = image[..., 3:].astype(np.float32) / 255
            image = (image[..., :3] * alpha + 255 * (1 - alpha)).round().astype(np.uint8)
        ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    else:
        ok, data = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"Could not encode {path.name}")
    encoded = data.tobytes()
    if info:
        encoded = pngmeta.add_card_info(encoded, info)
    path.write_bytes(encoded)  # handles non-ASCII paths, unlike cv2.imwrite
    return path

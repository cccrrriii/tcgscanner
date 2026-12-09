"""A condition to suggest from a card's scan.

Worn cards show it first at their corners and edges: the dark border wears
off and the white card stock shows through ("whitening"). `assess` measures
that along the border of the front (and the back, if scanned), and how well
the picture is centred. What a flatbed scan cannot show (scratches, bends,
dents) is left to the seller: the suggestion is never better than what the
scan shows, but a card can be worse.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .pipeline import read_image

# The band along the border searched for whitening, in mm from the edge: the
# outermost sliver may be scanner background.
BAND = (0.2, 1.0)
CORNER = 3.0  # mm beyond the corner's rounding that count as the corner
# A whitened pixel: light, grey and much lighter than the border around it.
WHITE_L, WHITE_ABOVE, WHITE_CHROMA = 195, 35, 25
# White this long along an edge is scanner background where the card was cut
# out a little off, not wear (which comes in short patches).
BACKGROUND_RUN = 10.0  # mm
SPOT = 0.03  # mm²: smaller white specks are dust or print

# Score (corner mm² + EDGE_WEIGHT × edge mm) up to which a condition is suggested.
EDGE_WEIGHT = 0.25
LIMITS = [(0.3, "Near Mint"), (1.2, "Excellent"), (4.0, "Good"), (9.0, "Light Played")]
WORST = "Played"  # tears and folds a scan cannot see: Poor is the seller's call

CORNER_NAMES = ("top left", "top right", "bottom left", "bottom right")
EDGE_NAMES = ("left", "right", "top", "bottom")
OFF_CENTRE = 60  # % of the border on one side from which centring is mentioned


@dataclass
class Side:
    """What one side of the card shows."""
    corners: list[float]  # whitened mm² at each corner (CORNER_NAMES)
    edges: list[float]  # whitened mm along each edge (EDGE_NAMES)
    spots: list[tuple[int, int, int, int]] = field(default_factory=list)  # x, y, w, h px
    unclear: list[str] = field(default_factory=list)  # edges showing scanner background

    @property
    def score(self) -> float:
        return sum(self.corners) + EDGE_WEIGHT * sum(self.edges)


@dataclass
class Assessment:
    front: Side
    back: Side | None = None
    # Share (%) of the border on the left and at the top; None if unclear.
    centring: tuple[int, int] | None = None

    @property
    def score(self) -> float:
        return max(side.score for side in self.sides)

    @property
    def sides(self) -> list[Side]:
        return [self.front] + ([self.back] if self.back else [])

    @property
    def condition(self) -> str:
        return next((name for limit, name in LIMITS if self.score < limit), WORST)

    def findings(self) -> list[str]:
        """What the suggestion rests on, in words."""
        lines = []
        for name, side in (("Front", self.front), ("Back", self.back)):
            if side is None:
                continue
            corners = [CORNER_NAMES[i] for i, area in enumerate(side.corners) if area >= SPOT]
            edges = [EDGE_NAMES[i] for i, length in enumerate(side.edges) if length >= 0.5]
            if not corners and not edges:
                lines.append(f"{name}: no white wear found")
            else:
                parts = []
                if len(corners) == 4:
                    parts.append("all 4 corners")
                elif corners:
                    parts.append(f"{_count(len(corners), 'corner')} ({', '.join(corners)})")
                if edges:
                    parts.append(f"{_count(len(edges), 'edge')} ({', '.join(edges)})")
                lines.append(f"{name}: white wear at " + " and ".join(parts))
            if side.unclear:
                lines.append(f"{name}: {', '.join(side.unclear)} edge not judged "
                             "(scanner background in the picture)")
        if self.centring:
            left, top = self.centring
            text = f"Centring {left}/{100 - left} left to right, {top}/{100 - top} top to bottom"
            if max(left, 100 - left, top, 100 - top) >= OFF_CENTRE:
                text += ": off-centre"
            lines.append(text)
        else:
            lines.append("Centring could not be measured")
        if not self.back:
            lines.append("Scan the back as well: wear shows most there")
        return lines


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("s" if n != 1 else "")


def assess(front: np.ndarray, game, back: np.ndarray | None = None) -> Assessment:
    """Assess the scans of a card (BGR, upright or upside down, cut out to
    the card's edge as the pipeline saves them)."""
    return Assessment(_side(front, game), _side(back, game) if back is not None else None,
                      centring(front, game))


def assess_files(front: str, game, back: str = "") -> Assessment | None:
    image = read_image(front) if front else None
    if image is None:
        return None
    return assess(image, game, read_image(back) if back else None)


def _distance(h: int, w: int, radius: float) -> np.ndarray:
    """Signed distance of each pixel to the card's rounded outline (< 0 inside)."""
    y, x = np.ogrid[0:h, 0:w]
    qx = np.abs(x + 0.5 - w / 2).astype(np.float32) - (w / 2 - radius)
    qy = np.abs(y + 0.5 - h / 2).astype(np.float32) - (h / 2 - radius)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    return outside + np.minimum(np.maximum(qx, qy), 0) - radius


def _side(image: np.ndarray, game) -> Side:
    h, w = image.shape[:2]
    mm = w / game.card_size_mm[0]
    radius = game.corner_radius_mm * mm
    distance = _distance(h, w, radius)
    band = (distance < -BAND[0] * mm) & (distance > -BAND[1] * mm)

    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    light = lab[..., 0]
    chroma = np.hypot(lab[..., 1] - 128, lab[..., 2] - 128)
    reference = float(np.median(light[band]))
    white = band & (light > max(WHITE_L, reference + WHITE_ABOVE)) & (chroma < WHITE_CHROMA)
    white = cv2.morphologyEx(white.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    # Patches of white, without dust and without scanner background.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    background = np.zeros(count, bool)
    unclear = set()
    for index in range(1, count):
        x, y, bw, bh, _area = stats[index]
        if max(bw, bh) > BACKGROUND_RUN * mm:
            background[index] = True
            unclear.add(_edge_of(x + bw / 2, y + bh / 2, w, h))
    # Bits of that background broken off by the print next to it go too.
    near = cv2.dilate(background[labels].astype(np.uint8), np.ones((3, 3), np.uint8),
                      iterations=max(1, int(mm))).astype(bool)
    keep = np.zeros(count, bool)
    for index in range(1, count):
        area = stats[index][4]
        if background[index] or area < SPOT * mm * mm or near[labels == index].any():
            continue
        keep[index] = True
    worn = keep[labels]
    # Where to circle it: patches close together as one.
    grouped = cv2.dilate(worn.astype(np.uint8), np.ones((3, 3), np.uint8),
                         iterations=max(1, int(mm)))
    _, _, boxes, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    spots = [(int(x), int(y), int(bw), int(bh)) for x, y, bw, bh, _ in boxes[1:]]

    reach = radius + CORNER * mm
    y, x = np.ogrid[0:h, 0:w]
    left, right = x < reach, x >= w - reach
    top, bottom = y < reach, y >= h - reach
    corners = []
    for vertical in (top, bottom):
        for horizontal in (left, right):
            corners.append(float(worn[vertical & horizontal].sum()) / mm ** 2)
    edge = worn & ~((left | right) & (top | bottom))
    depth = int(BAND[1] * mm) + 1
    edges = [float(edge[:, :depth].any(axis=1).sum()) / mm,
             float(edge[:, w - depth:].any(axis=1).sum()) / mm,
             float(edge[:depth].any(axis=0).sum()) / mm,
             float(edge[h - depth:].any(axis=0).sum()) / mm]
    return Side(corners, edges, spots, [name for name in EDGE_NAMES if name in unclear])


def _edge_of(x: float, y: float, w: int, h: int) -> str:
    distances = {"left": x, "right": w - x, "top": y, "bottom": h - y}
    return min(distances, key=distances.get)


def centring(image: np.ndarray, game) -> tuple[int, int] | None:
    """Share (%) of the printed border on the left and at the top: where the
    border meets the frame, measured in three places along each side."""
    h, w = image.shape[:2]
    mm = w / game.card_size_mm[0]
    if not game.border_mm:
        return None
    low, high = game.border_mm
    reach = int(high * 1.4 * mm)
    lab = cv2.cvtColor(cv2.GaussianBlur(image, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    step, start = max(1, int(0.25 * mm)), int(0.6 * mm)

    def width(profile: np.ndarray) -> float:
        change = np.linalg.norm(profile[step:] - profile[:-step], axis=1)
        return (start + int(np.argmax(change[start:])) + step / 2) / mm

    def side(strips) -> float | None:
        # Artwork reaching into the frame misleads one place, not two.
        widths = sorted(width(strip) for strip in strips)
        gap, pair = min((b - a, (a, b)) for a, b in zip(widths, widths[1:]))
        border = sum(pair) / 2
        return border if gap <= 0.2 and low <= border <= high else None

    thirds = [(0.25, 0.4), (0.42, 0.58), (0.6, 0.75)]
    rows = [(int(h * a), int(h * b)) for a, b in thirds]
    cols = [(int(w * a), int(w * b)) for a, b in thirds]
    borders = [
        side([lab[a:b, :reach].mean(axis=0) for a, b in rows]),
        side([lab[a:b, w - reach:][:, ::-1].mean(axis=0) for a, b in rows]),
        side([lab[:reach, a:b].mean(axis=1) for a, b in cols]),
        side([lab[h - reach:, a:b][::-1].mean(axis=1) for a, b in cols]),
    ]
    if None in borders:
        return None
    left, right, top, bottom = borders
    return round(100 * left / (left + right)), round(100 * top / (top + bottom))


def marked(image: np.ndarray, side: Side) -> np.ndarray:
    """The image with the white wear circled."""
    out = image[..., :3].copy()
    thickness = max(2, image.shape[1] // 150)
    for x, y, w, h in side.spots:
        centre = (x + w // 2, y + h // 2)
        radius = max(w, h) // 2 + 6 * thickness
        cv2.circle(out, centre, radius, (0, 0, 255), thickness, cv2.LINE_AA)
    return out

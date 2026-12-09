"""Find trading cards in a scanned image and cut them out.

The detector works on any background colour: it samples the colour along the
edges of the scan, marks everything that differs from it, and keeps the
blobs whose bounding rectangle has the aspect ratio of a card. A dark
background (scanner lid open, or black paper over the cards) gives the best
results.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

WORK_SIZE = 1200  # long side, in pixels, of the image used for detection


@dataclass
class DetectedCard:
    image: np.ndarray  # BGR, portrait orientation, perspective corrected
    corners: np.ndarray  # 4x2 float32, tl/tr/br/bl in source image coordinates


@dataclass
class DetectionResult:
    cards: list[DetectedCard] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def order_corners(pts: np.ndarray) -> np.ndarray:
    """Return the 4 points ordered top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


def _threshold(dist: np.ndarray, floor: int = 30) -> np.ndarray:
    dist = cv2.GaussianBlur(np.clip(dist * 2, 0, 255).astype(np.uint8), (5, 5), 0)
    otsu, _ = cv2.threshold(dist, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, mask = cv2.threshold(dist, max(otsu, floor), 255, cv2.THRESH_BINARY)
    return mask


def _local_background(lab: np.ndarray, foreground: np.ndarray) -> np.ndarray:
    """Smooth estimate of the background colour at every pixel.

    With the lid open the background is rarely uniform (room light, scanner
    lamp), so each pixel is compared with the background around it instead of
    one global colour. Foreground pixels are left out of the average.
    """
    valid = (foreground == 0).astype(np.float32)
    if valid.mean() < 0.05:
        return np.broadcast_to(np.median(lab.reshape(-1, 3), axis=0), lab.shape)
    sigma = max(lab.shape[:2]) / 12
    weight = cv2.GaussianBlur(valid, (0, 0), sigma) + 1e-6
    channels = [cv2.GaussianBlur(lab[:, :, i] * valid, (0, 0), sigma) / weight for i in range(3)]
    return np.dstack(channels)


def _foreground_mask(small: np.ndarray) -> np.ndarray:
    blurred = cv2.GaussianBlur(small, (5, 5), 0)
    lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB).astype(np.float32)

    # First guess: everything that differs from the colour along the scan's edges.
    border = 4
    strips = np.concatenate(
        [
            lab[:border].reshape(-1, 3),
            lab[-border:].reshape(-1, 3),
            lab[:, :border].reshape(-1, 3),
            lab[:, -border:].reshape(-1, 3),
        ]
    )
    first = _threshold(np.linalg.norm(lab - np.median(strips, axis=0), axis=2))
    first = cv2.dilate(first, np.ones((15, 15), np.uint8))

    # Second pass against the local background colour.
    mask = _threshold(np.linalg.norm(lab - _local_background(lab, first), axis=2), floor=24)

    # Colour edges catch card frames whose brightness matches the background.
    edges = np.zeros(mask.shape, np.uint8)
    for i, low in ((0, 30), (1, 12), (2, 12)):
        channel = np.clip(lab[:, :, i], 0, 255).astype(np.uint8)
        edges |= cv2.Canny(channel, low, low * 3)
    mask = cv2.bitwise_or(mask, edges)

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))
    # Small closing only: a larger one would bridge narrow gaps between cards.
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=1)
    # Fill holes so each card becomes one solid blob.
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, contours, -1, 255, thickness=cv2.FILLED)
    # Remove thin noise and separate cards that are barely touching.
    return cv2.morphologyEx(filled, cv2.MORPH_OPEN, kernel, iterations=2)


def _card_like(rect, area: float, aspect: float, tolerance: float, grow: float = 0.0) -> bool:
    """Does a blob with minimum-area rectangle `rect` look like a card?

    `grow` is added to both sides of the rectangle (to undo an erosion).
    """
    (_, _), (rw, rh), _ = rect
    if min(rw, rh) == 0:
        return False
    ratio = (max(rw, rh) + 2 * grow) / (min(rw, rh) + 2 * grow)
    return abs(ratio - aspect) / aspect <= tolerance and area / (rw * rh) >= 0.85


def _split_blob(contour, shape, aspect: float, tolerance: float, min_area: float):
    """Separate cards that touch (or whose shadows touch) by eroding the blob.

    Returns minimum-area rectangles of the cards found, in blob coordinates.
    """
    blob = np.zeros(shape, np.uint8)
    cv2.drawContours(blob, [contour], -1, 255, thickness=cv2.FILLED)
    kernel = np.ones((3, 3), np.uint8)
    found = []
    for k in range(2, 60, 2):
        eroded = cv2.erode(blob, kernel, iterations=k)
        if not eroded.any():
            break
        parts, _ = cv2.findContours(eroded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for part in parts:
            area = cv2.contourArea(part)
            rect = cv2.minAreaRect(part)
            if area < min_area * 0.5 or not _card_like(rect, area, aspect, tolerance, grow=k):
                continue
            (cx, cy), (rw, rh), angle = rect
            grown = ((cx, cy), (rw + 2 * k, rh + 2 * k), angle)
            found.append(grown)
            # Remove this card from the blob and keep splitting the rest.
            cv2.fillPoly(blob, [cv2.boxPoints(grown).astype(np.int32)], 0)
            blob = cv2.erode(cv2.dilate(blob, kernel, iterations=1), kernel, iterations=1)
    return found


# Brightness (0-255) by which the line between two touching cards must stand out.
RIDGE_CONTRAST = 6


def _split_row(rect, gray: np.ndarray, mask: np.ndarray, aspect: float, tolerance: float):
    """Separate cards that lie in a row with no gap the mask could see.

    The blob is then as wide as one card and two to four cards long. It is cut
    across where the scan is brightest near each expected border: the hairline
    of background between the cards, or their light edges. Returns minimum-area
    rectangles of the cards, or [] if the blob is not such a row. Each piece is
    fitted to the foreground inside it, as cards in a row rarely line up exactly.
    """
    (_, _), (rw, rh), _ = rect
    long_side, short_side = max(rw, rh), min(rw, rh)
    if short_side < 10:
        return []
    for piece in (short_side * aspect, short_side / aspect):  # stacked, side by side
        count = round(long_side / piece)
        if not 2 <= count <= 4 or abs(long_side / count - piece) / piece > tolerance:
            continue
        # The blob straightened, its long side along x.
        box = cv2.boxPoints(rect).astype(np.float32)
        if np.linalg.norm(box[1] - box[0]) < np.linalg.norm(box[2] - box[1]):
            box = np.roll(box, -1, axis=0)
        length, width = int(round(long_side)), int(round(short_side))
        target = np.float32([[0, 0], [length, 0], [length, width], [0, width]])
        to_row = cv2.getPerspectiveTransform(box, target)
        row = cv2.warpPerspective(gray, to_row, (length, width), flags=cv2.INTER_LINEAR)
        # Middle half of the width only: a neighbouring card's corner can reach in.
        profile = row[width // 4: width - width // 4].mean(axis=0).astype(np.float32)
        # A thin bright line (the cards' light edges, a hairline of background)
        # is brighter than both sides; the edge of a light area such as a text
        # box is not.
        side = max(2, int(piece * 0.03))
        padded = np.pad(profile, side + 1, mode="edge")
        sums = np.concatenate([[0], np.cumsum(padded)])
        index = np.arange(len(profile)) + side + 1
        before = (sums[index - 1] - sums[index - 1 - side]) / side
        after = (sums[index + 1 + side] - sums[index + 2]) / side
        ridge = profile - np.maximum(before, after)
        cuts = [0.0]
        for index in range(1, count):
            expected = index * length / count
            low = int(max(cuts[-1] + piece * 0.5, expected - piece * 0.12))
            high = int(min(length - piece * 0.5, expected + piece * 0.12))
            if high <= low:
                return []
            best = low + int(np.argmax(ridge[low:high + 1]))
            cuts.append(float(best) if ridge[best] >= RIDGE_CONTRAST else expected)
        cuts.append(float(length))
        back = np.linalg.inv(to_row)
        rects = []
        for start, end in zip(cuts, cuts[1:]):
            corners = np.float32([[start, 0], [end, 0], [end, width], [start, width]])
            polygon = cv2.perspectiveTransform(corners[None], back)[0]
            rects.append(_fit_foreground(polygon, mask))
        return rects
    return []


def _fit_foreground(polygon: np.ndarray, mask: np.ndarray):
    """Minimum-area rectangle of the largest foreground region inside `polygon`."""
    inside = np.zeros_like(mask)
    cv2.fillPoly(inside, [np.round(polygon).astype(np.int32)], 255)
    contours, _ = cv2.findContours(cv2.bitwise_and(mask, inside), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    fallback = cv2.minAreaRect(polygon)
    if not contours:
        return fallback
    largest = max(contours, key=cv2.contourArea)
    if cv2.contourArea(largest) < 0.5 * fallback[1][0] * fallback[1][1]:
        return fallback
    return cv2.minAreaRect(largest)


def warp_card(image: np.ndarray, corners: np.ndarray, aspect: float) -> np.ndarray:
    """Cut out the quadrilateral `corners` and map it to an exact card rectangle."""
    tl, tr, br, bl = corners
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    # Normalise to the card's aspect ratio, keeping roughly the scanned resolution.
    out_w = int(round((width + height / aspect) / 2))
    out_h = int(round(out_w * aspect))
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], np.float32)
    matrix = cv2.getPerspectiveTransform(corners.astype(np.float32), dst)
    return cv2.warpPerspective(image, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC)


def _edge_position(profile: np.ndarray, margin: int) -> float:
    """Sub-pixel position of the strongest edge in `profile`, preferring the
    middle of the window (where the coarse detection put the edge)."""
    x = np.arange(len(profile))
    weighted = profile * (1.0 - 0.5 * np.abs(x - margin) / margin)
    i = int(np.argmax(weighted))
    if 0 < i < len(profile) - 1:  # parabola through the peak
        a, b, c = weighted[i - 1], weighted[i], weighted[i + 1]
        denom = a - 2 * b + c
        if denom < 0:
            return i + 0.5 * (a - c) / denom
    return float(i)


def _fit_line(positions: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Robust straight line `across = a * along + b` through edge samples."""
    if len(positions) < 4:
        return None
    pts = np.array(positions, np.float64)
    for _ in range(2):  # drop samples far off the line (corners, neighbours)
        a, b = np.polyfit(pts[:, 0], pts[:, 1], 1)
        error = np.abs(pts[:, 1] - (a * pts[:, 0] + b))
        keep = error <= max(1.5, 2.5 * np.median(error))
        if keep.sum() < 4:
            break
        pts = pts[keep]
    a, b = np.polyfit(pts[:, 0], pts[:, 1], 1)
    return a, b


def refine_corners(image: np.ndarray, corners: np.ndarray, aspect: float) -> np.ndarray:
    """Move the four edges of a coarsely found card onto its real edges.

    The coarse detection works on a downscaled mask, and shadows or the
    scanner light can shift it by a few pixels, which makes the cut-out card
    look crooked. Here the card is straightened with a small margin around
    it, every edge is searched at full resolution along many short sections,
    and straight lines are fitted through them.
    """
    corners = corners.astype(np.float32)
    tl, tr, br, bl = corners
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    if width < 60:
        return corners
    out_w, out_h = int(round(width)), int(round(width * aspect))
    m = max(4, int(round(0.03 * width)))
    dst = np.array([[m, m], [m + out_w - 1, m], [m + out_w - 1, m + out_h - 1],
                    [m, m + out_h - 1]], np.float32)
    matrix = cv2.getPerspectiveTransform(corners, dst)
    big = cv2.warpPerspective(image, matrix, (out_w + 2 * m, out_h + 2 * m),
                              flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    lab = cv2.GaussianBlur(cv2.cvtColor(big, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 1.0)
    gx = np.sqrt(sum(cv2.Sobel(lab[:, :, i], cv2.CV_32F, 1, 0, ksize=3) ** 2 for i in range(3)))
    gy = np.sqrt(sum(cv2.Sobel(lab[:, :, i], cv2.CV_32F, 0, 1, ksize=3) ** 2 for i in range(3)))

    sections = 16
    lines = {}
    for side in ("left", "right", "top", "bottom"):
        vertical = side in ("left", "right")
        length = out_h if vertical else out_w
        start = m if side in ("left", "top") else (m + (out_w if vertical else out_h) - 1)
        lo = start - m
        samples = []
        for k in range(sections):
            # Stay away from the rounded corners.
            a0 = m + int(length * (0.1 + 0.8 * k / sections))
            a1 = m + int(length * (0.1 + 0.8 * (k + 1) / sections))
            if vertical:
                profile = gx[a0:a1, lo:lo + 2 * m + 1].mean(axis=0)
            else:
                profile = gy[lo:lo + 2 * m + 1, a0:a1].mean(axis=1)
            if profile.max() < 8:  # no visible edge in this section
                continue
            samples.append(((a0 + a1) / 2, lo + _edge_position(profile, m)))
        lines[side] = _fit_line(samples)
    if any(line is None for line in lines.values()):
        return corners

    def meet(vertical_line, horizontal_line):
        # x = a*y + b and y = c*x + d
        a, b = vertical_line
        c, d = horizontal_line
        y = (c * b + d) / (1 - a * c)
        return a * y + b, y

    refined = np.array([meet(lines["left"], lines["top"]), meet(lines["right"], lines["top"]),
                        meet(lines["right"], lines["bottom"]), meet(lines["left"], lines["bottom"])],
                       np.float32)
    if np.abs(refined - dst).max() > m:  # the search went astray: keep the coarse result
        return corners
    inverse = np.linalg.inv(matrix)
    return cv2.perspectiveTransform(refined[None], inverse)[0].astype(np.float32)


def find_cards(
    image: np.ndarray,
    aspect: float,
    aspect_tolerance: float = 0.12,
    min_area_fraction: float = 0.01,
) -> DetectionResult:
    """Detect all cards in `image` (BGR).

    `aspect` is height / width of the card in portrait orientation.
    """
    result = DetectionResult()
    h, w = image.shape[:2]
    scale = min(1.0, WORK_SIZE / max(h, w))
    small = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    mask = _foreground_mask(small)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    total_area = small.shape[0] * small.shape[1]
    found: list[tuple[np.ndarray, tuple[float, float]]] = []
    all_rects = []
    rejected_large = 0
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    min_area = min_area_fraction * total_area
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_area:
            continue
        rect = cv2.minAreaRect(contour)
        if _card_like(rect, area, aspect, aspect_tolerance):
            rects = [rect]
        else:
            rects = []
            if area / (rect[1][0] * rect[1][1] or 1) >= 0.8:
                # Cards in a row without a visible gap (eroding cannot part them)
                rects = _split_row(rect, gray, mask, aspect, aspect_tolerance)
            if not rects:
                rects = _split_blob(contour, mask.shape, aspect, aspect_tolerance, min_area)
            if not rects and area > 0.03 * total_area:
                rejected_large += 1
        all_rects += rects

    # Two cards side by side with no gap have nearly a card's shape (126 x 88 mm
    # for 88 x 63 mm cards): one about twice the size of the others is two.
    if len(all_rects) >= 3:
        usual = float(np.median([w * h for _, (w, h), _ in all_rects]))
        split = []
        for rect in all_rects:
            pair = (_split_row(rect, gray, mask, aspect, aspect_tolerance)
                    if rect[1][0] * rect[1][1] > 1.6 * usual else [])
            split += pair if len(pair) == 2 else [rect]
        all_rects = split

    for (cx, cy), size, angle in all_rects:
        # Pixel centres: small (x + 0.5) / scale - 0.5 is the full-size x.
        box = (cv2.boxPoints(((cx, cy), size, angle)) + 0.5) / scale - 0.5
        found.append((order_corners(box), (cx / scale, cy / scale)))

    if rejected_large:
        result.warnings.append(
            f"{rejected_large} object(s) did not look like a card. "
            "Leave a small gap between the cards and keep them flat."
        )

    # Reading order: rows top to bottom, then left to right.
    if found:
        card_h = np.median([np.linalg.norm(c[3] - c[0]) for c, _ in found])
        found.sort(key=lambda item: (round(item[1][1] / (card_h * 0.6)), item[1][0]))

    cut_off = []
    for number, (corners, _) in enumerate(found, start=1):
        tl, tr, br, bl = corners
        if np.linalg.norm(tr - tl) > np.linalg.norm(bl - tl):
            # Card lies sideways: rotate the corner order so the card ends up portrait.
            corners = np.array([bl, tl, tr, br], dtype=np.float32)
        corners = refine_corners(image, corners, aspect)
        if (corners.min() < -1 or corners[:, 0].max() > w or corners[:, 1].max() > h):
            cut_off.append(str(number))
        result.cards.append(DetectedCard(warp_card(image, corners, aspect), corners))
    if cut_off:
        cards = (f"Card {cut_off[0]} lies" if len(cut_off) == 1 else
                 f"Cards {', '.join(cut_off[:-1])} and {cut_off[-1]} lie")
        result.warnings.append(f"{cards} partly outside the scanned area: move "
                               f"{'it' if len(cut_off) == 1 else 'them'} away from the "
                               "edge of the glass.")
    return result

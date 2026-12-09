"""The "Cards" tab: the collection shown as a binder with 3 × 3 pockets per page.

Hovering a card (or focusing it with the keyboard) lifts it out of its pocket:
it grows, casts a shadow, tilts towards the pointer and shows its details.
The lifted card is drawn by a widget on top of the pages (`LiftedCard`), so it
can overlap the neighbouring pockets.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
import threading
from pathlib import Path

from gi.repository import (
    Adw,
    Gdk,
    GdkPixbuf,
    Gio,
    GLib,
    GObject,
    Graphene,
    Gsk,
    Gtk,
    Pango,
)

from . import collection, foil, recheckui, tradeui, zoomview
from .games import GAMES, CardInfo, http
from .games.base import Foil, SetCard, number_key

logger = logging.getLogger(__name__)

COLUMNS, ROWS = 3, 3
POCKETS = COLUMNS * ROWS
THUMB_HEIGHT = 360  # pixels of the textures in the pockets
LARGE_HEIGHT = 900  # pixels of the lifted card and the details
LIFT_SCALE = 1.9  # how much a hovered card grows
TILT_DEGREES = 9.0
SORTS = [("Number", "number"), ("Price: High to Low", "price-desc"),
         ("Price: Low to High", "price-asc"), ("Name", "name")]
ALL_SETS = None  # sidebar entry with every card
ADDED_TODAY = ("added", "today")  # sidebar entry with the cards added today

CSS = """
.binder { background-color: #141519; }
.binder-page { background-color: #1d1f25; border-radius: 14px; padding: 14px;
               box-shadow: 0 2px 8px alpha(black, 0.5), inset 0 0 0 1px alpha(white, 0.06); }
.binder-sidebar { background-color: alpha(black, 0.15); }
.binder-star { color: #f6d32d; }
.binder .dim-label, .binder-sidebar .dim-label { opacity: 0.7; }
"""


def card_number(code: str) -> tuple[int, str]:
    """Sort key from the number in a set code: "AMDE-DE018" -> 18, "OBF 094/197" -> 94."""
    match = re.search(r"(\d+)\s*/", code) or re.search(r"(\d+)\D*$", code)
    return (int(match.group(1)) if match else 10**6, code)


def money(value: float | None) -> str:
    return "–" if value is None else f"{value:,.2f} €".replace(",", " ").replace(".", ",")


def parse_money(text: str) -> float | None:
    """A price as typed: "12,50", "12.50 €", "1.234,50"; None if it is none."""
    text = text.replace("€", "").replace(" ", "").strip()
    if "," in text:  # German: the comma is the decimal mark
        text = text.replace(".", "").replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return round(value, 2) if value >= 0 else None


def sort_cards(cards: list[collection.Card], how: str) -> list[collection.Card]:
    if how == "price-desc":
        return sorted(cards, key=lambda c: (c.price is None, -(c.price or 0), card_number(c.code)))
    if how == "price-asc":
        return sorted(cards, key=lambda c: (c.price is None, c.price or 0, card_number(c.code)))
    if how == "name":
        return sorted(cards, key=lambda c: (c.name.lower(), card_number(c.code)))
    return sorted(cards, key=lambda c: (c.set.lower(), card_number(c.code)))


def summary(cards: list[collection.Card], prices: bool = True) -> str:
    copies = sum(card.quantity for card in cards)
    values = [card.value for card in cards if card.value is not None]
    text = f"{copies} card{'s' if copies != 1 else ''}"
    return text + (f" · {money(sum(values))}" if values and prices else "")


def set_progress(game, cards: list[collection.Card],
                 set_list: list[SetCard]) -> tuple[int, int]:
    """(cards of the set you have, cards in the set). Secret rares and other
    extras beyond the official count don't count."""
    owned = {number_key(game.number(c.code)) for c in cards if c.quantity > 0}
    main = [c for c in set_list if c.main]
    return sum(number_key(c.number) in owned for c in main), len(main)


def with_missing(game, cards: list[collection.Card], set_list: list[SetCard],
                 set_name: str) -> list[collection.Card]:
    """The set in order, a pocket per number like in a binder: your card, or a
    grey stand-in where it is missing. Other versions of a card go at the end."""
    by_number: dict[str, list[collection.Card]] = {}
    for card in sort_cards(cards, "number"):
        by_number.setdefault(number_key(game.number(card.code)), []).append(card)
    pockets, extras = [], []
    for entry in set_list:
        owned = by_number.pop(number_key(entry.number), [])
        if owned:
            pockets.append(owned[0])
            extras += owned[1:]
        else:
            pockets.append(collection.Card(code=entry.code, name=entry.name, set=set_name,
                                           rarity=entry.rarity, quantity=0,
                                           image=entry.image))
    for owned in by_number.values():
        extras += owned
    return pockets + extras


class Textures:
    """Card images scaled down for display, loaded in a thread and cached."""

    def __init__(self):
        self._cache: dict[tuple[str, int], Gdk.Texture | None] = {}
        self._waiting: dict[tuple[str, int], list] = {}
        self._lock = threading.Lock()

    def get(self, path: str, height: int, ready) -> Gdk.Texture | None:
        """The texture if loaded; otherwise None, and `ready(texture)` is called
        in the main loop once it is (with None if the image is missing)."""
        return self._get((path, height), ready, lambda: _scaled_texture(path, height))

    def get_foil(self, path: str, areas: list[Foil], ready) -> Gdk.Texture | None:
        """The foil mask of a card image, like `get`."""
        return self._get((path, tuple(areas)), ready, lambda: _foil_texture(path, areas))

    def _get(self, key, ready, load) -> Gdk.Texture | None:
        if key in self._cache:
            return self._cache[key]
        with self._lock:
            if key in self._waiting:
                self._waiting[key].append(ready)
                return None
            self._waiting[key] = [ready]
        threading.Thread(target=self._load, args=(key, load), daemon=True).start()
        return None

    def _load(self, key, load):
        try:
            texture = load()
        except Exception:  # a broken image must not break the binder
            logger.exception("Cannot show %s", key[0])
            texture = None
        GLib.idle_add(self._loaded, key, texture)

    def _loaded(self, key, texture):
        self._cache[key] = texture
        with self._lock:
            callbacks = self._waiting.pop(key, [])
        for ready in callbacks:
            ready(texture)
        return False


class Downloads:
    """Fetches pictures into the disk cache ahead of time, a few at once."""

    WORKERS = 4

    def __init__(self):
        self._pending: list[str] = []
        self._done: set[str] = set()
        self._running = 0
        self._lock = threading.Lock()

    def want(self, urls: list[str]):
        """Download these, in this order, instead of what was wanted before."""
        if http.offline:
            urls = []
        with self._lock:
            self._pending = [url for url in dict.fromkeys(urls) if url not in self._done]
            starting = max(0, min(self.WORKERS - self._running, len(self._pending)))
            self._running += starting
        for _ in range(starting):
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        while True:
            with self._lock:
                if not self._pending:
                    self._running -= 1
                    return
                url = self._pending.pop(0)
                self._done.add(url)
            try:
                http.get_bytes(url)
            except OSError as err:  # offline: try again on the next page turn
                logger.info("Cannot download %s: %s", url, err)
                with self._lock:
                    self._done.discard(url)
                    self._pending.clear()


def _scaled_texture(path: str, height: int) -> Gdk.Texture | None:
    if path.startswith("https://"):  # the picture of a missing card
        try:
            data = http.get_bytes(path)
        except OSError as err:
            logger.info("Cannot download %s: %s", path, err)
            return None
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)) if data else None
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, -1, height, True)
    except GLib.Error as err:
        logger.info("Cannot show %s: %s", path, err.message)
        return None
    return Gdk.Texture.new_for_pixbuf(pixbuf)


def _memory_texture(rgba) -> Gdk.Texture:
    height, width = rgba.shape[:2]
    return Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8A8,
                                 GLib.Bytes.new(rgba.tobytes()), width * 4)


def _foil_texture(path: str, areas: list[Foil]) -> Gdk.Texture | None:
    import cv2
    import numpy as np

    image = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3:
        return None
    mask = foil.mask(image, areas)
    if mask is None:
        return None
    white = np.full_like(mask, 255)
    return _memory_texture(np.dstack([white, white, white, mask]))


_sparkles: Gdk.Texture | None = None


def sparkle_texture() -> Gdk.Texture:
    """A tile of small coloured glints, for secret rares and up."""
    global _sparkles
    if _sparkles is None:
        import colorsys

        import numpy as np

        size = 96
        rng = np.random.default_rng(7)
        yy, xx = np.mgrid[0:size, 0:size]
        tile = np.zeros((size, size, 4), np.float32)
        for _ in range(26):
            x, y = rng.uniform(0, size, 2)
            radius = rng.uniform(0.6, 1.6)
            # distance on the tile, wrapping round so the tiles join up
            dx = (xx - x + size / 2) % size - size / 2
            dy = (yy - y + size / 2) % size - size / 2
            glow = np.exp(-(dx ** 2 + dy ** 2) / (2 * radius ** 2))
            glow += 0.35 * np.exp(-(dx ** 2) / 0.5 - dy ** 2 / (8 * radius ** 2))
            glow += 0.35 * np.exp(-(dy ** 2) / 0.5 - dx ** 2 / (8 * radius ** 2))
            r, g, b = colorsys.hsv_to_rgb(rng.uniform(0, 1), 0.35, 1.0)
            tile[..., 0] = np.maximum(tile[..., 0], glow * r)
            tile[..., 1] = np.maximum(tile[..., 1], glow * g)
            tile[..., 2] = np.maximum(tile[..., 2], glow * b)
            tile[..., 3] = np.maximum(tile[..., 3], glow)
        alpha = np.clip(tile[..., 3:], 1e-6, 1)
        rgba = np.concatenate([np.clip(tile[..., :3] / alpha, 0, 1), alpha], axis=2)
        _sparkles = _memory_texture((rgba * 255).astype(np.uint8))
    return _sparkles


RAINBOW = ["rgba(255,60,90,0.55)", "rgba(255,200,40,0.55)", "rgba(80,255,120,0.55)",
           "rgba(40,210,255,0.55)", "rgba(150,90,255,0.55)", "rgba(255,60,200,0.55)",
           "rgba(255,60,90,0.55)"]


# Polished metal for foil lettering: light and shade, repeating across the name.
METALS = {
    "gold": ["#8a6512", "#f7e08a", "#c99a2e", "#fff4c2", "#b0811f", "#8a6512"],
    "silver": ["#80858e", "#f2f4f7", "#a9aeb7", "#ffffff", "#9298a2", "#80858e"],
}


def _stops(colours: list[tuple[float, str]]) -> list[Gsk.ColorStop]:
    stops = []
    for offset, colour in colours:
        stop = Gsk.ColorStop()
        stop.offset, stop.color = offset, _rgba(colour)
        stops.append(stop)
    return stops


# PyGObject: `Graphene.Rect().init(...)` returns a pointer into the temporary
# object, which can be freed right away. These helpers keep the object.

def _rect(x: float, y: float, width: float, height: float) -> Graphene.Rect:
    rect = Graphene.Rect()
    rect.init(x, y, width, height)
    return rect


def _point(x: float, y: float) -> Graphene.Point:
    point = Graphene.Point()
    point.init(x, y)
    return point


def _vec3(x: float, y: float, z: float) -> Graphene.Vec3:
    vec = Graphene.Vec3()
    vec.init(x, y, z)
    return vec


_GREY_MATRIX = Graphene.Matrix()
_GREY_MATRIX.init_from_float([0.299, 0.299, 0.299, 0,
                              0.587, 0.587, 0.587, 0,
                              0.114, 0.114, 0.114, 0,
                              0, 0, 0, 1])
_GREY_OFFSET = Graphene.Vec4()
_GREY_OFFSET.init(0.1, 0.1, 0.1, 0)


def _push_missing(snapshot):
    """Draw what follows grey and faint, like a card that is not there."""
    snapshot.push_opacity(0.45)
    snapshot.push_color_matrix(_GREY_MATRIX, _GREY_OFFSET)


def _pop_missing(snapshot):
    snapshot.pop()
    snapshot.pop()


def added_on(cards: list[collection.Card], day: dt.date) -> list[collection.Card]:
    """The cards added (first scanned) on `day`."""
    return [card for card in cards if card.added[:10] == day.isoformat()]


def missing(card: collection.Card | None) -> bool:
    """A card of the set that is not in the collection (shown in grey)."""
    return card is not None and card.quantity <= 0


def _rounded(rect: Graphene.Rect, radius: float) -> Gsk.RoundedRect:
    rounded = Gsk.RoundedRect()
    rounded.init_from_rect(rect, radius)
    return rounded


def _rgba(text: str) -> Gdk.RGBA:
    color = Gdk.RGBA()
    color.parse(text)
    return color


def _card_rect(width: float, height: float, aspect: float, margin: float) -> Graphene.Rect:
    """The largest card rectangle with `aspect` (height / width) in the area."""
    w, h = width - 2 * margin, height - 2 * margin
    if h / w > aspect:
        h = w * aspect
    else:
        w = h / aspect
    return _rect((width - w) / 2, (height - h) / 2, w, h)


class Pocket(Gtk.Widget):
    """One pocket of a binder page, holding a card (or empty)."""

    __gtype_name__ = "TcgBinderPocket"

    def __init__(self, view: BinderView, card: collection.Card | None):
        super().__init__(focusable=card is not None, can_focus=card is not None)
        self.view = view
        self.card = card
        self.texture: Gdk.Texture | None = None
        self.lifted = False
        if card:
            if not missing(card):  # missing cards have no details to open
                self.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            image = view.picture(card)
            if image:
                self.texture = view.textures.get(image, THUMB_HEIGHT, self._loaded)
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda _c, x, y: view.lift(self, x, y))
            motion.connect("motion", lambda _c, x, y: view.tilt(self, x, y))
            motion.connect("leave", lambda *_: view.drop(self))
            self.add_controller(motion)
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: view.show_details(self.card))
            self.add_controller(click)
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", self._on_focus)
            focus.connect("leave", lambda *_: view.drop(self))
            self.add_controller(focus)
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._on_key)
            self.add_controller(keys)
            label = (f"Missing: {card.name}, {card.code}" if missing(card)
                     else f"{card.name}, {card.code}, {card.quantity}×")
            self.update_property([Gtk.AccessibleProperty.LABEL], [label])

    def _on_focus(self, *_):
        # Only for keyboard focus: a click also focuses the pocket.
        root = self.get_root()
        if root and root.get_focus_visible():
            self.view.lift(self, None, None)

    def _on_key(self, _controller, keyval, _code, _state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.view.show_details(self.card)
            return True
        return False

    def _loaded(self, texture):
        self.texture = texture
        self.queue_draw()

    def do_measure(self, orientation, _for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 50, 140, -1, -1
        return 70, 196, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        if width <= 0 or height <= 0:
            return
        pocket = _rect(1, 1, width - 2, height - 2)
        radius = min(width, height) * 0.05
        snapshot.push_rounded_clip(_rounded(pocket, radius))
        snapshot.append_color(_rgba("rgba(255,255,255,0.035)"), pocket)
        snapshot.pop()
        snapshot.append_border(_rounded(pocket, radius), [1] * 4,
                               [_rgba("rgba(255,255,255,0.08)")] * 4)
        if not self.card:
            return
        rect = _card_rect(width, height, self.view.aspect, max(3, width * 0.05))
        absent = missing(self.card)
        if absent:
            _push_missing(snapshot)
        if self.texture:
            # The lifted copy is drawn on top; the pocket keeps a faint shadow of it.
            if self.lifted:
                snapshot.push_opacity(0.25)
            snapshot.push_rounded_clip(_rounded(rect, rect.get_width() * 0.045))
            if hasattr(snapshot, "append_scaled_texture"):
                snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.TRILINEAR, rect)
            else:
                snapshot.append_texture(self.texture, rect)
            snapshot.pop()
            if self.lifted:
                snapshot.pop()
        else:
            self._draw_placeholder(snapshot, rect)
        if absent:
            _pop_missing(snapshot)
        if self.card.quantity > 1:
            self._draw_badge(snapshot, rect)
        if self.has_focus() and not self.lifted:
            snapshot.append_border(_rounded(rect, 6), [2] * 4,
                                   [_rgba("rgba(120,174,237,0.9)")] * 4)

    def _draw_placeholder(self, snapshot, rect):
        snapshot.push_rounded_clip(_rounded(rect, rect.get_width() * 0.045))
        snapshot.append_color(_rgba("rgba(255,255,255,0.07)"), rect)
        snapshot.pop()
        layout = self.create_pango_layout(f"{self.card.name}\n{self.card.code}")
        layout.set_width(int((rect.get_width() - 12) * Pango.SCALE))
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        _, logical = layout.get_pixel_extents()
        snapshot.save()
        snapshot.translate(_point(
            rect.get_x() + 6, rect.get_y() + (rect.get_height() - logical.height) / 2))
        snapshot.append_layout(layout, _rgba("rgba(255,255,255,0.7)"))
        snapshot.restore()

    def _draw_badge(self, snapshot, rect):
        layout = self.create_pango_layout(f"×{self.card.quantity}")
        layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 9"))
        _, logical = layout.get_pixel_extents()
        w, h = logical.width + 12, logical.height + 4
        x = rect.get_x() + rect.get_width() - w - 4
        y = rect.get_y() + 4
        badge = _rect(x, y, w, h)
        snapshot.push_rounded_clip(_rounded(badge, h / 2))
        snapshot.append_color(_rgba("rgba(20,20,24,0.85)"), badge)
        snapshot.pop()
        snapshot.save()
        snapshot.translate(_point(x + 6, y + 2))
        snapshot.append_layout(layout, _rgba("white"))
        snapshot.restore()


class LiftedCard(Gtk.Widget):
    """The hovered card, drawn enlarged above the binder pages."""

    __gtype_name__ = "TcgLiftedCard"

    def __init__(self, view: BinderView):
        super().__init__(can_target=False, can_focus=False, hexpand=True, vexpand=True)
        self.view = view
        self.pocket: Pocket | None = None
        self.texture: Gdk.Texture | None = None
        self.foil: list[Foil] = []
        self.foil_mask: Gdk.Texture | None = None
        self.metal: str = ""  # colour of foil lettering
        self.metal_mask: Gdk.Texture | None = None
        self.progress = 0.0
        self.tilt = (0.0, 0.0)
        target = Adw.CallbackAnimationTarget.new(self._animate)
        self.animation = Adw.TimedAnimation.new(self, 0.0, 1.0, 170, target)
        self.animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self.animation.connect("done", self._done)

    def lift(self, pocket: Pocket):
        if self.pocket and self.pocket is not pocket:
            self.pocket.lifted = False
            self.pocket.queue_draw()
            self.progress = 0.0
        self.pocket = pocket
        pocket.lifted = True
        pocket.queue_draw()
        self.tilt = (0.0, 0.0)
        card = pocket.card
        self.texture = pocket.texture
        image = self.view.picture(card)
        if image:
            large = self.view.textures.get(image, LARGE_HEIGHT, self._large_loaded(pocket))
            self.texture = large or self.texture
        areas = [] if missing(card) else self.view.game.foil(card.rarity, card.variant)
        # Rainbow where the card is foil; polished metal where its lettering is.
        self.foil = [area for area in areas if not area.metal]
        lettering = [area for area in areas if area.metal]
        self.metal = lettering[0].metal if lettering else ""
        self.foil_mask = self.metal_mask = None
        if image and not image.startswith("https://"):
            if self.foil:
                self.foil_mask = self.view.textures.get_foil(
                    image, self.foil, self._mask_loaded(pocket, "foil_mask"))
            if lettering:
                self.metal_mask = self.view.textures.get_foil(
                    image, lettering, self._mask_loaded(pocket, "metal_mask"))
        self._run(self.progress, 1.0)

    def _mask_loaded(self, pocket, attribute: str):
        def ready(texture):
            if self.pocket is pocket:
                setattr(self, attribute, texture)
                self.queue_draw()
        return ready

    def _large_loaded(self, pocket):
        def ready(texture):
            if self.pocket is pocket and texture:
                self.texture = texture
                self.queue_draw()
        return ready

    def drop(self, pocket: Pocket | None = None):
        if pocket is not None and pocket is not self.pocket:
            return
        if self.pocket:
            self._run(self.progress, 0.0)

    def clear(self):
        self.animation.skip()
        if self.pocket:
            self.pocket.lifted = False
        self.pocket, self.progress = None, 0.0
        self.queue_draw()

    def set_tilt(self, x: float, y: float):
        self.tilt = (max(-1.0, min(1.0, x)), max(-1.0, min(1.0, y)))
        self.queue_draw()

    def _run(self, start: float, end: float):
        self.animation.pause()
        self.animation.set_value_from(start)
        self.animation.set_value_to(end)
        self.animation.play()

    def _animate(self, value):
        self.progress = value
        self.queue_draw()

    def _done(self, _animation):
        if self.progress <= 0.001 and self.pocket:
            self.pocket.lifted = False
            self.pocket.queue_draw()
            self.pocket = None

    def do_snapshot(self, snapshot):
        pocket, t = self.pocket, self.progress
        if not pocket or t <= 0 or not pocket.get_mapped():
            return
        ok, bounds = pocket.compute_bounds(self)
        if not ok:
            return
        aspect = self.view.aspect
        rect = _card_rect(bounds.get_width(), bounds.get_height(), aspect,
                          max(3, bounds.get_width() * 0.05))
        w0, h0 = rect.get_width(), rect.get_height()
        start_x = bounds.get_x() + rect.get_x() + w0 / 2
        start_y = bounds.get_y() + rect.get_y() + h0 / 2
        info = self._info_layout(pocket.card)
        _, info_size = info.get_pixel_extents()
        info_h = info_size.height + 16
        # Grow as much as fits in the view, then keep the card inside it.
        width, height = self.get_width(), self.get_height()
        scale = min(LIFT_SCALE, (height - 24 - info_h) / h0, (width - 24) / w0)
        scale = max(1.0, scale)
        w1, h1 = w0 * scale, h0 * scale
        end_x = min(max(start_x, w1 / 2 + 12), width - w1 / 2 - 12)
        end_y = min(max(start_y, h1 / 2 + 12), height - h1 / 2 - 12 - info_h)
        s = 1 + (scale - 1) * t
        cx, cy = start_x + (end_x - start_x) * t, start_y + (end_y - start_y) * t
        w, h = w0 * s, h0 * s
        card_rect = _rect(-w / 2, -h / 2, w, h)
        radius = w * 0.045

        snapshot.save()
        snapshot.translate(_point(cx, cy))
        if not self._draw_flat(snapshot, card_rect, radius, pocket, t):
            self._draw_card(snapshot, card_rect, radius, pocket, t)

        # Details below the card.
        if t > 0.6:
            alpha = (t - 0.6) / 0.4
            box_w = max(info_size.width + 24, min(w, 260))
            box = _rect(-box_w / 2, h / 2 + 8, box_w, info_size.height + 12)
            snapshot.push_opacity(alpha)
            snapshot.push_rounded_clip(_rounded(box, 8))
            snapshot.append_color(_rgba("rgba(20,21,26,0.92)"), box)
            snapshot.pop()
            snapshot.translate(_point(-info_size.width / 2, h / 2 + 14))
            snapshot.append_layout(info, _rgba("white"))
            snapshot.pop()
        snapshot.restore()

    def _draw_flat(self, snapshot, card_rect, radius, pocket, t) -> bool:
        """Draw the tilted card into a picture of its own, then add that
        picture: GTK's GPU renderers can leave bright seams in tilted (3D)
        drawing where it crosses the edges of the binder pages below.
        Returns False if there is no renderer to draw with."""
        native = self.get_native()
        renderer = native.get_renderer() if native else None
        surface = native.get_surface() if native else None
        if not renderer or not surface:
            return False
        scale = surface.get_scale() if hasattr(surface, "get_scale") else self.get_scale_factor()
        inner = Gtk.Snapshot()
        inner.scale(scale, scale)
        self._draw_card(inner, card_rect, radius, pocket, t)
        node = inner.to_node()
        if node is None:
            return True  # nothing to draw
        bounds = node.get_bounds()
        x0, y0 = math.floor(bounds.get_x()), math.floor(bounds.get_y())
        x1 = math.ceil(bounds.get_x() + bounds.get_width())
        y1 = math.ceil(bounds.get_y() + bounds.get_height())
        if x1 <= x0 or y1 <= y0:
            return True
        texture = renderer.render_texture(node, _rect(x0, y0, x1 - x0, y1 - y0))
        snapshot.append_texture(texture, _rect(x0 / scale, y0 / scale,
                                               (x1 - x0) / scale, (y1 - y0) / scale))
        return True

    def _draw_card(self, snapshot, card_rect, radius, pocket, t):
        """The card with its shadow, tilted, centred on (0, 0)."""
        w, h = card_rect.get_width(), card_rect.get_height()
        shadow = _rounded(card_rect, radius)
        snapshot.append_outset_shadow(shadow, _rgba(f"rgba(0,0,0,{0.55 * t:.3f})"),
                                      0, 10 * t, 2 * t, 28 * t)
        snapshot.save()
        snapshot.perspective(1200)
        tx, ty = self.tilt
        snapshot.rotate_3d(-ty * TILT_DEGREES * t, _vec3(1, 0, 0))
        snapshot.rotate_3d(tx * TILT_DEGREES * t, _vec3(0, 1, 0))
        snapshot.push_rounded_clip(_rounded(card_rect, radius))
        absent = missing(pocket.card)
        if absent:
            _push_missing(snapshot)
        if self.texture:
            if hasattr(snapshot, "append_scaled_texture"):
                snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.TRILINEAR,
                                               card_rect)
            else:
                snapshot.append_texture(self.texture, card_rect)
            if self.foil_mask and hasattr(snapshot, "push_mask"):
                self._draw_foil(snapshot, card_rect, tx, ty, t)
            if self.metal_mask and hasattr(snapshot, "push_mask"):
                self._draw_metal(snapshot, card_rect, tx, ty, t)
            # A soft highlight that moves with the tilt, like light on a sleeve.
            highlight = _rect(-w / 2, -h / 2, w, h)
            start = _point(-w / 2 * (1 + tx), -h / 2 * (1 + ty))
            end = _point(w / 2, h / 2)
            stops = [Gsk.ColorStop(), Gsk.ColorStop()]
            stops[0].offset, stops[0].color = 0.0, _rgba(f"rgba(255,255,255,{0.12 * t:.3f})")
            stops[1].offset, stops[1].color = 0.6, _rgba("rgba(255,255,255,0)")
            snapshot.append_linear_gradient(highlight, start, end, stops)
        else:
            snapshot.append_color(_rgba("#2a2d35"), card_rect)
        if absent:
            _pop_missing(snapshot)
        snapshot.pop()
        snapshot.restore()

    def _draw_foil(self, snapshot, rect: Graphene.Rect, tx: float, ty: float, t: float):
        """Rainbow, glare and glints where the card is foil; they move as it tilts."""
        w, h = rect.get_width(), rect.get_height()
        x, y = rect.get_x(), rect.get_y()
        strength = t * (0.5 + 0.5 * min(1.0, math.hypot(tx, ty)))
        # push_mask records the mask first, then what it masks.
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        snapshot.append_texture(self.foil_mask, rect)
        snapshot.pop()
        snapshot.push_opacity(strength)
        snapshot.push_blend(Gsk.BlendMode.SCREEN)
        snapshot.append_texture(self.texture, rect)
        snapshot.pop()
        # Bands of colour across the card, shifted by the tilt
        shift_x, shift_y = tx * w * 0.5, ty * h * 0.5
        start = _point(x + shift_x, y + shift_y)
        end = _point(x + shift_x + w * 0.55, y + shift_y + h * 0.35)
        snapshot.append_repeating_linear_gradient(
            rect, start, end, _stops([(i / 6, c) for i, c in enumerate(RAINBOW)]))
        # A bright glare that runs across as the card turns
        glare = 0.5 + 0.45 * max(-1.0, min(1.0, tx + ty * 0.5))
        snapshot.append_linear_gradient(
            rect, _point(x, y), _point(x + w, y + h),
            _stops([(max(0.0, glare - 0.18), "rgba(255,255,255,0)"),
                    (glare, "rgba(255,255,255,0.55)"),
                    (min(1.0, glare + 0.18), "rgba(255,255,255,0)")]))
        if any(area.sparkle for area in self.foil):
            tile = sparkle_texture()
            size = w / 5
            offset_x, offset_y = tx * size * 0.6, ty * size * 0.6
            snapshot.push_repeat(rect, _rect(x + offset_x, y + offset_y, size, size))
            snapshot.append_texture(tile, _rect(x + offset_x, y + offset_y, size, size))
            snapshot.pop()
        snapshot.pop()  # blend
        snapshot.pop()  # opacity
        snapshot.pop()  # mask

    def _draw_metal(self, snapshot, rect: Graphene.Rect, tx: float, ty: float, t: float):
        """Foil lettering as polished gold or silver, with a shine that moves as
        the card tilts. Drawn over the scan: there, foil letters often come out
        dark, because the foil reflects the scanner's light away."""
        w, h = rect.get_width(), rect.get_height()
        x, y = rect.get_x(), rect.get_y()
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        snapshot.append_texture(self.metal_mask, rect)
        snapshot.pop()
        snapshot.push_opacity(t)
        # Bands of light and shade across the letters, shifted by the tilt
        shift = (tx + ty * 0.5) * w * 0.4
        start = _point(x + shift, y)
        end = _point(x + shift + w * 0.35, y + h * 0.12)
        snapshot.append_repeating_linear_gradient(
            rect, start, end, _stops([(i / (len(colours) - 1), c)
                                      for colours in [METALS[self.metal]]
                                      for i, c in enumerate(colours)]))
        # A bright glint that runs along the name as the card turns
        glint = 0.5 + 0.45 * max(-1.0, min(1.0, tx + ty * 0.5))
        snapshot.append_linear_gradient(
            rect, _point(x, y), _point(x + w, y + h * 0.3),
            _stops([(max(0.0, glint - 0.08), "rgba(255,255,255,0)"),
                    (glint, "rgba(255,255,255,0.8)"),
                    (min(1.0, glint + 0.08), "rgba(255,255,255,0)")]))
        snapshot.pop()  # opacity
        snapshot.pop()  # mask

    def _info_layout(self, card: collection.Card) -> Pango.Layout:
        facts = [card.code]
        if card.rarity:
            facts.append(card.rarity)
        if card.edition:
            facts.append("1st Edition")
        second = " · ".join(facts)
        prices = self.view.show_prices
        third = f"{card.quantity}× · {money(card.price)}" if prices else f"{card.quantity}×"
        if missing(card):
            third = "Not in your collection"
        elif prices and card.price is not None and card.quantity > 1:
            third += f" each · {money(card.value)}"
        layout = self.create_pango_layout("")
        layout.set_markup(f"<b>{GLib.markup_escape_text(card.name)}</b>\n"
                          f"<small>{GLib.markup_escape_text(second)}\n"
                          f"{GLib.markup_escape_text(third)}</small>", -1)
        layout.set_alignment(Pango.Alignment.CENTER)
        return layout


class BinderView(Gtk.Box):
    """Sidebar with the sets of the chosen game, and the binder pages."""

    __gtype_name__ = "TcgBinderView"

    spread = GObject.Property(type=bool, default=False)  # two pages side by side
    narrow = GObject.Property(type=bool, default=False)  # no room for the sidebar

    def __init__(self, window):
        super().__init__(css_classes=["binder"])
        self.window = window
        self.textures = Textures()
        self.downloads = Downloads()
        self.cards: list[collection.Card] = []
        self.game = next(iter(GAMES.values()))
        self.current_set = ALL_SETS
        self.page = 0  # first page shown
        self.loaded_from: tuple | None = None  # (path, mtime) of the cards shown
        self._loading = False
        # A reload asked for while one runs: None, or whether it was forced.
        self._reload_again: bool | None = None
        # Card lists of the sets, by (game id, set name): None while unknown
        self.set_lists: dict[tuple[str, str], list[SetCard] | None] = {}

        self.append(self._build_sidebar())
        self.append(self._build_content())
        self.connect("notify::spread", lambda *_: self._render())
        self.connect("notify::narrow", self._on_narrow)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    # --- construction ---------------------------------------------------

    def _build_sidebar(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=250,
                      css_classes=["binder-sidebar"])
        names = [game.display_name for game in GAMES.values()]
        self.game_dropdown = Gtk.DropDown.new_from_strings(names)
        self.game_dropdown.set_margin_top(12)
        self.game_dropdown.set_margin_start(12)
        self.game_dropdown.set_margin_end(12)
        self.game_dropdown.connect("notify::selected", self._on_game_changed)
        box.append(self.game_dropdown)
        self.search = Gtk.SearchEntry(placeholder_text="Search Cards", margin_start=12,
                                      margin_end=12)
        self.search.connect("search-changed", lambda *_: self._show_cards(reset=True))
        box.append(self.search)
        self.set_list = Gtk.ListBox(css_classes=["navigation-sidebar"],
                                    selection_mode=Gtk.SelectionMode.SINGLE)
        self.set_list.connect("row-selected", self._on_set_selected)
        box.append(Gtk.ScrolledWindow(child=self.set_list, vexpand=True,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.total_label = Gtk.Label(xalign=0, margin_start=16, margin_bottom=12,
                                     css_classes=["dim-label", "caption"])
        box.append(self.total_label)
        self.sidebar = box
        return box

    def _build_content(self) -> Gtk.Widget:
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6, margin_start=16, margin_end=16)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                         valign=Gtk.Align.CENTER)
        self.set_dropdown = Gtk.DropDown(visible=False, halign=Gtk.Align.START)
        self.set_dropdown.connect("notify::selected", self._on_set_dropdown)
        self.heading = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                 css_classes=["title-3"])
        self.subheading = Gtk.Label(xalign=0, css_classes=["dim-label", "caption"])
        titles.append(self.set_dropdown)
        titles.append(self.heading)
        titles.append(self.subheading)
        bar.append(titles)
        self.sort_dropdown = Gtk.DropDown.new_from_strings([label for label, _ in self.sorts])
        self.sort_dropdown.set_valign(Gtk.Align.CENTER)
        self.sort_dropdown.set_tooltip_text("Sort")
        self.sort_dropdown.connect("notify::selected", lambda *_: self._show_cards(reset=True))
        bar.append(self.sort_dropdown)
        self.missing_button = Gtk.ToggleButton(
            label="Show Missing", valign=Gtk.Align.CENTER,
            active=bool(getattr(self.window.settings, "show_missing", False)))
        self.missing_button.connect("toggled", self._on_missing_toggled)
        bar.append(self.missing_button)
        self.prices_button = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                                        tooltip_text="Update Prices")
        self.prices_button.connect("clicked", lambda *_: self.update_prices())
        bar.append(self.prices_button)
        actions = Gio.SimpleActionGroup()
        for name, callback in (("export-trade", lambda *_: tradeui.export(self)),
                               ("compare-trade", lambda *_: tradeui.compare(self)),
                               ("recheck", lambda *_: recheckui.start(self))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            actions.add_action(action)
        self.insert_action_group("binder", actions)
        trade_menu = Gio.Menu()
        trade_menu.append("Export Trade List…", "binder.export-trade")
        trade_menu.append("Compare With a Trade List…", "binder.compare-trade")
        bar.append(Gtk.MenuButton(icon_name="send-to-symbolic", menu_model=trade_menu,
                                  valign=Gtk.Align.CENTER, tooltip_text="Trade"))
        more_menu = Gio.Menu()
        more_menu.append("Recognise Cards Again…", "binder.recheck")
        bar.append(Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=more_menu,
                                  valign=Gtk.Align.CENTER, tooltip_text="More"))
        content.append(bar)
        self._show_online()

        self.pages_box = Gtk.Box(spacing=28, homogeneous=True, hexpand=True, vexpand=True,
                                 margin_start=20, margin_end=20, margin_top=8, margin_bottom=8)
        self.lifted = LiftedCard(self)
        overlay = Gtk.Overlay(child=self.pages_box, vexpand=True)
        overlay.add_overlay(self.lifted)
        overlay.set_clip_overlay(self.lifted, False)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL
                                           | Gtk.EventControllerScrollFlags.DISCRETE)
        scroll.connect("scroll", self._on_scroll)
        overlay.add_controller(scroll)

        self.empty = Adw.StatusPage(icon_name="view-grid-symbolic", vexpand=True,
                                    title="No Cards Yet",
                                    description="Scan cards and save them with "
                                                "“Add to Collection” turned on.")
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(overlay, "binder")
        self.stack.add_named(self.empty, "empty")
        content.append(self.stack)

        nav = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_bottom=12)
        self.previous = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Previous Page",
                                   css_classes=["circular", "flat"])
        self.previous.connect("clicked", lambda *_: self.turn(-1))
        self.next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Next Page",
                               css_classes=["circular", "flat"])
        self.next.connect("clicked", lambda *_: self.turn(1))
        self.page_label = Gtk.Label(css_classes=["dim-label", "numeric"], width_chars=16)
        nav.append(self.previous)
        nav.append(self.page_label)
        nav.append(self.next)
        content.append(nav)
        self.nav = nav
        return content

    # --- data -------------------------------------------------------------

    @property
    def aspect(self) -> float:
        return self.game.aspect

    @property
    def path(self) -> Path:
        return self.window.collection_path(self.game)

    def reload(self, force: bool = False):
        """Read the collection again if the workbook changed (in a thread)."""
        path = self.path
        try:
            stamp = (path, path.stat().st_mtime)
        except OSError:
            stamp = (path, None)
        if self._loading:
            # Always read again afterwards: the game (and so the path) may
            # have changed meanwhile.
            self._reload_again = bool(self._reload_again) or force
            return
        if stamp == self.loaded_from and not force:
            return
        self._loading = True

        def work():
            return collection.load(path)

        def done(cards, error):
            self._loading = False
            if error:
                self.window.toast(f"Could not read {path.name}: {error}")
                cards = []
            self.loaded_from = stamp
            self.set_cards(cards or [])
            if self._reload_again is not None:
                again, self._reload_again = self._reload_again, None
                self.reload(force=again)

        self.window.run_in_thread(work, done)

    def set_cards(self, cards: list[collection.Card]):
        self.cards = cards
        self._fill_sets()
        self._show_cards(reset=False)
        self._load_set_lists()
        sell = getattr(self.window, "sell", None)
        if sell and self.window.stack.get_visible_child_name() == "sell":
            sell.refresh()

    # --- complete sets --------------------------------------------------------

    def _load_set_lists(self):
        """Fetch the card lists of the sets in the collection (in a thread;
        cached for a week), for the progress, the star and the missing cards."""
        if not self.window.settings.set_lists:
            return
        game = self.game
        wanted = {}
        for card in self.cards:
            key = (game.id, card.set)
            if (card.set and key not in self.set_lists and key not in wanted
                    and game.number(card.code)):
                wanted[key] = card
        if not wanted:
            return
        for key in wanted:
            self.set_lists[key] = None

        def work():
            for key, card in wanted.items():
                try:
                    cards = game.set_list(card.code, card.language.lower(), card.card_id,
                                          set_name=card.set)
                except OSError as err:
                    logger.info("No card list for %s: %s", key[1], err)
                    GLib.idle_add(self.set_lists.pop, key, None)  # try again next time
                    continue
                GLib.idle_add(self._set_list_loaded, key, cards)

        threading.Thread(target=work, daemon=True).start()

    def _set_list_loaded(self, key, cards):
        self.set_lists[key] = cards
        if key[0] == self.game.id:
            self._fill_sets()
            # All Cards too: a card whose scan is gone now has a picture.
            if key[1] == self.current_set or self.current_set is ALL_SETS:
                self._render()
        return False

    def progress(self, set_name: str) -> tuple[int, int] | None:
        if not self.window.settings.set_lists:
            return None
        cards = self.set_lists.get((self.game.id, set_name))
        if not cards:
            return None
        return set_progress(self.game, [c for c in self.cards if c.set == set_name], cards)

    def with_missing(self, cards, set_list, set_name):
        return with_missing(self.game, cards, set_list, set_name)

    @property
    def show_prices(self) -> bool:
        return self.window.settings.prices

    @property
    def sorts(self) -> list[tuple[str, str]]:
        return [sort for sort in SORTS if self.show_prices or not sort[1].startswith("price")]

    def online_changed(self):
        """Follow the Online preferences: prices, set lists, offline mode."""
        self._show_online()
        if self.window.settings.set_lists:
            self._load_set_lists()
        self._fill_sets()
        self._show_cards(reset=False)

    def _show_online(self):
        settings = self.window.settings
        self.missing_button.set_visible(settings.set_lists)
        self.prices_button.set_visible(settings.prices)
        self.prices_button.set_sensitive(not settings.offline)
        self.prices_button.set_tooltip_text(
            "Update Prices" if not settings.offline else "Offline mode is on")
        # Without prices, no sorting by price: keep the chosen order if it stays.
        model = self.sort_dropdown.get_model()
        shown = [model.get_string(index) for index in range(model.get_n_items())]
        labels = [label for label, _ in self.sorts]
        if shown != labels:
            chosen = shown[self.sort_dropdown.get_selected()] if shown else ""
            self.sort_dropdown.set_model(Gtk.StringList.new(labels))
            self.sort_dropdown.set_selected(labels.index(chosen) if chosen in labels else 0)

    def picture(self, card: collection.Card) -> str:
        """The image to show for a card: its saved scan, or the picture from the
        set's card list if the scan is gone (moved, deleted, never saved)."""
        image = card.image
        if image.startswith("https://") or (image and Path(image).is_file()):
            return image
        set_list = self.set_lists.get((self.game.id, card.set)) or []
        number = number_key(self.game.number(card.code))
        stand_in = next((entry.image for entry in set_list
                         if number and number_key(entry.number) == number), "")
        return stand_in or image

    def _on_missing_toggled(self, button):
        self.window.settings.show_missing = button.get_active()
        self.window.settings.save()
        self._show_cards(reset=True)

    @property
    def showing_missing(self) -> bool:
        return (self.window.settings.set_lists and self.missing_button.get_active()
                and self.in_a_set
                and not self.search.get_text().strip()
                and bool(self.set_lists.get((self.game.id, self.current_set))))

    def _sets(self) -> list[str]:
        return sorted({card.set for card in self.cards if card.set}, key=str.lower)

    def _fill_sets(self):
        selected = self.current_set
        self._filling = True
        while row := self.set_list.get_row_at_index(0):
            self.set_list.remove(row)
        entries = [(ALL_SETS, "All Cards", self.cards)]
        today = self.added_today()
        if today or selected == ADDED_TODAY:
            entries.append((ADDED_TODAY, "Added Today", today))
        entries += [(name, name, [c for c in self.cards if c.set == name]) for name in self._sets()]
        for key, title, cards in entries:
            row = Gtk.ListBoxRow()
            row.set_key = key
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6,
                          margin_bottom=6, margin_start=6, margin_end=6)
            heading = Gtk.Box(spacing=6)
            heading.append(Gtk.Label(label=title, xalign=0, hexpand=True,
                                     ellipsize=Pango.EllipsizeMode.END))
            details = summary(cards, self.show_prices)
            done = self.progress(key) if key not in (ALL_SETS, ADDED_TODAY) else None
            if done:
                details += f" · {done[0]} / {done[1]}"
                if done[0] == done[1]:
                    heading.append(Gtk.Image(icon_name="starred-symbolic",
                                             css_classes=["binder-star"],
                                             tooltip_text="Set complete"))
            box.append(heading)
            box.append(Gtk.Label(label=details, xalign=0,
                                 css_classes=["dim-label", "caption"]))
            row.set_child(box)
            self.set_list.append(row)
            if key == selected:
                self.set_list.select_row(row)
        if not self.set_list.get_selected_row():
            self.current_set = ALL_SETS
            self.set_list.select_row(self.set_list.get_row_at_index(0))
        self.set_dropdown.set_model(Gtk.StringList.new([title for _k, title, _c in entries]))
        keys = [key for key, _t, _c in entries]
        self.set_dropdown.set_selected(keys.index(self.current_set))
        self._set_keys = keys
        self.total_label.set_label(f"{self.game.display_name}: {summary(self.cards, self.show_prices)}")
        self._filling = False

    @property
    def in_a_set(self) -> bool:
        """Whether one set is shown (not All Cards or Added Today)."""
        return self.current_set not in (ALL_SETS, ADDED_TODAY)

    def added_today(self) -> list[collection.Card]:
        return added_on(self.cards, dt.date.today())

    def visible_cards(self) -> list[collection.Card]:
        cards = self.cards
        query = self.search.get_text().strip().lower()
        if query:
            cards = [c for c in cards
                     if query in f"{c.name} {c.english} {c.code} {c.set}".lower()]
        elif self.current_set == ADDED_TODAY:
            cards = self.added_today()
        elif self.current_set is not ALL_SETS:
            cards = [c for c in cards if c.set == self.current_set]
            if self.showing_missing:
                return self.with_missing(
                    cards, self.set_lists[(self.game.id, self.current_set)], self.current_set)
        return sort_cards(cards, self.sorts[self.sort_dropdown.get_selected()][1])

    # --- showing ------------------------------------------------------------

    @property
    def pages_per_view(self) -> int:
        return 2 if self.spread else 1

    def _show_cards(self, reset: bool):
        if reset:
            self.page = 0
        self._render()

    def _render(self):
        self.lifted.clear()
        cards = self.visible_cards()
        query = self.search.get_text().strip()
        if query:
            self.heading.set_label(f"Search: {query}")
        else:
            self.heading.set_label({ALL_SETS: "All Cards", ADDED_TODAY: "Added Today"}
                                   .get(self.current_set, self.current_set))
        owned = [card for card in cards if not missing(card)]
        text = summary(owned, self.show_prices) if owned else ""
        done = self.progress(self.current_set) if self.in_a_set else None
        if done and not query:
            text += f" · {done[0]} of {done[1]} in the set"
            if done[0] == done[1]:
                text += " · complete ★"
        self.subheading.set_label(text)
        # In a set the toggle shows its missing cards; the set's order is fixed then.
        in_set = self.in_a_set and not query
        self.missing_button.set_sensitive(in_set)
        self.missing_button.set_tooltip_text(
            "Show the cards of this set you don't have, in grey" if in_set
            else "Choose a set to see its missing cards")
        self.sort_dropdown.set_sensitive(not self.showing_missing)
        self.stack.set_visible_child_name("binder" if self.cards else "empty")
        self.nav.set_visible(bool(self.cards))
        pages = max(1, math.ceil(len(cards) / POCKETS))
        per_view = self.pages_per_view
        self.page = max(0, min(self.page - self.page % per_view, pages - 1))
        while child := self.pages_box.get_first_child():
            self.pages_box.remove(child)
        for index in range(self.page, self.page + per_view):
            self.pages_box.append(self._page(cards[index * POCKETS:(index + 1) * POCKETS]))
        last = min(self.page + per_view, pages)
        self.page_label.set_label(f"Page {self.page + 1} of {pages}" if last == self.page + 1
                                  else f"Pages {self.page + 1}–{last} of {pages}")
        self.previous.set_sensitive(self.page > 0)
        self.next.set_sensitive(self.page + per_view < pages)
        self._preload(cards)

    def _preload(self, cards: list[collection.Card]):
        """Load the pages next to the shown ones, and download the other
        pictures of the set in the background, so turning a page does not
        wait for the network."""
        shown = self.pages_per_view * POCKETS
        start = self.page * POCKETS
        near = cards[start + shown:start + 2 * shown] + cards[max(0, start - shown):start]
        for card in near:
            if image := self.picture(card):
                self.textures.get(image, THUMB_HEIGHT, lambda _texture: None)
        ahead = cards[start:] + cards[:start]
        self.downloads.want([image for card in ahead
                             if (image := self.picture(card)).startswith("https://")])

    def _page(self, cards: list[collection.Card]) -> Gtk.Widget:
        grid = Gtk.Grid(row_homogeneous=True, column_homogeneous=True, row_spacing=10,
                        column_spacing=10, css_classes=["binder-page"])
        for index in range(POCKETS):
            card = cards[index] if index < len(cards) else None
            grid.attach(Pocket(self, card), index % COLUMNS, index // COLUMNS, 1, 1)
        # Past the last page (the right side of a spread) the pockets stay empty,
        # as in a real binder.
        return Gtk.AspectFrame(ratio=1 / self.aspect, obey_child=False, child=grid)

    def turn(self, step: int):
        cards = len(self.visible_cards())
        pages = max(1, math.ceil(cards / POCKETS))
        new = self.page + step * self.pages_per_view
        if 0 <= new < pages:
            self.page = new
            self._render()

    # --- hover ---------------------------------------------------------------

    def lift(self, pocket: Pocket, x, y):
        self.lifted.lift(pocket)
        if x is not None:
            self.tilt(pocket, x, y)

    def tilt(self, pocket: Pocket, x: float, y: float):
        if self.lifted.pocket is pocket:
            w, h = max(1, pocket.get_width()), max(1, pocket.get_height())
            self.lifted.set_tilt(2 * x / w - 1, 2 * y / h - 1)

    def drop(self, pocket: Pocket):
        self.lifted.drop(pocket)

    # --- events -----------------------------------------------------------

    def _on_game_changed(self, dropdown, _pspec):
        self.game = list(GAMES.values())[dropdown.get_selected()]
        self.current_set = ALL_SETS
        self.search.set_text("")
        self.reload(force=True)

    def select_game(self, game):
        games = list(GAMES.values())
        if game in games and games.index(game) != self.game_dropdown.get_selected():
            self.game_dropdown.set_selected(games.index(game))

    def _on_set_selected(self, _listbox, row):
        if row is None or getattr(self, "_filling", False):
            return
        self.current_set = row.set_key
        if self.search.get_text():
            self.search.set_text("")
        self._show_cards(reset=True)
        self.set_dropdown.set_selected(self._set_keys.index(self.current_set))

    def _on_set_dropdown(self, dropdown, _pspec):
        if getattr(self, "_filling", False) or not hasattr(self, "_set_keys"):
            return
        index = dropdown.get_selected()
        if index < len(self._set_keys):
            row = self.set_list.get_row_at_index(index)
            if row:
                self.set_list.select_row(row)

    def _on_narrow(self, *_):
        self.sidebar.set_visible(not self.narrow)
        self.set_dropdown.set_visible(self.narrow)
        self.heading.set_visible(not self.narrow)

    def _on_scroll(self, _controller, _dx, dy):
        if dy:
            self.turn(1 if dy > 0 else -1)
            return True
        return False

    def _on_key(self, _controller, keyval, _code, state):
        if state & Gdk.ModifierType.CONTROL_MASK:
            return False
        if keyval in (Gdk.KEY_Page_Down,):
            self.turn(1)
            return True
        if keyval in (Gdk.KEY_Page_Up,):
            self.turn(-1)
            return True
        return False

    # --- details and prices ----------------------------------------------------

    def show_details(self, card: collection.Card):
        if missing(card):
            return
        self.lifted.drop()
        CardDialog(self, card).present(self.window)

    def save_changes(self, card: collection.Card, fields: dict):
        self.save_many([(card, fields)], "Card updated")

    def save_many(self, changes: list[tuple[collection.Card, dict]], message: str):
        path = self.path

        def work():
            return collection.update(path, changes)

        self._write(work, message)

    def remove(self, card: collection.Card):
        path = self.path

        def work():
            return collection.remove(path, card)

        self._write(work, f"{card.name} removed from the collection")

    def update_prices(self):
        game, path, cards = self.game, self.path, list(self.cards)
        if not cards:
            return
        self.prices_button.set_sensitive(False)
        self.window.toast(f"Looking up prices for {len(cards)} cards…")

        def work():
            changes, failed = [], 0
            for card in cards:
                if card.own_price:
                    continue  # entered by the user: leave it
                info = CardInfo(card.name, card.code, set_name=card.set, rarity=card.rarity,
                                language=card.language.lower(), english_name=card.english,
                                card_id=card.card_id)
                try:
                    price = game.price(info, card.variant, max_age=3600)
                except OSError:
                    failed += 1
                    continue
                if price:
                    changes.append((card, {"price": price.value, "price_date": price.date}))
            if failed and failed == len([c for c in cards if not c.own_price]):
                raise OSError("the price database is not reachable")
            return collection.update(path, changes), len(changes)

        def done(result, error):
            self.prices_button.set_sensitive(not self.window.settings.offline)
            if isinstance(error, collection.Busy):
                self.window.toast(f"{path.name} is open in another program: close it first")
            elif error:
                self.window.toast(f"Could not update prices: {error}")
            else:
                cards, count = result
                self.loaded_from = None
                self.set_cards(cards)
                self.window.toast(f"Prices updated for {count} cards")

        self.window.run_in_thread(work, done)

    def _write(self, work, message: str):
        path = self.path

        def done(cards, error):
            if isinstance(error, collection.Busy):
                self.window.toast(f"{path.name} is open in another program: close it first")
            elif error:
                self.window.toast(f"Could not change {path.name}: {error}")
            else:
                self.loaded_from = None
                self.set_cards(cards)
                self.window.owned.pop(self.game.id, None)
                self.window.toast(message)

        self.window.run_in_thread(work, done)


class CardDialog(Adw.Dialog):
    """Everything about one card of the collection, with the user's fields editable."""

    __gtype_name__ = "TcgCardDialog"

    def __init__(self, view: BinderView, card: collection.Card):
        super().__init__(title=card.name, content_width=760, content_height=640,
                         width_request=340, height_request=400)
        self.view, self.card = view, card

        picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True,
                              width_request=260, margin_start=18, margin_top=6,
                              margin_bottom=18, valign=Gtk.Align.START)
        picture.set_size_request(260, int(260 * view.aspect))
        image = view.picture(card)
        if image:
            texture = view.textures.get(image, LARGE_HEIGHT, picture.set_paintable)
            if texture:
                picture.set_paintable(texture)
            # Click to look at it closely.
            picture.set_cursor(Gdk.Cursor.new_from_name("zoom-in"))
            picture.set_tooltip_text("Zoom In")
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: self._zoom(image))
            picture.add_controller(click)

        page = Adw.PreferencesPage()
        facts = Adw.PreferencesGroup()
        details = " · ".join(part for part in (
            card.rarity, card.language, "1st Edition" if card.edition else "") if part)
        price = money(card.price) if view.show_prices else ""
        if price and card.own_price:
            price += f" · your price, {card.price_date.removesuffix(collection.OWN_PRICE)}"
        elif price:
            if card.price_date:
                price += f" on {card.price_date}"
            if view.game.price_note:
                price += f" ({view.game.price_note})"
        if price and card.price is not None and card.quantity > 1:
            price += f" · {card.quantity}× = {money(card.value)}"
        english = card.english if card.english and card.english != card.name else ""
        for title, value in (("Set", " · ".join(p for p in (card.code, card.set) if p)),
                             ("English Name", english), ("Details", details),
                             ("Price", price)):
            if value:
                row = Adw.ActionRow(title=title, subtitle=value, subtitle_selectable=True,
                                    css_classes=["property"])
                facts.add(row)
        page.add(facts)

        mine = Adw.PreferencesGroup(title="Your Notes")
        self.quantity = Adw.SpinRow.new_with_range(1, 999, 1)
        self.quantity.set_title("Quantity")
        self.quantity.set_value(card.quantity)
        mine.add(self.quantity)
        self.condition = self._choice("Condition", collection.CONDITIONS, card.condition)
        mine.add(self.condition)
        variants = view.game.variants
        if variants:
            self.variant = self._choice("Variant", variants, card.variant)
        else:
            self.variant = Adw.EntryRow(title="Variant", text=card.variant)
        mine.add(self.variant)
        self.location = Adw.EntryRow(title="Storage", text=card.location)
        mine.add(self.location)
        self.trade = Adw.SwitchRow(title="For Trade",
                                   active=card.trade.lower() in ("yes", "ja", "true", "1", "x"))
        mine.add(self.trade)
        self.notes = Adw.EntryRow(title="Notes", text=card.notes)
        mine.add(self.notes)
        # Your own price, e.g. read on Cardmarket for this very printing.
        self.price = Adw.EntryRow(
            title="Your Price (€)", visible=view.show_prices,
            text=f"{card.price:.2f}".replace(".", ",") if card.own_price else "",
            tooltip_text="For this printing, e.g. from Cardmarket. Kept when prices are "
                         "updated; leave empty to use the looked-up price again.")
        mine.add(self.price)
        page.add(mine)

        actions = Adw.PreferencesGroup()
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        if card.market:
            market = Gtk.Button(label="Open on Cardmarket", css_classes=["pill"])
            market.connect("clicked", lambda *_: Gtk.UriLauncher(uri=card.market)
                           .launch(view.window, None, None))
            buttons.append(market)
        if card.image and Path(card.image).exists():
            show = Gtk.Button(label="Show Image", css_classes=["pill"])
            show.connect("clicked", lambda *_: Gtk.FileLauncher(
                file=Gio.File.new_for_path(card.image)).open_containing_folder(
                    view.window, None, None))
            buttons.append(show)
        if card.image and Path(card.image).is_file():
            again = Gtk.Button(label="Recognise Again", css_classes=["pill"],
                               tooltip_text="Read this card's image again with the current "
                                            "recognition, to correct a wrong card")
            again.connect("clicked", self._on_recognise)
            buttons.append(again)
        remove = Gtk.Button(label="Remove", css_classes=["pill", "destructive-action"])
        remove.connect("clicked", self._on_remove)
        buttons.append(remove)
        actions.add(buttons)
        page.add(actions)

        body = Gtk.Box(spacing=6)
        body.append(picture)
        body.append(page)
        page.set_hexpand(True)
        page.set_vexpand(True)
        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        # On a narrow screen the picture goes above the fields, smaller.
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 620sp"))
        narrow.add_setter(body, "orientation", Gtk.Orientation.VERTICAL)
        narrow.add_setter(picture, "width-request", 120)
        narrow.add_setter(picture, "height-request", int(120 * view.aspect))
        narrow.add_setter(picture, "halign", Gtk.Align.CENTER)
        narrow.add_setter(picture, "margin-start", 0)
        narrow.add_setter(picture, "margin-bottom", 0)
        narrow.add_setter(buttons, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(narrow)
        self.connect("closed", self._on_closed)

    def _zoom(self, image: str):
        if not zoomview.show(self, image, self.card.name):
            self.view.window.toast(f"Cannot open the image of {self.card.name}")

    def _on_recognise(self, *_):
        # Saves the fields changed here first (see _on_closed).
        self.close()
        recheckui.start(self.view, [self.card])

    def _choice(self, title: str, options: list[str], current: str) -> Adw.ComboRow:
        values = ["–", *options]
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new(values))
        if current in options:
            row.set_selected(options.index(current) + 1)
        row.values = values
        return row

    @staticmethod
    def _value(row) -> str:
        if isinstance(row, Adw.ComboRow):
            index = row.get_selected()
            return "" if index == 0 else row.values[index]
        return row.get_text().strip()

    def changes(self) -> dict:
        card, fields = self.card, {}
        new = {
            "quantity": int(self.quantity.get_value()),
            "condition": self._value(self.condition),
            "variant": self._value(self.variant),
            "location": self._value(self.location),
            "trade": "Yes" if self.trade.get_active() else
                     ("No" if card.trade else ""),
            "notes": self._value(self.notes),
        }
        for key, value in new.items():
            if value != getattr(card, key):
                fields[key] = value
        text = self._value(self.price)
        if text:
            price = parse_money(text)
            if price is not None and not (card.own_price and price == card.price):
                fields["price"] = price
                fields["price_date"] = dt.date.today().isoformat() + collection.OWN_PRICE
        elif card.own_price:  # emptied: back to the looked-up price
            fields["price"], fields["price_date"] = None, ""
        return fields

    def _on_closed(self, *_):
        if getattr(self, "_removed", False):
            return
        fields = self.changes()
        if fields:
            self.view.save_changes(self.card, fields)

    def _on_remove(self, *_):
        dialog = Adw.AlertDialog(heading=f"Remove {self.card.name}?",
                                 body="The row is deleted from the workbook. "
                                      "The card's image stays where it is.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._on_remove_response)
        dialog.present(self)

    def _on_remove_response(self, _dialog, response):
        if response == "remove":
            self._removed = True
            self.view.remove(self.card)
            self.close()


def install_css(display: Gdk.Display) -> None:
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

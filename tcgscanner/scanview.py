"""The scanner glass on the Scan page: the scan as it comes in, then the cards
found on it, outlined where they are cut out, with their state."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gsk, Gtk

MAX_HEIGHT = 1400  # pixels of the scan kept for showing
PADDING = 24
WORKING, FOUND, PROBLEM = "working", "found", "problem"
COLOURS = {WORKING: (0.21, 0.52, 0.89), FOUND: (0.15, 0.64, 0.41), PROBLEM: (0.90, 0.65, 0.04)}


@dataclass
class Mark:
    """A card found on the scan: its outline (as fractions of the image), its
    number in reading order and how far the app got with it."""

    index: int
    outline: np.ndarray  # 4x2, tl/tr/br/bl, 0 … 1
    state: str = WORKING
    label: str = ""
    row: object = None  # the card's row in the list, once it is there


def _texture(image: np.ndarray) -> Gdk.Texture:
    h, w = image.shape[:2]
    rgb = np.ascontiguousarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8,
                                 GLib.Bytes.new(rgb.tobytes()), w * 3)


def _rect(x, y, w, h) -> Graphene.Rect:
    rect = Graphene.Rect()
    rect.init(x, y, w, h)
    return rect


class _Glass(Gtk.Widget):
    """Draws the scan and the outlines of the cards."""

    __gtype_name__ = "TcgScanGlass"

    def __init__(self, view: "ScanView"):
        super().__init__(hexpand=True, vexpand=True, has_tooltip=True)
        self.view = view
        self.connect("query-tooltip", self._tooltip)
        click = Gtk.GestureClick()
        click.connect("released", self._clicked)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._moved)
        motion.connect("leave", lambda *_: self._hover(None))
        self.add_controller(motion)
        self.hovered: Mark | None = None

    def image_rect(self) -> Graphene.Rect | None:
        """Where the scan is drawn: as large as fits, keeping its shape."""
        view = self.view
        if not view.texture:
            return None
        width = self.get_width() - 2 * PADDING
        height = self.get_height() - 2 * PADDING
        if width <= 0 or height <= 0:
            return None
        aspect = view.aspect
        w = min(width, height / aspect)
        h = w * aspect
        return _rect((self.get_width() - w) / 2, (self.get_height() - h) / 2, w, h)

    def do_snapshot(self, snapshot):
        view = self.view
        rect = self.image_rect()
        if not rect:
            return
        x, y, w, h = rect.get_x(), rect.get_y(), rect.get_width(), rect.get_height()
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(rect, 6)
        # The glass, then the part of the scan that has arrived.
        snapshot.append_color(_rgba(0.13, 0.14, 0.16), rect)
        snapshot.push_rounded_clip(rounded)
        done = view.done if view.scanning else 1.0
        if view.scanning and done > 0:
            snapshot.push_clip(_rect(x, y, w, h * done))
        if hasattr(snapshot, "append_scaled_texture"):
            snapshot.append_scaled_texture(view.texture, Gsk.ScalingFilter.TRILINEAR, rect)
        else:
            snapshot.append_texture(view.texture, rect)
        if view.scanning and done > 0:
            snapshot.pop()
        snapshot.pop()
        if view.scanning and 0 < done < 1:
            # The scanner's light, a bright bar below the last line
            line_y = y + h * done
            glow = _rect(x, line_y - 18, w, 24)
            stops = [Gsk.ColorStop(), Gsk.ColorStop(), Gsk.ColorStop()]
            for stop, (offset, alpha) in zip(stops, ((0.0, 0.0), (0.75, 0.55), (1.0, 0.0))):
                stop.offset, stop.color = offset, _rgba(0.55, 0.8, 1.0, alpha)
            start, end = Graphene.Point(), Graphene.Point()
            start.init(x, line_y - 18)
            end.init(x, line_y + 6)
            snapshot.append_linear_gradient(glow, start, end, stops)
            snapshot.append_color(_rgba(0.8, 0.92, 1.0, 0.95), _rect(x, line_y - 1, w, 2))
        if view.marks:
            context = snapshot.append_cairo(_rect(0, 0, self.get_width(), self.get_height()))
            self._draw_marks(context, x, y, w, h)

    def _points(self, mark: Mark, x, y, w, h) -> list[tuple[float, float]]:
        return [(x + px * w, y + py * h) for px, py in mark.outline]

    def _draw_marks(self, cr, x, y, w, h):
        for mark in self.view.marks:
            points = self._points(mark, x, y, w, h)
            red, green, blue = COLOURS[mark.state]
            cr.new_path()
            cr.move_to(*points[0])
            for point in points[1:]:
                cr.line_to(*point)
            cr.close_path()
            cr.set_source_rgba(red, green, blue, 0.28 if mark is self.hovered else 0.12)
            cr.fill_preserve()
            cr.set_line_width(3 if mark is self.hovered else 2)
            cr.set_source_rgba(red, green, blue, 0.95)
            cr.stroke()
            # The card's number in a circle at its centre
            cx = sum(p[0] for p in points) / 4
            cy = sum(p[1] for p in points) / 4
            radius = max(11.0, min(18.0, math.dist(points[0], points[1]) * 0.14))
            cr.arc(cx, cy, radius, 0, 2 * math.pi)
            cr.set_source_rgba(red, green, blue, 0.95)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.select_font_face("Sans", 0, 1)
            cr.set_font_size(radius * 1.05)
            text = "!" if mark.state == PROBLEM else str(mark.index)
            extents = cr.text_extents(text)
            cr.move_to(cx - extents.width / 2 - extents.x_bearing,
                       cy - extents.height / 2 - extents.y_bearing)
            cr.show_text(text)

    def mark_at(self, px: float, py: float) -> Mark | None:
        rect = self.image_rect()
        if not rect:
            return None
        x, y, w, h = rect.get_x(), rect.get_y(), rect.get_width(), rect.get_height()
        for mark in self.view.marks:
            contour = np.array(self._points(mark, x, y, w, h), np.float32)
            if cv2.pointPolygonTest(contour, (px, py), False) >= 0:
                return mark
        return None

    def _hover(self, mark: Mark | None):
        if mark is not self.hovered:
            self.hovered = mark
            self.set_cursor(Gdk.Cursor.new_from_name("pointer") if mark and mark.row else None)
            self.queue_draw()

    def _moved(self, _motion, px, py):
        self._hover(self.mark_at(px, py))

    def _clicked(self, _gesture, _count, px, py):
        mark = self.mark_at(px, py)
        if mark and mark.row:
            self.view.emit("card-activated", mark.row)

    def _tooltip(self, _widget, px, py, _keyboard, tooltip):
        mark = self.mark_at(px, py)
        if not mark:
            return False
        tooltip.set_text(f"Card {mark.index}: {mark.label}" if mark.label
                         else f"Card {mark.index}: reading…")
        return True


def _rgba(red, green, blue, alpha=1.0) -> Gdk.RGBA:
    colour = Gdk.RGBA()
    colour.red, colour.green, colour.blue, colour.alpha = red, green, blue, alpha
    return colour


class ScanView(Gtk.Overlay):
    """The scanner glass: what was scanned and the cards found on it."""

    __gtype_name__ = "TcgScanView"
    __gsignals__ = {"card-activated": (GObject.SignalFlags.RUN_FIRST, None, (object,))}

    def __init__(self, tips: str):
        super().__init__(css_classes=["scan-view"])
        self.texture: Gdk.Texture | None = None
        self.aspect = 1.4  # height / width of the image shown
        self.scanning = False
        self.done = 0.0
        self.marks: list[Mark] = []
        self.glass = _Glass(self)
        self.set_child(self.glass)
        self.empty = Adw.StatusPage(icon_name="scanner-symbolic", title="Ready to Scan",
                                    description=tips, css_classes=["compact"])
        self.add_overlay(self.empty)
        self.status = Gtk.Label(css_classes=["osd", "scan-status"], halign=Gtk.Align.CENTER,
                                valign=Gtk.Align.END, margin_bottom=PADDING + 12,
                                visible=False, wrap=True, justify=Gtk.Justification.CENTER)
        self.add_overlay(self.status)

    # --- what is shown ------------------------------------------------------

    def clear(self):
        self.texture, self.scanning, self.marks = None, False, []
        self.empty.set_visible(True)
        self.say("")
        self.glass.queue_draw()

    def start_scan(self):
        """The scanner is warming up: nothing to show yet."""
        self.clear()
        self.empty.set_visible(False)
        self.scanning, self.done = True, 0.0
        self.say("Waiting for the scanner…")

    def show_progress(self, progress) -> bool:
        """A part of the scan has arrived (scanner.Progress)."""
        if not self.scanning:
            return False
        self._set_image(progress.preview)
        self.done = progress.done
        self.say(f"Scanning… {round(progress.done * 100)} %" if progress.done else "Scanning…")
        return False

    def show_image(self, image: np.ndarray, text: str = "Looking for cards…") -> bool:
        """The whole scan (or an opened picture), before its cards are found."""
        self.scanning, self.marks = False, []
        h = image.shape[0]
        if h > MAX_HEIGHT:
            image = cv2.resize(image, None, fx=MAX_HEIGHT / h, fy=MAX_HEIGHT / h,
                               interpolation=cv2.INTER_AREA)
        self._set_image(image[..., :3])
        self.say(text)
        return False

    def show_cards(self, outlines: list[np.ndarray], size: tuple[int, int]) -> bool:
        """The cards found, as their corners in an image of `size` (w, h)."""
        width, height = size
        self.marks = [Mark(index, np.asarray(corners, np.float32) / (width, height))
                      for index, corners in enumerate(outlines, start=1)]
        count = len(self.marks)
        self.say(f"{count} card{'s' if count != 1 else ''} found: reading them…" if count
                 else "No cards found")
        self.glass.queue_draw()
        return False

    def card_done(self, index: int, label: str, ok: bool, row=None) -> bool:
        for mark in self.marks:
            if mark.index == index:
                mark.state, mark.label, mark.row = (FOUND if ok else PROBLEM), label, row
        if self.marks and all(mark.state != WORKING for mark in self.marks):
            problems = sum(mark.state == PROBLEM for mark in self.marks)
            self.say(f"{problems} card{'s' if problems != 1 else ''} to check: "
                     "click to see" if problems else "")
        self.glass.queue_draw()
        return False

    def say(self, text: str):
        self.status.set_label(text)
        self.status.set_visible(bool(text))

    def _set_image(self, image: np.ndarray):
        self.texture = _texture(image)
        self.aspect = image.shape[0] / max(1, image.shape[1])
        self.empty.set_visible(False)
        self.glass.queue_draw()


CSS = """
.scan-view { background: alpha(@view_fg_color, 0.04); border-radius: 12px; }
.scan-status { padding: 6px 14px; border-radius: 999px; }
.valuable-badge { background-color: alpha(#f6d32d, 0.18); color: #f6d32d; font-weight: bold;
                  border-radius: 999px; padding: 1px 8px; }
.scan-button { padding: 10px 26px; font-weight: bold; font-size: 1.1em; }
"""

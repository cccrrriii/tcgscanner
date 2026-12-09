"""A card image to look at closely: zoom with the wheel, a pinch, the
keyboard or the buttons; drag to move; double-click to switch between the
whole card and full size."""

from __future__ import annotations

import logging

from gi.repository import Adw, Gdk, GLib, Gtk

from .games import http

logger = logging.getLogger(__name__)

MAX_ZOOM = 4.0  # times the image's own pixels
STEP = 1.25


def load(path: str) -> Gdk.Texture | None:
    """The image at full resolution (a file, or a picture from the web)."""
    try:
        if path.startswith("https://"):
            data = http.get_bytes(path)
            return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)) if data else None
        return Gdk.Texture.new_from_filename(path)
    except (GLib.Error, OSError) as err:
        logger.info("Cannot open %s: %s", path, err)
        return None


class ZoomedPicture(Gtk.Picture):
    """A picture exactly `size` big: the scrolled window would otherwise
    stretch it to its own width, squeezing the card."""

    __gtype_name__ = "TcgZoomedPicture"

    def __init__(self, texture: Gdk.Texture):
        super().__init__(paintable=texture, content_fit=Gtk.ContentFit.CONTAIN,
                         can_shrink=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.size = (texture.get_width(), texture.get_height())

    def set_size(self, width: int, height: int) -> None:
        self.size = (width, height)
        self.queue_resize()

    def do_measure(self, orientation, for_size):
        size = self.size[0 if orientation == Gtk.Orientation.HORIZONTAL else 1]
        return size, size, -1, -1


class ZoomView(Adw.Dialog):
    __gtype_name__ = "TcgZoomView"

    def __init__(self, texture: Gdk.Texture, title: str):
        super().__init__(title=title, content_width=900, content_height=900,
                         width_request=300, height_request=300)
        self.texture = texture
        self.zoom = 0.0  # 0 until shown: then fitted to the window
        self.picture = ZoomedPicture(texture)
        self.scroll = Gtk.ScrolledWindow(child=self.picture, hexpand=True, vexpand=True)
        self.scroll.set_cursor(Gdk.Cursor.new_from_name("grab"))

        out = Gtk.Button(icon_name="zoom-out-symbolic", tooltip_text="Zoom Out (−)")
        out.connect("clicked", lambda *_: self.zoom_by(1 / STEP))
        self.label = Gtk.Button(css_classes=["flat", "numeric"],
                                tooltip_text="Whole Card / Full Size (double-click)")
        self.label.connect("clicked", lambda *_: self.toggle())
        into = Gtk.Button(icon_name="zoom-in-symbolic", tooltip_text="Zoom In (+)")
        into.connect("clicked", lambda *_: self.zoom_by(STEP))
        controls = Gtk.Box(css_classes=["linked"])
        for button in (out, self.label, into):
            controls.append(button)
        header = Adw.HeaderBar()
        header.pack_start(controls)
        toolbar = Adw.ToolbarView(content=self.scroll)
        toolbar.add_top_bar(header)
        self.set_child(toolbar)

        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self._on_wheel)
        self.scroll.add_controller(wheel)
        self._pointer = None
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: setattr(self, "_pointer", (x, y)))
        motion.connect("leave", lambda *_: setattr(self, "_pointer", None))
        self.scroll.add_controller(motion)
        pinch = Gtk.GestureZoom()
        pinch.connect("begin", lambda *_: setattr(self, "_pinch_from", self.zoom))
        pinch.connect("scale-changed", self._on_pinch)
        self.scroll.add_controller(pinch)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", lambda *_: self.scroll.set_cursor(
            Gdk.Cursor.new_from_name("grab")))
        self.scroll.add_controller(drag)
        clicks = Gtk.GestureClick()
        clicks.connect("pressed", self._on_click)
        self.scroll.add_controller(clicks)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self._pending = None
        for adjustment in (self.scroll.get_hadjustment(), self.scroll.get_vadjustment()):
            adjustment.connect("changed", self._move)
        self.add_tick_callback(self._first_layout)

    # --- zoom -----------------------------------------------------------------

    @property
    def fit(self) -> float:
        """The zoom that shows the whole card."""
        width, height = self.scroll.get_width(), self.scroll.get_height()
        if width <= 1 or height <= 1:
            return 1.0
        return min(width / self.texture.get_width(), height / self.texture.get_height(), 1.0)

    def _first_layout(self, *_):
        if self.scroll.get_width() <= 1:
            return GLib.SOURCE_CONTINUE
        self.set_zoom(self.fit)
        return GLib.SOURCE_REMOVE

    def set_zoom(self, zoom: float, at: tuple[float, float] | None = None) -> None:
        """Zoom, keeping the point `at` (in the scrolled window) where it is."""
        zoom = max(self.fit, min(zoom, MAX_ZOOM))  # never smaller than the whole card
        hadj, vadj = self.scroll.get_hadjustment(), self.scroll.get_vadjustment()
        if at is None:
            at = (self.scroll.get_width() / 2, self.scroll.get_height() / 2)
        old = self.zoom or zoom
        # The image point under `at`, in image pixels.
        point = ((hadj.get_value() + at[0] - self._offset(hadj)) / old,
                 (vadj.get_value() + at[1] - self._offset(vadj)) / old)
        self.zoom = zoom
        self.picture.set_size(round(self.texture.get_width() * zoom),
                              round(self.texture.get_height() * zoom))
        self.label.set_label(f"{round(zoom * 100)} %")

        # The scrolled area grows at the next layout: move there once it has.
        self._pending = (point, at)
        self._move()

    def _move(self, *_):
        if not self._pending:
            return
        (x, y), at = self._pending
        hadj, vadj = self.scroll.get_hadjustment(), self.scroll.get_vadjustment()
        width, height = (self.texture.get_width() * self.zoom,
                         self.texture.get_height() * self.zoom)
        if hadj.get_upper() < round(width) - 1 or vadj.get_upper() < round(height) - 1:
            return  # not laid out yet
        hadj.set_value(x * self.zoom + self._offset(hadj) - at[0])
        vadj.set_value(y * self.zoom + self._offset(vadj) - at[1])
        if (abs(hadj.get_upper() - max(width, hadj.get_page_size())) < 2
                and abs(vadj.get_upper() - max(height, vadj.get_page_size())) < 2):
            self._pending = None

    def _offset(self, adjustment: Gtk.Adjustment) -> float:
        """Where the image starts inside the scrolled area (centred when smaller)."""
        horizontal = adjustment is self.scroll.get_hadjustment()
        size = (self.texture.get_width() if horizontal else self.texture.get_height()) * (
            self.zoom or 1)
        return max(0.0, (adjustment.get_upper() - size) / 2)

    def zoom_by(self, factor: float, at=None) -> None:
        self.set_zoom(self.zoom * factor, at)

    def toggle(self, at=None) -> None:
        """Whole card, or full size (the image's own pixels) at `at`."""
        fit = self.fit
        self.set_zoom(1.0 if abs(self.zoom - fit) < 0.01 and fit < 1.0 else fit, at)

    # --- events ---------------------------------------------------------------

    def _on_wheel(self, controller, _dx, dy):
        if not dy:
            return False
        self.zoom_by(STEP ** -dy if abs(dy) < 5 else (STEP if dy < 0 else 1 / STEP),
                     self._pointer)
        return True

    def _on_pinch(self, gesture, scale):
        ok, x, y = gesture.get_bounding_box_center()
        self.set_zoom(self._pinch_from * scale, (x, y) if ok else None)

    def _on_drag_begin(self, _gesture, _x, _y):
        self._drag_from = (self.scroll.get_hadjustment().get_value(),
                           self.scroll.get_vadjustment().get_value())
        self.scroll.set_cursor(Gdk.Cursor.new_from_name("grabbing"))

    def _on_drag_update(self, _gesture, dx, dy):
        self.scroll.get_hadjustment().set_value(self._drag_from[0] - dx)
        self.scroll.get_vadjustment().set_value(self._drag_from[1] - dy)

    def _on_click(self, gesture, presses, x, y):
        if presses == 2:
            self.toggle((x, y))

    def _on_key(self, _controller, keyval, _code, _state):
        if keyval in (Gdk.KEY_plus, Gdk.KEY_KP_Add, Gdk.KEY_equal):
            self.zoom_by(STEP)
        elif keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.zoom_by(1 / STEP)
        elif keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.set_zoom(self.fit)
        elif keyval in (Gdk.KEY_1, Gdk.KEY_KP_1):
            self.set_zoom(1.0)
        else:
            return False
        return True


def show(parent: Gtk.Widget, path: str, title: str) -> bool:
    """Open the zoom view on `path`; False if the image cannot be read."""
    texture = load(path)
    if not texture:
        return False
    ZoomView(texture, title).present(parent)
    return True

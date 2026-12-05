"""Large, zoomable preview of a detected card."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gsk, Gtk

if TYPE_CHECKING:
    from .window import CardRow, Window

ZOOM_STEP = 1.25
MIN_ZOOM, MAX_ZOOM = 0.05, 4.0


class ZoomedTexture(GObject.Object, Gdk.Paintable):
    """A texture whose size (and so the picture's size) is scaled by `zoom`."""

    def __init__(self, texture: Gdk.Texture):
        super().__init__()
        self.texture = texture
        self.zoom = 1.0

    def set_zoom(self, zoom: float):
        self.zoom = zoom
        self.invalidate_size()

    def do_get_intrinsic_width(self):
        return max(1, round(self.texture.get_width() * self.zoom))

    def do_get_intrinsic_height(self):
        return max(1, round(self.texture.get_height() * self.zoom))

    def do_snapshot(self, snapshot, width, height):
        rect = Graphene.Rect().init(0, 0, width, height)
        if hasattr(snapshot, "append_scaled_texture"):  # GTK 4.10+: smooth downscaling
            snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.LINEAR, rect)
        else:
            self.texture.snapshot(snapshot, width, height)


class CardPreview(Adw.Dialog):
    """Shows one card at full resolution.

    Zoom with the scroll wheel (towards the mouse pointer), a touchpad pinch,
    the buttons or the keys + - 0 1; Shift + wheel scrolls; drag to pan; double-click switches between fit and 100 %; the
    arrow keys (or the header buttons) move to the previous / next card.
    """

    def __init__(self, window: "Window", row: "CardRow"):
        super().__init__(content_width=760, content_height=900)
        self.window = window
        self.row: CardRow = row
        self.zoom = 1.0
        self.fit = True
        self._texture: Gdk.Texture | None = None
        self._paintable: ZoomedTexture | None = None

        self.title = Adw.WindowTitle()
        header = Adw.HeaderBar(title_widget=self.title)
        self.prev_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Previous Card")
        self.prev_button.connect("clicked", lambda *_: self.step(-1))
        self.next_button = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Next Card")
        self.next_button.connect("clicked", lambda *_: self.step(1))
        header.pack_start(self.prev_button)
        header.pack_start(self.next_button)

        self.picture = Gtk.Picture(can_shrink=False, content_fit=Gtk.ContentFit.FILL,
                                   halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.picture.set_cursor(Gdk.Cursor.new_from_name("grab"))
        self.scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True, child=self.picture)
        # The visible area is known only after layout, and changes when the
        # dialog is resized: re-fit whenever it changes.
        for adjustment in (self.scroller.get_hadjustment(), self.scroller.get_vadjustment()):
            adjustment.connect("notify::page-size", lambda *_: self._refit())

        bar = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)
        for icon, tip, callback in (
            ("zoom-out-symbolic", "Zoom Out", lambda *_: self.set_zoom(self.zoom / ZOOM_STEP)),
            ("zoom-fit-best-symbolic", "Fit to Window", lambda *_: self.fit_to_window()),
            ("zoom-original-symbolic", "Original Size (100 %)", lambda *_: self.set_zoom(1.0)),
            ("zoom-in-symbolic", "Zoom In", lambda *_: self.set_zoom(self.zoom * ZOOM_STEP)),
        ):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat"])
            button.connect("clicked", callback)
            bar.append(button)
        self.zoom_label = Gtk.Label(width_chars=6, css_classes=["numeric", "dim-label"])
        bar.append(self.zoom_label)

        view = Adw.ToolbarView(content=self.scroller)
        view.add_top_bar(header)
        view.add_bottom_bar(bar)
        self.set_child(view)

        self._add_controllers()
        self.show_row(row)

    # --- input ---------------------------------------------------------

    def _add_controllers(self):
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self._on_scroll)
        self.scroller.add_controller(scroll)

        self._pointer: tuple[float, float] | None = None
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: setattr(self, "_pointer", (x, y)))
        motion.connect("leave", lambda _c: setattr(self, "_pointer", None))
        self.scroller.add_controller(motion)

        pinch = Gtk.GestureZoom()
        pinch.connect("begin", lambda *_: setattr(self, "_pinch_start", self.zoom))
        pinch.connect("scale-changed", lambda _g, scale: self.set_zoom(self._pinch_start * scale))
        self.scroller.add_controller(pinch)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        self.scroller.add_controller(drag)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.scroller.add_controller(click)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def _on_scroll(self, controller, dx, dy):
        state = controller.get_current_event_state()
        if state & Gdk.ModifierType.SHIFT_MASK or (dx and not dy):
            return False  # scroll the view (horizontal touchpad scrolling too)
        if not dy:
            return True
        # Wheels report steps of 1; touchpads report small smooth deltas.
        dy = max(-3.0, min(3.0, dy))
        self.set_zoom(self.zoom * ZOOM_STEP ** -dy, anchor=self._pointer)
        return True

    def _on_drag_begin(self, _gesture, _x, _y):
        self._drag_origin = (self.scroller.get_hadjustment().get_value(),
                             self.scroller.get_vadjustment().get_value())

    def _on_drag_update(self, _gesture, dx, dy):
        h0, v0 = self._drag_origin
        self.scroller.get_hadjustment().set_value(h0 - dx)
        self.scroller.get_vadjustment().set_value(v0 - dy)

    def _on_click(self, _gesture, n_press, _x, _y):
        if n_press == 2:
            self.fit_to_window() if not self.fit else self.set_zoom(1.0)

    def _on_key(self, _controller, keyval, _keycode, _state):
        actions = {
            Gdk.KEY_Left: lambda: self.step(-1),
            Gdk.KEY_Right: lambda: self.step(1),
            Gdk.KEY_plus: lambda: self.set_zoom(self.zoom * ZOOM_STEP),
            Gdk.KEY_KP_Add: lambda: self.set_zoom(self.zoom * ZOOM_STEP),
            Gdk.KEY_minus: lambda: self.set_zoom(self.zoom / ZOOM_STEP),
            Gdk.KEY_KP_Subtract: lambda: self.set_zoom(self.zoom / ZOOM_STEP),
            Gdk.KEY_0: self.fit_to_window,
            Gdk.KEY_1: lambda: self.set_zoom(1.0),
        }
        action = actions.get(keyval)
        if action:
            action()
            return True
        return False

    # --- display -------------------------------------------------------

    def show_row(self, row: "CardRow"):
        from .window import to_texture

        self.row = row
        self._texture = to_texture(row.image)
        self._paintable = ZoomedTexture(self._texture)
        self.picture.set_paintable(self._paintable)
        self.title.set_title(f"{row.stem}{row.window.image_suffix}")
        h, w = row.image.shape[:2]
        details = [f"{w} × {h} px"]
        if row.result.message:
            details.insert(0, row.result.message)
        self.title.set_subtitle(" · ".join(details))
        rows = self.window.rows
        index = rows.index(row) if row in rows else 0
        self.prev_button.set_sensitive(index > 0)
        self.next_button.set_sensitive(index < len(rows) - 1)
        self.fit_to_window()

    def step(self, delta: int):
        rows = self.window.rows
        if self.row not in rows:
            return
        index = rows.index(self.row) + delta
        if 0 <= index < len(rows):
            self.show_row(rows[index])

    def _fit_zoom(self) -> float:
        width = self.scroller.get_hadjustment().get_page_size() or self.scroller.get_width()
        height = self.scroller.get_vadjustment().get_page_size() or self.scroller.get_height()
        if not self._texture or width <= 1 or height <= 1:
            return 1.0
        return min(width / self._texture.get_width(), height / self._texture.get_height(), 1.0)

    def _refit(self):
        # Called while GTK lays out the dialog: resize afterwards, not during.
        if self.fit and not getattr(self, "_refit_pending", False):
            self._refit_pending = True
            GLib.idle_add(self._do_refit)

    def _do_refit(self):
        self._refit_pending = False
        if self.fit and abs(self._fit_zoom() - self.zoom) > 0.002:
            self._apply(self._fit_zoom())
        return False

    def fit_to_window(self):
        self.fit = True
        self._apply(self._fit_zoom())

    def set_zoom(self, zoom: float, anchor: tuple[float, float] | None = None):
        self.fit = False
        self._apply(zoom, anchor)

    def _apply(self, zoom: float, anchor: tuple[float, float] | None = None):
        """Change the zoom, keeping the image point under `anchor` (a position
        in the view, default its centre) in place."""
        if not self._texture:
            return
        hadj, vadj = self.scroller.get_hadjustment(), self.scroller.get_vadjustment()
        ax, ay = anchor or (hadj.get_page_size() / 2, vadj.get_page_size() / 2)
        cx = (hadj.get_value() + ax) / max(hadj.get_upper(), 1)
        cy = (vadj.get_value() + ay) / max(vadj.get_upper(), 1)
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self._paintable.set_zoom(self.zoom)
        self.zoom_label.set_text(f"{round(self.zoom * 100)} %")

        def recenter():
            hadj.set_value(cx * hadj.get_upper() - ax)
            vadj.set_value(cy * vadj.get_upper() - ay)
            return False

        GLib.idle_add(recenter)

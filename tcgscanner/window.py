"""Main window."""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

import logging
import time

from .detect import find_cards
from . import (APP_NAME, binder, collection, enhance, ocr, pipeline, pngmeta, scanner, scanview,
               sellview, updates)
from .binder import money
from .games import GAMES, http
from .games.base import FILENAME_PARTS
from .settings import Settings, base_folder, game_folder

logger = logging.getLogger(__name__)
RESOLUTIONS = [300, 600, 1200]
THUMB_HEIGHT = 200
TIPS = (
    "Put the cards face down on the glass with a small gap between them. "
    "A dark background works best: leave the lid open or lay black paper over the cards."
)


def to_texture(image: np.ndarray, max_height: int | None = None) -> Gdk.Texture:
    if max_height and image.shape[0] > max_height:
        scale = max_height / image.shape[0]
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = image.shape[:2]
    if image.ndim == 3 and image.shape[2] == 4:  # rounded corners: keep the transparency
        rgba = np.ascontiguousarray(cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA))
        return Gdk.MemoryTexture.new(
            w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(rgba.tobytes()), w * 4
        )
    rgb = np.ascontiguousarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    return Gdk.MemoryTexture.new(
        w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(rgb.tobytes()), w * 3
    )


class CardRow(Adw.PreferencesRow):
    """One detected card: thumbnail, editable file name and status."""

    def __init__(self, window: "Window", result: pipeline.CardResult):
        super().__init__()
        self.window = window
        self.result = result
        self.saved_path: Path | None = None
        self.collected = False  # added to the collection: saving again won't add it twice
        self.strength = window.enhance_strength
        self.back: pipeline.CardResult | None = None  # the scan of the card's back
        self.back_path: Path | None = None
        self.price = None  # games.base.Price, once looked up
        self.price_label: Gtk.Label | None = None

        box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        self.picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.picture.set_size_request(int(THUMB_HEIGHT / 1.46), THUMB_HEIGHT)
        preview = Gtk.Button(child=self.picture, tooltip_text="Show Larger",
                             css_classes=["flat", "card-thumbnail"])
        preview.set_cursor(Gdk.Cursor.new_from_name("zoom-in"))
        preview.connect("clicked", lambda *_: window.show_preview(self))
        box.append(preview)
        # The back, once scanned (see Window.on_scan_backs).
        self.back_picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN,
                                        visible=False, tooltip_text="Back",
                                        valign=Gtk.Align.CENTER)
        self.back_picture.set_size_request(int(THUMB_HEIGHT / 1.46), THUMB_HEIGHT)
        box.append(self.back_picture)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True,
                       valign=Gtk.Align.CENTER)
        name_label = Gtk.Label(label="File name", xalign=0, css_classes=["caption", "dim-label"])
        self._auto_name = result.name_as(window.name_parts)
        self.entry = Gtk.Entry(text=self._auto_name, hexpand=True)
        self.entry.connect("changed", lambda *_: self.set_saved(None))
        self.suffix = Gtk.Label(label=window.image_suffix, css_classes=["dim-label"])
        entry_box = Gtk.Box(spacing=6)
        entry_box.append(self.entry)
        entry_box.append(self.suffix)
        self.status = Gtk.Label(xalign=0, wrap=True, css_classes=["caption"])
        info.append(name_label)
        info.append(entry_box)
        info.append(self.status)
        # Per-card options, labels in one column.
        self.options = Gtk.Grid(column_spacing=8, row_spacing=6, margin_top=2)
        info.append(self.options)
        self._add_colour_toggle()
        if result.info and result.game:
            self._add_rarity_menu(info, result)
            self._add_quantity()
            self._add_price()
        box.append(info)

        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                          valign=Gtk.Align.CENTER)
        rotate = Gtk.Button(icon_name="object-rotate-right-symbolic",
                            tooltip_text="Rotate by 180°", css_classes=["flat"])
        rotate.connect("clicked", self.on_rotate)
        remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove",
                            css_classes=["flat"])
        remove.connect("clicked", lambda *_: window.remove_card(self))
        buttons.append(rotate)
        buttons.append(remove)
        box.append(buttons)
        self.set_child(box)

        self.update_picture()
        self.set_status(result.message, warning=result.info is None)

    @property
    def stem(self) -> str:
        from .games import sanitize_filename

        return sanitize_filename(self.entry.get_text())

    def _option_label(self, text: str, row: int):
        self.options.attach(Gtk.Label(label=text, xalign=0, css_classes=["caption", "dim-label"]),
                            0, row, 1, 1)

    def _add_colour_toggle(self):
        self._option_label("Colours", 0)
        toggles = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.START)
        self.colour_buttons: list[Gtk.ToggleButton] = []
        group = None
        for label, strength in enhance.LEVELS:
            button = Gtk.ToggleButton(label=label, group=group,
                                      active=strength == self.strength)
            button.connect("toggled", self.on_colour_toggled, strength)
            toggles.append(button)
            self.colour_buttons.append(button)
            group = group or button
        self.options.attach(toggles, 1, 0, 1, 1)

    def set_strength(self, strength: float):
        """Called by the window when the default changes."""
        for button, (_label, value) in zip(self.colour_buttons, enhance.LEVELS):
            if value == strength:
                button.set_active(True)

    def on_colour_toggled(self, button: Gtk.ToggleButton, strength: float):
        if not button.get_active() or strength == self.strength:
            return
        self.strength = strength
        self.set_saved(None)
        # Enhancing a 600 dpi card takes a moment: do it off the UI thread.
        self.window.run_in_thread(lambda: (self.image, self.back_image),
                                  lambda *_: self.update_picture())

    def _add_rarity_menu(self, info: Gtk.Box, result: pipeline.CardResult):
        known = result.info.rarities or ([result.info.rarity] if result.info.rarity else [])
        # Only the rarities this number was printed in; all of them if unknown.
        self.rarities = known or list(result.game.rarities)
        dropdown = Gtk.DropDown.new_from_strings(self.rarities)
        if result.info.rarity in self.rarities:
            dropdown.set_selected(self.rarities.index(result.info.rarity))
        dropdown.connect("notify::selected", self.on_rarity_changed)
        dropdown.set_sensitive(len(self.rarities) > 1)
        dropdown.set_halign(Gtk.Align.START)
        self._option_label("Rarity", 1)
        self.options.attach(dropdown, 1, 1, 1, 1)
        if len(known) > 1:
            info.append(Gtk.Label(
                label=f"This card exists as {', '.join(known[:-1])} and {known[-1]}: check the card",
                xalign=0, wrap=True, css_classes=["caption", "warning"]))

    def _add_quantity(self):
        self._option_label("Quantity", 2)
        self.quantity = Gtk.SpinButton.new_with_range(1, 999, 1)
        self.quantity.set_valign(Gtk.Align.CENTER)
        self.quantity.set_tooltip_text("How many of this card you own: added to the collection")
        self.owned = Gtk.Label(xalign=0, css_classes=["caption", "dim-label"])
        box = Gtk.Box(spacing=8)
        box.append(self.quantity)
        box.append(self.owned)
        self.options.attach(box, 1, 2, 1, 1)
        self.quantity_widgets = [self.options.get_child_at(0, 2), box]
        self.show_quantity(self.window.settings.add_to_collection)

    def _add_price(self):
        if not self.window.settings.prices:
            return
        self._option_label("Price", 3)
        self.price_label = Gtk.Label(xalign=0, css_classes=["heading", "numeric"],
                                     label="…", tooltip_text="Looking up the price…")
        self.valuable_badge = Gtk.Label(label="★ Valuable", visible=False,
                                        css_classes=["valuable-badge", "caption"],
                                        valign=Gtk.Align.CENTER)
        box = Gtk.Box(spacing=8)
        box.append(self.price_label)
        box.append(self.valuable_badge)
        self.options.attach(box, 1, 3, 1, 1)
        self.quantity.connect("value-changed", lambda *_: self.window.show_total())

    @property
    def valuable(self) -> bool:
        limit = self.window.settings.valuable
        return bool(self.price and limit > 0 and self.price.value >= limit)

    def show_price(self, price, error: str = "", refresh_only: bool = False) -> bool:
        self.price = price
        if self.price_label:
            if price:
                self.price_label.set_label(money(price.value))
                self.price_label.set_tooltip_text(
                    f"Each, from {price.source} ({price.date})")
            elif not refresh_only:
                self.price_label.set_label("–")
                self.price_label.set_tooltip_text(error or "No price known for this card")
            self.valuable_badge.set_visible(self.valuable)
            if self.valuable:
                self.valuable_badge.set_tooltip_text(
                    f"Worth at least {money(self.window.settings.valuable)} "
                    "(set in the preferences)")
        if not refresh_only:
            self.window.show_total()
        return False

    def show_quantity(self, visible: bool):
        for widget in getattr(self, "quantity_widgets", []):
            widget.set_visible(visible)

    def png_info(self) -> dict | None:
        """The card's information for the saved PNG, with the user's choices."""
        return self.result.png_info()

    def collection_card(self) -> collection.Card | None:
        quantity = int(self.quantity.get_value()) if hasattr(self, "quantity") else 1
        return self.result.collection_card(quantity, self.saved_path, self.back_path)

    @property
    def back_image(self) -> np.ndarray | None:
        """The back as it will be saved: like the front (colours, corners)."""
        if self.back is None:
            return None
        return self.back.enhanced(self.strength, self.window.settings.round_corners)

    def set_back(self, back: pipeline.CardResult):
        self.back, self.back_path = back, None
        self.back_picture.set_visible(True)
        self.update_picture()

    def save_back(self) -> Path | None:
        """Save the back next to the saved front, as <front>_back."""
        if self.back is None or not self.saved_path:
            return None
        self.back_path = pipeline.save_card(
            self.back_image, self.saved_path.parent, f"{self.saved_path.stem}_back",
            None, self.window.settings.image_format)
        return self.back_path

    def update_owned(self, quantities: dict):
        """Show how many of this card the collection already holds."""
        card = self.result.collection_card(1, None)
        if not card or not hasattr(self, "owned"):
            return
        owned = quantities.get(card.key, 0)
        self.owned.set_label(f"{owned} in your collection" if owned else "New in your collection")

    def on_rarity_changed(self, dropdown, _pspec):
        info = self.result.info
        info.rarity = self.rarities[dropdown.get_selected()]
        self.result.message = " · ".join(p for p in (info.set_name, info.rarity) if p)
        self.set_status(self.result.message)
        self.apply_name_format()
        self.set_saved(None)
        self.update_owned(self.window.owned.get(self.result.game.id, {}))
        self.window.look_up_price(self)  # it may be another printing's
        logger.info("Rarity changed by the user: %s -> %s", info.code, info.rarity)

    def apply_name_format(self):
        """Follow the chosen file name format, unless the user typed a name."""
        if self.entry.get_text() == self._auto_name:
            self._auto_name = self.result.name_as(self.window.name_parts)
            self.entry.set_text(self._auto_name)

    @property
    def image(self) -> np.ndarray:
        """The card as it will be saved: enhanced and with round corners if
        the user chose so."""
        return self.result.enhanced(self.strength, self.window.settings.round_corners)

    def update_picture(self):
        self.picture.set_paintable(to_texture(self.image, THUMB_HEIGHT * 2))
        if self.back is not None:
            self.back_picture.set_paintable(to_texture(self.back_image, THUMB_HEIGHT * 2))

    def set_status(self, text: str, warning: bool = False):
        self.status.set_text(text)
        self.status.set_css_classes(["caption", "warning" if warning else "dim-label"])

    def set_saved(self, path: Path | None):
        self.saved_path = path
        if path:
            self.set_status(f"Saved as {path.name}")

    def on_rotate(self, *_):
        self.result.rotate()
        if self.back is not None:
            self.back.rotate()
        self.update_picture()
        self.set_saved(None)
        logger.info("Card rotated by the user: %s", self.stem)


class Window(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(title=APP_NAME, default_width=980, default_height=860,
                         width_request=360, height_request=420, **kwargs)
        self.settings = Settings.load()
        http.offline = self.settings.offline
        self.scanners: list[scanner.Scanner] = []
        self.rows: list[CardRow] = []
        self.owned: dict[str, dict] = {}  # game id -> collection quantities by card
        self._retry_game = None
        self._price_rows: list[CardRow] = []  # waiting for their price
        self._pricing = False  # a thread is looking prices up
        self._price_lock = threading.Lock()
        self.busy = False
        self.scans = 0  # scans read this session: backs pair with the last one

        self._add_actions()
        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar(title_widget=Adw.ViewSwitcher(
            stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        self.scan_buttons = Gtk.Box(spacing=6)
        self.scan_buttons.append(Gtk.Button(icon_name="document-open-symbolic",
                                            action_name="win.open",
                                            tooltip_text="Open scanned images…"))
        backs = Gio.Menu()
        backs.append("Scan Backs", "win.scan-backs")
        backs.append("Open Scan of Backs…", "win.open-backs")
        self.scan_buttons.append(Gtk.MenuButton(
            label="Backs", menu_model=backs,
            tooltip_text="Turn the cards over where they lie, then scan their backs: "
                         "each is saved with its front (for selling)"))
        header.pack_start(self.scan_buttons)
        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("Preferences", "win.preferences")
        section.append("Report a Problem", "app.report")
        section.append("About TCG Scanner", "app.about")
        menu.append_section(None, section)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text="Main Menu"))
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        # Progress of a scan, next to the spinner
        self.title = Gtk.Label(css_classes=["dim-label"], ellipsize=3, max_width_chars=30)
        header.pack_end(self.title)

        # The scan page holds what a scan needs; everything that stays the same
        # from scan to scan is in the preferences (main menu).
        page = Adw.PreferencesPage()
        page.add(self._build_settings_group())
        self.preferences = self._build_preferences()
        self.cards_group = Adw.PreferencesGroup(title="Cards")
        self.placeholder = Adw.ActionRow(title="No cards yet", subtitle=TIPS)
        self.placeholder.add_prefix(Gtk.Image(icon_name="scanner-symbolic", pixel_size=32))
        self.cards_group.add(self.placeholder)
        buttons = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, margin_start=12)
        buttons.append(Gtk.Button(
            child=Adw.ButtonContent(icon_name="scanner-symbolic", label="Scan"),
            action_name="win.scan", css_classes=["suggested-action", "scan-button"],
            tooltip_text="Scan the cards on the glass", margin_end=6))
        buttons.append(Gtk.Button(label="Clear", action_name="win.clear"))
        buttons.append(Gtk.Button(label="Save All", action_name="win.save",
                                  css_classes=["suggested-action"]))
        self.cards_group.set_header_suffix(buttons)
        page.add(self.cards_group)

        binder.install_css(self.get_display())
        # Run from the source tree, the app's own icons are not installed.
        icons = Path(__file__).resolve().parent.parent / "data" / "icons"
        if icons.is_dir():
            Gtk.IconTheme.get_for_display(self.get_display()).add_search_path(str(icons))
        css = Gtk.CssProvider()
        css.load_from_string(scanview.CSS)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # The scanner glass beside the cards when there is room, above them when not.
        self.scan_view = scanview.ScanView(TIPS)
        self.scan_view.set_size_request(-1, 300)
        self.scan_view.set_vexpand(False)  # a steady height above the list
        self.scan_view.set_margin_start(12)
        self.scan_view.set_margin_end(12)
        self.scan_view.set_margin_top(12)
        self.scan_view.connect("card-activated", lambda _view, row: self.show_card_row(row))
        page.set_vexpand(True)
        scan_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scan_page.append(self.scan_view)
        scan_page.append(page)
        self.binder = binder.BinderView(self)
        self.sell = sellview.SellView(self)
        self.stack.add_titled_with_icon(scan_page, "scan", "Scan", "scanner-symbolic")
        self.stack.add_titled_with_icon(self.binder, "cards", "Cards",
                                        "view-grid-symbolic")
        self.stack.add_titled_with_icon(self.sell, "sell", "Sell", sellview.ICON)
        self.stack.connect("notify::visible-child-name", self.on_tab_changed)
        self.binder.select_game(self.game)
        self.toasts = Adw.ToastOverlay(child=self.stack)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        switcher_bar = Adw.ViewSwitcherBar(stack=self.stack)
        view.add_bottom_bar(switcher_bar)
        self.set_content(view)

        # Two binder pages side by side when there is room, no sidebar when narrow
        wide = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("min-width: 1150sp"))
        wide.add_setter(self.binder, "spread", True)
        self.add_breakpoint(wide)
        # Scan page: the glass beside the list of cards
        beside = Adw.BreakpointCondition.parse("min-width: 1000sp")
        side = Adw.Breakpoint.new(beside)
        side.add_setter(scan_page, "orientation", Gtk.Orientation.HORIZONTAL)
        side.add_setter(self.scan_view, "height-request", -1)
        side.add_setter(self.scan_view, "vexpand", True)
        side.add_setter(self.scan_view, "margin-bottom", 12)
        side.add_setter(page, "hexpand", False)
        side.add_setter(page, "width-request", 600)
        self.add_breakpoint(side)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 700sp"))
        narrow.add_setter(self.binder, "narrow", True)
        narrow.add_setter(header, "show-title", False)
        narrow.add_setter(switcher_bar, "reveal", True)
        self.add_breakpoint(narrow)

        self._update_actions()
        if not ocr.available():
            self.toast("Tesseract is missing: set codes cannot be read.")
        self.refresh_scanners()
        self.check_for_updates()

    # --- construction -------------------------------------------------

    def _add_actions(self):
        for name, callback in (("scan", self.on_scan), ("open", self.on_open),
                               ("scan-backs", self.on_scan_backs),
                               ("open-backs", self.on_open_backs),
                               ("save", self.on_save_all), ("open-folder", self.on_open_folder),
                               ("clear", self.on_clear),
                               ("open-collection", self.on_open_collection),
                               ("retry-collection", self.on_retry_collection),
                               ("show-cards", self.on_show_cards),
                               ("preferences", lambda *_: self.preferences.present(self))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
        self._release_url = updates.RELEASES_PAGE
        download = Gio.SimpleAction.new("download-update", None)
        download.connect("activate", lambda *_: Gtk.UriLauncher(uri=self._release_url)
                         .launch(self, None, None))
        self.add_action(download)

    def _build_online_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Online",
            description="Card names and sets are looked up online. Card images and "
                        "your collection never leave this computer.")
        self.offline_row = Adw.SwitchRow(
            title="Offline Mode",
            subtitle="Send nothing to the internet. Answers fetched before are still "
                     "used; other cards need their name typed in",
            active=self.settings.offline,
        )
        self.offline_row.connect("notify::active", self.on_offline_changed)
        group.add(self.offline_row)
        self.prices_row = Adw.SwitchRow(
            title="Prices",
            subtitle="Look up Cardmarket prices for saved cards and show them",
            active=self.settings.prices,
        )
        self.prices_row.connect("notify::active", self.on_prices_changed)
        group.add(self.prices_row)
        self.valuable_row = Adw.SpinRow(
            title="Mark Valuable Cards",
            subtitle="On the Scan tab, cards worth at least this much (€) are marked "
                     "“Valuable”; 0 marks none",
            digits=2, adjustment=Gtk.Adjustment(lower=0, upper=10000, step_increment=0.5,
                                                page_increment=5,
                                                value=self.settings.valuable))
        self.valuable_row.connect("notify::value", self.on_valuable_changed)
        self.prices_row.bind_property("active", self.valuable_row, "sensitive",
                                      GObject.BindingFlags.SYNC_CREATE)
        group.add(self.valuable_row)
        self.set_lists_row = Adw.SwitchRow(
            title="Set Lists",
            subtitle="Fetch every card of your sets for the Cards tab: missing cards, "
                     "progress and the ★ for complete sets",
            active=self.settings.set_lists,
        )
        self.set_lists_row.connect("notify::active", self.on_set_lists_changed)
        group.add(self.set_lists_row)
        self.updates_row = None
        if updates.allowed():
            self.updates_row = Adw.SwitchRow(
                title="Check for Updates",
                subtitle="Once a day, ask GitHub whether a newer version is available",
                active=self.settings.check_updates,
            )
            self.updates_row.connect("notify::active", self.on_check_updates_changed)
            group.add(self.updates_row)
        self._show_offline()
        return group

    def _show_offline(self):
        # Offline, the switches for what would go online have no effect.
        online = not self.settings.offline
        for row in (self.prices_row, self.updates_row):
            if row:
                row.set_sensitive(online)

    def on_offline_changed(self, *_):
        self.settings.offline = http.offline = self.offline_row.get_active()
        self.settings.save()
        logger.info("Offline mode %s", "on" if self.settings.offline else "off")
        self._show_offline()
        self.binder.online_changed()
        if not self.settings.offline:
            self.check_for_updates()

    def on_prices_changed(self, *_):
        self.settings.prices = self.prices_row.get_active()
        self.settings.save()
        self.binder.online_changed()

    def on_valuable_changed(self, *_):
        self.settings.valuable = round(self.valuable_row.get_value(), 2)
        self.settings.save()
        for row in self.rows:
            row.show_price(row.price, refresh_only=True)
        self.show_total()

    def on_set_lists_changed(self, *_):
        self.settings.set_lists = self.set_lists_row.get_active()
        self.settings.save()
        self.binder.online_changed()

    def on_check_updates_changed(self, *_):
        self.settings.check_updates = self.updates_row.get_active()
        self.settings.save()
        if self.settings.check_updates:
            self.check_for_updates(force=True)

    def check_for_updates(self, force: bool = False):
        """Look for a newer release in the background, at most once a day."""
        if not (updates.allowed() and self.settings.check_updates) or self.settings.offline:
            return
        if not force and time.time() - self.settings.last_update_check < updates.CHECK_INTERVAL:
            return
        self.settings.last_update_check = time.time()
        self.settings.save()

        def work():
            try:
                return updates.newer_release()
            except (OSError, ValueError) as err:  # offline: try again next time
                logger.info("Update check failed: %s", err)
                return None

        def done(result, _error):
            if result:
                version, self._release_url = result
                self.toast(f"TCG Scanner {version} is available", "Download",
                           "win.download-update", timeout=0)

        self.run_in_thread(work, done)

    def _raw_scan_info(self) -> Gtk.MenuButton:
        text = Gtk.Label(
            label=(f"Raw scans help to fix problems: if a card is not found or read wrongly, "
                   f"please attach the raw scan to your bug report.\n\n"
                   f"The last {pipeline.RECENT_SCANS} scans are always kept for this, even "
                   f"with this switch off. Turn it on to keep every scan next to your cards."),
            wrap=True, max_width_chars=40, xalign=0,
        )
        show = Gtk.Button(label="Show Recent Scans", halign=Gtk.Align.START)
        show.connect("clicked", self.on_show_recent_scans)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6,
                      margin_bottom=6, margin_start=6, margin_end=6)
        box.append(text)
        box.append(show)
        return Gtk.MenuButton(icon_name="help-about-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text="Why raw scans?", css_classes=["flat"],
                              popover=Gtk.Popover(child=box))

    def on_show_recent_scans(self, *_):
        folder = pipeline.recent_scans_dir()
        folder.mkdir(parents=True, exist_ok=True)
        Gtk.FileLauncher(file=Gio.File.new_for_path(str(folder))).launch(self, None, None)

    @property
    def image_suffix(self) -> str:
        return pipeline.IMAGE_FORMATS.get(self.settings.image_format, ".png")

    def on_image_format(self, *_):
        self.settings.image_format = "jpg" if self.format_row.get_selected() == 1 else "png"
        self.settings.save()
        for row in self.rows:
            row.suffix.set_label(self.image_suffix)
            row.set_saved(None)

    def on_round_corners(self, *_):
        self.settings.round_corners = self.corners_row.get_active()
        self.settings.save()
        for row in self.rows:
            row.set_saved(None)
            row.update_picture()

    def on_add_to_collection(self, *_):
        self.settings.add_to_collection = self.collection_row.get_active()
        self.settings.save()
        for row in self.rows:
            row.show_quantity(self.settings.add_to_collection)

    def game_folder(self, game=None) -> Path:
        """The folder of a game's cards (not created here)."""
        return game_folder(self.settings.folder, (game or self.game).id)

    def collection_path(self, game=None) -> Path:
        return collection.path_for(self.game_folder(game), (game or self.game).id)

    def on_open_collection(self, *_):
        path = self.collection_path()
        if not path.exists():
            self.toast(f"No collection yet: save cards to create {path.name}")
            return
        # Show the workbook in the file manager instead of opening it: inside
        # the Flatpak, opening hands it over through the document portal, which
        # a sandboxed LibreOffice cannot open, and the lock file LibreOffice
        # writes there would be invisible to collection.lock_file(), so cards
        # saved meanwhile could be overwritten. Opened from the file manager,
        # the office program gets the real path.
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))
        launcher.open_containing_folder(self, None, None)

    def _load_owned(self, game) -> None:
        """Read how many of each card the collection holds (in a thread)."""
        try:
            self.owned[game.id] = collection.quantities(collection.load(self.collection_path(game)))
        except Exception as err:  # noqa: BLE001 - a broken workbook must not stop scanning
            logger.warning("Could not read the collection: %s", err)
            self.owned[game.id] = {}

    def _show_owned(self) -> bool:
        for row in self.rows:
            row.update_owned(self.owned.get(row.result.game.id, {}))
        return False

    def on_keep_raw(self, *_):
        self.settings.keep_raw = self.raw_row.get_active()
        self.settings.save()

    def show_preview(self, row: "CardRow"):
        from .preview import CardPreview

        CardPreview(self, row).present(self)

    def _build_settings_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Scan")

        self.scanner_row = Adw.ComboRow(title="Scanner", model=Gtk.StringList())
        self.scanner_row.connect("notify::selected", self.on_scanner_changed)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Search for scanners", css_classes=["flat"])
        refresh.connect("clicked", lambda *_: self.refresh_scanners())
        self.scanner_row.add_suffix(refresh)
        group.add(self.scanner_row)

        games = list(GAMES.values())
        self.game_row = Adw.ComboRow(
            title="Card game", model=Gtk.StringList.new([g.display_name for g in games])
        )
        ids = [g.id for g in games]
        self.game_row.set_selected(ids.index(self.settings.game) if self.settings.game in ids else 0)
        self.game_row.connect("notify::selected", self.on_game_changed)
        group.add(self.game_row)

        return group

    def _build_preferences(self) -> Adw.PreferencesDialog:
        dialog = Adw.PreferencesDialog(title="Preferences")
        page = Adw.PreferencesPage(title="General", icon_name="emblem-system-symbolic")
        page.add(self._build_quality_group())
        page.add(self._build_save_group())
        page.add(self._build_online_group())
        dialog.add(page)
        return dialog

    def _build_quality_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Scanning")
        self.dpi_row = Adw.ComboRow(
            title="Resolution",
            subtitle="600 dpi is plenty for most uses",
            model=Gtk.StringList.new([f"{dpi} dpi" for dpi in RESOLUTIONS]),
        )
        if self.settings.dpi in RESOLUTIONS:
            self.dpi_row.set_selected(RESOLUTIONS.index(self.settings.dpi))
        self.dpi_row.connect("notify::selected", self.on_dpi_changed)
        group.add(self.dpi_row)

        self.enhance_row = Adw.ComboRow(
            title="Enhance Colours",
            subtitle="More contrast, colour and sharpness. Each card can be changed",
            model=Gtk.StringList.new([label for label, _ in enhance.LEVELS]),
        )
        if 0 <= self.settings.enhance < len(enhance.LEVELS):
            self.enhance_row.set_selected(self.settings.enhance)
        self.enhance_row.connect("notify::selected", self.on_enhance_changed)
        group.add(self.enhance_row)

        return group

    def _build_save_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Saving")
        self.folder_row = Adw.ActionRow(title="Save to", subtitle_selectable=True,
                                        tooltip_text="Each game gets its own folder in here, "
                                                     "made when its first card is saved")
        choose = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        choose.connect("clicked", self.on_choose_folder)
        self.folder_row.add_suffix(choose)
        group.add(self.folder_row)
        self._show_folder()

        # File name: one row per part, each with a check box and up / down
        # buttons. The rows are fixed slots that show the parts in their order.
        self.name_row = Adw.ExpanderRow(title="File Name")
        self._name_slots = []
        self._updating_slots = False
        count = len(FILENAME_PARTS)
        for index in range(count):
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            check.connect("toggled", self.on_name_part_toggled, index)
            up = Gtk.Button(icon_name="go-up-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Move Up", css_classes=["flat"], sensitive=index > 0)
            up.connect("clicked", self.on_name_part_moved, index, -1)
            down = Gtk.Button(icon_name="go-down-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text="Move Down", css_classes=["flat"],
                              sensitive=index < count - 1)
            down.connect("clicked", self.on_name_part_moved, index, 1)
            slot = Adw.ActionRow(activatable_widget=check)
            slot.add_prefix(check)
            slot.add_suffix(up)
            slot.add_suffix(down)
            self.name_row.add_row(slot)
            self._name_slots.append((slot, check))
        self._show_name_parts()
        group.add(self.name_row)

        self.format_row = Adw.ComboRow(
            title="Image Format",
            subtitle="PNG is lossless; JPEG is compressed and smaller, as Cardmarket wants it",
            model=Gtk.StringList.new(["PNG", "JPEG"]),
            selected=1 if self.settings.image_format == "jpg" else 0,
        )
        self.format_row.connect("notify::selected", self.on_image_format)
        group.add(self.format_row)

        self.corners_row = Adw.SwitchRow(
            title="Round Corners",
            subtitle="Cut the corners round like the real card, transparent outside (white in JPEG)",
            active=self.settings.round_corners,
        )
        self.corners_row.connect("notify::active", self.on_round_corners)
        group.add(self.corners_row)

        self.collection_row = Adw.SwitchRow(
            title="Add to Collection",
            subtitle="Saved cards go into an Excel file in the game's folder",
            active=self.settings.add_to_collection,
        )
        self.collection_row.connect("notify::active", self.on_add_to_collection)
        open_collection = Gtk.Button(icon_name="x-office-spreadsheet-symbolic",
                                     valign=Gtk.Align.CENTER, css_classes=["flat"],
                                     tooltip_text="Show the Collection in Its Folder",
                                     action_name="win.open-collection")
        self.collection_row.add_suffix(open_collection)
        group.add(self.collection_row)

        self.raw_row = Adw.SwitchRow(
            title="Save Raw Scans Too",
            subtitle="The whole scan goes into the “raw” folder next to the cards",
            active=self.settings.keep_raw,
        )
        self.raw_row.connect("notify::active", self.on_keep_raw)
        self.raw_row.add_suffix(self._raw_scan_info())
        group.add(self.raw_row)
        return group

    # --- helpers ------------------------------------------------------

    @property
    def game(self):
        return list(GAMES.values())[self.game_row.get_selected()]

    def toast(self, text: str, button: str | None = None, action: str | None = None,
              timeout: int = 5):
        toast = Adw.Toast(title=GLib.markup_escape_text(text), timeout=timeout)
        if button and action:
            toast.set_button_label(button)
            toast.set_action_name(action)
        self.toasts.add_toast(toast)

    def set_busy(self, busy: bool, text: str = ""):
        self.busy = busy
        self.spinner.set_spinning(busy)
        self.title.set_label(text)
        self._update_actions()

    def _update_actions(self):
        has_scanner = bool(self.scanners)
        self.lookup_action("scan").set_enabled(not self.busy and has_scanner)
        fronts = bool(self.scan_rows())
        self.lookup_action("scan-backs").set_enabled(not self.busy and has_scanner and fronts)
        self.lookup_action("open-backs").set_enabled(not self.busy and fronts)
        self.lookup_action("open").set_enabled(not self.busy)
        self.lookup_action("save").set_enabled(not self.busy and bool(self.rows))
        self.lookup_action("clear").set_enabled(not self.busy and bool(self.rows))
        if hasattr(self, "enhance_row"):
            self.enhance_row.set_sensitive(not self.busy)
        if hasattr(self, "placeholder"):
            self.placeholder.set_visible(not self.rows)

    def run_in_thread(self, work, done):
        """Run `work()` in a thread, then `done(result, error)` in the main loop."""

        def target():
            try:
                result, error = work(), None
            except Exception as err:  # reported to the user
                logger.exception("Background task failed")
                result, error = None, err
            GLib.idle_add(done, result, error)

        threading.Thread(target=target, daemon=True).start()

    # --- scanners -----------------------------------------------------

    def refresh_scanners(self):
        if not scanner.available():
            self.scanner_row.set_subtitle("SANE is not installed: open image files instead")
            return
        self.scanner_row.set_subtitle("Searching…")
        self.run_in_thread(scanner.list_scanners, self._scanners_found)

    def _scanners_found(self, found, error):
        self.scanners = found or []
        model = Gtk.StringList.new([s.label for s in self.scanners])
        self.scanner_row.set_model(model)
        if error:
            self.scanner_row.set_subtitle(f"Error: {error}")
        elif not self.scanners:
            self.scanner_row.set_subtitle("No scanner found. Is it plugged in and switched on?")
        else:
            self.scanner_row.set_subtitle("")
            names = [s.name for s in self.scanners]
            if self.settings.scanner in names:
                self.scanner_row.set_selected(names.index(self.settings.scanner))
        self._update_actions()

    def on_scanner_changed(self, *_):
        index = self.scanner_row.get_selected()
        if 0 <= index < len(self.scanners):
            self.settings.scanner = self.scanners[index].name
            self.settings.save()

    def on_game_changed(self, *_):
        self.settings.game = self.game.id
        self.settings.save()
        self._show_folder()
        if hasattr(self, "binder"):
            self.binder.select_game(self.game)

    def on_show_cards(self, *_):
        self.stack.set_visible_child_name("cards")

    def on_tab_changed(self, *_):
        tab = self.stack.get_visible_child_name()
        self.scan_buttons.set_visible(tab == "scan")
        if tab in ("cards", "sell"):
            self.binder.reload()
        if tab == "sell":
            self.sell.refresh()

    @property
    def enhance_strength(self) -> float:
        return enhance.LEVELS[self.enhance_row.get_selected()][1]

    def on_enhance_changed(self, *_):
        """The default for new cards; also applied to the cards on screen."""
        self.settings.enhance = self.enhance_row.get_selected()
        self.settings.save()
        strength, rows = self.enhance_strength, list(self.rows)
        if not rows:
            return
        self.set_busy(True, "Enhancing…")

        def work():
            for row in rows:
                row.result.enhanced(strength)  # slow part, cached for the UI

        def done(_result, _error):
            self.set_busy(False)
            for row in rows:
                row.set_strength(strength)

        self.run_in_thread(work, done)

    @property
    def name_parts(self) -> list[str]:
        """The file name parts the user chose, in their order."""
        return [part for part, used in self.settings.filename_parts if used]

    def _show_name_parts(self):
        labels = dict(FILENAME_PARTS)
        used_count = len(self.name_parts)
        self._updating_slots = True
        for (slot, check), (part, used) in zip(self._name_slots, self.settings.filename_parts):
            slot.set_title(labels[part])
            check.set_active(used)
            # At least one part must stay: a file needs a name.
            check.set_sensitive(not (used and used_count == 1))
        self._updating_slots = False
        self.name_row.set_subtitle(" + ".join(labels[p] for p in self.name_parts))

    def _name_parts_changed(self):
        self.settings.save()
        self._show_name_parts()
        for row in self.rows:
            row.apply_name_format()

    def on_name_part_toggled(self, check: Gtk.CheckButton, index: int):
        if self._updating_slots:
            return
        self.settings.filename_parts[index][1] = check.get_active()
        self._name_parts_changed()

    def on_name_part_moved(self, _button, index: int, step: int):
        parts = self.settings.filename_parts
        other = index + step
        if 0 <= other < len(parts):
            parts[index], parts[other] = parts[other], parts[index]
            self._name_parts_changed()

    def on_dpi_changed(self, *_):
        self.settings.dpi = RESOLUTIONS[self.dpi_row.get_selected()]
        self.settings.save()

    # --- scanning and importing -------------------------------------------

    def on_scan(self, *_):
        index = self.scanner_row.get_selected()
        if not 0 <= index < len(self.scanners):
            return
        name, dpi = self.scanners[index].name, self.settings.dpi
        keep_raw, folder = self.settings.keep_raw, self.game_folder() / "raw"

        def progress(state):
            GLib.idle_add(self.scan_view.show_progress, state)

        def work():
            image = scanner.scan(name, dpi, progress)
            GLib.idle_add(self.title.set_label, "Saving raw scan…")
            stem = time.strftime(f"scan-%Y%m%d-%H%M%S-{dpi}dpi")
            try:
                recent = pipeline.keep_recent_scan(image, stem)
                logger.info("Raw scan kept for bug reports: %s", recent)
                if keep_raw:  # lossless, for the user's own archive
                    path = pipeline.save_card(image, folder, stem)
                    logger.info("Raw scan saved: %s", path)
            except OSError as err:
                logger.error("Could not store the raw scan: %s", err)
            return [image]

        self.set_busy(True, "Scanning…")
        self.scan_view.start_scan()
        self.run_in_thread(work, self._process_images)

    # --- backs ------------------------------------------------------------

    def scan_rows(self) -> list[CardRow]:
        """The cards of the last scan, which a scan of backs pairs with."""
        rows = [row for row in self.rows if row.result.corners is not None]
        last = max((row.result.scan for row in rows), default=0)
        return [row for row in rows if row.result.scan == last]

    def on_scan_backs(self, *_):
        index = self.scanner_row.get_selected()
        if not 0 <= index < len(self.scanners):
            return
        name, dpi = self.scanners[index].name, self.settings.dpi

        def progress(state):
            GLib.idle_add(self.scan_view.show_progress, state)

        self.set_busy(True, "Scanning backs…")
        self.scan_view.start_scan()
        self.run_in_thread(lambda: scanner.scan(name, dpi, progress), self._process_backs)

    def on_open_backs(self, *_):
        filters = Gio.ListStore.new(Gtk.FileFilter)
        image_filter = Gtk.FileFilter(name="Images")
        for mime in ("image/png", "image/jpeg", "image/tiff", "image/bmp"):
            image_filter.add_mime_type(mime)
        filters.append(image_filter)
        dialog = Gtk.FileDialog(title="Open the Scan of the Backs", filters=filters)

        def chosen(dialog, task):
            try:
                path = dialog.open_finish(task).get_path()
            except GLib.Error:
                return  # cancelled

            def load():
                image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError(f"Cannot read {Path(path).name}")
                return image

            self.set_busy(True, "Loading…")
            self.run_in_thread(load, self._process_backs)

        dialog.open(self, None, chosen)

    def _process_backs(self, image, error):
        if error:
            self.set_busy(False)
            self.toast(str(error))
            return
        rows = self.scan_rows()
        fronts = [row.result.corners for row in rows]
        strength_of = {id(row): row.strength for row in rows}
        rounded = self.settings.round_corners
        game = rows[0].result.game if rows else self.game
        self.title.set_label("Looking for cards…")
        self.scan_view.show_image(image, "Looking for the backs…")

        def work():
            found = find_cards(image, game.aspect)
            outlines = [card.corners for card in found.cards]
            GLib.idle_add(self.scan_view.show_cards, outlines, (image.shape[1], image.shape[0]))
            pairs = pipeline.match_backs(fronts, outlines, image.shape[1])
            backs = {}
            for front, back in pairs.items():
                row = rows[front]
                result = pipeline.CardResult(image=found.cards[back].image, game=game)
                if row.result.turned:  # upside down there, so is its back
                    result.rotate()
                result.enhanced(strength_of[id(row)], rounded)  # here, not in the UI
                backs[back] = (row, result)
            return backs, len(found.cards)

        def done(result, error):
            self.set_busy(False)
            if error:
                self.toast(f"Error: {error}")
                return
            backs, count = result
            for index in range(count):
                if index in backs:
                    row = backs[index][0]
                    self.scan_view.card_done(index + 1, f"Back of {row.result.info.name}"
                                             if row.result.info else "Back", True, row)
                else:
                    self.scan_view.card_done(index + 1, "No card was here on the last scan",
                                             False)
            for row, back in backs.values():
                row.set_back(back)
            self._backs_found([row for row, _ in backs.values()], len(rows), count)

        self.run_in_thread(work, done)

    def _backs_found(self, rows: list[CardRow], fronts: int, backs: int):
        """Save the backs of cards already saved, and link them in the collection."""
        if not rows:
            self.toast("No back lies where a card of the last scan was: turn each card "
                       "over where it lies")
            return
        saved = []
        for row in rows:
            try:
                if row.save_back():
                    saved.append(row)
            except OSError as err:
                logger.error("Saving the back of %s failed: %s", row.stem, err)
        text = f"{len(rows)} back(s) found"
        if len(rows) < fronts:
            text += f" · {fronts - len(rows)} card(s) without back"
        if backs > len(rows):
            text += f" · {backs - len(rows)} back(s) without card"
        if not saved:
            text += ": saved with the cards"
        self.toast(text)
        self.link_backs([row for row in saved if row.collected])

    def link_backs(self, rows: list[CardRow]):
        """Note the saved backs of cards already in the collection there."""
        changes: dict = {}
        for row in rows:
            card = row.collection_card()
            if card and row.back_path:
                changes.setdefault(row.result.game, []).append(
                    (card, {"back": str(row.back_path)}))
        if not changes:
            return

        def work():
            for game, game_changes in changes.items():
                collection.update(self.collection_path(game), game_changes)

        def done(_result, error):
            if isinstance(error, collection.Busy):
                self.toast(f"{error}: the backs are not noted in it")
            elif error:
                self.toast(f"Could not note the backs in the collection: {error}")
            else:
                self.binder.reload(force=True)

        self.run_in_thread(work, done)

    def on_open(self, *_):
        filters = Gio.ListStore.new(Gtk.FileFilter)
        image_filter = Gtk.FileFilter(name="Images")
        for mime in ("image/png", "image/jpeg", "image/tiff", "image/bmp"):
            image_filter.add_mime_type(mime)
        filters.append(image_filter)
        dialog = Gtk.FileDialog(title="Open Scanned Images", filters=filters)
        dialog.open_multiple(self, None, self._files_chosen)

    def _files_chosen(self, dialog, task):
        try:
            files = dialog.open_multiple_finish(task)
        except GLib.Error:
            return  # cancelled
        paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]

        def load():
            images = []
            for path in paths:
                data = np.fromfile(path, dtype=np.uint8)
                image = cv2.imdecode(data, cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError(f"Cannot read {Path(path).name}")
                # A card saved by this app knows what it is: no need to read it.
                info = pngmeta.card_info(data.tobytes())
                images.append((image, info) if info else image)
            return images

        self.set_busy(True, "Loading…")
        self.run_in_thread(load, self._process_images)

    def _process_images(self, images, error):
        if error:
            self.set_busy(False)
            self.scan_view.clear()
            self.toast(str(error))
            return
        game, strength = self.game, self.enhance_strength
        rounded = self.settings.round_corners

        def progress(index, total, result):
            result.enhanced(strength, rounded)  # in this thread, not in the UI
            GLib.idle_add(self.add_card, result)
            GLib.idle_add(self.title.set_label, f"Identifying card {index} of {total}…")

        def work():
            warnings, count = [], 0
            self._load_owned(game)
            for image in images:
                if isinstance(image, tuple):
                    result = pipeline.CardResult.from_png_info(*image)
                    if result:
                        logger.info("Opened saved card %s (%s)", result.code, result.info.name)
                        GLib.idle_add(self.scan_view.show_image, result.image,
                                      f"Saved card: {result.info.name}")
                        count += 1
                        progress(count, count, result)
                        continue
                    image = image[0]
                GLib.idle_add(self.title.set_label, "Looking for cards…")
                GLib.idle_add(self.scan_view.show_image, image)
                size = (image.shape[1], image.shape[0])

                def detected(outlines, size=size):
                    GLib.idle_add(self.scan_view.show_cards, outlines, size)

                self.scans += 1

                def numbered(index, total, result, scan=self.scans):
                    result.scan = scan
                    progress(index, total, result)

                scan = pipeline.process(image, game, numbered, detected)
                warnings += scan.warnings
                count += len(scan.cards)
            return count, warnings

        self.run_in_thread(work, self._processing_done)

    def _processing_done(self, result, error):
        self.set_busy(False)
        if error:
            self.toast(f"Error: {error}")
            return
        count, warnings = result
        for warning in warnings:
            self.toast(warning)
        if count == 0:
            self.toast("No cards found. " + TIPS)
        else:
            self.toast(f"{count} card(s) found")

    def add_card(self, result: pipeline.CardResult):
        row = CardRow(self, result)
        if result.index:
            label = result.info.name if result.info else (result.message or "not read")
            # Recognised by its name only: the set may be another, worth a look.
            ok = result.info is not None and not result.name_only
            self.scan_view.card_done(result.index, label, ok, row)
        row.update_owned(self.owned.get(result.game.id, {}) if result.game else {})
        self.rows.append(row)
        self.cards_group.add(row)
        self._update_actions()
        self.look_up_price(row)
        self.show_total()

    def remove_card(self, row: CardRow):
        self.rows.remove(row)
        self.cards_group.remove(row)
        self._update_actions()
        self.show_total()

    # --- prices ---------------------------------------------------------

    def look_up_price(self, row: CardRow):
        """Show the card's market price once looked up, one card after the other."""
        if not row.price_label:
            return
        if self.settings.offline:
            row.show_price(None, "Offline mode: no prices are looked up")
            return
        row.price_label.set_label("…")
        with self._price_lock:
            if row not in self._price_rows:
                self._price_rows.append(row)
            if self._pricing:
                return
            self._pricing = True

        def work():
            while True:
                with self._price_lock:
                    if not self._price_rows:
                        self._pricing = False
                        return
                    row = self._price_rows.pop(0)
                try:
                    price, error = row.result.game.price(row.result.info), ""
                except OSError as err:
                    price, error = None, f"The price could not be looked up: {err}"
                GLib.idle_add(row.show_price, price, error)

        threading.Thread(target=work, daemon=True).start()

    def show_total(self) -> bool:
        """The cards' count and worth above the list."""
        rows = [row for row in self.rows if row.result.info]
        if not rows:
            self.cards_group.set_description(None)
            return False
        copies = sum(int(row.quantity.get_value()) if hasattr(row, "quantity") else 1
                     for row in rows)
        text = f"{copies} card{'s' if copies != 1 else ''}"
        priced = [row for row in rows if row.price]
        if priced:
            worth = sum(row.price.value * int(row.quantity.get_value()) for row in priced)
            text += f" · {money(worth)}"
            if len(priced) < len(rows) and not self._price_rows:
                text += f" ({len(rows) - len(priced)} without price)"
            valuable = sum(1 for row in priced if row.valuable)
            if valuable:
                text += f" · ★ {valuable} valuable"
        self.cards_group.set_description(text)
        return False

    def on_clear(self, *_):
        for row in list(self.rows):
            self.remove_card(row)
        self.scan_view.clear()

    def show_card_row(self, row: "CardRow"):
        """A card clicked on the scan: its row in the list, and the card larger."""
        if row in self.rows:
            row.grab_focus()
            self.show_preview(row)

    # --- saving -------------------------------------------------------

    def on_choose_folder(self, *_):
        dialog = Gtk.FileDialog(title="Save Cards To",
                                initial_folder=Gio.File.new_for_path(self.settings.folder))
        dialog.select_folder(self, None, self._folder_chosen)

    def _folder_chosen(self, dialog, task):
        try:
            folder = dialog.select_folder_finish(task)
        except GLib.Error:
            return
        self.settings.folder = base_folder(folder.get_path())
        self.settings.save()
        self._show_folder()

    def _show_folder(self):
        if hasattr(self, "folder_row"):
            self.folder_row.set_subtitle(str(self.game_folder()))

    def on_save_all(self, *_):
        folder = self.game_folder()
        saved, errors = 0, []
        for row in self.rows:
            if row.saved_path:
                continue
            try:
                folder = self.game_folder(row.result.game)
                row.set_saved(pipeline.save_card(row.image, folder, row.stem,
                                                 row.png_info(),
                                                 self.settings.image_format))
                row.save_back()
                saved += 1
            except OSError as err:
                logger.error("Saving %s failed: %s", row.stem, err)
                errors.append(str(err))
        if errors:
            self.toast(f"Could not save: {errors[0]}")
        if saved:
            logger.info("%d card(s) saved to %s", saved, folder)
            self.toast(f"{saved} card(s) saved", "Open Folder", "win.open-folder")
        if self.settings.add_to_collection:
            self.add_to_collection([row for row in self.rows
                                    if row.saved_path and not row.collected])

    def add_to_collection(self, rows: list[CardRow]):
        """Add the cards of `rows` to their game's collection, with today's
        prices (in a thread: looking up prices takes a moment)."""
        entries = [(row, row.collection_card()) for row in rows]
        entries = [(row, card) for row, card in entries if card]
        if not entries:
            return
        for row, _card in entries:
            row.collected = True

        def work():
            by_game: dict = {}
            for row, card in entries:
                game = row.result.game
                price = row.price  # looked up when it was scanned
                if not price and self.settings.prices and not self.settings.offline:
                    try:
                        price = game.price(row.result.info)
                    except OSError as err:
                        logger.warning("No price for %s: %s", card.code, err)
                if price:
                    card.price, card.price_date = price.value, price.date
                by_game.setdefault(game, []).append(card)
            done, busy = [], []
            for game, cards in by_game.items():
                path = self.collection_path(game)
                try:
                    current = collection.add(path, cards, variants=game.variants)
                except collection.Busy:
                    busy.append(path.name)
                    self._retry_game = game
                    continue
                self.owned[game.id] = collection.quantities(current)
                done.append((path.name, sum(card.quantity for card in cards)))
            return done, busy

        def finished(result, error):
            if error:
                for row, _card in entries:
                    row.collected = False
                self.toast(f"Could not update the collection: {error}")
                return
            done, busy = result
            self._show_owned()
            self.binder.reload(force=True)
            for name, count in done:
                self.toast(f"{count} card(s) added to {name}", "Show", "win.show-cards")
            for name in busy:
                self.toast(f"{name} is open in another program: close it to add the cards",
                           "Retry", "win.retry-collection", timeout=0)

        self.run_in_thread(work, finished)

    def on_retry_collection(self, *_):
        game = self._retry_game or self.game
        path = self.collection_path(game)

        def work():
            return collection.add(path, [], variants=game.variants)

        def finished(cards, error):
            if isinstance(error, collection.Busy):
                self.toast(f"{path.name} is still open in another program", "Retry",
                           "win.retry-collection", timeout=0)
            elif error:
                self.toast(f"Could not update the collection: {error}")
            else:
                self.owned[game.id] = collection.quantities(cards)
                self._show_owned()
                self.binder.reload(force=True)
                self.toast(f"Collection updated: {path.name}", "Show", "win.show-cards")

        self.run_in_thread(work, finished)

    def on_open_folder(self, *_):
        folder = self.game_folder()
        if not folder.is_dir():
            folder = Path(self.settings.folder)
        folder = Gio.File.new_for_path(str(folder))
        Gtk.FileLauncher(file=folder).launch(self, None, None)

    def do_close_request(self):
        self.settings.save()
        return False

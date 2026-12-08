"""The Sell tab: choose the cards to sell and export them for Cardmarket.

The cards come from the collection of the game chosen in the Cards tab;
changes (condition, back image) are saved into the workbook through it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from . import selling
from .binder import money

logger = logging.getLogger(__name__)

WHICH = [("Doubles", selling.DOUBLES), ("For Trade", selling.FOR_TRADE),
         ("All Cards", selling.ALL)]
THUMB = 84  # px high
SLOT = 78  # px wide: a picture or the “Add Back” button
ICON = "io.github.cccrrriii.tcgscanner-sell-symbolic"
CONDITIONS = list(selling.CONDITIONS)


class SellView(Gtk.Box):
    __gtype_name__ = "TcgSellView"

    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.offers: list[selling.Offer] = []
        self.unticked: set[tuple] = set()  # Card.key of the cards not to export
        self.quantities: dict[tuple, int] = {}  # copies to sell, where changed
        self.last_export: Path | None = None
        settings = window.settings

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6, margin_start=16,
                      margin_end=16)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                         valign=Gtk.Align.CENTER)
        self.heading = Gtk.Label(label="Sell", xalign=0, css_classes=["title-3"])
        self.subheading = Gtk.Label(xalign=0, css_classes=["dim-label", "caption"])
        titles.append(self.heading)
        titles.append(self.subheading)
        bar.append(titles)

        self.which = Gtk.DropDown.new_from_strings([label for label, _ in WHICH])
        self.which.set_valign(Gtk.Align.CENTER)
        self.which.set_tooltip_text("Which cards to offer")
        keys = [key for _, key in WHICH]
        chosen = settings.sell_which
        self.which.set_selected(keys.index(chosen) if chosen in keys else 0)
        self.which.connect("notify::selected", self._on_filter_changed)
        bar.append(self.which)

        self.keep_box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.keep_box.append(Gtk.Label(label="Keep", css_classes=["dim-label"]))
        self.keep = Gtk.SpinButton.new_with_range(0, 99, 1)
        self.keep.set_value(settings.sell_keep)
        self.keep.set_tooltip_text("Copies of each card you keep: the rest are offered")
        self.keep.connect("value-changed", self._on_filter_changed)
        self.keep_box.append(self.keep)
        bar.append(self.keep_box)

        worth = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        worth.append(Gtk.Label(label="From", css_classes=["dim-label"]))
        self.min_price = Gtk.SpinButton.new_with_range(0, 10000, 0.5)
        self.min_price.set_digits(2)
        self.min_price.set_value(settings.sell_min_price)
        self.min_price.set_tooltip_text("Only cards worth at least this much each "
                                        "(0: every card, unknown prices too)")
        self.min_price.connect("value-changed", self._on_filter_changed)
        worth.append(self.min_price)
        worth.append(Gtk.Label(label="€", css_classes=["dim-label"]))
        bar.append(worth)

        self.export_button = Gtk.Button(label="Export for Cardmarket",
                                        css_classes=["suggested-action"],
                                        valign=Gtk.Align.CENTER,
                                        tooltip_text="A JPEG of each ticked card (front and "
                                                     "back) and a list, in a folder of "
                                                     "their own")
        self.export_button.connect("clicked", lambda *_: self.export())
        bar.append(self.export_button)
        self.append(bar)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                css_classes=["boxed-list"], valign=Gtk.Align.START)
        hint = Gtk.Label(
            wrap=True, xalign=0, css_classes=["dim-label", "caption"],
            label="Prices are the market price, less for worn cards; a price you entered "
                  "in a card's details is used as it is. Cardmarket shows your photo with "
                  "the offer: add the back of each card for it (click “Add Back”).")
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                         margin_top=6, margin_bottom=24, margin_start=16, margin_end=16)
        column.append(hint)
        column.append(self.list)
        scroll = Gtk.ScrolledWindow(child=Adw.Clamp(child=column, maximum_size=1100),
                                    vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.empty = Adw.StatusPage(icon_name=ICON, vexpand=True, title="Nothing to Sell")
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(scroll, "list")
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)

        action = Gio.SimpleAction.new("open-sell-folder", None)
        action.connect("activate", lambda *_: self.open_folder())
        window.add_action(action)

    # --- data -------------------------------------------------------------------

    @property
    def binder(self):
        return self.window.binder

    @property
    def which_key(self) -> str:
        return WHICH[self.which.get_selected()][1]

    def refresh(self):
        """Show the offers for the collection as the Cards tab has it loaded."""
        self.keep_box.set_visible(self.which_key == selling.DOUBLES)
        self.offers = selling.offers(self.binder.cards, self.which_key,
                                     int(self.keep.get_value()), self.min_price.get_value())
        for offer in self.offers:
            wanted = self.quantities.get(offer.card.key)
            if wanted:
                offer.quantity = min(wanted, offer.quantity)
        while row := self.list.get_row_at_index(0):
            self.list.remove(row)
        for offer in self.offers:
            self.list.append(self._row(offer))
        self.heading.set_label(f"Sell {self.binder.game.display_name} Cards")
        if not self.offers:
            self.empty.set_description(self._empty_text())
        self.stack.set_visible_child_name("list" if self.offers else "empty")
        self._show_total()

    def _empty_text(self) -> str:
        if not self.binder.cards:
            return "Your collection is empty: scan cards first."
        which = self.which_key
        text = {selling.DOUBLES: "No card is there more often than you keep.",
                selling.FOR_TRADE: "No card is marked “For Trade” (in its details, "
                                   "Cards tab).",
                selling.ALL: "No card matches."}[which]
        if self.min_price.get_value() > 0:
            text += f" Only cards from {money(self.min_price.get_value())} are shown."
        return text

    def chosen(self) -> list[selling.Offer]:
        return [offer for offer in self.offers if offer.card.key not in self.unticked]

    def _show_total(self):
        chosen = self.chosen()
        copies = sum(offer.quantity for offer in chosen)
        values = [offer.total for offer in chosen if offer.total is not None]
        text = f"{copies} card{'s' if copies != 1 else ''} chosen"
        if values:
            text += f" · {money(sum(values))}"
        missing = sum(1 for offer in chosen if not offer.card.back)
        if missing:
            text += f" · {missing} without back"
        self.subheading.set_label(text)
        self.export_button.set_sensitive(bool(chosen))

    # --- rows ---------------------------------------------------------------------

    def _row(self, offer: selling.Offer) -> Gtk.ListBoxRow:
        card = offer.card
        box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=12,
                      margin_end=12)
        check = Gtk.CheckButton(active=card.key not in self.unticked,
                                valign=Gtk.Align.CENTER, tooltip_text="Export this card")
        check.connect("toggled", self._on_ticked, card)
        box.append(check)
        box.append(self._picture(card.image, f"{card.name}: front", card))
        if card.back:
            back = self._picture(card.back, f"{card.name}: back (click to change)", card)
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: self.choose_back(card))
            back.add_controller(click)
            back.set_cursor_from_name("pointer")
            box.append(back)
        else:
            add = Gtk.Button(css_classes=["flat"], valign=Gtk.Align.CENTER,
                             tooltip_text="Choose the scan of this card's back")
            add.set_child(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4))
            add.get_child().append(Gtk.Image(icon_name="list-add-symbolic"))
            add.get_child().append(Gtk.Label(label="Add Back", css_classes=["caption"]))
            add.set_size_request(SLOT, THUMB)
            add.connect("clicked", lambda *_: self.choose_back(card))
            box.append(add)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                       valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=card.name, xalign=0, css_classes=["heading"],
                              ellipsize=Pango.EllipsizeMode.END))
        details = " · ".join(part for part in (
            card.code, card.set, card.rarity, card.language,
            "1st Edition" if card.edition else "") if part)
        text.append(Gtk.Label(label=details, xalign=0, css_classes=["dim-label", "caption"],
                              ellipsize=Pango.EllipsizeMode.END, tooltip_text=details))
        box.append(text)

        condition = Gtk.DropDown.new_from_strings(CONDITIONS)
        condition.set_selected(CONDITIONS.index(offer.condition))
        condition.set_valign(Gtk.Align.CENTER)
        condition.set_size_request(140, -1)  # the same width in every row
        condition.set_tooltip_text("Condition (saved with the card)")
        condition.connect("notify::selected", self._on_condition, card)
        box.append(condition)

        copies = Gtk.SpinButton.new_with_range(1, max(1, offer.quantity), 1)
        copies.set_value(offer.quantity)
        copies.set_valign(Gtk.Align.CENTER)
        copies.set_tooltip_text("Copies to sell")
        copies.set_sensitive(offer.quantity > 1)
        price = Gtk.Label(xalign=1, width_chars=9, css_classes=["numeric"],
                          valign=Gtk.Align.CENTER)

        def show_price(*_):
            each = money(offer.price) if offer.price is not None else "no price"
            price.set_label(each)
            price.set_tooltip_text(
                f"Each; market price {money(card.price)}" if not card.own_price
                else "Each: your own price for this card")

        def changed(spin):
            offer.quantity = int(spin.get_value())
            self.quantities[card.key] = offer.quantity
            self._show_total()

        copies.connect("value-changed", changed)
        show_price()
        box.append(copies)
        box.append(price)
        return Gtk.ListBoxRow(child=box, activatable=False)

    def _picture(self, path: str, label: str, card) -> Gtk.Widget:
        from .recheckui import CardPicture

        frame = Gtk.Box(valign=Gtk.Align.CENTER, hexpand=False, tooltip_text=label)
        frame.set_size_request(SLOT, THUMB)

        def show(texture):
            if texture and not frame.get_first_child():
                frame.append(CardPicture(texture, THUMB, hexpand=True,
                                         halign=Gtk.Align.CENTER))

        texture = self.binder.textures.get(path, THUMB * 2, show) if path else None
        show(texture)
        return frame

    # --- events ---------------------------------------------------------------------

    def _on_filter_changed(self, *_):
        settings = self.window.settings
        settings.sell_which = self.which_key
        settings.sell_keep = int(self.keep.get_value())
        settings.sell_min_price = round(self.min_price.get_value(), 2)
        settings.save()
        self.refresh()

    def _on_ticked(self, check, card):
        if check.get_active():
            self.unticked.discard(card.key)
        else:
            self.unticked.add(card.key)
        self._show_total()

    def _on_condition(self, dropdown, _pspec, card):
        value = CONDITIONS[dropdown.get_selected()]
        if value != card.condition:
            self.binder.save_changes(card, {"condition": value})

    def choose_back(self, card):
        filters = Gio.ListStore.new(Gtk.FileFilter)
        images = Gtk.FileFilter(name="Images")
        for mime in ("image/png", "image/jpeg"):
            images.add_mime_type(mime)
        filters.append(images)
        dialog = Gtk.FileDialog(title=f"Back of {card.name}", filters=filters)
        folder = Path(card.back or card.image or "").parent
        if folder.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))

        def chosen(dialog, result):
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return  # cancelled
            if file and file.get_path():
                self.binder.save_changes(card, {"back": file.get_path()})

        dialog.open(self.window, None, chosen)

    def export(self):
        chosen = self.chosen()
        if not chosen:
            return
        folder = selling.export_folder(self.window.game_folder(self.binder.game))
        self.export_button.set_sensitive(False)

        def work():
            return selling.export(chosen, folder)

        def done(result, error):
            self.export_button.set_sensitive(True)
            if error:
                self.window.toast(f"Could not export the cards: {error}")
                return
            images, incomplete = result
            self.last_export = folder
            no_image = len(chosen) - len(images)
            no_back = len(incomplete) - no_image
            text = f"{len(images)} card image(s) and the list saved"
            if no_back:
                text += f" · {no_back} without back"
            if no_image:
                text += f" · {no_image} without image"
            self.window.toast(text, "Open Folder", "win.open-sell-folder", timeout=8)

        self.window.run_in_thread(work, done)

    def open_folder(self):
        if self.last_export:
            Gtk.FileLauncher(file=Gio.File.new_for_path(str(self.last_export))).launch(
                self.window, None, None)

"""The Sell tab: choose the cards to sell and export them for Cardmarket.

The cards come from the collection of the game chosen in the Cards tab;
changes (condition, back image) are saved into the workbook through it.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from . import grading, selling
from .binder import money

logger = logging.getLogger(__name__)

WHICH = [("Doubles", selling.DOUBLES), ("For Trade", selling.FOR_TRADE),
         ("All Cards", selling.ALL)]
PICTURE = 250  # px high: the card, as large as in the binder
SLOT_WIDTH = 172  # px: a card PICTURE high
BACK = 66  # px high: its back, in the corner
TILE_WIDTH = 196
CSS = """
.sell-tile { background-color: alpha(white, 0.03); border-radius: 10px; padding: 10px;
             box-shadow: inset 0 0 0 1px alpha(white, 0.06); }
.sell-tile.unticked > overlay { opacity: 0.4; }
.sell-back { box-shadow: 0 1px 6px alpha(black, 0.8); border-radius: 3px; }
.sell-check { background-color: alpha(black, 0.55); border-radius: 6px; padding: 2px; margin: 4px; }
.sell-suggest { padding-left: 6px; padding-right: 6px; }
"""
ICON = "io.github.cccrrriii.tcgscanner-sell-symbolic"
CONDITIONS = list(selling.CONDITIONS)
PREVIEW = 300  # px high: the card with its wear circled


class SellView(Gtk.Box):
    __gtype_name__ = "TcgSellView"

    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["binder"])
        self.window = window
        self.offers: list[selling.Offer] = []
        self.unticked: set[tuple] = set()  # Card.key of the cards not to export
        self.quantities: dict[tuple, int] = {}  # copies to sell, where changed
        self.last_export: Path | None = None
        # Condition suggestions by (front, back) image paths, and the rows' buttons.
        self.assessments: dict[tuple[str, str], grading.Assessment | None] = {}
        self.suggest_buttons: dict[tuple[str, str], list[tuple[Gtk.MenuButton, object]]] = {}
        self.generation = 0  # of the rows: a check of older rows stops
        settings = window.settings
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            window.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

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

        self.use_button = Gtk.Button(
            label="Use Suggestions", valign=Gtk.Align.CENTER,
            tooltip_text="Set the condition suggested from the scan for every card "
                         "whose condition you have not set yet")
        self.use_button.connect("clicked", lambda *_: self.use_suggestions())
        bar.append(self.use_button)

        self.export_button = Gtk.Button(label="Export for Cardmarket",
                                        css_classes=["suggested-action"],
                                        valign=Gtk.Align.CENTER,
                                        tooltip_text="A JPEG of each ticked card (front and "
                                                     "back) and a list, in a folder of "
                                                     "their own")
        self.export_button.connect("clicked", lambda *_: self.export())
        bar.append(self.export_button)
        self.append(bar)

        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                column_spacing=14, row_spacing=14, valign=Gtk.Align.START,
                                min_children_per_line=1, max_children_per_line=12)
        hint = Gtk.Label(
            wrap=True, xalign=0, css_classes=["dim-label", "caption"],
            label="Prices are the market price, less for worn cards. Cardmarket shows your "
                  "photo with the offer: add each card's back (+ on the card). “Scan: …” is "
                  "the condition its scan suggests: click it to see why. Scratches, bends "
                  "and dents do not show on a scan: check the card yourself.")
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                         margin_top=6, margin_bottom=24, margin_start=16, margin_end=16)
        column.append(hint)
        page = Gtk.Box(css_classes=["binder-page"])
        page.append(self.grid)
        column.append(page)
        scroll = Gtk.ScrolledWindow(child=Adw.Clamp(child=column, maximum_size=1500),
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
        while child := self.grid.get_child_at_index(0):
            self.grid.remove(child)
        self.suggest_buttons = {}
        for offer in self.offers:
            self.grid.append(Gtk.FlowBoxChild(child=self._tile(offer), focusable=False))
        self._assess()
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

    def _tile(self, offer: selling.Offer) -> Gtk.Widget:
        """A card as in the binder: its picture large, its back in the corner,
        and below it what the offer needs."""
        card = offer.card
        tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       css_classes=["sell-tile"], width_request=TILE_WIDTH)
        if card.key in self.unticked:
            tile.add_css_class("unticked")

        overlay = Gtk.Overlay(halign=Gtk.Align.CENTER)
        front = self._picture(card.image, PICTURE, SLOT_WIDTH)
        front.set_tooltip_text(f"{card.name}: click for the details")
        front.set_cursor_from_name("pointer")
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.binder.show_details(card))
        front.add_controller(click)
        overlay.set_child(front)

        check = Gtk.CheckButton(active=card.key not in self.unticked, halign=Gtk.Align.START,
                                valign=Gtk.Align.START, css_classes=["sell-check"],
                                tooltip_text="Export this card")
        check.connect("toggled", self._on_ticked, card, tile)
        overlay.add_overlay(check)

        if card.back:
            back = self._picture(card.back, BACK, None)
            back.set_tooltip_text("The back: click to choose another")
            back.add_css_class("sell-back")
            back.set_cursor_from_name("pointer")
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: self.choose_back(card))
            back.add_controller(click)
        else:
            back = Gtk.Button(icon_name="list-add-symbolic", css_classes=["osd", "circular"],
                              tooltip_text="Add the scan of this card's back")
            back.connect("clicked", lambda *_: self.choose_back(card))
        back.set_halign(Gtk.Align.END)
        back.set_valign(Gtk.Align.END)
        back.set_margin_end(4)
        back.set_margin_bottom(4)
        overlay.add_overlay(back)
        tile.append(overlay)

        tile.append(Gtk.Label(label=card.name, xalign=0, css_classes=["heading"],
                              ellipsize=Pango.EllipsizeMode.END, tooltip_text=card.name,
                              margin_top=2))
        details = " · ".join(part for part in (
            card.code, card.rarity, card.language, "1st Ed." if card.edition else "") if part)
        long_details = " · ".join(part for part in (
            card.code, card.set, card.rarity, card.language,
            "1st Edition" if card.edition else "") if part)
        tile.append(Gtk.Label(label=details, xalign=0, css_classes=["dim-label", "caption"],
                              ellipsize=Pango.EllipsizeMode.END, tooltip_text=long_details))

        condition = Gtk.DropDown.new_from_strings(CONDITIONS)
        condition.set_selected(CONDITIONS.index(offer.condition))
        condition.set_hexpand(True)
        condition.set_tooltip_text("Condition (saved with the card)")
        condition.connect("notify::selected", self._on_condition, card)
        suggest = Gtk.MenuButton(label="…", tooltip_text="Checking the scan…",
                                 sensitive=False, css_classes=["flat", "sell-suggest"])
        suggest.condition = condition
        key = (card.image, card.back)
        self.suggest_buttons.setdefault(key, []).append((suggest, card))
        if key in self.assessments:
            self._show_suggestion(suggest, card, self.assessments[key])
        tile.append(condition)

        price = Gtk.Label(xalign=1, hexpand=True, css_classes=["heading", "numeric"])
        each = money(offer.price) if offer.price is not None else "no price"
        price.set_label(each if offer.quantity == 1 or offer.price is None else f"{each} each")
        price.set_tooltip_text(
            f"Each; market price {money(card.price)}" if not card.own_price
            else "Each: your own price for this card")
        line = Gtk.Box(spacing=6)
        line.append(suggest)
        if offer.quantity > 1:
            copies = Gtk.SpinButton.new_with_range(1, offer.quantity, 1)
            copies.set_value(offer.quantity)
            copies.set_tooltip_text(f"Copies to sell (of {offer.quantity} spare)")

            def changed(spin):
                offer.quantity = int(spin.get_value())
                self.quantities[card.key] = offer.quantity
                self._show_total()

            copies.connect("value-changed", changed)
            line.append(copies)
            line.append(Gtk.Label(label="×", css_classes=["dim-label"]))
        line.append(price)
        tile.append(line)
        return tile

    def _picture(self, path: str, height: int, width: int | None) -> Gtk.Widget:
        from .recheckui import CardPicture

        frame = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        if width:  # room for the picture while it loads, or if it is missing
            frame.set_size_request(width, height)

        def show(texture):
            if texture and not frame.get_first_child():
                frame.append(CardPicture(texture, height, hexpand=True,
                                         halign=Gtk.Align.CENTER))

        texture = self.binder.textures.get(path, height * 2, show) if path else None
        show(texture)
        if not path:
            frame.append(Gtk.Label(label="No picture", css_classes=["dim-label"],
                                   hexpand=True))
        return frame

    # --- condition suggestions ---------------------------------------------------------

    def _assess(self):
        """Check the scans of the cards shown, one after the other, in the background."""
        self.generation += 1
        generation, game = self.generation, self.binder.game
        todo = [key for key in self.suggest_buttons if key not in self.assessments]
        self._show_use_button()
        if not todo:
            return

        def work():
            for key in todo:
                if generation != self.generation:
                    return
                try:
                    assessment = grading.assess_files(key[0], game, key[1])
                except Exception:  # a broken image must not stop the others
                    logger.exception("Checking %s failed", key[0])
                    assessment = None
                GLib.idle_add(self._assessed, key, assessment)

        threading.Thread(target=work, daemon=True).start()

    def _assessed(self, key, assessment):
        if key in self.assessments:
            return False  # checked twice (the rows were rebuilt meanwhile): shown already
        self.assessments[key] = assessment
        for button, card in self.suggest_buttons.get(key, []):
            self._show_suggestion(button, card, assessment)
        self._show_use_button()
        return False

    def _show_suggestion(self, button: Gtk.MenuButton, card, assessment):
        if assessment is None:
            button.set_label("–")
            button.set_tooltip_text("No scan of this card to check")
            return
        condition = assessment.condition
        button.set_label(f"Scan: {selling.CONDITIONS[condition]}")
        button.set_tooltip_text(f"Suggested from the scan: {condition}. Click to see why")
        button.set_sensitive(True)
        button.set_popover(self._suggestion_popover(button, card, assessment))

    def _suggestion_popover(self, button, card, assessment) -> Gtk.Popover:
        from .window import to_texture

        # The pictures beside the words: a tall popover finds no room in the window.
        outer = Gtk.Box(spacing=16, margin_top=12, margin_bottom=12, margin_start=12,
                        margin_end=12)
        sides = [(card.image, assessment.front)]
        if assessment.back:
            sides.append((card.back, assessment.back))
        pictures = Gtk.Box(spacing=8, valign=Gtk.Align.START)
        # Their room from the start, so the popover keeps its size when they come.
        width = round(PREVIEW / self.binder.game.aspect)
        pictures.set_size_request(len(sides) * width + (len(sides) - 1) * 8, PREVIEW)
        outer.append(pictures)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.append(box)
        box.append(Gtk.Label(label=f"Suggested: {assessment.condition}", xalign=0,
                             css_classes=["title-4"]))

        def load():
            images = []
            for path, side in sides:
                image = selling.read_image(path)
                if image is not None:
                    images.append(grading.marked(image, side))
            return images

        def loaded(images, error):
            from .recheckui import CardPicture
            for image in images or []:
                pictures.append(CardPicture(to_texture(image, PREVIEW), PREVIEW))

        def opened(*_):
            if not pictures.get_first_child():
                self.window.run_in_thread(load, loaded)

        for line in assessment.findings():
            box.append(Gtk.Label(label=line, xalign=0, wrap=True, max_width_chars=34,
                                 width_chars=34))
        box.append(Gtk.Label(
            label="White wear is circled. Scratches, bends and dents do not show on a "
                  "scan: check them yourself.",
            xalign=0, wrap=True, max_width_chars=34, css_classes=["dim-label", "caption"]))
        use = Gtk.Button(label=f"Use {assessment.condition}", halign=Gtk.Align.END,
                         valign=Gtk.Align.END, vexpand=True, css_classes=["suggested-action"])
        box.append(use)
        popover = Gtk.Popover(child=outer)
        popover.connect("show", opened)

        def chosen(*_):
            popover.popdown()
            button.condition.set_selected(CONDITIONS.index(assessment.condition))

        use.connect("clicked", chosen)
        return popover

    def _suggestions_to_use(self) -> list[tuple]:
        changes = []
        for offer in self.offers:
            assessment = self.assessments.get((offer.card.image, offer.card.back))
            if assessment and not offer.card.condition:
                changes.append((offer.card, {"condition": assessment.condition}))
        return changes

    def _show_use_button(self):
        self.use_button.set_sensitive(bool(self._suggestions_to_use()))

    def use_suggestions(self):
        changes = self._suggestions_to_use()
        if changes:
            self.binder.save_many(changes, f"Condition set for {len(changes)} card(s)")

    # --- events ---------------------------------------------------------------------

    def _on_filter_changed(self, *_):
        settings = self.window.settings
        settings.sell_which = self.which_key
        settings.sell_keep = int(self.keep.get_value())
        settings.sell_min_price = round(self.min_price.get_value(), 2)
        settings.save()
        self.refresh()

    def _on_ticked(self, check, card, tile):
        if check.get_active():
            self.unticked.discard(card.key)
            tile.remove_css_class("unticked")
        else:
            self.unticked.add(card.key)
            tile.add_css_class("unticked")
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

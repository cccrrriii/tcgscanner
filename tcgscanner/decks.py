"""The Decks tab: build decks from a search over all cards of a game, with
your own cards in colour and the ones you lack in grey (see deck.py)."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from . import collection, deck
from .deck import Deck, DeckCard
from .games import GAMES, http

logger = logging.getLogger(__name__)
THUMB_HEIGHT = 64
SEARCH_DELAY = 400  # ms after the last key press


class CardThumb(Gtk.Picture):
    """A small card picture, grey when you do not own enough copies."""

    def __init__(self, view: "DeckView", url: str, owned: bool):
        super().__init__(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True,
                         width_request=int(THUMB_HEIGHT * 0.7), height_request=THUMB_HEIGHT)
        if not owned:
            self.set_opacity(0.4)
        if url:
            texture = view.window.binder.textures.get(url, THUMB_HEIGHT * 2, self._loaded)
            if texture:
                self.set_paintable(texture)

    def _loaded(self, texture):
        if texture:
            self.set_paintable(texture)


class DeckView(Gtk.Box):
    """Sidebar with the decks of a game, the open deck, and the card search."""

    __gtype_name__ = "TcgDeckView"

    narrow = GObject.Property(type=bool, default=False)  # deck or search, not both
    compact = GObject.Property(type=bool, default=False)  # no sidebar

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.game = next(iter(GAMES.values()))
        self.decks: list[tuple[Path, Deck]] = []
        self.deck: Deck | None = None
        self.path: Path | None = None
        self.owned_cards: list[collection.Card] = []
        self._search_timer = 0
        self._search_serial = 0
        self._results: list[DeckCard] = []
        self._groups: list[Adw.PreferencesGroup] = []
        self._filling = False

        self.append(self._build_sidebar())
        self.content = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.content.add_named(self._build_deck(), "deck")
        self.content.add_named(self._build_search(), "search")
        self.panes = Gtk.Box(hexpand=True)
        self.panes.append(self.content)
        self.append(self.panes)
        self.connect("notify::narrow", self._on_narrow)
        self.connect("notify::compact", self._on_narrow)
        self._on_narrow()
        self._show_deck()

    # --- construction -------------------------------------------------------

    def _build_sidebar(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=250,
                      css_classes=["binder-sidebar"])
        self.game_dropdown = Gtk.DropDown.new_from_strings(
            [game.display_name for game in GAMES.values()])
        self.game_dropdown.set_margin_top(12)
        self.game_dropdown.set_margin_start(12)
        self.game_dropdown.set_margin_end(12)
        self.game_dropdown.connect("notify::selected", self._on_game_changed)
        box.append(self.game_dropdown)
        new = Gtk.Button(label="New Deck", margin_start=12, margin_end=12,
                         css_classes=["suggested-action"])
        new.connect("clicked", self._on_new_deck)
        box.append(new)
        self.deck_list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.deck_list.connect("row-selected", self._on_deck_selected)
        box.append(Gtk.ScrolledWindow(child=self.deck_list, vexpand=True,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.sidebar = box
        return box

    def _build_deck(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6, margin_start=16, margin_end=16)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                         valign=Gtk.Align.CENTER)
        self.deck_dropdown = Gtk.DropDown(visible=False, halign=Gtk.Align.START)
        self.deck_dropdown.connect("notify::selected", self._on_deck_dropdown)
        self.heading = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                 css_classes=["title-3"])
        self.subheading = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"])
        titles.append(self.deck_dropdown)
        titles.append(self.heading)
        titles.append(self.subheading)
        bar.append(titles)
        self.add_button = Gtk.Button(label="Add Cards", valign=Gtk.Align.CENTER,
                                     visible=False)
        self.add_button.connect("clicked", lambda *_: self.content.set_visible_child_name(
            "search"))
        bar.append(self.add_button)

        actions = Gio.SimpleActionGroup()
        for name, callback in (("ydk", self._on_save_ydk), ("text", self._on_copy_text),
                               ("missing", self._on_copy_missing),
                               ("rename", self._on_rename), ("delete", self._on_delete)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            actions.add_action(action)
        self.insert_action_group("deck", actions)
        self.actions = actions
        menu = Gio.Menu()
        export = Gio.Menu()
        export.append("Save as .ydk…", "deck.ydk")
        export.append("Copy Deck List", "deck.text")
        export.append("Copy Missing Cards", "deck.missing")
        menu.append_section(None, export)
        manage = Gio.Menu()
        manage.append("Rename…", "deck.rename")
        manage.append("Delete", "deck.delete")
        menu.append_section(None, manage)
        self.menu_button = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu,
                                          valign=Gtk.Align.CENTER, tooltip_text="Deck")
        bar.append(self.menu_button)
        page.append(bar)

        self.problems = Gtk.Label(xalign=0, wrap=True, margin_start=16, margin_end=16,
                                  css_classes=["warning", "caption"], visible=False)
        page.append(self.problems)
        self.sections = Adw.PreferencesPage(vexpand=True)
        self.empty = Adw.StatusPage(icon_name="view-grid-symbolic", vexpand=True)
        self.deck_stack = Gtk.Stack(vexpand=True)
        self.deck_stack.add_named(self.sections, "cards")
        self.deck_stack.add_named(self.empty, "empty")
        page.append(self.deck_stack)
        return page

    def _build_search(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=340,
                      hexpand=False, css_classes=["view"])
        top = Gtk.Box(spacing=6, margin_top=12, margin_start=12, margin_end=12)
        self.back_button = Gtk.Button(icon_name="go-previous-symbolic", visible=False,
                                      tooltip_text="Back to the Deck")
        self.back_button.connect("clicked", lambda *_: self.content.set_visible_child_name(
            "deck"))
        top.append(self.back_button)
        self.search = Gtk.SearchEntry(placeholder_text="Search All Cards", hexpand=True)
        self.search.connect("search-changed", self._on_search_changed)
        top.append(self.search)
        box.append(top)
        self.search_status = Gtk.Label(wrap=True, margin_start=12, margin_end=12, xalign=0,
                                       css_classes=["dim-label", "caption"])
        box.append(self.search_status)
        self.results = Gtk.ListBox(css_classes=["boxed-list"], margin_start=12, margin_end=12,
                                   margin_bottom=12, selection_mode=Gtk.SelectionMode.NONE,
                                   valign=Gtk.Align.START)
        box.append(Gtk.ScrolledWindow(child=self.results, vexpand=True,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.search_pane = box
        self._show_search_hint()
        return box

    # --- layout -------------------------------------------------------------------

    def _on_narrow(self, *_):
        narrow = self.narrow
        self.sidebar.set_visible(not (narrow or self.compact))
        self.deck_dropdown.set_visible(narrow or self.compact)
        self.add_button.set_visible(narrow and self.deck is not None)
        self.back_button.set_visible(narrow)
        # Wide: the search sits next to the deck. Narrow: one or the other.
        if narrow and self.search_pane.get_parent() is not self.content:
            self.panes.remove(self.search_pane)
            self.content.add_named(self.search_pane, "search")
        elif not narrow and self.search_pane.get_parent() is self.content:
            self.content.set_visible_child_name("deck")
            self.content.remove(self.search_pane)
            self.panes.append(self.search_pane)

    # --- games and decks --------------------------------------------------------

    def select_game(self, game):
        ids = list(GAMES)
        if self.game_dropdown.get_selected() != ids.index(game.id):
            self.game_dropdown.set_selected(ids.index(game.id))
        else:
            self._load_game()

    def _on_game_changed(self, *_):
        self.game = list(GAMES.values())[self.game_dropdown.get_selected()]
        self._load_game()

    def _folder(self) -> Path:
        return self.window.game_folder(self.game) / "decks"

    def _load_game(self):
        game = self.game
        self.decks = deck.load_all(self._folder())
        self.deck, self.path = None, None
        self._fill_decks()
        self.results.remove_all()
        self._show_search_hint()

        def work():
            path = self.window.collection_path(game)
            return collection.load(path) if path.exists() else []

        def done(cards, error):
            if game is not self.game:
                return
            if error:
                logger.warning("Could not read the collection: %s", error)
            self.owned_cards = cards or []
            self._show_deck()

        self.window.run_in_thread(work, done)

    def reload(self):
        """Read the collection again (it may have changed in another tab)."""
        selected = self.path
        self._load_game_keep(selected)

    def _load_game_keep(self, selected: Path | None):
        self._load_game()
        for index, (path, _deck) in enumerate(self.decks):
            if path == selected:
                self.deck_list.select_row(self.deck_list.get_row_at_index(index))

    def _fill_decks(self):
        self._filling = True
        self.deck_list.remove_all()
        names = []
        for path, item in self.decks:
            problems = deck.problems(item)
            row = Adw.ActionRow(title=GLib.markup_escape_text(item.name),
                                subtitle=f"{item.count()} cards"
                                         + (" · ✓" if not problems else ""))
            row.path = path
            self.deck_list.append(row)
            names.append(item.name)
        self.deck_dropdown.set_model(Gtk.StringList.new(names))
        self._filling = False
        if self.deck is None and self.decks:
            self.deck_list.select_row(self.deck_list.get_row_at_index(0))

    def _on_deck_selected(self, _list, row):
        if row is None or self._filling:
            return
        for index, (path, item) in enumerate(self.decks):
            if path == row.path:
                self.path, self.deck = path, item
                if self.deck_dropdown.get_selected() != index:
                    self.deck_dropdown.set_selected(index)
        self._show_deck()

    def _on_deck_dropdown(self, *_):
        index = self.deck_dropdown.get_selected()
        if 0 <= index < len(self.decks) and not self._filling:
            self.deck_list.select_row(self.deck_list.get_row_at_index(index))

    def _on_new_deck(self, *_):
        self._ask_name("New Deck", "", "Create", self._create)

    def _create(self, name: str):
        new = Deck(name=name, game=self.game.id)
        self._save(new, None)
        self._load_game_keep(self.path)

    def _ask_name(self, heading: str, name: str, action: str, done):
        entry = Gtk.Entry(text=name, placeholder_text="Deck name", activates_default=True)
        dialog = Adw.AlertDialog(heading=heading, extra_child=entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("ok", action)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")

        def chosen(_dialog, response):
            text = entry.get_text().strip()
            if response == "ok" and text:
                done(text)

        dialog.connect("response", chosen)
        dialog.present(self.window)

    def _save(self, item: Deck, old: Path | None):
        try:
            path = deck.save(item, self._folder())
        except OSError as err:
            self.window.toast(f"Could not save the deck: {err.strerror or err}")
            return
        if old and old != path:
            old.unlink(missing_ok=True)
        self.path, self.deck = path, item

    def _changed(self):
        """Save the deck and show it again."""
        if self.deck:
            self._save(self.deck, self.path)
            row = self.deck_list.get_selected_row()
            if row:
                problems = deck.problems(self.deck)
                row.set_subtitle(f"{self.deck.count()} cards" + (" · ✓" if not problems else ""))
        self._show_deck()
        self._refresh_results()

    def _on_rename(self, *_):
        if self.deck:
            self._ask_name("Rename Deck", self.deck.name, "Rename", self._rename)

    def _rename(self, name: str):
        self.deck.name = name
        self._save(self.deck, self.path)
        self._load_game_keep(self.path)

    def _on_delete(self, *_):
        if not self.deck:
            return
        dialog = Adw.AlertDialog(heading=f"Delete {self.deck.name}?",
                                 body="The deck is deleted; your cards are not touched.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def chosen(_dialog, response):
            if response == "delete" and self.path:
                self.path.unlink(missing_ok=True)
                self._load_game()

        dialog.connect("response", chosen)
        dialog.present(self.window)

    # --- the deck ------------------------------------------------------------------

    def _show_deck(self):
        item = self.deck
        has_deck = item is not None
        for name in ("ydk", "text", "missing", "rename", "delete"):
            self.actions.lookup_action(name).set_enabled(has_deck)
        self.actions.lookup_action("ydk").set_enabled(has_deck and item.game == "yugioh")
        self.menu_button.set_sensitive(has_deck)
        self.add_button.set_visible(self.narrow and has_deck)
        self.search.set_sensitive(has_deck)
        if not has_deck:
            self.heading.set_label("Decks")
            self.subheading.set_label("")
            self.problems.set_visible(False)
            self.empty.set_title("No Deck Yet" if not self.decks else "Choose a Deck")
            self.empty.set_description(f"Create a {self.game.display_name} deck, then search "
                                       f"for cards to add. Cards you own are shown in colour.")
            self.deck_stack.set_visible_child_name("empty")
            return
        self.heading.set_label(item.name)
        sections = deck.SECTIONS.get(item.game, ["main"])
        counts = " · ".join(f"{deck.SECTION_TITLES[s]} {item.count(s)}" for s in sections)
        lacking = sum(n for _card, n in deck.missing(item, self.owned_cards))
        own = item.count() - lacking
        self.subheading.set_label(f"{counts} · you own {own} of {item.count()}")
        problems = deck.problems(item) if item.cards else []
        self.problems.set_label("\n".join(problems))
        self.problems.set_visible(bool(problems))

        # The page stays (and keeps its scroll position); its groups are new.
        for group in self._groups:
            self.sections.remove(group)
        self._groups = []
        for section in sections:
            cards = item.section(section)
            if section != "main" and not cards:
                continue
            group = Adw.PreferencesGroup(
                title=f"{deck.SECTION_TITLES[section]} ({item.count(section)})")
            for card in cards:
                group.add(self._deck_row(card, sections))
            if not cards:
                group.set_description("Search for cards on the right to add them."
                                      if not self.narrow else "Tap Add Cards to search.")
            self.sections.add(group)
            self._groups.append(group)
        self.deck_stack.set_visible_child_name("cards")

    def _deck_row(self, card: DeckCard, sections: list[str]) -> Gtk.Widget:
        have = deck.owned(card, self.owned_cards)
        need = deck.needed(self.deck, card)
        row = Adw.ActionRow(title=GLib.markup_escape_text(f"{card.quantity}× {card.name}"),
                            subtitle=self._owned_text(have, need))
        row.add_prefix(CardThumb(self, card.image, have >= need))
        if len(sections) > 1 and not card.extra:
            move = Gtk.Button(icon_name="object-flip-vertical-symbolic", valign=Gtk.Align.CENTER,
                              css_classes=["flat"],
                              tooltip_text="Move to the Side Deck" if card.section == "main"
                              else "Move to the Main Deck")
            move.connect("clicked", self._on_move, card)
            row.add_suffix(move)
        less = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER,
                          css_classes=["flat"], tooltip_text="One Less")
        less.connect("clicked", self._on_less, card)
        more = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER,
                          css_classes=["flat"], tooltip_text="One More")
        more.connect("clicked", self._on_more, card)
        row.add_suffix(less)
        row.add_suffix(more)
        return row

    @staticmethod
    def _owned_text(have: int, need: int) -> str:
        if have >= need:
            return f"You own {have}" if have != need else "You own them all"
        return f"You own {have} of {need}" if have else "You don't own this card"

    def _on_less(self, _button, card: DeckCard):
        self.deck.remove(card)
        self._changed()

    def _on_more(self, _button, card: DeckCard):
        self.deck.add(card, card.section)
        self._changed()

    def _on_move(self, _button, card: DeckCard):
        target = "side" if card.section == "main" else "main"
        self.deck.remove(card)
        self.deck.add(card, target)
        self._changed()

    # --- search ---------------------------------------------------------------------

    def _language(self) -> str:
        """Search in the language most of your cards are in, else the
        desktop's language."""
        languages = Counter(card.language.lower() for card in self.owned_cards if card.language)
        if languages:
            return languages.most_common(1)[0][0]
        return (GLib.get_language_names()[0] or "en")[:2].lower()

    def _show_search_hint(self):
        self.search_status.set_label(
            "Search by name. Cards you own are in colour." if not http.offline
            else "Offline mode: only searches made before are available.")

    def _on_search_changed(self, *_):
        if self._search_timer:
            GLib.source_remove(self._search_timer)
        self._search_timer = GLib.timeout_add(SEARCH_DELAY, self._start_search)

    def _start_search(self):
        self._search_timer = 0
        query = self.search.get_text().strip()
        self._search_serial += 1
        serial, game, language = self._search_serial, self.game, self._language()
        if len(query) < 3:
            self.results.remove_all()
            self._show_search_hint()
            return False
        self.search_status.set_label("Searching…")

        def work():
            try:
                cards = game.search(query, language)
                if not cards and language != "en":  # e.g. an English name typed
                    cards = game.search(query, "en")
                return cards, None
            except OSError as err:
                return [], err

        def done(result, error):
            if serial != self._search_serial:
                return  # a newer search is running
            cards, failure = result if result else ([], error)
            self._results = cards
            if isinstance(failure, http.Offline):
                self.search_status.set_label("Offline mode: this search was not made before.")
            elif failure:
                self.search_status.set_label(f"The card database is not reachable ({failure}).")
            else:
                self.search_status.set_label(
                    f"{len(cards)} cards" if cards else "No card with this name.")
            self._refresh_results()

        self.window.run_in_thread(work, done)
        return False

    def _refresh_results(self):
        self.results.remove_all()
        for card in self._results:
            have = deck.owned(card, self.owned_cards)
            in_deck = sum(c.quantity for c in self.deck.cards if c.id == card.id) \
                if self.deck else 0  # this printing
            details = [f"you own {have}" if have else "not in your collection"]
            if in_deck:
                details.insert(0, f"{in_deck} in the deck")
            if card.limit is not None:
                details.append({0: "forbidden", 1: "limited", 2: "semi-limited"}[card.limit])
            row = Adw.ActionRow(title=GLib.markup_escape_text(card.name),
                                subtitle=" · ".join(details))
            row.add_prefix(CardThumb(self, card.image, have > 0))
            add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER,
                             css_classes=["flat"], tooltip_text="Add to the Deck",
                             sensitive=self.deck is not None)
            add.connect("clicked", self._on_add, card)
            row.add_suffix(add)
            row.set_activatable_widget(add)
            self.results.append(row)

    def _on_add(self, button, card: DeckCard):
        game, item = self.game, self.deck
        if item is None:
            return
        button.set_sensitive(False)

        def work():
            try:
                return game.deck_details(card)
            except OSError as err:  # the rules can still be checked later
                logger.info("No details for %s: %s", card.name, err)
                return card

        def done(detailed, _error):
            button.set_sensitive(True)
            if item is self.deck:
                item.add(detailed or card)
                self._changed()

        self.window.run_in_thread(work, done)

    # --- export ------------------------------------------------------------------------

    def _on_save_ydk(self, *_):
        item = self.deck
        dialog = Gtk.FileDialog(title="Save Deck", initial_name=f"{item.name}.ydk")

        def done(dialog, task):
            try:
                file = dialog.save_finish(task)
            except GLib.Error:
                return
            try:
                Path(file.get_path()).write_text(deck.to_ydk(item), "utf-8")
            except OSError as err:
                self.window.toast(f"Could not save: {err.strerror or err}")
                return
            self.window.toast(f"Saved {Path(file.get_path()).name}")

        dialog.save(self.window, None, done)

    def _copy(self, text: str, what: str):
        Gdk.Display.get_default().get_clipboard().set(text)
        self.window.toast(f"{what} copied")

    def _on_copy_text(self, *_):
        self._copy(deck.to_text(self.deck), "Deck list")

    def _on_copy_missing(self, *_):
        lacking = deck.missing(self.deck, self.owned_cards)
        if not lacking:
            self.window.toast("You own every card of this deck")
            return
        lines = [f"Missing for {self.deck.name}:"]
        lines += [f"{count}x {card.name}" for card, count in lacking]
        self._copy("\n".join(lines) + "\n", "Missing cards")

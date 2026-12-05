"""Dialogs for trade lists (see trade.py): export one, compare with another."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import trade

logger = logging.getLogger(__name__)


def my_list(view) -> trade.TradeList:
    """The user's trade list, as chosen in the export dialog."""
    settings = view.window.settings
    game = view.game
    offers = trade.offers(view.cards, doubles=settings.trade_doubles)
    wants = []
    if settings.trade_wants and settings.set_lists:
        lists = {name: cards for (game_id, name), cards in view.set_lists.items()
                 if game_id == game.id and cards}
        wants = trade.wants(game, view.cards, lists)
    return trade.TradeList(game=game.id, offers=offers, wants=wants,
                           created=time.strftime("%Y-%m-%d"))


def export(view):
    window, settings = view.window, view.window.settings
    group = Adw.PreferencesGroup()
    doubles = Adw.SwitchRow(title="Doubles Too",
                            subtitle="Offer every copy beyond the first of each card",
                            active=settings.trade_doubles)
    group.add(doubles)
    wants = Adw.SwitchRow(title="Missing Cards as Wants",
                          subtitle="The cards missing from your sets" if settings.set_lists
                          else "Needs Set Lists (Preferences → Online)",
                          active=settings.trade_wants and settings.set_lists,
                          sensitive=settings.set_lists)
    group.add(wants)
    count = Gtk.Label(css_classes=["dim-label"], wrap=True, margin_top=12)

    def update(*_):
        settings.trade_doubles = doubles.get_active()
        settings.trade_wants = wants.get_active()
        settings.save()
        mine = my_list(view)
        count.set_label(f"{len(mine.offers)} cards offered · {len(mine.wants)} looked for")

    doubles.connect("notify::active", update)
    wants.connect("notify::active", update)
    update()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(group)
    box.append(count)

    dialog = Adw.AlertDialog(
        heading="Export Trade List",
        body=(f"Cards marked “For Trade” in the card details are offered. Share the file "
              f"or the text with whoever you trade with: they can compare it with their "
              f"collection in TCG Scanner."),
        extra_child=box)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("copy", "Copy as Text")
    dialog.add_response("save", "Save File…")
    dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("save")

    def chosen(_dialog, response):
        mine = my_list(view)
        if response == "copy":
            copy_text(window, trade.to_text(mine, view.game.display_name))
        elif response == "save":
            save(view, mine)

    dialog.connect("response", chosen)
    dialog.present(window)


def copy_text(window, text: str):
    Gdk.Display.get_default().get_clipboard().set(text)
    window.toast("Copied: paste it into your chat")


def save(view, mine: trade.TradeList):
    window = view.window
    dialog = Gtk.FileDialog(title="Save Trade List",
                            initial_name=f"trade-{view.game.id}-{mine.created}.json")

    def done(dialog, task):
        try:
            file = dialog.save_finish(task)
        except GLib.Error:
            return  # cancelled
        path = Path(file.get_path())
        try:
            path.write_text(trade.to_json(mine), "utf-8")
        except OSError as err:
            window.toast(f"Could not save: {err.strerror or err}")
            return
        logger.info("Trade list saved: %s (%d offers, %d wants)", path, len(mine.offers),
                    len(mine.wants))
        window.toast(f"Saved {path.name}")

    dialog.save(window, None, done)


def compare(view):
    window = view.window
    filters = Gio.ListStore.new(Gtk.FileFilter)
    json_filter = Gtk.FileFilter(name="Trade Lists")
    json_filter.add_pattern("*.json")
    filters.append(json_filter)
    dialog = Gtk.FileDialog(title="Compare With a Trade List", filters=filters)

    def done(dialog, task):
        try:
            file = dialog.open_finish(task)
        except GLib.Error:
            return  # cancelled
        path = Path(file.get_path())
        try:
            theirs = trade.from_json(path.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as err:
            window.toast(str(err) if isinstance(err, ValueError) else f"Cannot read {path.name}")
            return
        if theirs.game != view.game.id:
            from .games import GAMES

            other = GAMES.get(theirs.game)
            window.toast(f"This list is for {other.display_name if other else theirs.game}: "
                         f"choose that game first")
            return
        CompareDialog(view, my_list(view), theirs, path.stem).present(window)

    dialog.open(window, None, done)


class CompareDialog(Adw.Dialog):
    """What two trade lists have for each other."""

    __gtype_name__ = "TcgCompareDialog"

    def __init__(self, view, mine: trade.TradeList, theirs: trade.TradeList, name: str):
        super().__init__(title=f"Trade with {name}", content_width=560, content_height=640)
        for_me, for_them = trade.compare(mine, theirs)
        page = Adw.PreferencesPage()
        if not mine.wants:
            page.add(Adw.PreferencesGroup(
                description="Your list has no wants: turn on “Missing Cards as Wants” "
                            "when exporting to see what they have for you."))
        page.add(self._group("They Have, You Need", for_me,
                             "None of their offers is missing from your sets."))
        page.add(self._group("You Have, They Need", for_them,
                             "None of your offers is on their list."))
        lines = [f"Trade with {name}", "", "They have, I need:"]
        lines += [f"- {trade.describe(item)}" for item in for_me] or ["- nothing"]
        lines += ["", "I have, they need:"]
        lines += [f"- {trade.describe(item)}" for item in for_them] or ["- nothing"]
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy as Text")
        copy.connect("clicked", lambda *_: copy_text(view.window, "\n".join(lines)))
        header = Adw.HeaderBar()
        header.pack_start(copy)
        toolbar = Adw.ToolbarView(content=page)
        toolbar.add_top_bar(header)
        self.set_child(toolbar)

    @staticmethod
    def _group(title: str, items: list[dict], empty: str) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=f"{title} ({len(items)})")
        if not items:
            group.set_description(empty)
        for item in items:
            details = " · ".join(part for part in (
                item.get("code", ""), item.get("rarity", ""),
                "1st Edition" if item.get("first_edition") else "",
                item.get("condition", "")) if part)
            quantity = item.get("quantity", 1)
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(item.get("name") or item.get("code", "")),
                subtitle=GLib.markup_escape_text(details))
            if quantity and quantity != 1:
                row.add_suffix(Gtk.Label(label=f"{quantity}×", css_classes=["dim-label"]))
            group.add(row)
        return group

"""“Recognise Cards Again”: the Cards tab's dialogs for recheck."""

from __future__ import annotations

import threading

from gi.repository import Adw, GLib, Gtk

from . import collection, recheck
from .games import http


def start(view) -> None:
    """Read the saved images of the cards shown again (in a thread), then let
    the user choose which differences to correct."""
    from .binder import missing

    window, game, path = view.window, view.game, view.path
    cards = [card for card in view.visible_cards() if not missing(card)]
    if not cards:
        return
    if window.settings.offline:
        window.toast("Recognising cards needs the card database: turn off offline mode")
        return
    stop = threading.Event()
    bar = Gtk.ProgressBar(show_text=True, text=f"0 of {len(cards)}")
    progress = Adw.AlertDialog(
        heading="Recognising Cards Again",
        body=(f"The saved images of {len(cards)} cards are read with the current "
              f"recognition. Nothing is changed before you confirm."),
        extra_child=bar)
    progress.add_response("cancel", "Cancel")
    progress.set_can_close(False)
    progress.connect("response", lambda *_: stop.set())

    def show(number, total):
        bar.set_fraction((number - 1) / total)
        bar.set_text(f"{number} of {total}")
        return False

    def work():
        return recheck.check(game, cards,
                             lambda number, total: GLib.idle_add(show, number, total),
                             stop.is_set)

    def done(result, error):
        cancelled = stop.is_set()
        progress.set_can_close(True)
        progress.force_close()
        if cancelled:
            return
        if isinstance(error, http.Offline):
            window.toast("Recognising cards needs the card database: turn off offline mode")
        elif error:
            window.toast(f"Could not recognise the cards: {error}")
        else:
            changes, unchecked = result
            not_checked = f"{unchecked} could not be read" if unchecked else ""
            if changes:
                review(view, path, changes, len(cards), not_checked)
            else:
                window.toast("Every card recognised as before"
                             + (f" ({not_checked})" if not_checked else ""))

    progress.present(window)
    window.run_in_thread(work, done)


def review(view, path, changes: list[recheck.Change], total: int, not_checked: str) -> None:
    window = view.window
    rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
    checks = []
    for change in changes:
        old, new = change.card, change.new
        subtitle = f"{old.name} → {new.name}" if old.name != new.name else new.name
        details = " · ".join(part for part in (new.set, new.rarity) if part)
        if details:
            subtitle += f"\n{details}"
        if change.name_only:
            subtitle += "\nCode not readable, recognised by the name: check the set"
        row = Adw.ActionRow(title=GLib.markup_escape_text(f"{old.code} → {new.code}"),
                            subtitle=GLib.markup_escape_text(subtitle), subtitle_lines=3)
        check = Gtk.CheckButton(active=not change.name_only, valign=Gtk.Align.CENTER)
        row.add_prefix(check)
        row.set_activatable_widget(check)
        rows.append(row)
        checks.append(check)
    scroll = Gtk.ScrolledWindow(child=rows, propagate_natural_height=True,
                                max_content_height=360,
                                hscrollbar_policy=Gtk.PolicyType.NEVER)
    dialog = Adw.AlertDialog(
        heading=f"{len(changes)} of {total} Cards Recognised Differently",
        body=("The chosen cards are corrected in the workbook, with today's price, and "
              "their images are renamed. Quantity, notes and the other fields you filled "
              "in stay." + (f" {not_checked.capitalize()}." if not_checked else "")),
        extra_child=scroll)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("apply", "Correct")
    dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("apply")

    def update(*_):
        dialog.set_response_enabled("apply", any(check.get_active() for check in checks))

    for check in checks:
        check.connect("toggled", update)
    update()

    def chosen(_dialog, response):
        if response != "apply":
            return
        apply(view, path, [change for change, check in zip(changes, checks)
                           if check.get_active()])

    dialog.connect("response", chosen)
    dialog.present(window)


def apply(view, path, changes: list[recheck.Change]) -> None:
    window, game, parts = view.window, view.game, view.window.name_parts

    def work():
        recheck.add_prices(game, changes)
        return recheck.apply(path, game, changes, parts)

    def done(cards, error):
        if isinstance(error, collection.Busy):
            window.toast(f"{path.name} is open in another program: close it first")
        elif error:
            window.toast(f"Could not correct the cards: {error}")
        else:
            view.loaded_from = None
            view.set_cards(cards)
            window.owned.pop(game.id, None)
            window.toast(f"{len(changes)} card(s) corrected")

    window.run_in_thread(work, done)


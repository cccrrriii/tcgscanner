"""“Recognise Cards Again”: the Cards tab's dialogs for recheck."""

from __future__ import annotations

import threading

from gi.repository import Adw, Gdk, GLib, Gtk

from . import collection, recheck
from .games import http


def start(view, cards: list[collection.Card] | None = None) -> None:
    """Read the saved images of `cards` (default: the cards shown) again (in a
    thread), then let the user choose which differences to correct."""
    from .binder import missing

    window, game, path = view.window, view.game, view.path
    if cards is None:
        cards = view.visible_cards()
    cards = [card for card in cards if not missing(card)]
    single = len(cards) == 1
    if not cards:
        return
    if window.settings.offline:
        window.toast("Recognising cards needs the card database: turn off offline mode")
        return
    stop = threading.Event()
    bar = Gtk.ProgressBar(show_text=True, text=f"0 of {len(cards)}")
    progress = Adw.AlertDialog(
        heading="Recognising Cards Again",
        body=("The saved image of the card is read with the current recognition. "
              if single else f"The saved images of {len(cards)} cards are read with the "
              f"current recognition. ") + "Nothing is changed before you confirm.",
        extra_child=bar)
    progress.add_response("cancel", "Cancel")
    progress.set_can_close(False)
    progress.connect("response", lambda *_: stop.set())

    def show(number, total):
        bar.set_fraction((number - 1) / total)
        bar.set_text(f"{number} of {total}")
        return False

    def work():
        changes, unchecked = recheck.check(
            game, cards, lambda number, total: GLib.idle_add(show, number, total), stop.is_set,
            view.cards)
        if changes and not stop.is_set():
            GLib.idle_add(bar.set_text, "Fetching the cards' pictures…")
            recheck.add_pictures(game, changes)
        return changes, unchecked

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
            if single and not changes:
                window.toast(f"{cards[0].name}: the image could not be read or recognised"
                             if unchecked else f"{cards[0].name} is recognised as before")
            elif changes:
                review(view, path, changes, len(cards), not_checked)
            else:
                window.toast("Every card recognised as before"
                             + (f" ({not_checked})" if not_checked else ""))

    progress.present(window)
    window.run_in_thread(work, done)


def review(view, path, changes: list[recheck.Change], total: int, not_checked: str) -> None:
    """The differences found, each with the scan beside the card it now is;
    the ticked ones are corrected."""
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
                            subtitle=GLib.markup_escape_text(subtitle), subtitle_lines=4)
        check = Gtk.CheckButton(active=not change.name_only, valign=Gtk.Align.CENTER)
        row.add_prefix(_pictures(change))
        row.add_prefix(check)  # prefixes are added from the right
        row.set_activatable_widget(check)
        rows.append(row)
        checks.append(check)

    body = Gtk.Label(
        wrap=True, xalign=0, css_classes=["dim-label"],
        label=("The ticked cards are corrected in the workbook, with today's price, and "
               "their images are renamed. Quantity, notes and the other fields you filled "
               "in stay. Click a picture to compare it larger."
               + (f" {not_checked.capitalize()}." if not_checked else "")))
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6,
                      margin_bottom=18, margin_start=18, margin_end=18)
    content.append(body)
    content.append(rows)
    scroll = Gtk.ScrolledWindow(child=content, propagate_natural_height=True,
                                hscrollbar_policy=Gtk.PolicyType.NEVER)
    cancel = Gtk.Button(label="Cancel")
    correct = Gtk.Button(label="Correct", css_classes=["suggested-action"])
    header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
    header.pack_start(cancel)
    header.pack_end(correct)
    toolbar = Adw.ToolbarView(content=scroll)
    toolbar.add_top_bar(header)
    title = ("Recognised as Another Card" if total == 1
             else f"{len(changes)} of {total} Cards Recognised Differently")
    dialog = Adw.Dialog(title=title,
                        content_width=640, content_height=min(720, 190 + 110 * len(changes)),
                        child=toolbar)

    def update(*_):
        correct.set_sensitive(any(check.get_active() for check in checks))

    for check in checks:
        check.connect("toggled", update)
    update()

    def chosen(*_):
        dialog.close()
        apply(view, path, [change for change, check in zip(changes, checks)
                           if check.get_active()])

    cancel.connect("clicked", lambda *_: dialog.close())
    correct.connect("clicked", chosen)
    dialog.set_default_widget(correct)
    dialog.present(window)


THUMB = 93  # px high, in the list
LARGE = 360  # px high, in the popover


class CardPicture(Gtk.Picture):
    """A picture shown `height` px high, whatever its pixel size (sharp on HiDPI)."""

    __gtype_name__ = "TcgCardPicture"

    def __init__(self, texture: Gdk.Texture, height: int, **kwargs):
        super().__init__(paintable=texture, content_fit=Gtk.ContentFit.CONTAIN,
                         can_shrink=True, **kwargs)
        self.height = height

    def do_measure(self, orientation, for_size):
        texture = self.get_paintable()
        if orientation == Gtk.Orientation.VERTICAL:
            size = self.height
        else:
            size = round(self.height * texture.get_intrinsic_aspect_ratio())
        return size, size, -1, -1


def _texture(data: bytes) -> Gdk.Texture | None:
    if not data:
        return None
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except GLib.Error:
        return None


def _pictures(change: recheck.Change) -> Gtk.Widget:
    """The scan and, if there is one, the new card's picture; clicked, both large."""
    shown = [(texture, label) for texture, label in (
        (_texture(change.scan), "Your scan"),
        (_texture(change.picture), f"{change.new.code} (official picture)")) if texture]
    box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
    for number, (texture, label) in enumerate(shown):
        if number:
            box.append(Gtk.Image(icon_name="go-next-symbolic", css_classes=["dim-label"]))
        box.append(CardPicture(texture, THUMB, tooltip_text=label))
    if not shown:
        return box
    large = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
    for texture, label in shown:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        column.append(CardPicture(texture, LARGE))
        column.append(Gtk.Label(label=label, css_classes=["caption"]))
        large.append(column)
    return Gtk.MenuButton(child=box, css_classes=["flat"], valign=Gtk.Align.CENTER,
                          popover=Gtk.Popover(child=large), tooltip_text="Compare")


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


"""The user's card collection: one Excel workbook per game.

The workbook is the only place the collection is stored, so it can be edited
in Excel or LibreOffice: the app finds its columns by their headers, only
writes the cells it owns and keeps everything else (the user's own columns,
their order, formatting, sorting). Sheet "Cards" has one row per card and
printing; sheet "Overview" is rebuilt with formulas on every write.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CARDS = "Cards"
OVERVIEW = "Overview"
CONDITIONS = ["Mint", "Near Mint", "Excellent", "Good", "Light Played", "Played", "Poor"]
MAX_ROWS = 10000  # rows covered by the drop-down lists
# A price the user entered: its date in the workbook ends with this, and price
# updates leave it alone. The price database knows one price per card, not per
# printing, so for rare printings the user's own price is the better one.
OWN_PRICE = " (own)"


@dataclass(frozen=True)
class Column:
    key: str
    header: str
    width: int
    app: bool  # filled by the app; False: for the user


COLUMNS = [
    Column("code", "Set Number", 16, True),
    Column("name", "Name", 30, True),
    Column("english", "English Name", 30, True),
    Column("set", "Set", 28, True),
    Column("rarity", "Rarity", 18, True),
    Column("language", "Language", 10, True),
    Column("edition", "1st Edition", 11, True),
    Column("quantity", "Quantity", 10, True),
    Column("price", "Price (€)", 11, True),
    Column("price_date", "Price Date", 12, True),
    Column("value", "Value (€)", 11, True),
    Column("condition", "Condition", 14, False),
    Column("variant", "Variant", 14, False),
    Column("location", "Storage", 18, False),
    Column("trade", "For Trade", 10, False),
    Column("notes", "Notes", 30, False),
    Column("market", "Cardmarket", 12, True),
    Column("image", "Image", 30, True),
    Column("added", "Added", 12, True),
    Column("card_id", "Card ID", 12, True),  # the card in the game's database
    Column("back", "Back Image", 30, True),  # the scan of the card's back, for selling
]
# Columns the user may change from the app, besides these.
EDITABLE = ["quantity", "condition", "variant", "location", "trade", "notes"]
BY_KEY = {column.key: column for column in COLUMNS}
EURO = '#,##0.00 "€"'
DATE = "yyyy-mm-dd"


@dataclass
class Card:
    """One row of the collection."""

    code: str
    name: str = ""
    english: str = ""
    set: str = ""
    rarity: str = ""
    language: str = ""
    edition: bool = False
    quantity: int = 1
    price: float | None = None
    price_date: str = ""  # ISO date
    market: str = ""  # URL
    image: str = ""  # path of the saved PNG
    added: str = ""  # ISO date
    # The user's columns, read from the workbook.
    condition: str = ""
    variant: str = ""
    location: str = ""
    trade: str = ""
    notes: str = ""
    card_id: str = ""
    back: str = ""  # path of the scan of the card's back
    row: int = field(default=0, compare=False)

    @property
    def key(self) -> tuple:
        """The same card in the same printing: scanning it again adds to its quantity."""
        return (self.code.upper(), self.rarity.lower(), self.language.lower(), self.edition)

    @property
    def own_price(self) -> bool:
        return self.price_date.endswith(OWN_PRICE)

    @property
    def value(self) -> float | None:
        return None if self.price is None else self.price * self.quantity


class Busy(OSError):
    """The workbook is open in another program."""


def path_for(folder: str | Path, game_id: str) -> Path:
    return Path(folder) / f"collection-{game_id}.xlsx"


def lock_file(path: Path) -> Path | None:
    """The lock file LibreOffice or Excel keeps while the workbook is open."""
    for name in (f".~lock.{path.name}#", f"~${path.name}"):
        candidate = path.with_name(name)
        if candidate.exists():
            return candidate
    return None


# Reading -------------------------------------------------------------------

def load(path: Path) -> list[Card]:
    """All cards in the workbook; an empty list if there is none yet."""
    if not path.exists():
        return []
    from openpyxl import load_workbook

    workbook = load_workbook(path, data_only=True)
    if CARDS not in workbook.sheetnames:
        return []
    sheet = workbook[CARDS]
    columns = _header_map(sheet)
    cards = []
    for row in range(2, sheet.max_row + 1):
        values = {key: sheet.cell(row, index).value for key, index in columns.items()}
        if not values.get("code"):
            continue
        card = _card_from_values(values, row)
        card.market = _link_target(sheet.cell(row, columns["market"])) if "market" in columns else ""
        if "image" in columns:
            target = _link_target(sheet.cell(row, columns["image"]))
            card.image = _path_from_uri(target) if target.startswith("file:") else target
        if "back" in columns:
            target = _link_target(sheet.cell(row, columns["back"]))
            card.back = _path_from_uri(target) if target.startswith("file:") else target
        cards.append(card)
    return cards


def _link_target(cell) -> str:
    if cell.hyperlink is not None and cell.hyperlink.target:
        return cell.hyperlink.target
    return "" if cell.value is None else str(cell.value)


def _path_from_uri(uri: str) -> str:
    from urllib.parse import unquote, urlparse

    return unquote(urlparse(uri).path)


def quantities(cards: list[Card]) -> dict[tuple, int]:
    """How many of each card (by Card.key) the collection holds."""
    total: dict[tuple, int] = {}
    for card in cards:
        total[card.key] = total.get(card.key, 0) + card.quantity
    return total


def _card_from_values(values: dict, row: int) -> Card:
    def text(key):
        value = values.get(key)
        if isinstance(value, (dt.date, dt.datetime)):
            return value.strftime("%Y-%m-%d")
        return "" if value is None else str(value).strip()

    def number(key):
        value = values.get(key)
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(str(value).replace("€", "").replace(",", ".").strip())
        except (TypeError, ValueError):
            return None

    quantity = number("quantity")
    return Card(
        code=text("code"), name=text("name"), english=text("english"), set=text("set"),
        rarity=text("rarity"), language=text("language"),
        edition=text("edition").lower() in ("yes", "ja", "true", "1", "x"),
        quantity=int(quantity) if quantity is not None else 1,
        price=number("price"), price_date=text("price_date"), added=text("added"),
        condition=text("condition"), variant=text("variant"), location=text("location"),
        trade=text("trade"), notes=text("notes"), card_id=text("card_id"), row=row,
    )


# Writing -------------------------------------------------------------------

def add(path: Path, cards: list[Card], variants: list[str] | None = None) -> list[Card]:
    """Add `cards` to the workbook at `path`, creating it if needed.

    A card already in the collection (same Card.key) gets its quantity raised
    and its price updated; the user's cells are never touched. Cards that
    could not be written before (workbook busy) are added first. Returns the
    collection after the change. Raises Busy while the workbook is open in
    another program; the cards are then kept and added next time.
    """
    pending = _load_pending(path) + cards
    if lock_file(path):
        _save_pending(path, pending)
        raise Busy(f"{path.name} is open in another program")
    workbook, sheet, columns = _open(path, variants)
    rows = {}
    for row in range(2, sheet.max_row + 1):
        values = {key: sheet.cell(row, index).value for key, index in columns.items()}
        if values.get("code"):
            rows.setdefault(_card_from_values(values, row).key, row)
    for card in pending:
        row = rows.get(card.key)
        if row:
            _merge_row(sheet, columns, row, card)
        else:
            row = _first_empty_row(sheet, columns)
            _write_row(sheet, columns, row, card)
            rows[card.key] = row
    _finish(workbook, sheet, columns)
    _save(workbook, path)
    _save_pending(path, [])
    return load(path)


def update(path: Path, changes: list[tuple[Card, dict]]) -> list[Card]:
    """Change cells of cards loaded with `load`: `changes` pairs a card with
    {key: value} for the keys in EDITABLE, "price" / "price_date" and "back"
    (the path of the back's image; "" to remove it).
    Returns the collection after the change; raises Busy like `add`."""
    if lock_file(path):
        raise Busy(f"{path.name} is open in another program")
    workbook, sheet, columns = _open(path, None)
    for card, fields in changes:
        row = _find_row(sheet, columns, card)
        if not row:
            logger.warning("Card %s is no longer in %s", card.code, path.name)
            continue
        for key, value in fields.items():
            if key == "price":
                new = Card(card.code, price=value, price_date=fields.get("price_date", ""))
                if new.price is not None and not new.own_price and _own_price(sheet, columns, row):
                    continue  # the user's own price stays
                _write_price(sheet, columns, row, new)
            elif key == "back":
                cell = sheet.cell(row, columns["back"])
                if value:
                    _link(cell, Path(value).as_uri(), Path(value).name)
                else:
                    _clear_cell(cell)
            elif key == "quantity":
                sheet.cell(row, columns["quantity"]).value = int(value)
            elif key in EDITABLE:
                sheet.cell(row, columns[key]).value = value if value not in ("", None) else None
    _finish(workbook, sheet, columns)
    _save(workbook, path)
    return load(path)


def remove(path: Path, card: Card) -> list[Card]:
    """Delete the card's row. Rows below move up, with their links, styles and
    value formulas."""
    if lock_file(path):
        raise Busy(f"{path.name} is open in another program")
    workbook, sheet, columns = _open(path, None)
    row = _find_row(sheet, columns, card)
    if row:
        _delete_row(sheet, columns, row)
    _finish(workbook, sheet, columns)
    _save(workbook, path)
    return load(path)


# What `reassign` changes: the card's identity, not the user's columns.
IDENTITY = ["code", "name", "english", "set", "rarity", "language", "market", "image", "card_id"]


def reassign(path: Path, changes: list[tuple[Card, Card]]) -> list[Card]:
    """Correct cards recognised as the wrong card: `changes` pairs a card
    loaded with `load` with the card it really is (the IDENTITY fields are
    taken from it, and its price unless the user entered their own). The
    quantity and the user's columns stay. If the
    collection already holds the new card, the rows are merged: quantities
    add up, the user's cells fill gaps. Returns the collection after the
    change; raises Busy like `add`."""
    if lock_file(path):
        raise Busy(f"{path.name} is open in another program")
    workbook, sheet, columns = _open(path, None)
    # Find every row first: a change can give a row the key another one had.
    rows = [(_find_row(sheet, columns, old), old, new) for old, new in changes]
    changed = set()
    for row, old, new in rows:
        if not row:
            logger.warning("Card %s is no longer in %s", old.code, path.name)
            continue
        for key in ("code", "name", "english", "set", "rarity", "language", "card_id"):
            sheet.cell(row, columns[key]).value = getattr(new, key) or None
        for key, text in (("market", "Open"), ("image", Path(new.image).name)):
            cell = sheet.cell(row, columns[key])
            if getattr(new, key):
                url = Path(new.image).as_uri() if key == "image" else new.market
                _link(cell, url, text)
            else:
                _clear_cell(cell)
        if not _own_price(sheet, columns, row) and new.key != old.key:
            # The old card's price is not this one's.
            _write_price(sheet, columns, row,
                         Card(new.code, price=new.price, price_date=new.price_date))
        changed.add(row)
    # Rows that now hold the same card become one.
    first: dict[tuple, int] = {}
    duplicates = []
    for row in range(2, sheet.max_row + 1):
        values = {key: sheet.cell(row, index).value for key, index in columns.items()}
        if not values.get("code"):
            continue
        key = _card_from_values(values, row).key
        if key in first and (row in changed or first[key] in changed):
            duplicates.append((first[key], row))
        else:
            first.setdefault(key, row)
    for target, row in duplicates:
        _join_rows(sheet, columns, target, row)
    for _target, row in sorted(duplicates, key=lambda pair: -pair[1]):
        _delete_row(sheet, columns, row)
    _finish(workbook, sheet, columns)
    _save(workbook, path)
    return load(path)


def _join_rows(sheet, columns, target: int, row: int) -> None:
    """Add `row`'s quantity to `target`; its cells fill `target`'s empty ones."""
    def number(r):
        try:
            return int(float(sheet.cell(r, columns["quantity"]).value))
        except (TypeError, ValueError):
            return 0

    sheet.cell(target, columns["quantity"]).value = number(target) + number(row)
    for key in ["name", "english", "set", "market", "image", "card_id", "back",
                "price"] + EDITABLE[1:]:
        if key in columns and sheet.cell(target, columns[key]).value in (None, ""):
            source = sheet.cell(row, columns[key])
            if source.value not in (None, ""):
                _copy_cell(source, sheet.cell(target, columns[key]))
                if key == "price":
                    _copy_cell(sheet.cell(row, columns["price_date"]),
                               sheet.cell(target, columns["price_date"]))


def _delete_row(sheet, columns, row: int) -> None:
    last = sheet.max_row
    for target in range(row, last):
        for index in range(1, sheet.max_column + 1):
            _copy_cell(sheet.cell(target + 1, index), sheet.cell(target, index))
    for index in range(1, sheet.max_column + 1):
        _clear_cell(sheet.cell(last, index))
    quantity, price = _letter(columns["quantity"]), _letter(columns["price"])
    for target in range(row, last):  # the formulas still name their old row
        cell = sheet.cell(target, columns["value"])
        if isinstance(cell.value, str) and cell.value.startswith("="):
            cell.value = (f'=IF(AND(ISNUMBER({quantity}{target}),ISNUMBER({price}{target})),'
                          f'{quantity}{target}*{price}{target},"")')


def _find_row(sheet, columns, card: Card) -> int:
    """The card's row: where it was loaded from, unless the user moved rows."""
    def matches(row):
        values = {key: sheet.cell(row, index).value for key, index in columns.items()}
        return values.get("code") and _card_from_values(values, row).key == card.key

    if card.row >= 2 and matches(card.row):
        return card.row
    return next((row for row in range(2, sheet.max_row + 1) if matches(row)), 0)


def _copy_cell(source, target) -> None:
    target.value = source.value
    target._style = copy.copy(source._style)
    target.hyperlink = copy.copy(source.hyperlink) if source.hyperlink else None
    if target.hyperlink is not None:
        target.hyperlink.ref = target.coordinate


def _clear_cell(cell) -> None:
    cell.value = None
    cell.hyperlink = None
    cell.style = "Normal"


def _open(path: Path, variants: list[str] | None):
    from openpyxl import Workbook, load_workbook

    if path.exists():
        workbook = load_workbook(path)
    else:
        workbook = Workbook()
        workbook.active.title = CARDS
    if CARDS not in workbook.sheetnames:
        workbook.create_sheet(CARDS)
    sheet = workbook[CARDS]
    columns = _header_map(sheet)
    if not columns:
        _new_sheet(sheet, variants)
        columns = _header_map(sheet)
    for column in COLUMNS:  # a column the user deleted comes back at the end
        if column.key not in columns:
            index = sheet.max_column + 1
            _header_cell(sheet.cell(1, index), column)
            sheet.column_dimensions[_letter(index)].width = column.width
            columns[column.key] = index
    return workbook, sheet, columns


def _header_map(sheet) -> dict[str, int]:
    by_header = {column.header.lower(): column.key for column in COLUMNS}
    columns = {}
    for index in range(1, sheet.max_column + 1):
        header = sheet.cell(1, index).value
        key = by_header.get(str(header).strip().lower()) if header else None
        if key and key not in columns:
            columns[key] = index
    return columns


def _new_sheet(sheet, variants: list[str] | None) -> None:
    from openpyxl.worksheet.datavalidation import DataValidation

    for index, column in enumerate(COLUMNS, start=1):
        _header_cell(sheet.cell(1, index), column)
        sheet.column_dimensions[_letter(index)].width = column.width
    sheet.freeze_panes = "B2"
    lists = {"condition": CONDITIONS, "trade": ["Yes", "No"], "variant": variants or []}
    for key, options in lists.items():
        if not options:
            continue
        letter = _letter(COLUMNS.index(BY_KEY[key]) + 1)
        validation = DataValidation(type="list", formula1='"' + ",".join(options) + '"',
                                    allow_blank=True)
        validation.add(f"{letter}2:{letter}{MAX_ROWS}")
        sheet.add_data_validation(validation)


def _header_cell(cell, column: Column) -> None:
    from openpyxl.styles import Font, PatternFill

    cell.value = column.header
    cell.font = Font(bold=True)
    # The user's columns are tinted: those are the ones to fill in.
    cell.fill = PatternFill("solid", fgColor="D9E2F3" if column.app else "FFF2CC")


def _first_empty_row(sheet, columns) -> int:
    row = sheet.max_row + 1
    while row > 2 and not any(sheet.cell(row - 1, i).value for i in columns.values()):
        row -= 1
    return max(row, 2)


def _write_row(sheet, columns, row: int, card: Card) -> None:
    def cell(key):
        return sheet.cell(row, columns[key])

    for key in ("code", "name", "english", "set", "rarity", "language"):
        cell(key).value = getattr(card, key) or None
    cell("edition").value = "Yes" if card.edition else None
    cell("quantity").value = card.quantity
    _write_price(sheet, columns, row, card)
    quantity, price = _letter(columns["quantity"]), _letter(columns["price"])
    cell("value").value = (f'=IF(AND(ISNUMBER({quantity}{row}),ISNUMBER({price}{row})),'
                           f'{quantity}{row}*{price}{row},"")')
    cell("value").number_format = EURO
    _link(cell("market"), card.market, "Open")
    _link(cell("image"), Path(card.image).as_uri() if card.image else "",
          Path(card.image).name if card.image else "")
    _date(cell("added"), card.added or dt.date.today().isoformat())
    cell("card_id").value = card.card_id or None
    _link(cell("back"), Path(card.back).as_uri() if card.back else "",
          Path(card.back).name if card.back else "")


def _merge_row(sheet, columns, row: int, card: Card) -> None:
    quantity = sheet.cell(row, columns["quantity"])
    try:
        current = int(float(quantity.value))
    except (TypeError, ValueError):
        current = 0
    quantity.value = current + card.quantity
    for key in ("name", "english", "set"):  # fill gaps, keep the user's corrections
        target = sheet.cell(row, columns[key])
        if not target.value and getattr(card, key):
            target.value = getattr(card, key)
    if card.price is not None and not _own_price(sheet, columns, row):
        _write_price(sheet, columns, row, card)
    if card.image and not sheet.cell(row, columns["image"]).value:
        _link(sheet.cell(row, columns["image"]), Path(card.image).as_uri(), Path(card.image).name)
    if card.market and not sheet.cell(row, columns["market"]).value:
        _link(sheet.cell(row, columns["market"]), card.market, "Open")
    if card.card_id and not sheet.cell(row, columns["card_id"]).value:
        sheet.cell(row, columns["card_id"]).value = card.card_id
    if card.back:  # the latest scan of a back: the one that goes with the latest image
        _link(sheet.cell(row, columns["back"]), Path(card.back).as_uri(), Path(card.back).name)


def _own_price(sheet, columns, row: int) -> bool:
    return str(sheet.cell(row, columns["price_date"]).value or "").endswith(OWN_PRICE)


def _write_price(sheet, columns, row: int, card: Card) -> None:
    price = sheet.cell(row, columns["price"])
    price.value = card.price
    price.number_format = EURO
    date = sheet.cell(row, columns["price_date"])
    if card.price is None:
        date.value = None
    elif card.own_price:
        date.value = card.price_date  # text: the marker must stay
    else:
        _date(date, card.price_date or dt.date.today().isoformat())


def _link(cell, url: str, text: str) -> None:
    if not url:
        return
    cell.value = text or url
    cell.hyperlink = url
    cell.style = "Hyperlink"


def _date(cell, iso: str) -> None:
    try:
        cell.value = dt.date.fromisoformat(iso[:10])
    except ValueError:
        cell.value = iso
    cell.number_format = DATE


def _finish(workbook, sheet, columns) -> None:
    last = max(sheet.max_row, 2)
    sheet.auto_filter.ref = f"A1:{_letter(sheet.max_column)}{last}"
    _overview(workbook, columns)


def _overview(workbook, columns) -> None:
    """Sets with the number of different cards, copies and value, as formulas
    so the sheet follows the user's edits."""
    from openpyxl.styles import Font

    sets = []
    sheet = workbook[CARDS]
    for row in range(2, sheet.max_row + 1):
        name = sheet.cell(row, columns["set"]).value
        if name and name not in sets:
            sets.append(name)
    if OVERVIEW in workbook.sheetnames:
        del workbook[OVERVIEW]
    overview = workbook.create_sheet(OVERVIEW, 0)
    set_col, quantity, value = (f"{CARDS}!${_letter(columns[k])}:${_letter(columns[k])}"
                                for k in ("set", "quantity", "value"))
    for index, (header, width) in enumerate(
            [("Set", 36), ("Different Cards", 16), ("Cards", 10), ("Value (€)", 12)], start=1):
        overview.cell(1, index, header).font = Font(bold=True)
        overview.column_dimensions[_letter(index)].width = width
    for row, name in enumerate(sorted(sets, key=str.lower), start=2):
        overview.cell(row, 1, name)
        overview.cell(row, 2, f"=COUNTIF({set_col},A{row})")
        overview.cell(row, 3, f"=SUMIF({set_col},A{row},{quantity})")
        overview.cell(row, 4, f"=SUMIF({set_col},A{row},{value})").number_format = EURO
    total = len(sets) + 2
    overview.cell(total, 1, "Total").font = Font(bold=True)
    for index in (2, 3, 4):
        letter = _letter(index)
        cell = overview.cell(total, index, f"=SUM({letter}2:{letter}{total - 1})")
        cell.font = Font(bold=True)
        if index == 4:
            cell.number_format = EURO
    overview.freeze_panes = "A2"
    workbook.active = workbook.sheetnames.index(CARDS)


def _save(workbook, path: Path) -> None:
    """Write to a temporary file first: a failed write never breaks the collection."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(suffix=".xlsx", dir=path.parent, prefix=".tcgscanner-")
    os.close(handle)
    try:
        workbook.save(temp)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _letter(index: int) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(index)


# Cards waiting for a busy workbook -------------------------------------------

def _pending_file(path: Path) -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    folder = Path(base) / "tcgscanner" / "pending"
    digest = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:10]
    return folder / f"{path.stem}-{digest}.json"


def _load_pending(path: Path) -> list[Card]:
    try:
        data = json.loads(_pending_file(path).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    names = set(Card.__dataclass_fields__)
    return [Card(**{k: v for k, v in item.items() if k in names}) for item in data]


def _save_pending(path: Path, cards: list[Card]) -> None:
    file = _pending_file(path)
    if not cards:
        file.unlink(missing_ok=True)
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps([asdict(card) for card in cards]), "utf-8")


def pending_count(path: Path) -> int:
    return sum(card.quantity for card in _load_pending(path))

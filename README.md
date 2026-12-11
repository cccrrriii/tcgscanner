# TCG Scanner

A program to scan trading cards with a flatbed scanner. TCG Scanner finds every card
on the scan automatically, cuts it out straight, recognises it by its set number and
saves it as an image named after the card: for your collection, for trading or for
selling.

![Screenshot](data/screenshots/main.png)

## Features

**Scanning and detection**
- Works with every scanner supported by [SANE](http://www.sane-project.org/)
  (developed with a Canon CanoScan LiDE 400), or with image files you already have.
- Finds any number of cards on one scan, also crooked, sideways or close together,
  on a dark or white background.
- Searches the card edges at full resolution and straightens every card to an exact
  card rectangle.
- Resolution: 300, 600 or 1200 dpi.
- **Watch the scan**: the scan appears line by line while the scanner head moves.
  Then every card found is outlined where it is cut out and numbered; the outline
  turns green once the card is recognised, or orange with a "!" if it needs a look.
  Click a card on the scan to open it. In a wide window the scan sits beside the
  list of cards.
- **Scan the backs** (for selling): after a scan, turn each card over where it lies
  and choose **Backs → Scan Backs** (or **Open Scan of Backs…** for an image file).
  Every back is paired with the card that lay there (also when you turned the whole
  page over, which mirrors them), shown beside it in the list and saved with it as
  `<file name>_back.png`; for cards already in the collection it is noted there too.

**Card recognition**
- Reads the number printed on the card with Tesseract OCR (Yu-Gi-Oh!: the set number,
  e.g. `AMDE-DE022`; Pokémon: the set abbreviation and collector number, e.g.
  `OBF 094/197`), also on foil and holo frames and on upside-down cards.
- Looks the card up online: name **in the card's own language** (German, French,
  Italian, Spanish or English; Yu-Gi-Oh! also Portuguese), set and rarity.
- If the set number cannot be read, a Yu-Gi-Oh! card is recognised by its **name**
  instead (read from the top of the card, gold and silver foil names too). The other
  cards on the scan tell which set it is most likely from; such cards are marked to
  check on the scan.
- Shows each recognised card's **Cardmarket price** right away, and above the list
  the number of cards and what they are worth together (with Prices on in the
  preferences; Yu-Gi-Oh! prices are the lowest of all printings). Cards worth at least
  the value you choose in the preferences (**Mark Valuable Cards**, 1 € to start with)
  are marked **★ Valuable**, so they don't end up in the bulk box.
- Knows when one set number was printed in several rarities (e.g. Ultra Rare and
  Collector's Rare) and lets you pick the right one per card.

**Images and file names**
- Optional colour enhancement (Off, Light, Strong) for more contrast, colour and
  sharpness. Set a default and change it for every card.
- Build the file name from **Set Number**, **Name** and **Rarity**, in any order,
  e.g. `AMDE-DE022_Schöne-Purrely-Erinnerung_Collectors-Rare.png`.
  Every name can still be edited before saving.
- Click a card for a large preview: zoom with the mouse wheel, drag to move,
  arrow keys for the next card.
- Save as **PNG** (lossless, the default) or **JPEG** (compressed, about a fifth of the
  size; Cardmarket takes only JPEG).
- Round corners: cards are cut out with the rounded corners of the real card (Pokémon
  3.2 mm, Yu-Gi-Oh! 1.5 mm), transparent outside (white in a JPEG). Can be turned off.
- Rotate a card by 180° or remove it before saving.
- Each game gets its own folder in the folder you save to (`TCGScanner/yugioh`,
  `TCGScanner/pokemon`), made when its first card is saved, so choosing a game by
  mistake leaves no empty folder behind.
- Every saved card carries its details (game, set number, name, set, rarity,
  language, 1st edition) inside the file, PNG or JPEG. Opening such a file with the open button names
  the card at once, without reading it again and without internet. The format is
  described in [`tcgscanner/pngmeta.py`](tcgscanner/pngmeta.py).
- Optionally keep every raw scan next to your cards.
- Tells you when a new version is available (once a day, can be turned off).

The Scan tab only holds what a scan needs: the scanner, the card game and the cards.
Everything that stays the same from scan to scan (resolution, colours, save folder,
file name, image format, round corners, collection, raw scans, prices, set lists, offline mode, update
check) is in the app menu (☰)
→ **Preferences** (<kbd>Ctrl</kbd>+<kbd>,</kbd>).

**Collection**
- Saved cards are added to an Excel workbook per game in that game's folder
  (`collection-yugioh.xlsx`, `collection-pokemon.xlsx`): set number, name in the card's
  language and in English, set, rarity, language, 1st edition, quantity, Cardmarket price
  with its date, value, a Cardmarket link and a link to the card's image.
- Columns for you to fill in: condition, variant (e.g. holo), storage, for trade, notes.
- The workbook is yours: edit it in Excel or LibreOffice, sort it, add your own columns.
  The app only writes its own cells and finds its columns by their headers. An
  "Overview" sheet adds up cards and value per set.
- Set the quantity per card before saving; the app shows how many you already have.
  Scanning a card again raises its quantity instead of adding a row.
- Prices: Pokémon from Cardmarket via TCGdex (for normal and holo / reverse holo cards);
  Yu-Gi-Oh! from Cardmarket via YGOPRODeck, which has one price for all printings of a
  card: the lowest, so a Collector's or Secret Rare is worth more. Enter **Your Price**
  for such a card in its details (e.g. read on Cardmarket): it is marked "(own)" in the
  workbook's price date and kept when prices are updated. Leave it empty to go back to
  the looked-up price.
- While the workbook is open in another program, new cards wait and are added later.
- The spreadsheet button next to **Preferences → Add to Collection** shows the workbook in your file
  manager; open it from there. (Opened directly from the Flatpak, it would reach the
  office program through the document portal, which a sandboxed LibreOffice cannot open.)

**Cards tab**

![The Cards tab: a binder page with a lifted card](data/screenshots/cards.png)

- Your collection as a binder: 3 × 3 pockets per page, two pages side by side when the
  window is wide enough. Pick the game, a set or search by name or number in the sidebar;
  sort by number, price or name. **Added Today** shows the cards you scanned today.
- Hover a card (or move to it with the keyboard) and it comes out of its pocket, bigger,
  with name, set number, rarity and price. Where the real card is foil (the name of a
  Rare, the picture of a Super Rare, a reverse holo's frame…), it shines and glitters as
  it tilts. Foil names shine in gold (Ultra Rare) or silver (Rare, Secret Rare).
- Click a card for everything about it: change quantity, condition, variant, storage,
  for trade, notes and your own price (saved into the workbook), open it on Cardmarket, show the image
  file or remove the card from the collection. **Recognise Again** reads this one card's
  image again (see below). Click the picture to look at the card closely: zoom with the
  mouse wheel, a pinch, `+`/`-` or the buttons, drag to move, double-click for full size.
- **Show Missing**: in a set, every card has its own pocket by its number, as in a
  binder sorted by set number; the cards you don't have are shown in grey (Pokémon with
  the official picture, Yu-Gi-Oh! with name and number). The sidebar shows how many cards
  of each set you have, and a ★ when the set is complete (secret rares beyond the
  set's official count don't count). Set lists come from Yugipedia and TCGdex and are
  kept for a week. The pictures of a set's cards are downloaded in the background and
  kept, so pages turn without waiting. A Pokémon card whose image file is gone (moved or
  deleted) is shown with the official picture instead.
- **Update Prices** (the button next to the sorting) fetches today's prices for the cards
  shown.
- Changes you make to the workbook in Excel or LibreOffice show up when you come back to
  the tab.
- **Trade** (the share button):
  - **Export Trade List…** offers the cards you marked “For Trade” in their details
    (and, if you like, your doubles) and lists the cards missing from your sets as
    wants. Save it as a file or copy it as text for Discord or any chat.
  - **Compare With a Trade List…** opens someone else's list and shows what they have
    that you need, and what you have that they need. Cards match by their printed set
    number, so a German card does not match an English one.
  - Nothing is uploaded: you share the file yourself. The format is described in
    [`tcgscanner/trade.py`](tcgscanner/trade.py).
- **Recognise Cards Again…** (in the ⋮ menu) reads the saved images of the cards shown
  with the current recognition, for cards saved before it improved. It lists the cards
  it now sees as other cards (e.g. `OP20-DE019 → RATE-DESE1`), each with your scan
  next to an official picture of the card it now is (click them to compare them larger).
  The ones you tick are corrected:
  - the workbook row gets the right card and today's price;
  - quantity, notes and your other fields stay;
  - the image is renamed and the card information in it rewritten.

  If the collection already holds the right card, the two rows become one. Cards
  recognised only by their name are listed unticked: check the set first.

**Sell tab**

Getting cards ready to sell on Cardmarket, for the game chosen in the Cards tab. The
cards are laid out as in the binder, each with its back in the corner; click a card for
its details:

- Show your **doubles** (every copy beyond the number you keep), the cards marked
  **For Trade**, or **all cards**, from a value you choose (e.g. 0,50 € each).
- **Condition from the scan:** next to each card the condition its scan suggests
  (e.g. `Scan: EX`), from the white wear at its corners and edges, on the back too if
  scanned. Click it to see the card with the wear circled, what was found, and the
  centring (e.g. 46/54 left to right). **Use Suggestions** sets it for every card whose
  condition you have not set. Near Mint is the best it suggests, Played the worst:
  scratches, bends and dents do not show on a flatbed scan, so check the card yourself.
- Set each card's **condition** (saved into the workbook) and how many copies to sell.
  The suggested price is the market price, less for worn cards (Excellent 85 %, Good
  70 %, Light Played 60 %, Played 45 %, Poor 30 %); a price you entered in the card's
  details is used as it is. Yu-Gi-Oh! prices are the lowest of all printings, so check
  rare printings on Cardmarket.
- Backs scanned with **Backs → Scan Backs** on the Scan tab show up here; **Add Back**
  (the + in the card's corner) picks one by hand. It is kept in the workbook's “Back Image” column.
- **Export for Cardmarket** writes, into `Sell/<date>/` in the game's folder, a JPEG of
  each ticked card (front and back side by side on white, named
  `<set number>_<name>_<condition>.jpg`, e.g. `SDJ-G046_Waboku_EX.jpg`) and
  `sell-list.csv` with set number, name, set, rarity, language, condition (with
  Cardmarket's abbreviation), 1st edition, copies, price and image.

Supported games: **Yu-Gi-Oh!** and **Pokémon**. More games are planned, and you can help:
see [Help add more card games](#help-add-more-card-games).

## Install

### Flatpak from the releases page

Download `tcgscanner-<version>-x86_64.flatpak` (or `-aarch64` for ARM computers) from the
[latest release](https://github.com/cccrrriii/tcgscanner/releases/latest) and install it:

```bash
flatpak install --user tcgscanner-*-x86_64.flatpak
flatpak run io.github.cccrrriii.tcgscanner
```

The GNOME runtime is installed from Flathub automatically if it is missing. The app
tells you when a new version is out; install it the same way. Development builds of
every commit are in the
[Flatpak workflow](https://github.com/cccrrriii/tcgscanner/actions/workflows/flatpak.yml)
(artifact `tcgscanner-x86_64`).

A Flathub release is planned.

**Scanner access:** the Flatpak talks to the scanner over USB through SANE. Your
system must allow your user to access the scanner, which is the case when the
distribution's SANE package (`sane-backends` / `libsane1`) with its udev rules is
installed. If the app says "No scanner found", try `scanimage -L` outside the Flatpak.

### Build the Flatpak yourself

```bash
flatpak install flathub org.gnome.Sdk//51 org.gnome.Platform//51
flatpak-builder --user --install --force-clean build-dir io.github.cccrrriii.tcgscanner.yml
flatpak run io.github.cccrrriii.tcgscanner
```

### Run from source

Needs Python 3.11+, GTK 4, libadwaita 1.5+, PyGObject, OpenCV for Python, NumPy,
openpyxl, Tesseract (with English data) and optionally python-sane.

```bash
python3 -m tcgscanner
```

Tests: `python3 -m pytest`

### Making a release

1. Set the new version in `tcgscanner/__init__.py` and `meson.build`, and add a
   `<release>` with notes at the top of `data/io.github.cccrrriii.tcgscanner.metainfo.xml`.
2. Merge to `main`, then tag and push: `git tag v1.2.3 && git push origin v1.2.3`.
   Or on GitHub: Releases → Draft a new release, create the tag `v1.2.3` on `main` and
   publish; title and notes can be left empty.
3. GitHub Actions checks that the versions match the tag, builds and tests the Flatpak
   and publishes a release with the bundle, its SHA-256 checksum and the notes from the
   metainfo file. For a release made on GitHub the bundles are added to it after the
   build (about 20 minutes), and an empty title and notes are filled in.

## Tips for good scans

- Put the cards **face down** on the glass with a gap of a few millimetres between them.
- A **dark background** gives the most reliable detection: leave the lid open, or lay a
  sheet of black paper over the cards. A closed white lid works too.
- 600 dpi is plenty for most uses; 1200 dpi files get very large.
- For the backs, turn each card over on the spot without pushing it: a back is paired
  with the card that lay within half a card's width of it.
- A flatbed scanner lights the card evenly from the front, so foil and holo effects
  look flat. No software can bring the shine back; for foil cards, add a phone photo
  with flash to your listing.
- When one number exists in several rarities, the card shows a yellow hint: check
  the card and pick the right rarity.

## Reporting problems

Bug reports with the **scan that caused the problem** help the most: card detection
and OCR problems can only be fixed when the scan can be tested.

1. Open the app menu (☰) → **Report a Problem**. This copies the debug info
   (versions, scanner, last lines of the log) and opens the issue form.
2. Paste the debug info into the form and describe what happened.
3. **Attach the raw scan.** The app always keeps your last 3 scans: open ☰ → **Preferences**,
   click the ⓘ next to **Save Raw Scans Too** → **Show Recent Scans** and drag the newest `.jpg` into the
   issue form. They are stored as high-quality JPEG (5 to 15 MB at 600 dpi), small
   enough for GitHub's 25 MB limit. If a card is read wrongly, say which card it is and
   what the right name, number or rarity is.

Scans of your own cards only show the cards; still, look at the scan before you
upload it, as everything you attach to an issue is public.

The log file is at
`~/.var/app/io.github.cccrrriii.tcgscanner/.local/state/tcgscanner/tcgscanner.log`
(Flatpak) or `~/.local/state/tcgscanner/tcgscanner.log`. Start the app with
`TCGSCANNER_DEBUG=1` to also print debug messages in the terminal:

```bash
flatpak run --env=TCGSCANNER_DEBUG=1 io.github.cccrrriii.tcgscanner
```

To check OCR, card detection, colour enhancement and the scanner without the user
interface:

```bash
flatpak run --command=python3 io.github.cccrrriii.tcgscanner -m tcgscanner.selftest
```

## Help add more card games

I mainly collect Yu-Gi-Oh! cards, so every other game needs scans from people who
own those cards. Each game has its own issue where scans are collected; the
recognition is developed and tested with them.

1. Look for your game among the
   [open game issues](https://github.com/cccrrriii/tcgscanner/issues?q=is%3Aissue+is%3Aopen+label%3A%22new+game%22).
   If there is none yet, open one with the
   [**Scans for a new card game**](https://github.com/cccrrriii/tcgscanner/issues/new?template=game_scans.yml)
   form.
2. Scan 4 to 9 cards at 600 dpi, face down with small gaps. A mix of normal, foil and
   full-art cards from different sets helps most, and cards in your own language.
3. Open the scan in TCG Scanner (any game mode: the cards are found anyway) and take the
   newest `.jpg` from ⓘ → **Show Recent Scans**, or upload any 600 dpi JPEG or PNG
   under 25 MB.
4. **List the cards on the scan** in reading order: number, name and rarity as printed.
   Without this "right answer" the recognition cannot be checked.

Small crops of these scans (for example the set number area) may be added to the
repository as test images, as already done for Yu-Gi-Oh! and Pokémon; the issue form asks for your
permission. Only scan cards you own and leave out anything personal.

Writing the support for a game yourself? See [Adding a card game](#adding-a-card-game).

## Privacy

TCG Scanner only goes online to look up cards, their prices and the card lists of your
sets (Yugipedia and YGOPRODeck for Yu-Gi-Oh!, TCGdex for Pokémon: the set number or card
name is sent; pictures of missing Pokémon cards come from TCGdex) and once a day to ask
GitHub for the latest version. Scans and your collection never leave your computer
unless you attach them to an issue yourself.

All of this can be turned off in ☰ → **Preferences → Online**:
- **Prices**: no price lookups; prices are not shown in the Cards tab.
- **Set Lists**: no card lists of your sets, so no missing cards, progress or ★.
- **Check for Updates**: no daily question to GitHub.
- **Offline Mode**: nothing is sent at all. Cards and sets looked up before are still
  known from the cache; a new card is cut out and its set number read as usual, and you
  type its name yourself.

## Contributing

Bug reports, scans of other card games and code are all welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). Ideas for later, like a deck builder and a website,
are collected in the [roadmap](ROADMAP.md).

## How it works

| Step | Module |
| --- | --- |
| Scan via SANE (in a short-lived helper process per scan), passing on the lines as they come | `tcgscanner/scanner.py`, `scanworker.py`, `sanestream.py` |
| Find cards, refine their edges, straighten them (OpenCV) | `tcgscanner/detect.py` |
| OCR (Tesseract) | `tcgscanner/ocr.py` |
| Read the set number, look up the card, build the file name | `tcgscanner/games/` |
| Colour enhancement | `tcgscanner/enhance.py` |
| Collection workbooks (openpyxl) | `tcgscanner/collection.py` |
| Glue between the steps | `tcgscanner/pipeline.py` |
| User interface (GTK 4, libadwaita) | `tcgscanner/window.py`, `preview.py` |
| The scan with the cards found on it | `tcgscanner/scanview.py` |
| Cards tab (binder) | `tcgscanner/binder.py` |

Card data for Yu-Gi-Oh! comes from [Yugipedia](https://yugipedia.com), which lists every
printing by its own number with the name in that language and its rarities.
[YGOPRODeck](https://ygoprodeck.com/api-guide/) is the fallback.

Pokémon cards are looked up on [TCGdex](https://tcgdex.dev/). Since 2023 the set
abbreviation (e.g. `OBF`) is printed next to the collector number; on older cards only
the number and the set size are printed (`25/185`), so the card name read from the top
of the card picks the set and the language.

Answers are cached in `~/.cache/tcgscanner`.

### Adding a card game

Subclass `CardGame` in `tcgscanner/games/base.py` and register an instance in
`tcgscanner/games/__init__.py`. A game defines:

- `card_size_mm`: the physical size, used for detection (Magic and Pokémon: 63 × 88 mm),
- `read_codes(card_image)`: read the identifier from the upright card image,
- `lookup(code)`: return a `CardInfo` from an online database,
- `rarities`: the rarities offered when the database does not know them.

`tcgscanner/games/pokemon.py` is a compact example. A likely data source for Magic is
[Scryfall](https://scryfall.com/docs/api) (set code and collector number at the bottom
left). Pull requests are welcome.

## Publishing on Flathub

The manifest follows Flathub's rules (no network during the build, pinned sources,
AppStream metadata, OARS rating). For the submission, the app module's `dir` source is
replaced by a `git` source with a release tag and commit. See
<https://docs.flathub.org/docs/for-app-authors/submission>.

## AI disclosure

This project is developed with the help of an AI assistant (Anthropic's Claude, via
Claude Code). The AI wrote most of the code, tests and documentation, based on my
ideas and requirements, real scans and my feedback from testing the app with a real
scanner and real cards. If something looks wrong, please open an issue.

## License

GPL-3.0-or-later. Card data is provided by Yugipedia (CC BY-SA 4.0), YGOPRODeck and
TCGdex. This project is not affiliated with Konami, The Pokémon Company, Nintendo,
Yugipedia, YGOPRODeck or TCGdex. Yu-Gi-Oh! is a trademark of Konami; Pokémon is a
trademark of Nintendo, Creatures and GAME FREAK.

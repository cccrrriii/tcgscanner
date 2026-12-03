# Card Slicer

Scan trading cards with a flatbed scanner, cut every card out of the scan and save
it as a PNG named after the card — ready to upload to an online marketplace.

![Screenshot](data/screenshots/main.png)

## Features

- Detects any number of cards on one scan, also when they lie crooked or sideways,
  and corrects the perspective to an exact card rectangle.
- Reads the set code printed on the card (e.g. `LOB-DE001`) with Tesseract OCR and
  looks the card up online: name, set and rarity.
- Uses the card name in the card's own language (German cards get German names).
- Lets you check and edit every file name before saving.
- Works with every scanner supported by [SANE](http://www.sane-project.org/)
  (tested target: Canon CanoScan LiDE 400), or with image files you already have.

Supported games: **Yu-Gi-Oh!** (data from [YGOPRODeck](https://ygoprodeck.com/api-guide/)).
Magic: The Gathering and Pokémon are planned (see below).

## Tips for good scans

- Put the cards **face down** on the glass with a gap of a few millimetres between them.
- A **dark background** gives the most reliable detection: leave the lid open, or lay a
  sheet of black paper over the cards.
- 600 dpi is plenty for marketplace pictures. 1200 dpi files get very large.
- Holo and foil cards often look dark on flatbed scanners; that is a property of the
  scanner light, not of the app.

## Install

### Flatpak (local build)

```bash
flatpak install flathub org.gnome.Sdk//51 org.gnome.Platform//51
flatpak-builder --user --install --force-clean build-dir io.github.cccrrriii.cardsclicer.yml
flatpak run io.github.cccrrriii.cardsclicer
```

Every push also builds a Flatpak bundle in GitHub Actions (`Flatpak` workflow, artifact
`cardslicer-x86_64`). Install a downloaded bundle with
`flatpak install --user cardslicer.flatpak`.

**USB permissions:** the Flatpak talks to the scanner through libusb. Your system must
allow your user to access the scanner, which is the case when the distribution's SANE
package (`sane-backends` / `libsane1`) with its udev rules is installed. If the app says
"No scanner found", check with `scanimage -L` outside the Flatpak first.

### Run from source

Needs Python 3.11+, GTK 4, libadwaita 1.5+, PyGObject, OpenCV for Python, numpy,
Tesseract (with English data) and optionally python-sane.

```bash
python3 -m cardslicer
```

Tests: `python3 -m pytest`

## How it works

| Step | Module |
| --- | --- |
| Scan via SANE | `cardslicer/scanner.py` |
| Find and straighten cards (OpenCV) | `cardslicer/detect.py` |
| OCR (Tesseract) | `cardslicer/ocr.py` |
| Read code, look up card, build file name | `cardslicer/games/` |
| Glue between the steps | `cardslicer/pipeline.py` |
| User interface (GTK 4, libadwaita) | `cardslicer/window.py` |

### Adding a card game

Subclass `CardGame` in `cardslicer/games/base.py` and register an instance in
`cardslicer/games/__init__.py`. A game defines:

- `card_size_mm` — physical size, used for detection (Magic and Pokémon: 63 × 88 mm),
- `read_codes(card_image)` — read the identifier from the upright card image,
- `lookup(code)` — return a `CardInfo` from an online database,
- optionally `filename(info)`.

Likely data sources: [Scryfall](https://scryfall.com/docs/api) for Magic (set code and
collector number at the bottom left) and [pokemontcg.io](https://pokemontcg.io/) for Pokémon.

## Publishing on Flathub

The manifest is written to Flathub's rules (no network during the build, pinned sources,
AppStream metadata, OARS rating). For the submission the app module's `dir` source is
replaced by a `git` source with a release tag and commit. See
<https://docs.flathub.org/docs/for-app-authors/submission>.

## License

GPL-3.0-or-later. Card data is provided by YGOPRODeck. This project is not affiliated
with Konami, YGOPRODeck or any marketplace.

# TCG Scanner

Scan trading cards with a flatbed scanner, cut every card out of the scan and save
it as a PNG named after the card — ready to upload to an online marketplace.

![Screenshot](data/screenshots/main.png)

## Features

- Detects any number of cards on one scan, also when they lie crooked or sideways,
  and corrects the perspective to an exact card rectangle.
- Reads the set code printed on the card (e.g. `LOB-DE001`) with Tesseract OCR and
  looks the card up online: name, set and rarity.
- Uses the card name in the card's own language (German cards get German names).
- Lets you check and edit every file name before saving; click a card for a
  large, zoomable preview to check the scan quality.
- Works with every scanner supported by [SANE](http://www.sane-project.org/)
  (tested target: Canon CanoScan LiDE 400), or with image files you already have.

Supported games: **Yu-Gi-Oh!** (card names in the card's language and rarities from
[Yugipedia](https://yugipedia.com), with [YGOPRODeck](https://ygoprodeck.com/api-guide/) as fallback).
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
flatpak-builder --user --install --force-clean build-dir io.github.cccrrriii.tcgscanner.yml
flatpak run io.github.cccrrriii.tcgscanner
```

Every push also builds a Flatpak bundle in GitHub Actions (`Flatpak` workflow, artifact
`tcgscanner-x86_64`). Unzip it and install the bundle with
`flatpak install --user tcgscanner.flatpak`.

**USB permissions:** the Flatpak talks to the scanner through libusb. Your system must
allow your user to access the scanner, which is the case when the distribution's SANE
package (`sane-backends` / `libsane1`) with its udev rules is installed. If the app says
"No scanner found", check with `scanimage -L` outside the Flatpak first.

### Run from source

Needs Python 3.11+, GTK 4, libadwaita 1.5+, PyGObject, OpenCV for Python, numpy,
Tesseract (with English data) and optionally python-sane.

```bash
python3 -m tcgscanner
```

Tests: `python3 -m pytest`

## Reporting problems

1. Open the app menu (☰) → **Report a Problem**. This copies the debug info
   (versions, scanner, the last lines of the log) and opens the issue form.
2. Paste the debug info into the form and describe what happened.
3. For detection or OCR problems, attach the raw scan. The last 3 scans are
   always kept: click the ⓘ next to **Save Raw Scans Too** → **Show Recent Scans**
   (in the Flatpak: `~/.var/app/io.github.cccrrriii.tcgscanner/cache/tcgscanner/recent-scans`).

The log file is at
`~/.var/app/io.github.cccrrriii.tcgscanner/.local/state/tcgscanner/tcgscanner.log`
(Flatpak) or `~/.local/state/tcgscanner/tcgscanner.log`. Start the app with
`TCGSCANNER_DEBUG=1` to also print debug messages in the terminal:

```bash
flatpak run --env=TCGSCANNER_DEBUG=1 io.github.cccrrriii.tcgscanner
```

To check OCR, card detection and the scanner without the user interface:

```bash
flatpak run --command=python3 io.github.cccrrriii.tcgscanner -m tcgscanner.selftest
```

## How it works

| Step | Module |
| --- | --- |
| Scan via SANE | `tcgscanner/scanner.py` |
| Find and straighten cards (OpenCV) | `tcgscanner/detect.py` |
| OCR (Tesseract) | `tcgscanner/ocr.py` |
| Read code, look up card, build file name | `tcgscanner/games/` |
| Glue between the steps | `tcgscanner/pipeline.py` |
| User interface (GTK 4, libadwaita) | `tcgscanner/window.py` |

### Adding a card game

Subclass `CardGame` in `tcgscanner/games/base.py` and register an instance in
`tcgscanner/games/__init__.py`. A game defines:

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

GPL-3.0-or-later. Card data is provided by Yugipedia (CC BY-SA 4.0) and YGOPRODeck.
This project is not affiliated with Konami, Yugipedia, YGOPRODeck or any marketplace.

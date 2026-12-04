# Contributing to TCG Scanner

Thanks for helping! There are three main ways to contribute.

## 1. Report problems

Open an issue with the **Bug report** form. In the app, menu (☰) → **Report a Problem**
copies the debug info for you. For anything about card detection or recognition,
**attach the scan**: ⓘ next to **Save Raw Scans Too** → **Show Recent Scans**.
Problems that cannot be reproduced with a scan can rarely be fixed.

## 2. Share scans of other card games

The maintainer only owns Yu-Gi-Oh! cards. Every other game needs scans from people who
own those cards: see [Help add more card games](README.md#help-add-more-card-games) and
the [game issues](https://github.com/cccrrriii/tcgscanner/issues?q=is%3Aissue+is%3Aopen+label%3A%22new+game%22).
Always list the cards on your scan, so the recognition can be checked against them.

## 3. Contribute code

### Set up

Run from a checkout with the system packages (Arch names, other distributions similar):

```bash
sudo pacman -S python-gobject gtk4 libadwaita python-opencv python-numpy python-pillow \
  python-pytest tesseract tesseract-data-eng sane
# For scanning from source you also need python-sane (pip or your distribution);
# without it the app can still open image files.
python3 -m tcgscanner          # the app
python3 -m pytest              # the tests
python3 -m tcgscanner.selftest # detection, OCR and scanner check
```

Or build the Flatpak as described in the [README](README.md#build-the-flatpak-yourself).
Set `TCGSCANNER_DEBUG=1` to see debug messages in the terminal.

### Where things are

See [How it works](README.md#how-it-works). Card games live in `tcgscanner/games/`;
[Adding a card game](README.md#adding-a-card-game) explains the interface.

### Guidelines

- **Tests:** add a test for every fix and feature. Detection and OCR tests use
  synthetic cards from `tests/synthetic.py`; for a real-world case, add a small crop of a
  scan to `tests/data/` (only the part that matters, e.g. the set number area, and only
  from scans whose owner agreed).
- **Real scans:** run detection changes against real scans as well, not only the
  synthetic ones; they behave differently (shadows, foil, uneven light).
- **Style:** Python 3.11+, type hints, short functions, comments that explain *why*.
  Keep lines under 100 characters.
- **User interface:** follow the [GNOME Human Interface Guidelines](https://developer.gnome.org/hig/)
  and use libadwaita widgets.
- **Text:** the app, the code and the repository are in English.
- **Commits and pull requests:** one topic per pull request, describe what changed and
  why. CI must be green: unit tests, data file validation, Flatpak build and the self-test
  inside the Flatpak.
- **Versions:** don't bump the version in a pull request; that happens when a release is
  made (see [Making a release](README.md#making-a-release)).

### AI-assisted contributions

Much of this project was written with an AI assistant (see the
[AI disclosure](README.md#ai-disclosure)). AI-assisted pull requests are welcome too, as
long as you have read, understood and tested what you submit, and say in the pull request
that an AI helped.

## License

By contributing, you agree that your contribution is licensed under the
[GPL-3.0-or-later](LICENSE), like the rest of the project.

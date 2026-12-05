"""Every module must be installed by meson, or the Flatpak fails to start."""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "tcgscanner"


def test_meson_installs_every_module():
    listed = set(re.findall(r"'([\w/]+\.py)'", (PACKAGE / "meson.build").read_text()))
    modules = {str(path.relative_to(PACKAGE)) for path in PACKAGE.rglob("*.py")
               if "__pycache__" not in path.parts}
    assert modules - listed == set(), "add these to tcgscanner/meson.build"

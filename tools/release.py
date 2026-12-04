#!/usr/bin/env python3
"""Release helpers for CI.

    release.py check vX.Y.Z   fail unless the tag matches every version number
    release.py notes X.Y.Z    print Markdown release notes from the AppStream file
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
METAINFO = ROOT / "data" / "io.github.cccrrriii.tcgscanner.metainfo.xml"


def versions() -> dict[str, str]:
    init = (ROOT / "tcgscanner" / "__init__.py").read_text()
    meson = (ROOT / "meson.build").read_text()
    release = ET.parse(METAINFO).getroot().find("releases/release")
    return {
        "tcgscanner/__init__.py": re.search(r'VERSION = "([^"]+)"', init).group(1),
        "meson.build": re.search(r"version: '([^']+)'", meson).group(1),
        "metainfo (newest release)": release.get("version") if release is not None else "",
    }


def check(tag: str) -> int:
    wanted = tag.removeprefix("v")
    wrong = {name: found for name, found in versions().items() if found != wanted}
    for name, found in wrong.items():
        print(f"::error::{name} says {found!r}, the tag says {wanted!r}")
    if not wrong:
        print(f"All version numbers are {wanted}")
    return 1 if wrong else 0


def notes(version: str) -> str:
    root = ET.parse(METAINFO).getroot()
    release = root.find(f"releases/release[@version='{version}']")
    lines = []
    if release is not None:
        description = release.find("description")
        for element in description if description is not None else []:
            if element.tag == "p":
                lines.append(" ".join(element.text.split()))
            elif element.tag in ("ul", "ol"):
                lines += [f"- {' '.join(li.text.split())}" for li in element]
    lines += [
        "",
        "## Install",
        "",
        f"Download `tcgscanner-{version}-x86_64.flatpak` below (or `-aarch64` for ARM"
        " computers such as a Raspberry Pi), then:",
        "",
        "```bash",
        f"flatpak install --user tcgscanner-{version}-x86_64.flatpak",
        "flatpak run io.github.cccrrriii.tcgscanner",
        "```",
        "",
        "The GNOME runtime is installed from Flathub automatically if it is missing.",
        "Problems? Please [open an issue](https://github.com/cccrrriii/tcgscanner/issues/new/choose)"
        " and attach the scan.",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "check":
        sys.exit(check(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == "notes":
        print(notes(sys.argv[2]))
        sys.exit(0)
    sys.exit(__doc__)

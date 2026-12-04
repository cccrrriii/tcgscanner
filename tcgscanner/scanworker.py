"""Helper process for SANE, see scanner.py.

Usage:
    python3 -m tcgscanner.scanworker list
    python3 -m tcgscanner.scanworker scan DEVICE DPI OUTPUT.npy

Errors are written to stderr; the exit code is non-zero on failure.
"""

from __future__ import annotations

import json
import sys

import numpy as np
import sane

from .scanner import to_bgr


def _set(device, option: str, value) -> None:
    try:
        setattr(device, option, value)
    except (AttributeError, ValueError, sane._sane.error):
        pass  # not every scanner has every option


def list_devices(version) -> None:
    devices = sane.get_devices()
    if isinstance(version, tuple) and len(version) >= 4:
        version = ".".join(str(part) for part in version[1:4])
    print(json.dumps({
        "sane": str(version or ""),
        "devices": [[name, f"{vendor} {model}".strip()] for name, vendor, model, _type in devices],
    }))


def scan(name: str, dpi: int, output: str) -> None:
    device = sane.open(name)
    try:
        _set(device, "mode", "Color")
        _set(device, "resolution", dpi)
        # Use the whole scan area.
        for option in ("br_x", "br_y"):
            opt = device.opt.get(option)
            if opt is not None and isinstance(opt.constraint, tuple):
                _set(device, option, opt.constraint[1])
        device.start()
        data = device.arr_snap()
    finally:
        try:
            device.cancel()  # SANE requires this after every image
        except sane._sane.error:
            pass
        device.close()
    np.save(output, to_bgr(data))


def main(argv: list[str]) -> int:
    version = sane.init()
    try:
        if argv[:1] == ["list"]:
            list_devices(version)
        elif len(argv) == 4 and argv[0] == "scan":
            scan(argv[1], int(argv[2]), argv[3])
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (sane._sane.error, RuntimeError) as err:
        print(str(err), file=sys.stderr)
        return 1
    finally:
        sane.exit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

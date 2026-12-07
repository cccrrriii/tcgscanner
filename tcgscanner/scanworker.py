"""Helper process for SANE, see scanner.py.

Usage:
    python3 -m tcgscanner.scanworker list
    python3 -m tcgscanner.scanworker scan DEVICE DPI OUTPUT.npy

While scanning, the data goes into OUTPUT.npy.raw as the scanner sends it,
and progress is printed on stdout, one JSON object per line:

    {"started": {"width": 5100, "height": 7020, "channels": 3, "depth": 8,
                 "bytes_per_line": 15300}}
    {"bytes": 4587520}

The finished image is saved as OUTPUT.npy (8-bit BGR). Errors are written to
stderr; the exit code is non-zero on failure.
"""

from __future__ import annotations

import json
import os
import sys
import time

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


def _report(data: dict) -> None:
    print(json.dumps(data), flush=True)


def stream_scan(name: str, dpi: int, output: str) -> bool:
    """Scan with libsane directly, reporting the lines as they come (see
    sanestream.py). Returns False if that cannot be done here: then nothing
    was scanned yet."""
    from . import sanestream

    try:
        lib = sanestream.load()
    except OSError:
        return False
    version = sanestream.Word()
    lib.sane_init(version, None)
    raw = output + ".raw"
    try:
        device = sanestream.Device(lib, name)
        try:
            colour = next((m for m in device.string_choices("mode") if m.lower() == "color"),
                          None) or next((m for m in device.string_choices("mode")
                                         if "colo" in m.lower()), "Color")
            device.set("mode", colour)
            device.set("resolution", dpi)
            for option in ("br_x", "br_y"):  # the whole glass
                maximum = device.range_max(option)
                if maximum is not None:
                    device.set(option, maximum)
            last = [0.0]

            def started(p):
                _report({"started": {
                    "width": p.pixels_per_line, "height": p.lines,
                    "channels": 3 if p.format == sanestream.FRAME_RGB else 1,
                    "depth": p.depth, "bytes_per_line": p.bytes_per_line}})

            def progress(total):
                now = time.monotonic()
                if now - last[0] >= 0.15:
                    last[0] = now
                    _report({"bytes": total})

            with open(raw, "wb") as out:
                try:
                    p = device.scan(out, started, progress)
                except sanestream.Unsupported as err:
                    print(f"Not read line by line: {err}", file=sys.stderr)
                    return False
        finally:
            device.close()
        image = read_raw(raw, p.pixels_per_line, 3 if p.format == sanestream.FRAME_RGB else 1,
                         p.depth, p.bytes_per_line)
        np.save(output, to_bgr(image))
        return True
    except sanestream.SaneError as err:
        raise RuntimeError(str(err)) from err
    finally:
        lib.sane_exit()
        if os.path.exists(raw):
            os.unlink(raw)


def read_raw(path: str, width: int, channels: int, depth: int, bytes_per_line: int,
             lines: int | None = None) -> np.ndarray:
    """SANE image data in `path` (complete lines only) as (height, width, channels)."""
    available = os.path.getsize(path) // bytes_per_line
    lines = available if lines is None else min(lines, available)
    data = np.fromfile(path, np.uint8, count=lines * bytes_per_line)
    data = data.reshape(lines, bytes_per_line)
    size = depth // 8
    data = data[:, :width * channels * size]
    if size == 2:
        data = data.copy().view(np.uint16)  # SANE: 16 bit in the machine's byte order
    return data.reshape(lines, width, channels)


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


def _real_sane() -> bool:
    """python-sane's C module, not the stand-in the tests use: then libsane is
    there, and can be used directly."""
    return hasattr(getattr(sane, "_sane", None), "__file__")


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[0] == "scan":
        name, dpi, output = argv[1], int(argv[2]), argv[3]
        try:
            # libsane directly, line by line (with its own init and exit) …
            if _real_sane() and stream_scan(name, dpi, output):
                return 0
        except RuntimeError as err:
            print(str(err), file=sys.stderr)
            return 1
        # … or python-sane, which hands over the image only at the end.
        return _with_sane(lambda version: scan(name, dpi, output))
    if argv[:1] == ["list"]:
        return _with_sane(list_devices)
    print(__doc__, file=sys.stderr)
    return 2


def _with_sane(work) -> int:
    version = sane.init()
    try:
        work(version)
    except (sane._sane.error, RuntimeError) as err:
        print(str(err), file=sys.stderr)
        return 1
    finally:
        sane.exit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

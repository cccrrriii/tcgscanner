"""Scanner access through SANE (python-sane)."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

try:
    import sane
except ImportError:  # the app still works with image files
    sane = None

_lock = threading.Lock()
_initialised = False


@dataclass
class Scanner:
    name: str  # SANE device name, e.g. "genesys:libusb:001:004"
    label: str  # human readable, e.g. "Canon LiDE 400"


class ScanError(Exception):
    pass


def available() -> bool:
    return sane is not None


def _init() -> None:
    global _initialised
    if not _initialised:
        sane.init()
        _initialised = True


def list_scanners() -> list[Scanner]:
    """Find connected scanners. Slow (a few seconds): call it from a thread."""
    if sane is None:
        return []
    with _lock:
        _init()
        devices = sane.get_devices()
    return [Scanner(name, f"{vendor} {model}".strip()) for name, vendor, model, _type in devices]


def _set(device, option: str, value) -> None:
    try:
        setattr(device, option, value)
    except (AttributeError, ValueError, sane._sane.error):
        pass  # not every scanner has every option


def scan(scanner_name: str, dpi: int) -> np.ndarray:
    """Scan the full glass in colour. Returns a BGR image."""
    if sane is None:
        raise ScanError("SANE is not available.")
    with _lock:
        _init()
        try:
            device = sane.open(scanner_name)
        except sane._sane.error as err:
            raise ScanError(f"Could not open the scanner: {err}") from err
        try:
            _set(device, "mode", "Color")
            _set(device, "resolution", dpi)
            # Use the whole scan area.
            for option, index in (("br_x", 1), ("br_y", 1)):
                opt = device.opt.get(option)
                if opt is not None and isinstance(opt.constraint, tuple):
                    _set(device, option, opt.constraint[index])
            data = device.arr_scan()
        except sane._sane.error as err:
            raise ScanError(f"Scanning failed: {err}") from err
        finally:
            device.close()
    return to_bgr(data)


def to_bgr(data: np.ndarray) -> np.ndarray:
    """Convert SANE output (height, width, samples; 8 or 16 bit) to 8-bit BGR."""
    if data.dtype == np.uint16:
        data = (data >> 8).astype(np.uint8)
    if data.ndim == 2:
        data = data[:, :, None]
    if data.shape[2] == 1:
        data = np.repeat(data, 3, axis=2)
    return np.ascontiguousarray(data[:, :, 2::-1])

"""Scanner access through SANE.

Every SANE operation runs in a short-lived helper process
(`python3 -m tcgscanner.scanworker`), the same way `scanimage` works:
initialise SANE, open the device, scan, cancel, close, exit. Some backends
(e.g. pixma) fail with "Error during device I/O" on the next scan when the
library state of an earlier scan lingers in a long-running process. A helper
process also lets the app give up on a scanner that stops responding.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PACKAGE_PARENT = str(Path(__file__).resolve().parent.parent)


@dataclass
class Scanner:
    name: str  # SANE device name, e.g. "pixma:04A91912_50C615"
    label: str  # human readable, e.g. "CANON CanoScan LiDE 400"


class ScanError(Exception):
    pass


def available() -> bool:
    return importlib.util.find_spec("sane") is not None


def _run_worker(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [PACKAGE_PARENT, env.get("PYTHONPATH")]))
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "tcgscanner.scanworker", *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired as err:
        raise ScanError(
            "The scanner did not respond. Unplug it, plug it back in and try again."
        ) from err
    if proc.returncode != 0:
        message = proc.stderr.strip().splitlines()[-1:] or ["unknown error"]
        raise ScanError(_explain(message[0]))
    return proc


def _explain(message: str) -> str:
    if "I/O" in message or "busy" in message.lower():
        return (f"{message}. The scanner may still be busy: wait a moment, or unplug it "
                "and plug it back in, then try again.")
    return message


def list_scanners() -> list[Scanner]:
    """Find connected scanners. Slow (a few seconds): call it from a thread."""
    if not available():
        return []
    proc = _run_worker(["list"], timeout=90)
    return [Scanner(name, label) for name, label in json.loads(proc.stdout or "[]")]


def scan(scanner_name: str, dpi: int) -> np.ndarray:
    """Scan the full glass in colour. Returns a BGR image."""
    if not available():
        raise ScanError("SANE is not available.")
    with tempfile.TemporaryDirectory(prefix="tcgscanner-") as tmp:
        out = Path(tmp) / "scan.npy"
        _run_worker(["scan", scanner_name, str(dpi), str(out)], timeout=120 + dpi * 0.4)
        return np.load(out)


def to_bgr(data: np.ndarray) -> np.ndarray:
    """Convert SANE output (height, width, samples; 8 or 16 bit) to 8-bit BGR."""
    if data.dtype == np.uint16:
        data = (data >> 8).astype(np.uint8)
    if data.ndim == 2:
        data = data[:, :, None]
    if data.shape[2] == 1:
        data = np.repeat(data, 3, axis=2)
    return np.ascontiguousarray(data[:, :, 2::-1])

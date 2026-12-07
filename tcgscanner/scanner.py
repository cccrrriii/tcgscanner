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
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

PACKAGE_PARENT = str(Path(__file__).resolve().parent.parent)
logger = logging.getLogger(__name__)
sane_version = ""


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
    logger.debug("SANE helper: %s", " ".join(args))
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "tcgscanner.scanworker", *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired as err:
        logger.error("SANE helper timed out after %.0f s: %s", timeout, " ".join(args))
        raise ScanError(
            "The scanner did not respond. Unplug it, plug it back in and try again."
        ) from err
    if proc.stderr.strip():
        logger.debug("SANE helper stderr:\n%s", proc.stderr.strip()[-4000:])
    if proc.returncode != 0:
        message = proc.stderr.strip().splitlines()[-1:] or ["unknown error"]
        logger.error("SANE helper failed (%s): %s", proc.returncode, message[0])
        raise ScanError(_explain(message[0]))
    logger.debug("SANE helper finished in %.1f s", time.monotonic() - start)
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
    global sane_version
    proc = _run_worker(["list"], timeout=90)
    data = json.loads(proc.stdout or "{}")
    sane_version = data.get("sane", "")
    scanners = [Scanner(name, label) for name, label in data.get("devices", [])]
    logger.info("SANE %s, scanners: %s", sane_version or "?",
                ", ".join(f"{s.label} ({s.name})" for s in scanners) or "none")
    return scanners


PREVIEW_WIDTH = 900  # pixels across the live preview


@dataclass
class Progress:
    """The scan so far: what the scanner has sent, made small for showing."""

    preview: np.ndarray  # BGR, PREVIEW_WIDTH wide; the lines not scanned yet are black
    done: float  # 0 … 1; 0 while the size of the scan is not known


class _Preview:
    """Builds a small picture from the lines in the helper's raw file."""

    def __init__(self, path: Path, started: dict):
        self.path = path
        self.width = started["width"]
        self.height = started["height"]  # -1 if the scanner does not know
        self.channels = started["channels"]
        self.size = started["depth"] // 8
        self.bytes_per_line = started["bytes_per_line"]
        self.step = max(1, -(-self.width // PREVIEW_WIDTH))
        rows = -(-max(self.height, 1) // self.step)
        self.image = np.zeros((rows, -(-self.width // self.step), 3), np.uint8)
        self.lines = 0  # full-size lines taken in

    def update(self, available: int) -> Progress:
        lines = available // self.bytes_per_line
        first = -(-self.lines // self.step) * self.step  # next line that is kept
        if lines > first:
            with open(self.path, "rb") as raw:
                raw.seek(first * self.bytes_per_line)
                data = raw.read((lines - first) * self.bytes_per_line)
            count = len(data) // self.bytes_per_line
            rows = np.frombuffer(data[:count * self.bytes_per_line], np.uint8)
            rows = rows.reshape(count, self.bytes_per_line)[::self.step]
            rows = rows[:, :self.width * self.channels * self.size]
            if self.size == 2:
                rows = rows.copy().view(np.uint16)
            rows = to_bgr(rows.reshape(len(rows), self.width, self.channels))[:, ::self.step]
            start = first // self.step
            if start + len(rows) > len(self.image):  # height unknown: grow
                grown = np.zeros((start + len(rows), *self.image.shape[1:]), np.uint8)
                grown[:len(self.image)] = self.image
                self.image = grown
            self.image[start:start + len(rows)] = rows
            # Only what was in the file: lines not written yet are read next time.
            lines = min(lines, first + count)
        self.lines = max(self.lines, lines)
        done = min(1.0, self.lines / self.height) if self.height > 0 else 0.0
        return Progress(self.image, done)


def scan(scanner_name: str, dpi: int,
         on_progress: Callable[[Progress], None] | None = None) -> np.ndarray:
    """Scan the full glass in colour. Returns a BGR image. `on_progress` is
    called (in this thread) as the lines come in, if the scanner allows it."""
    if not available():
        raise ScanError("SANE is not available.")
    with tempfile.TemporaryDirectory(prefix="tcgscanner-") as tmp:
        out = Path(tmp) / "scan.npy"
        logger.info("Scanning with %s at %d dpi", scanner_name, dpi)
        _stream_worker(["scan", scanner_name, str(dpi), str(out)], 120 + dpi * 0.4,
                       Path(f"{out}.raw"), on_progress)
        image = np.load(out)
        logger.info("Scan done: %d x %d px", image.shape[1], image.shape[0])
        return image


def _stream_worker(args: list[str], timeout: float, raw: Path,
                   on_progress: Callable[[Progress], None] | None) -> None:
    """Run the helper like `_run_worker`, passing on its progress reports."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [PACKAGE_PARENT, env.get("PYTHONPATH")]))
    logger.debug("SANE helper: %s", " ".join(args))
    start = time.monotonic()
    with tempfile.TemporaryFile(mode="w+") as errors:
        proc = subprocess.Popen([sys.executable, "-m", "tcgscanner.scanworker", *args],
                                stdout=subprocess.PIPE, stderr=errors, text=True, env=env)
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        preview = None
        try:
            for line in proc.stdout:
                try:
                    report = json.loads(line)
                except ValueError:
                    continue
                if "started" in report:
                    logger.info("Scanner sends %s", report["started"])
                    preview = _Preview(raw, report["started"])
                elif "bytes" in report and preview and on_progress:
                    try:
                        on_progress(preview.update(report["bytes"]))
                    except (OSError, ValueError) as err:  # only the preview is lost
                        logger.debug("No preview: %s", err)
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        errors.seek(0)
        stderr = errors.read().strip()
    if stderr:
        logger.debug("SANE helper stderr:\n%s", stderr[-4000:])
    if proc.returncode in (-9, -signal.SIGKILL) and time.monotonic() - start >= timeout - 1:
        logger.error("SANE helper timed out after %.0f s: %s", timeout, " ".join(args))
        raise ScanError("The scanner did not respond. Unplug it, plug it back in and try again.")
    if proc.returncode != 0:
        message = stderr.splitlines()[-1:] or ["unknown error"]
        logger.error("SANE helper failed (%s): %s", proc.returncode, message[0])
        raise ScanError(_explain(message[0]))
    logger.debug("SANE helper finished in %.1f s", time.monotonic() - start)


def to_bgr(data: np.ndarray) -> np.ndarray:
    """Convert SANE output (height, width, samples; 8 or 16 bit) to 8-bit BGR."""
    if data.dtype == np.uint16:
        data = (data >> 8).astype(np.uint8)
    if data.ndim == 2:
        data = data[:, :, None]
    if data.shape[2] == 1:
        data = np.repeat(data, 3, axis=2)
    return np.ascontiguousarray(data[:, :, 2::-1])

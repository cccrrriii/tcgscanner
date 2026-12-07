import os
from pathlib import Path

import numpy as np
import pytest

from tcgscanner import scanner

FAKE = str(Path(__file__).parent / "fakesane")


@pytest.fixture
def fake_sane(monkeypatch, tmp_path):
    log = tmp_path / "sane.log"
    monkeypatch.setenv("PYTHONPATH", FAKE)
    monkeypatch.setenv("FAKESANE_LOG", str(log))
    monkeypatch.setattr(scanner, "available", lambda: True)
    return log


def test_list_scanners(fake_sane):
    assert scanner.list_scanners() == [
        scanner.Scanner("pixma:FAKE", "CANON CanoScan LiDE 400")
    ]
    assert scanner.sane_version == "1.4.0"


def test_repeated_scans_release_the_device(fake_sane):
    for _ in range(3):
        image = scanner.scan("pixma:FAKE", 600)
        assert image.shape == (40, 30, 3)
        assert (image[..., 2] == 200).all()  # BGR
    steps = fake_sane.read_text().split()
    assert steps == ["init", "open", "start", "cancel", "close", "exit"] * 3


def test_scan_error(fake_sane):
    with pytest.raises(scanner.ScanError, match="Invalid argument"):
        scanner.scan("pixma:OTHER", 600)


def test_io_error_message():
    assert "unplug" in scanner._explain("Error during device I/O")


TEST_CONF = """number_of_devices 1
mode Color
depth 8
resolution 75.0
test-picture "Color pattern"
read-limit true
read-limit-size 32768
read-delay true
read-delay-duration 40000
br_x 80.0
br_y 100.0
"""


def _sane_test_backend() -> bool:
    import importlib.util
    import shutil

    return importlib.util.find_spec("sane") is not None and shutil.which("scanimage") \
        and any(Path(d).glob("libsane-test.so*") for d in
                ("/usr/lib/x86_64-linux-gnu/sane", "/usr/lib/sane", "/usr/lib64/sane"))


@pytest.mark.skipif(not _sane_test_backend(), reason="SANE test backend not installed")
def test_scan_shows_the_lines_as_they_come(monkeypatch, tmp_path):
    """With real libsane (its "test" scanner), the scan arrives line by line."""
    (tmp_path / "dll.conf").write_text("test\n")
    (tmp_path / "test.conf").write_text(TEST_CONF)
    monkeypatch.setenv("SANE_CONFIG_DIR", str(tmp_path))
    updates = []
    image = scanner.scan("test:0", 75, lambda p: updates.append((p.done, p.preview.copy())))
    # The whole glass: the test scanner's 200 x 200 mm at 75 dpi.
    assert image.shape == (590, 590, 3) and image.mean() > 20
    assert len(updates) >= 3
    dones = [done for done, _ in updates]
    assert dones == sorted(dones) and 0 < dones[0] < 0.6 and dones[-1] > 0.8
    # The preview shows the image, black below the lines not scanned yet.
    done, preview = updates[len(updates) // 2]
    assert preview.shape == (590, 590, 3)
    filled = int(done * 590) - 1
    assert (preview[:filled] == image[:filled]).all()
    assert not preview[filled + 2:].any()


def test_preview_waits_for_lines_not_in_the_file_yet(tmp_path):
    """The helper reports bytes it has handed on; if the file lags behind, the
    lines missing in it must be read later, not stay black."""
    width, height = 40, 60
    image = np.random.default_rng(0).integers(1, 255, (height, width, 3), np.uint8)
    raw = tmp_path / "scan.npy.raw"
    data = image.tobytes()  # RGB lines as SANE sends them
    raw.write_bytes(data[:len(data) // 3])
    preview = scanner._Preview(raw, {"width": width, "height": height, "channels": 3,
                                     "depth": 8, "bytes_per_line": width * 3})
    preview.update(len(data) // 2)  # more than the file holds
    raw.write_bytes(data)
    result = preview.update(len(data))
    assert result.done == 1.0
    assert (result.preview == image[..., ::-1]).all()

import os
from pathlib import Path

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

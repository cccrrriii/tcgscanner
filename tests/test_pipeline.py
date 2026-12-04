import cv2
import numpy as np

from tcgscanner.pipeline import save_card


def test_save_card_unique_names(tmp_path):
    image = np.zeros((86, 59, 3), np.uint8)
    first = save_card(image, tmp_path / "out", "LOB-DE001_Blauäugiger")
    second = save_card(image, tmp_path / "out", "LOB-DE001_Blauäugiger")
    assert first.name == "LOB-DE001_Blauäugiger.png"
    assert second.name == "LOB-DE001_Blauäugiger_2.png"
    loaded = cv2.imdecode(np.fromfile(second, np.uint8), cv2.IMREAD_COLOR)
    assert loaded.shape == (86, 59, 3)


def test_scanner_output_conversion():
    from tcgscanner.scanner import to_bgr

    rgb = np.zeros((2, 3, 3), np.uint16)
    rgb[..., 0] = 0xFF00  # red
    bgr = to_bgr(rgb)
    assert bgr.dtype == np.uint8 and bgr.shape == (2, 3, 3)
    assert (bgr[..., 2] == 0xFF).all() and (bgr[..., 0] == 0).all()
    assert to_bgr(np.zeros((2, 3, 1), np.uint8)).shape == (2, 3, 3)


def test_keep_recent_scans(tmp_path, monkeypatch):
    import numpy as np

    from tcgscanner import pipeline

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    image = np.zeros((40, 30, 3), np.uint8)
    paths = [pipeline.keep_recent_scan(image, f"scan-{i}") for i in range(5)]
    left = sorted(p.name for p in pipeline.recent_scans_dir().iterdir())
    assert len(left) == pipeline.RECENT_SCANS
    assert paths[-1].name in left and paths[-1].suffix == ".jpg"

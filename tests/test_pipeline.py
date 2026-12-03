import cv2
import numpy as np

from cardslicer.pipeline import save_card


def test_save_card_unique_names(tmp_path):
    image = np.zeros((86, 59, 3), np.uint8)
    first = save_card(image, tmp_path / "out", "LOB-DE001_Blauäugiger")
    second = save_card(image, tmp_path / "out", "LOB-DE001_Blauäugiger")
    assert first.name == "LOB-DE001_Blauäugiger.png"
    assert second.name == "LOB-DE001_Blauäugiger_2.png"
    loaded = cv2.imdecode(np.fromfile(second, np.uint8), cv2.IMREAD_COLOR)
    assert loaded.shape == (86, 59, 3)

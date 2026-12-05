import cv2
import numpy as np

from tcgscanner import ocr


def test_find_text_lines_separates_code_from_text_box():
    img = np.full((220, 700, 3), (120, 60, 160), np.uint8)  # purple frame
    cv2.putText(img, "AMDE-DE036", (380, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (40, 20, 40), 2)
    cv2.rectangle(img, (0, 90), (699, 219), (220, 210, 230), -1)  # effect text box
    cv2.line(img, (0, 90), (699, 90), (30, 30, 30), 3)  # frame border
    for y in (130, 170, 205):
        cv2.putText(img, "Lorem ipsum dolor sit amet", (10, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (20, 20, 20), 2)
    lines = ocr.find_text_lines(img, text_height=24, text="dark")
    assert len(lines) == 4
    x0, y0, x1, y1 = lines[0]
    assert 370 <= x0 <= 385 and x1 >= 540 and y1 <= 70


def test_merge_lines_joins_gaps_on_same_line():
    merged = ocr._merge_lines([(0, 10, 50, 30), (60, 12, 120, 31), (0, 60, 100, 80)], 20)
    assert sorted(merged) == [(0, 10, 120, 31), (0, 60, 100, 80)]


def test_find_text_line_touching_a_dark_edge():
    """Link monsters: the set code touches the dark outline of the Link arrow."""
    from pathlib import Path

    crop = cv2.imread(str(Path(__file__).parent / "data" / "link-code.png"))  # BLCR-DE096
    lines = ocr.find_text_lines(crop, 27.5)
    assert any(abs(y0 - 44) < 6 and abs(y1 - 74) < 6 and abs(x0 - 98) < 10
               for x0, y0, x1, y1 in lines), lines

import cv2
import numpy as np

from tcgscanner import pngmeta
from tcgscanner.games import GAMES, CardInfo
from tcgscanner.pipeline import CardResult, save_card


def test_round_trip(tmp_path):
    image = np.full((86, 59, 4), 200, np.uint8)
    info = CardInfo("Schöne Purrely-Erinnerung", "AMDE-DE022", set_name="Amazing Defenders",
                    rarity="Collector's Rare", language="de",
                    english_name="Purrely Pretty Memory", card_id="123")
    result = CardResult(image=image[:, :, :3], info=info, game=GAMES["yugioh"],
                        first_edition=True)
    path = save_card(image, tmp_path, "card", result.png_info())

    data = path.read_bytes()
    # Still a PNG every program can open, with the alpha channel intact.
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (86, 59, 4)
    stored = pngmeta.card_info(data)
    assert stored["format"] == 1 and stored["game"] == "yugioh"
    assert stored["name"] == "Schöne Purrely-Erinnerung" and stored["first_edition"] is True
    assert "saved" in stored

    opened = CardResult.from_png_info(decoded[:, :, :3], stored)
    assert opened.info.code == "AMDE-DE022" and opened.info.rarity == "Collector's Rare"
    assert opened.first_edition is True and opened.game is GAMES["yugioh"]
    assert opened.filename == GAMES["yugioh"].filename(opened.info)


def test_plain_png_and_garbage():
    ok, data = cv2.imencode(".png", np.zeros((4, 4, 3), np.uint8))
    assert pngmeta.card_info(data.tobytes()) is None
    assert pngmeta.card_info(b"not a png") is None
    assert CardResult.from_png_info(np.zeros((4, 4, 3), np.uint8),
                                    {"game": "magic", "code": "X-1"}) is None


def test_jpeg_for_cardmarket(tmp_path):
    image = np.full((86, 59, 4), (40, 90, 160, 255), np.uint8)
    image[:3, :3, 3] = 0  # a round corner
    info = CardInfo("Kashtira Riseheart", "PHHY-DE006", rarity="Ultra Rare", language="de")
    result = CardResult(image=image[:, :, :3], info=info, game=GAMES["yugioh"])
    path = save_card(image, tmp_path, "card", result.png_info(), "jpg")

    assert path.name == "card.jpg"
    data = path.read_bytes()
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (86, 59, 3)  # no transparency in JPEG …
    assert decoded[0, 0].min() > 230  # … so the corners are white
    assert abs(int(decoded[40, 30, 2]) - 160) < 8
    stored = pngmeta.card_info(data)
    assert stored["code"] == "PHHY-DE006" and stored["rarity"] == "Ultra Rare"
    assert CardResult.from_png_info(decoded, stored).info.name == "Kashtira Riseheart"


def test_plain_jpeg():
    ok, data = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))
    assert pngmeta.card_info(data.tobytes()) is None
    assert pngmeta.card_info(b"\xff\xd8\xff") is None

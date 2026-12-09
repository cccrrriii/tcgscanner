import cv2
import numpy as np

from tcgscanner import pipeline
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


def test_round_corners():
    image = np.full((880, 630, 3), 100, np.uint8)
    rounded = pipeline.round_corners(image, 32.0)
    assert rounded.shape == (880, 630, 4)
    assert (rounded[:, :, :3] == image).all()
    alpha = rounded[:, :, 3]
    for y, x in ((0, 0), (0, 629), (879, 0), (879, 629), (5, 5)):
        assert alpha[y, x] == 0
    for y, x in ((0, 32), (32, 0), (440, 0), (0, 315), (440, 315), (879, 597), (25, 25)):
        assert alpha[y, x] == 255
    # With an inset, the outermost pixels become transparent as well.
    inset = pipeline.round_corners(image, 32.0, inset=2.0)[:, :, 3]
    assert inset[440, 0] == 0 and inset[440, 1] < 255 and inset[440, 3] == 255
    # The arc is smooth: some pixels are partly transparent.
    assert ((alpha[:32, :32] > 0) & (alpha[:32, :32] < 255)).any()
    # Symmetric in all four corners.
    assert (alpha[:40, :40] == alpha[:40, ::-1][:, :40]).all()
    assert (alpha[:40, :40] == alpha[::-1][:40, :40]).all()


def test_card_result_rounded_uses_the_game_radius():
    from tcgscanner.games import GAMES

    image = np.full((2000, 1430, 3), 90, np.uint8)
    result = pipeline.CardResult(image=image, game=GAMES["pokemon"])
    assert result.enhanced(0.0).shape[2] == 3
    rounded = result.enhanced(0.0, rounded=True)
    assert rounded.shape[2] == 4
    radius = 3.2 * 2000 / 88  # about 73 px
    assert rounded[int(radius * 0.25), int(radius * 0.25), 3] == 0
    assert rounded[int(radius), int(radius), 3] == 255
    assert rounded[1000, 0, 3] == 0  # the mixed outer pixel is cut off
    assert result.enhanced(0.0, rounded=True) is rounded  # cached


def test_offline_card_needs_a_name(monkeypatch):
    from tcgscanner.games import GAMES, http
    from tcgscanner.pipeline import identify

    game = GAMES["yugioh"]
    monkeypatch.setattr(game, "read_codes", lambda image: ["AMDE-DE022"])
    monkeypatch.setattr(game, "read_first_edition", lambda image: None)

    def lookup(code):
        raise http.Offline(code)

    monkeypatch.setattr(game, "lookup", lookup)
    result = identify(game, np.zeros((860, 590, 3), np.uint8), 1)
    assert result.info is None and result.code == "AMDE-DE022"
    assert result.message == "Offline mode: enter the name yourself."


def test_cards_not_found_by_code_are_named_with_the_sets_of_the_others(monkeypatch):
    """The cards found by their code tell which set the scan holds: the card
    recognised by its name is looked for there."""
    from tcgscanner.detect import DetectedCard, DetectionResult
    from tcgscanner.games import GAMES, CardInfo

    game = GAMES["yugioh"]
    images = [np.full((860, 590, 3), value, np.uint8) for value in (10, 20)]
    monkeypatch.setattr(pipeline, "find_cards", lambda image, aspect: DetectionResult(
        cards=[DetectedCard(image, np.zeros((4, 2), np.float32)) for image in images]))
    monkeypatch.setattr(game, "read_codes",
                        lambda image: ["AMDE-DE022"] if image[0, 0, 0] == 20 else [])
    monkeypatch.setattr(game, "read_first_edition", lambda image: None)
    monkeypatch.setattr(game, "lookup", lambda code: CardInfo(name="Purrely", code=code))
    asked = []

    def by_name(image, hints):
        asked.append(hints)
        return CardInfo(name="Isolde", code="AMDE-DE052") if image[0, 0, 0] == 10 else None

    monkeypatch.setattr(game, "identify_by_name", by_name)
    order = []
    scan = pipeline.process(np.zeros((10, 10, 3), np.uint8), game,
                            on_card=lambda index, total, result: order.append(index))
    assert order == [2, 1]  # the card found by its code first
    assert asked == [["AMDE-DE022"]]
    first, second = scan.cards
    assert first.info.name == "Isolde" and first.name_only and first.code == "AMDE-DE052"
    assert "recognised by the name" in first.message
    assert second.info.name == "Purrely" and not second.name_only


def _card_at(x, y, width=200, height=290):
    return np.float32([[x, y], [x + width, y], [x + width, y + height], [x, y + height]])


def test_backs_turned_over_in_place():
    fronts = [_card_at(50, 50), _card_at(400, 50), _card_at(50, 500)]
    # Found in another order, a little moved; the third card is missing.
    backs = [_card_at(410, 60), _card_at(45, 40)]
    assert pipeline.match_backs(fronts, backs, 1000) == {1: 0, 0: 1}


def test_backs_of_a_page_turned_over_mirror_left_to_right():
    fronts = [_card_at(50, 50), _card_at(400, 50), _card_at(50, 500)]
    backs = [_card_at(1200 - 400 - 200, 52), _card_at(1200 - 50 - 200, 500)]
    assert pipeline.match_backs(fronts, backs, 1200) == {1: 0, 2: 1}


def test_backs_too_far_away_are_left_out():
    fronts = [_card_at(50, 50)]
    assert pipeline.match_backs(fronts, [_card_at(50, 600)], 1000) == {}
    assert pipeline.match_backs([], [_card_at(50, 50)], 1000) == {}
    assert pipeline.match_backs(fronts, [], 1000) == {}

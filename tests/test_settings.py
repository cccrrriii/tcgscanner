from tcgscanner.settings import _clean_parts


def test_clean_filename_parts():
    assert _clean_parts([["name", True], ["code", False]]) == [
        ["name", True], ["code", False], ["rarity", False]]
    # Broken or missing values fall back to something usable.
    assert _clean_parts("name") == [["code", True], ["name", False], ["rarity", False]]
    assert _clean_parts([["code", False], ["code", True], ["bogus", True]])[0] == ["code", True]


def test_folder_per_game():
    from pathlib import Path

    from tcgscanner.settings import base_folder, game_folder

    assert base_folder("/home/me/Pictures/TCGScanner") == "/home/me/Pictures/TCGScanner"
    # A game's own folder chosen before there were folders per game
    assert base_folder("/home/me/Pictures/TCGScanner/yugioh") == "/home/me/Pictures/TCGScanner"
    assert base_folder("/home/me/Pictures/TCGScanner/Pokemon") == "/home/me/Pictures/TCGScanner"
    assert game_folder("/cards", "pokemon") == Path("/cards/pokemon")


def test_choosing_a_game_creates_no_folder(tmp_path):
    from tcgscanner.settings import game_folder

    game_folder(str(tmp_path), "yugioh")
    assert list(tmp_path.iterdir()) == []

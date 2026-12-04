from tcgscanner.settings import _clean_parts


def test_clean_filename_parts():
    assert _clean_parts([["name", True], ["code", False]]) == [
        ["name", True], ["code", False], ["rarity", False]]
    # Broken or missing values fall back to something usable.
    assert _clean_parts("name") == [["code", True], ["name", False], ["rarity", False]]
    assert _clean_parts([["code", False], ["code", True], ["bogus", True]])[0] == ["code", True]

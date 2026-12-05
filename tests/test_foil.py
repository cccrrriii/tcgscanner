import numpy as np

from tcgscanner import foil
from tcgscanner.games import GAMES
from tcgscanner.games.base import Foil

YUGIOH, POKEMON = GAMES["yugioh"], GAMES["pokemon"]


def card(height=880, width=630):
    image = np.full((height, width, 3), (60, 160, 40), np.uint8)  # green frame
    return image


def test_box_and_outside():
    image = card()
    inside = foil.mask(image, [Foil((0.25, 0.25, 0.75, 0.75))])
    outside = foil.mask(image, [Foil((0.25, 0.25, 0.75, 0.75), outside=True)])
    assert inside[440, 315] == 255 and inside[50, 50] == 0
    assert outside[440, 315] == 0 and outside[50, 50] == 255


def test_letters_only_where_they_differ_from_the_frame():
    image = card(560, 400)  # name box: y 25-57, x 24-328
    image[35:50, 60:68] = 20  # a dark "letter" (silver foil scans dark)
    image[35:50, 150:158] = 235  # a light one
    image[300:315, 60:68] = 20  # dark, but not in the name box
    mask = foil.mask(image, [Foil((0.06, 0.045, 0.82, 0.102), letters=True)])
    assert mask[42, 64] == 255 and mask[42, 154] == 255
    assert mask[42, 100] == 0  # frame between the letters
    assert mask[307, 64] == 0


def test_rounded_corners_and_scaling():
    image = np.dstack([card(1760, 1260), np.full((1760, 1260), 255, np.uint8)])
    image[:40, :40, 3] = 0
    mask = foil.mask(image, [Foil()])
    assert mask.shape == (foil.MASK_HEIGHT, round(1260 * foil.MASK_HEIGHT / 1760))
    assert mask[2, 2] == 0 and mask[300, 200] == 255


def test_no_foil():
    assert foil.mask(card(), []) is None


def test_yugioh_rarities():
    assert YUGIOH.foil("Common") == []
    assert [a.letters for a in YUGIOH.foil("Rare")] == [True]
    assert [a.letters for a in YUGIOH.foil("Super Rare")] == [False]
    assert len(YUGIOH.foil("Ultra Rare")) == 2
    # Foil names are drawn as metal: gold on Ultra Rares, silver on Rares and Secret Rares.
    assert [a.metal for a in YUGIOH.foil("Rare")] == ["silver"]
    assert [a.metal for a in YUGIOH.foil("Ultra Rare")] == ["gold", ""]
    secret = YUGIOH.foil("Quarter Century Secret Rare")
    assert [a.metal for a in secret] == ["silver", ""] and secret[1].sparkle
    assert YUGIOH.foil("Starlight Rare")[0].box == (0.0, 0.0, 1.0, 1.0)


def test_pokemon_rarities_and_variants():
    assert POKEMON.foil("Common") == []
    assert POKEMON.foil("Common", "Reverse Holo")[0].outside
    holo = POKEMON.foil("Rare Holo")[0]
    assert not holo.outside and holo.box != (0.0, 0.0, 1.0, 1.0)
    assert POKEMON.foil("Rare", "Holo") == [holo]
    assert POKEMON.foil("Special illustration rare")[0].sparkle


def test_frame_edges_above_the_name_are_not_letters():
    # A Link monster's frame: its dark top edge reaches into the name box.
    image = card(560, 400)  # name box: y 25-57, x 24-328
    image[25:29, 24:328] = 20  # the frame's edge, at the top of the box
    image[35:52, 60:68] = 235  # a letter
    mask = foil.mask(image, [Foil((0.06, 0.045, 0.82, 0.102), letters=True)])
    assert mask[43, 64] == 255
    assert mask[27, 200] == 0


def test_thin_letters_of_a_large_scan():
    # At 600 dpi a name's strokes are a few pixels wide: found before scaling down.
    image = card(2040, 1400)
    box = (0.06, 0.045, 0.82, 0.102)
    for x in range(200, 1000, 40):
        image[110:180, x:x + 6] = (40, 60, 90)  # dark, thin, a little apart from the frame
    mask = foil.mask(image, [Foil(box, letters=True, metal="gold")])
    scale = foil.MASK_HEIGHT / 2040
    assert mask[round(145 * scale), round(203 * scale)] > 100
    assert mask[round(145 * scale), round(222 * scale)] < 50  # frame between strokes

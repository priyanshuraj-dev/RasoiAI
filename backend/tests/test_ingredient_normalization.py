"""Unit tests for recipe-agnostic ingredient normalization, forms/roles, unknown items, and ambiguity."""

import unicodedata

from app.services.ingredient_normalization import (
    make_ingredient_id,
    normalize_ingredient_key,
    normalize_ingredient_name,
    parse_ingredient_name,
)


def test_generic_text_unicode_punctuation_and_safe_spelling_normalization() -> None:
    # Lowercase, whitespace, punctuation, and safe spelling variants
    assert normalize_ingredient_name("  red   chilli  !! ") == "Red Chili"
    assert normalize_ingredient_name("Red Chili") == "Red Chili"
    assert normalize_ingredient_name("  yoghurt  ") == "Yogurt"
    assert normalize_ingredient_name("yogurt") == "Yogurt"
    assert normalize_ingredient_name("Star–Anise") == "Star Anise"
    assert normalize_ingredient_name("star anise") == "Star Anise"

    # Unicode NFC + zero-width characters normalize identically
    nfd = unicodedata.normalize("NFD", "प्याज़\u200b")
    nfc = unicodedata.normalize("NFC", "प्याज़")
    assert normalize_ingredient_name(nfd) == normalize_ingredient_name(nfc) == "Onion"

    # Plurals match singulars cleanly for unknown ingredients too
    assert normalize_ingredient_name("Avocados") == normalize_ingredient_name("avocado") == "Avocado"
    assert normalize_ingredient_name("Chickpeas") == normalize_ingredient_name("Chickpea") == "Chickpea"


def test_distinct_ingredients_are_never_incorrectly_merged() -> None:
    assert normalize_ingredient_name("Sweet Potato") != normalize_ingredient_name("Potato")
    assert normalize_ingredient_name("Black Salt") != normalize_ingredient_name("Salt")
    assert normalize_ingredient_name("Black Cardamom") != normalize_ingredient_name("Green Cardamom")
    assert normalize_ingredient_name("Coriander Powder") != normalize_ingredient_name("Coriander Leaves")
    assert normalize_ingredient_name("Garlic Powder") != normalize_ingredient_name("Garlic")


def test_unknown_ingredients_accepted_and_preserved_with_unique_ids() -> None:
    kokum = parse_ingredient_name("  Kokum   (dried) ")
    assert kokum.base_name == "Kokum (Dried)" or kokum.base_name == "Kokum"
    assert kokum.original_name == "Kokum   (dried)"

    hindi_unknown_a = parse_ingredient_name("सोया चंक्स")
    hindi_unknown_b = parse_ingredient_name("कोकम")
    assert hindi_unknown_a.base_name == "सोया चंक्स"
    assert hindi_unknown_b.base_name == "कोकम"
    assert make_ingredient_id(hindi_unknown_a.base_name) != make_ingredient_id(hindi_unknown_b.base_name)

    kalonji = normalize_ingredient_key("  Kalonji  ")
    assert kalonji == "kalonji"


def test_preparation_forms_and_roles_preserved_separately_from_identity() -> None:
    grated = parse_ingredient_name("Grated Paneer (for grating)")
    cubes = parse_ingredient_name("Paneer cubes")

    assert grated.base_name == cubes.base_name == "Paneer"
    assert grated.canonical_key == cubes.canonical_key == "paneer"
    assert "grated" in grated.preparation_forms
    assert "for grating" in grated.roles
    assert "cubes" in cubes.preparation_forms

    shallots_chopped = parse_ingredient_name("Finely Chopped Shallots")
    shallots_sliced = parse_ingredient_name("Sliced Shallots")
    assert shallots_chopped.base_name == shallots_sliced.base_name == "Shallot"
    assert shallots_chopped.preparation_forms == ("finely chopped",)
    assert shallots_sliced.preparation_forms == ("sliced",)


def test_ambiguous_identities_stay_separate_and_flagged() -> None:
    # True alternative between distinct ingredients stays ambiguous
    disj = parse_ingredient_name("Paneer or Tofu")
    assert disj.is_ambiguous is True
    assert disj.canonical_key != "paneer"
    assert disj.canonical_key != "tofu"
    assert set(disj.candidate_identities) == {"Paneer", "Tofu"}

    slash_ambig = parse_ingredient_name("Pumpkin Seeds / Sunflower Seeds")
    assert slash_ambig.is_ambiguous is True
    assert slash_ambig.ambiguity_reason is not None

    q_mark = parse_ingredient_name("Spinach?")
    assert q_mark.is_ambiguous is True

    # Equivalent bilingual slash does NOT falsely trigger ambiguity
    bilingual = parse_ingredient_name("Cumin / Jeera")
    assert bilingual.is_ambiguous is False
    assert bilingual.base_name == "Cumin"

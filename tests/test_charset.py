"""Tests for the character tables.

Every codepoint and name below is transcribed by hand from ``docs/SPEC.md`` section 2.
They are deliberately written independently of ``charset.py``: the point of this
file is to catch a typo in the tables, so nothing here may be derived from the
implementation.
"""

from __future__ import annotations

import unicodedata

import pytest

from ghostchars import charset
from ghostchars.charset import Action, CharClass

# --- Class A - bidirectional controls (SPEC section 2, severity: error) ------

CLASS_A_EXPECTED = {
    0x202A: "LEFT-TO-RIGHT EMBEDDING",
    0x202B: "RIGHT-TO-LEFT EMBEDDING",
    0x202C: "POP DIRECTIONAL FORMATTING",
    0x202D: "LEFT-TO-RIGHT OVERRIDE",
    0x202E: "RIGHT-TO-LEFT OVERRIDE",
    0x2066: "LEFT-TO-RIGHT ISOLATE",
    0x2067: "RIGHT-TO-LEFT ISOLATE",
    0x2068: "FIRST STRONG ISOLATE",
    0x2069: "POP DIRECTIONAL ISOLATE",
    0x200E: "LEFT-TO-RIGHT MARK",
    0x200F: "RIGHT-TO-LEFT MARK",
    0x061C: "ARABIC LETTER MARK",
}

# --- Class B - zero-width and invisible (SPEC section 2, severity: warning) --

CLASS_B_SINGLES_EXPECTED = {
    0x200B: "ZERO WIDTH SPACE",
    0xFEFF: "ZERO WIDTH NO-BREAK SPACE",
    0x2060: "WORD JOINER",
    0x180E: "MONGOLIAN VOWEL SEPARATOR",
    0x200C: "ZERO WIDTH NON-JOINER",
    0x200D: "ZERO WIDTH JOINER",
}
VARIATION_SELECTORS = list(range(0xFE00, 0xFE0F + 1))
TAG_CHARACTERS = list(range(0xE0000, 0xE007F + 1))

# --- Class C - non-ASCII whitespace (SPEC section 2, severity: warning) ------

CLASS_C_EXPECTED = {
    0x00A0: "NO-BREAK SPACE",
    0x202F: "NARROW NO-BREAK SPACE",
    0x1680: "OGHAM SPACE MARK",
    0x2000: "EN QUAD",
    0x2001: "EM QUAD",
    0x2002: "EN SPACE",
    0x2003: "EM SPACE",
    0x2004: "THREE-PER-EM SPACE",
    0x2005: "FOUR-PER-EM SPACE",
    0x2006: "SIX-PER-EM SPACE",
    0x2007: "FIGURE SPACE",
    0x2008: "PUNCTUATION SPACE",
    0x2009: "THIN SPACE",
    0x200A: "HAIR SPACE",
    0x205F: "MEDIUM MATHEMATICAL SPACE",
    0x3000: "IDEOGRAPHIC SPACE",
}

CLASS_B_EXPECTED_CODEPOINTS = (
    set(CLASS_B_SINGLES_EXPECTED) | set(VARIATION_SELECTORS) | set(TAG_CHARACTERS)
)


# --- Membership --------------------------------------------------------------


def test_class_a_membership_is_exact():
    assert frozenset(CLASS_A_EXPECTED) == charset.CLASS_A


def test_class_b_membership_is_exact():
    assert frozenset(CLASS_B_EXPECTED_CODEPOINTS) == charset.CLASS_B


def test_class_c_membership_is_exact():
    assert frozenset(CLASS_C_EXPECTED) == charset.CLASS_C


def test_class_sizes():
    assert len(charset.CLASS_A) == 12
    assert len(charset.CLASS_B) == 150
    assert len(charset.CLASS_C) == 16


def test_classes_are_pairwise_disjoint():
    assert not charset.CLASS_A & charset.CLASS_B
    assert not charset.CLASS_A & charset.CLASS_C
    assert not charset.CLASS_B & charset.CLASS_C


def test_charset_is_exactly_the_union_of_the_three_classes():
    assert set(charset.CHARSET) == (charset.CLASS_A | charset.CLASS_B | charset.CLASS_C)
    assert len(charset.CHARSET) == 12 + 150 + 16


# --- Range expansion ---------------------------------------------------------


def test_variation_selector_range_expands_to_16():
    selectors = charset.CLASS_B & frozenset(range(0xFE00, 0xFE0F + 1))
    assert len(selectors) == 16
    assert min(selectors) == 0xFE00
    assert max(selectors) == 0xFE0F


def test_tag_character_range_expands_to_128():
    tags = charset.CLASS_B & frozenset(range(0xE0000, 0xE007F + 1))
    assert len(tags) == 128
    assert min(tags) == 0xE0000
    assert max(tags) == 0xE007F


def test_general_punctuation_space_range_expands_to_11():
    spaces = charset.CLASS_C & frozenset(range(0x2000, 0x200A + 1))
    assert len(spaces) == 11
    assert min(spaces) == 0x2000
    assert max(spaces) == 0x200A


# --- Lookup: class, name, default action -------------------------------------


@pytest.mark.parametrize(("codepoint", "name"), sorted(CLASS_A_EXPECTED.items()))
def test_class_a_entries(codepoint: int, name: str):
    info = charset.lookup(codepoint)
    assert info is not None
    assert info.codepoint == codepoint
    assert info.name == name
    assert info.char_class is CharClass.A
    # SPEC section 2: always reported as error, never auto-fixed by default.
    assert info.action is Action.REPORT
    assert info.severity == "error"
    assert info.fix_flag == "--fix-bidi"


@pytest.mark.parametrize(
    ("codepoint", "name"), sorted(CLASS_B_SINGLES_EXPECTED.items())
)
def test_class_b_named_entries(codepoint: int, name: str):
    info = charset.lookup(codepoint)
    assert info is not None
    assert info.codepoint == codepoint
    assert info.name == name
    assert info.char_class is CharClass.B
    assert info.severity == "warning"


@pytest.mark.parametrize("codepoint", [0x200B, 0x2060, 0x180E])
def test_class_b_plain_removals(codepoint: int):
    info = charset.lookup(codepoint)
    assert info.action is Action.REMOVE
    assert info.exempt_at_offset_zero is False
    assert info.fix_flag is None


def test_feff_carries_the_offset_rule_as_data():
    info = charset.lookup(0xFEFF)
    assert info.action is Action.REMOVE
    # SPEC section 2: remove - except at byte offset 0, a legitimate BOM.
    assert info.exempt_at_offset_zero is True
    assert all(
        charset.lookup(cp).exempt_at_offset_zero is False
        for cp in charset.CHARSET
        if cp != 0xFEFF
    )


@pytest.mark.parametrize("codepoint", [0x200C, 0x200D])
def test_joiners_are_report_only(codepoint: int):
    info = charset.lookup(codepoint)
    assert info.action is Action.REPORT
    assert info.fix_flag == "--fix-joiners"


@pytest.mark.parametrize("codepoint", VARIATION_SELECTORS)
def test_variation_selectors_are_report_only(codepoint: int):
    info = charset.lookup(codepoint)
    assert info is not None
    assert info.char_class is CharClass.B
    assert info.action is Action.REPORT
    assert info.severity == "warning"
    assert info.fix_flag is None
    index = codepoint - 0xFE00 + 1
    assert info.name == f"VARIATION SELECTOR-{index}"


# U+E0000 and U+E0002-U+E001F are unassigned: 31 codepoints with no Unicode
# name. Transcribed from the block chart, not read back from charset.py.
UNASSIGNED_TAG_CHARACTERS = [0xE0000, *range(0xE0002, 0xE001F + 1)]

# Spot checks on the assigned tag names, hand-transcribed from the block chart.
NAMED_TAG_CHARACTERS = {
    0xE0001: "LANGUAGE TAG",
    0xE0020: "TAG SPACE",
    0xE0041: "TAG LATIN CAPITAL LETTER A",
    0xE0061: "TAG LATIN SMALL LETTER A",
    0xE007E: "TAG TILDE",
    0xE007F: "CANCEL TAG",
}


@pytest.mark.parametrize("codepoint", TAG_CHARACTERS)
def test_tag_characters_are_removed(codepoint: int):
    info = charset.lookup(codepoint)
    assert info is not None
    assert info.char_class is CharClass.B
    assert info.action is Action.REMOVE
    assert info.severity == "warning"
    assert info.fix_flag is None


@pytest.mark.parametrize(("codepoint", "name"), sorted(NAMED_TAG_CHARACTERS.items()))
def test_assigned_tag_characters_use_their_real_unicode_name(codepoint: int, name: str):
    assert charset.lookup(codepoint).name == name


@pytest.mark.parametrize("codepoint", UNASSIGNED_TAG_CHARACTERS)
def test_unassigned_tag_characters_fall_back_to_a_marked_name(codepoint: int):
    assert unicodedata.name(chr(codepoint), None) is None, "expected unassigned"
    assert charset.lookup(codepoint).name == "TAG CHARACTER (unassigned)"


def test_exactly_31_tag_characters_are_unassigned():
    fallbacks = [
        cp
        for cp in TAG_CHARACTERS
        if charset.lookup(cp).name == "TAG CHARACTER (unassigned)"
    ]
    assert fallbacks == UNASSIGNED_TAG_CHARACTERS
    assert len(fallbacks) == 31


def test_no_tag_character_keeps_the_old_uniform_name():
    """Regression guard: the whole block used to be named "TAG CHARACTER"."""
    stale = [cp for cp in TAG_CHARACTERS if charset.lookup(cp).name == "TAG CHARACTER"]
    assert stale == []


@pytest.mark.parametrize(("codepoint", "name"), sorted(CLASS_C_EXPECTED.items()))
def test_class_c_entries(codepoint: int, name: str):
    info = charset.lookup(codepoint)
    assert info is not None
    assert info.codepoint == codepoint
    assert info.name == name
    assert info.char_class is CharClass.C
    assert info.severity == "warning"
    # SPEC section 2: Class C is replaced by U+0020.
    assert info.action is Action.REPLACE
    assert info.replacement == " "
    assert info.fix_flag is None


def test_only_class_c_has_a_replacement():
    for codepoint, info in charset.CHARSET.items():
        if info.char_class is CharClass.C:
            assert info.replacement == " ", hex(codepoint)
        else:
            assert info.replacement is None, hex(codepoint)


# --- Names cross-checked against the Unicode database ------------------------


@pytest.mark.parametrize(
    "codepoint",
    sorted(
        set(CLASS_A_EXPECTED) | set(CLASS_B_SINGLES_EXPECTED) | set(CLASS_C_EXPECTED)
    ),
)
def test_individually_named_codepoints_match_the_unicode_database(codepoint: int):
    """Independent check that the hand-transcribed names are the real ones."""
    assert charset.lookup(codepoint).name == unicodedata.name(chr(codepoint))


def test_every_assigned_codepoint_uses_its_unicode_name():
    """SPEC section 2, range naming: no entry invents a name for a real character.

    Covers the range-expanded entries - variation selectors and tag characters -
    that the parametrized check above does not enumerate.
    """
    for codepoint, info in charset.CHARSET.items():
        real = unicodedata.name(chr(codepoint), None)
        if real is not None:
            assert info.name == real, hex(codepoint)


# --- Regression guard: ordinary ASCII whitespace is in no class --------------


@pytest.mark.parametrize("codepoint", [0x0020, 0x0009, 0x000A, 0x000D])
def test_ascii_whitespace_is_never_flagged(codepoint: int):
    assert codepoint not in charset.CLASS_A
    assert codepoint not in charset.CLASS_B
    assert codepoint not in charset.CLASS_C
    assert codepoint not in charset.CHARSET
    assert charset.lookup(codepoint) is None


def test_lookup_returns_none_for_ordinary_characters():
    for codepoint in (ord("a"), ord("0"), 0x00E9, 0x4E2D, 0x1F600):
        assert charset.lookup(codepoint) is None


# --- Immutability ------------------------------------------------------------


def test_tables_are_immutable():
    assert isinstance(charset.CLASS_A, frozenset)
    assert isinstance(charset.CLASS_B, frozenset)
    assert isinstance(charset.CLASS_C, frozenset)
    with pytest.raises(TypeError):
        charset.CHARSET[0x0041] = charset.lookup(0x200B)  # type: ignore[index]
    with pytest.raises(AttributeError):
        charset.lookup(0x200B).name = "nope"  # type: ignore[misc]

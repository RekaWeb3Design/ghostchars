"""The character tables.

Single source of truth for every codepoint ``ghostchars`` knows about, per
``docs/SPEC.md`` section 2. No codepoint literal from these tables may be
repeated anywhere else in the package.

Everything exported here is immutable: the class sets are ``frozenset``, the
lookup table is a read-only mapping, and each entry is a frozen dataclass.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

__all__ = [
    "CHARSET",
    "CLASS_A",
    "CLASS_B",
    "CLASS_C",
    "ERROR",
    "NOTICE",
    "VARIATION_SELECTORS",
    "WARNING",
    "Action",
    "CharClass",
    "CharInfo",
    "lookup",
]

#: The three severities (SPEC section 5). Only `error` and `warning` affect the
#: exit code; `notice` is printed and otherwise ignored. No entry in the tables
#: below is a notice: a notice is always a decision about context, which this
#: module cannot see, so `scanner.py` is the only thing that produces one.
ERROR = "error"
WARNING = "warning"
NOTICE = "notice"


class CharClass(Enum):
    """The three character classes of SPEC section 2."""

    A = "A"  # bidirectional controls
    B = "B"  # zero-width and invisible
    C = "C"  # non-ASCII whitespace


class Action(Enum):
    """What ``fix`` does with a character by default."""

    REPORT = "report"  # never rewritten unless the entry's fix_flag is passed
    REMOVE = "remove"  # deleted
    REPLACE = "replace"  # rewritten as CharInfo.replacement


#: Severity per class (SPEC section 2).
SEVERITY: Mapping[CharClass, str] = MappingProxyType(
    {CharClass.A: ERROR, CharClass.B: WARNING, CharClass.C: WARNING}
)


@dataclass(frozen=True, slots=True)
class CharInfo:
    """One row of the SPEC section 2 tables."""

    codepoint: int
    name: str
    char_class: CharClass
    action: Action
    #: Text substituted when ``action`` is ``REPLACE``; ``None`` otherwise.
    replacement: str | None = None
    #: CLI flag that opts into fixing a ``REPORT`` entry; ``None`` if there is
    #: no way to fix it.
    fix_flag: str | None = None
    #: U+FEFF at byte offset 0 is a legitimate BOM and must be left alone. The
    #: rule lives here as data so no module has to special-case a codepoint.
    exempt_at_offset_zero: bool = False

    @property
    def severity(self) -> str:
        return SEVERITY[self.char_class]

    @property
    def escape(self) -> str:
        """The ``U+XXXX`` form, for output that must never emit the raw char."""
        return f"U+{self.codepoint:04X}"


_SPACE = " "

# --- Class A: bidirectional controls -----------------------------------------
# Always error, never auto-fixed by default; removal requires --fix-bidi.

_CLASS_A_NAMES: dict[int, str] = {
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

# --- Class B: zero-width and invisible ---------------------------------------

_CLASS_B_ENTRIES: tuple[CharInfo, ...] = (
    CharInfo(0x200B, "ZERO WIDTH SPACE", CharClass.B, Action.REMOVE),
    CharInfo(
        0xFEFF,
        "ZERO WIDTH NO-BREAK SPACE",
        CharClass.B,
        Action.REMOVE,
        exempt_at_offset_zero=True,
    ),
    CharInfo(0x2060, "WORD JOINER", CharClass.B, Action.REMOVE),
    CharInfo(0x180E, "MONGOLIAN VOWEL SEPARATOR", CharClass.B, Action.REMOVE),
    # ZWNJ and ZWJ are load-bearing in real text: report only, --fix-joiners
    # opts into removal.
    CharInfo(
        0x200C,
        "ZERO WIDTH NON-JOINER",
        CharClass.B,
        Action.REPORT,
        fix_flag="--fix-joiners",
    ),
    CharInfo(
        0x200D,
        "ZERO WIDTH JOINER",
        CharClass.B,
        Action.REPORT,
        fix_flag="--fix-joiners",
    ),
)

#: U+FE00-U+FE0F, VARIATION SELECTORS. Report only, with no fix flag.
#:
#: Whether a selector is a problem depends entirely on what precedes it, and
#: this module never looks at a character's neighbours. The severity rule of
#: SPEC section 2 lives in `scanner.py`; all that is exported here is which
#: codepoints it applies to.
_VARIATION_SELECTORS = range(0xFE00, 0xFE0F + 1)

#: U+E0000-U+E007F, TAG CHARACTERS. No legitimate use in source code; the
#: primary vector for invisible instruction smuggling. Safe to remove.
_TAG_CHARACTERS = range(0xE0000, 0xE007F + 1)

#: Name for the 31 tag codepoints the Unicode database does not name: U+E0000
#: and U+E0002-U+E001F are unassigned. Every other entry in the tables carries
#: the character's own Unicode name (SPEC section 2, range naming).
_UNASSIGNED_TAG_NAME = "TAG CHARACTER (unassigned)"


def _unicode_name(codepoint: int, default: str | None = None) -> str:
    """The character's Unicode name, or ``default`` if it has none.

    Ranges are expanded entry by entry and each entry is named for itself, so a
    report says ``TAG LATIN CAPITAL LETTER A`` rather than the name of the block
    it came from. Only unassigned codepoints need a ``default``.
    """
    name = unicodedata.name(chr(codepoint), "")
    if name:
        return name
    if default is None:
        raise ValueError(f"U+{codepoint:04X} has no Unicode name")
    return default


# --- Class C: non-ASCII whitespace -------------------------------------------
# All replaced by U+0020.

_CLASS_C_NAMES: dict[int, str] = {
    0x00A0: "NO-BREAK SPACE",
    0x202F: "NARROW NO-BREAK SPACE",
    0x1680: "OGHAM SPACE MARK",
    # U+2000-U+200A, EN QUAD ... HAIR SPACE.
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


def _build() -> dict[int, CharInfo]:
    table: dict[int, CharInfo] = {}

    for codepoint, name in _CLASS_A_NAMES.items():
        table[codepoint] = CharInfo(
            codepoint, name, CharClass.A, Action.REPORT, fix_flag="--fix-bidi"
        )

    for entry in _CLASS_B_ENTRIES:
        table[entry.codepoint] = entry

    for codepoint in _VARIATION_SELECTORS:
        # All 16 are assigned: VARIATION SELECTOR-1 through -16.
        table[codepoint] = CharInfo(
            codepoint, _unicode_name(codepoint), CharClass.B, Action.REPORT
        )

    for codepoint in _TAG_CHARACTERS:
        table[codepoint] = CharInfo(
            codepoint,
            _unicode_name(codepoint, _UNASSIGNED_TAG_NAME),
            CharClass.B,
            Action.REMOVE,
        )

    for codepoint, name in _CLASS_C_NAMES.items():
        table[codepoint] = CharInfo(
            codepoint, name, CharClass.C, Action.REPLACE, replacement=_SPACE
        )

    return table


#: Every known codepoint, mapped to its table row.
CHARSET: Mapping[int, CharInfo] = MappingProxyType(_build())

#: The variation selector block, as data. `scanner.py` needs to recognise these
#: to apply the context rule, and no module may repeat the codepoints.
VARIATION_SELECTORS: frozenset[int] = frozenset(_VARIATION_SELECTORS)

CLASS_A: frozenset[int] = frozenset(
    cp for cp, info in CHARSET.items() if info.char_class is CharClass.A
)
CLASS_B: frozenset[int] = frozenset(
    cp for cp, info in CHARSET.items() if info.char_class is CharClass.B
)
CLASS_C: frozenset[int] = frozenset(
    cp for cp, info in CHARSET.items() if info.char_class is CharClass.C
)


def lookup(codepoint: int) -> CharInfo | None:
    """Return the table row for ``codepoint``, or ``None`` if it is not known."""
    return CHARSET.get(codepoint)

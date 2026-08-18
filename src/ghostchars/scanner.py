"""Detection (SPEC sections 2 and 8).

Turns decoded text into findings. Positions are 1-indexed and columns are
counted in Unicode codepoints - not bytes, not UTF-16 units.

This is also the only module that looks at a character's *neighbours*.
`charset.py` is context-free data: it says what class a codepoint is in and what
`fix` would do to it. Whether a particular occurrence matters can depend on what
sits next to it, and deciding that is this module's job.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import charset
from .charset import CharInfo
from .walker import TextFile, WalkResult

__all__ = ["Finding", "scan", "scan_file", "scan_text"]

#: Consecutive variation selectors at or above this length are an error however
#: they are positioned (SPEC section 2, Class B). Two selectors can still be
#: real typography - a base character with a selector, then a joined sequence.
#: Three in a row select nothing: it is a payload, not a presentation form.
_SMUGGLING_RUN = 3


@dataclass(frozen=True, slots=True)
class Finding:
    """One offending character, located."""

    path: Path
    line: int
    column: int
    char: CharInfo
    #: The severity of *this occurrence*. Usually `char.severity` straight from
    #: the tables, but a variation selector's severity depends on what precedes
    #: it, so the two can differ. Everything downstream - the summary counts,
    #: the exit code - reads this one, never `char.severity`.
    severity: str
    #: The whole line the character sits on, without its line terminator, raw.
    #: Rendering it safely (SPEC section 8: never emit the character itself) is
    #: the reporter's job.
    line_text: str
    #: Why `fix` left this one alone, when that is not obvious - SPEC section 8
    #: prints it after the character's name. Empty for everything `scan`
    #: produces: only `fixer.py` has anything to say here.
    note: str = ""


def scan_text(text: str, *, path: Path) -> Iterator[Finding]:
    """Yield findings in ``text``, in reading order."""
    table = charset.CHARSET
    offset = 0  # codepoint index, within the whole text, of the current line
    for line_number, line in enumerate(text.split("\n"), start=1):
        # A CR belonging to a CRLF terminator is part of the line ending, not of
        # the line: it is never a finding and never shown.
        display = line[:-1] if line.endswith("\r") else line
        for column, character in enumerate(line, start=1):
            info = table.get(ord(character))
            if info is None:
                continue
            # The one offset-dependent rule in the tables: U+FEFF at offset 0 is
            # a legitimate BOM. The condition lives in charset.py; all this does
            # is ask whether this is the first character of the file. In UTF-8
            # the first codepoint is byte offset 0.
            if info.exempt_at_offset_zero and offset + column - 1 == 0:
                continue
            yield Finding(
                path,
                line_number,
                column,
                info,
                _severity(line, column - 1, info),
                display,
            )
        offset += len(line) + 1  # the split consumed one "\n"


def _severity(line: str, index: int, info: CharInfo) -> str:
    """The severity of the character at ``index`` in ``line``.

    Only variation selectors are context-sensitive. Everything else takes the
    severity of its class, straight from the tables.
    """
    if info.codepoint in charset.VARIATION_SELECTORS:
        return _selector_severity(line, index)
    return info.severity


def _selector_severity(line: str, index: int) -> str:
    """SPEC section 2, Class B: a variation selector judged by its neighbours.

    - Three or more in a row are an error whatever precedes them. Checked first:
      the run outranks the other two rules.
    - Otherwise, a selector after a non-ASCII character is selecting a
      presentation form for that character - what selectors are for. A notice.
    - Otherwise it is at the start of a line or after plain ASCII, where there
      is nothing to select a form of. A warning.
    """
    if _run_length(line, index) >= _SMUGGLING_RUN:
        return charset.ERROR
    if index > 0 and not line[index - 1].isascii():
        return charset.NOTICE
    return charset.WARNING


def _run_length(line: str, index: int) -> int:
    """Length of the unbroken block of variation selectors containing ``index``.

    Runs never cross a line break: ``line`` is already one line.
    """
    selectors = charset.VARIATION_SELECTORS
    start = index
    while start > 0 and ord(line[start - 1]) in selectors:
        start -= 1
    end = index + 1
    while end < len(line) and ord(line[end]) in selectors:
        end += 1
    return end - start


def scan_file(result: WalkResult) -> Iterator[Finding]:
    """Yield findings for one walker result. Skipped files yield nothing."""
    if isinstance(result, TextFile):
        yield from scan_text(result.text, path=result.path)


def scan(results: Iterable[WalkResult]) -> Iterator[Finding]:
    """Yield findings for a stream of walker results."""
    for result in results:
        yield from scan_file(result)

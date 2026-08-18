"""Rewriting (SPEC sections 3 and 10).

Given a file's text and the findings in it, produce the corrected text and the
list of findings that were deliberately left alone. Nothing here decides *what*
a character is - that is `charset.py` - and nothing here looks for characters -
that is `scanner.py`. This module answers one question per finding: rewrite it,
or hand it back to a human?

The answers, in the order they are asked:

1. **U+FEFF at byte offset 0 is a BOM and is never touched.** The scanner
   already declines to report it; the guarantee is restated here, where the
   writing happens, and read from `charset.py` rather than spelled out again.
2. **A notice is never fixed.** A notice is by definition a finding the tool has
   judged legitimate, and rewriting one would be acting against its own verdict.
3. **Class B remove-actions and Class C replacements are applied.** These are
   the defaults of SPEC section 2.
4. **Everything else needs a flag.** Class A wants `--fix-bidi`, the joiners
   want `--fix-joiners`, and variation selectors have no flag at all: they are
   reported and never rewritten.
5. **Class C is held back inside string literals and in prose files**, per SPEC
   section 3, unless `--fix-in-strings` overrides the first of those.

SPEC section 10 is the other half of this module, and it is all in `write`:
line endings, trailing newline, BOM, and permissions survive untouched, the
write is atomic, and a second run changes nothing.
"""

from __future__ import annotations

import difflib
import os
import stat
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from . import charset, reporter
from .charset import Action
from .scanner import Finding
from .walker import TextFile

__all__ = [
    "PROSE_SUFFIXES",
    "FixResult",
    "Options",
    "diff",
    "fix_file",
    "fix_text",
    "looks_like_string",
    "write",
]

#: Suffixes where Class C is report-only whatever the flags say (SPEC section
#: 3). A non-breaking space in Markdown, plain text or a locale catalogue is
#: typography somebody typed on purpose, not a parser hazard.
PROSE_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".po", ".pot"})

#: Why a Class C finding was reported rather than fixed. Printed after the
#: character's name in the listing, as in SPEC section 8.
_NOTE_IN_STRING = "in string literal - not fixed"
_NOTE_PROSE = "prose file - not fixed"

_REMOVED = ""


@dataclass(frozen=True, slots=True)
class Options:
    """The three `fix` flags of SPEC section 4 that change what is rewritten."""

    fix_bidi: bool = False
    fix_joiners: bool = False
    fix_in_strings: bool = False

    def enables(self, fix_flag: str | None) -> bool:
        """Whether the flag a `REPORT` entry names was passed.

        `charset.py` records the flag as the string a user would type; this is
        the one place that maps that string back to a setting, so no codepoint
        or class has to be named here.
        """
        return bool(fix_flag) and self._by_flag.get(fix_flag, False)

    @property
    def _by_flag(self) -> Mapping[str, bool]:
        return MappingProxyType(
            {
                "--fix-bidi": self.fix_bidi,
                "--fix-joiners": self.fix_joiners,
            }
        )


@dataclass(frozen=True, slots=True)
class FixResult:
    """One file's corrected text, and the account of what happened to it."""

    path: Path
    original: str
    text: str
    #: Findings whose characters were rewritten. Gone from the text.
    applied: tuple[Finding, ...] = ()
    #: Findings deliberately left in place, each carrying its `note` if there
    #: is something to say about why. These are what `fix` reports.
    remaining: tuple[Finding, ...] = ()

    @property
    def changed(self) -> bool:
        return self.text != self.original


def fix_text(
    text: str,
    findings: Iterable[Finding],
    *,
    path: Path,
    options: Options,
) -> FixResult:
    """Apply ``options`` to ``findings`` and return the corrected ``text``.

    ``findings`` must be the scan of this exact ``text``: positions are taken at
    face value.
    """
    prose = path.suffix.lower() in PROSE_SUFFIXES
    lines = text.split("\n")
    edits: dict[int, dict[int, str]] = {}
    applied: list[Finding] = []
    remaining: list[Finding] = []

    for finding in findings:
        line = lines[finding.line - 1] if finding.line <= len(lines) else ""
        replacement, note = _decide(finding, line, prose=prose, options=options)
        if replacement is None:
            remaining.append(replace(finding, note=note) if note else finding)
            continue
        edits.setdefault(finding.line, {})[finding.column - 1] = replacement
        applied.append(finding)

    return FixResult(
        path=path,
        original=text,
        text=_rewrite(lines, edits) if edits else text,
        applied=tuple(applied),
        remaining=tuple(remaining),
    )


def fix_file(
    text_file: TextFile, findings: Iterable[Finding], *, options: Options
) -> FixResult:
    """``fix_text`` for a walker result."""
    return fix_text(text_file.text, findings, path=text_file.path, options=options)


def _rewrite(lines: list[str], edits: Mapping[int, Mapping[int, str]]) -> str:
    """``lines`` with the edits applied, rejoined exactly as it was split.

    Splitting on ``"\\n"`` and joining on ``"\\n"`` is what keeps SPEC section 10
    honest: a CR belonging to a CRLF stays inside its line and is never looked
    at, the final element of the split carries the trailing-newline state, and a
    file that ends without one still ends without one.
    """
    rebuilt = list(lines)
    for number, columns in edits.items():
        line = rebuilt[number - 1]
        rebuilt[number - 1] = "".join(
            columns.get(index, character) for index, character in enumerate(line)
        )
    return "\n".join(rebuilt)


def _decide(
    finding: Finding, line: str, *, prose: bool, options: Options
) -> tuple[str | None, str]:
    """What to write in place of ``finding``, or ``None`` to leave it alone.

    The second element is the note explaining a ``None`` that a user would
    otherwise find surprising; it is empty when the reason is a flag they know
    they did not pass.
    """
    info = finding.char

    # SPEC section 10: the leading BOM is not ours to remove. `charset.py` says
    # which codepoint this applies to; all that is checked here is the offset.
    if info.exempt_at_offset_zero and finding.line == 1 and finding.column == 1:
        return None, ""

    # SPEC section 5: a notice is a finding the tool has decided is legitimate.
    if finding.severity == charset.NOTICE:
        return None, ""

    if info.action is Action.REMOVE:
        return _REMOVED, ""

    if info.action is Action.REPLACE:
        if prose:
            return None, _NOTE_PROSE
        if not options.fix_in_strings and looks_like_string(line, finding.column - 1):
            return None, _NOTE_IN_STRING
        return info.replacement, ""

    # Action.REPORT: rewritten only when the flag the table names was passed.
    return (_REMOVED, "") if options.enables(info.fix_flag) else (None, "")


# --- The string-literal heuristic (SPEC section 3) ---------------------------


def looks_like_string(line: str, index: int) -> bool:
    """Whether ``index`` in ``line`` looks like it sits inside a quoted string.

    Deliberately crude, exactly as SPEC section 3 requires: an odd number of
    unescaped ``"`` or unescaped ``'`` earlier on the line. It has false
    positives - an apostrophe in a comment opens a string as far as this is
    concerned - and that is the point. The cost of a false positive is a fix
    that does not happen and is reported instead; the cost of a false negative
    is a silently changed string literal. Only one of those is acceptable.
    """
    counts = {'"': 0, "'": 0}
    escaped = False
    for character in line[:index]:
        if escaped:
            escaped = False
            continue
        if character == "\\":
            escaped = True
        elif character in counts:
            counts[character] += 1
    return any(count % 2 for count in counts.values())


# --- Writing (SPEC section 10) -----------------------------------------------


def write(result: FixResult) -> bool:
    """Write ``result`` back to its file. Returns whether anything was written.

    Atomic: the new text goes to a temp file in the same directory - the same
    directory so that the final step is a rename within one filesystem and not a
    copy - which is given the original's permissions and then moved over it with
    ``os.replace``. A reader of the path sees either the whole old file or the
    whole new one, and a failure anywhere leaves the original untouched.

    A file with nothing to change is not written at all: `fix` must not touch
    the mtime of every file in a repository to report that it found nothing.
    """
    if not result.changed:
        return False
    _write_atomic(result.path, result.text.encode("utf-8"))
    return True


def _write_atomic(path: Path, data: bytes) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    handle, name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        _replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _replace(temporary: Path, path: Path) -> None:
    try:
        os.replace(temporary, path)
    except PermissionError:
        # Windows refuses to replace a read-only destination. Clearing the bit
        # loses nothing: the mode that survives is the one already copied onto
        # the temp file, which is the original's.
        os.chmod(path, stat.S_IMODE(path.stat().st_mode) | stat.S_IWRITE)
        os.replace(temporary, path)


# --- Diff --------------------------------------------------------------------


def diff(result: FixResult) -> str:
    """A unified diff of ``result``, or ``""`` if nothing changed.

    Escaped like every other output (SPEC section 8): a patch that contains a
    raw bidirectional control would misrender the very change it is showing.
    That makes it a diff to read, not one to pipe into `patch`.
    """
    if not result.changed:
        return ""
    name = result.path.as_posix()
    body = "".join(
        difflib.unified_diff(
            _diff_lines(result.original),
            _diff_lines(result.text),
            fromfile=f"a/{name}",
            tofile=f"b/{name}",
        )
    )
    return body if body.endswith("\n") else body + "\n"


def _diff_lines(text: str) -> list[str]:
    """``text`` as escaped display lines, one terminator each.

    Split the way the scanner splits, so the line numbers in a diff and the line
    numbers in the listing mean the same thing. A CR that terminates a line is
    part of the line ending and is not shown, exactly as in the listing.
    """
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [
        reporter.escape(line[:-1] if line.endswith("\r") else line) + "\n"
        for line in lines
    ]

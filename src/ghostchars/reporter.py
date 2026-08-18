"""Output rendering (SPEC section 8).

Two formats over the same report: a human-readable one for terminals and a
stable JSON object for machines.

The rule this module exists to enforce: **an offending character is never
emitted raw.** Printing a zero-width space to a terminal tells the reader
nothing, and a bidirectional control can reorder the very line that is meant to
expose it. Everything that comes out of a scanned file - context lines, paths,
skip details - goes through `escape` first.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from . import charset
from .scanner import Finding
from .walker import SkippedFile

__all__ = ["JSON_VERSION", "Report", "escape", "render_human", "render_json"]

#: Schema version of the JSON output. Bumped only for a breaking change.
JSON_VERSION = 1

#: Column widths of the human-readable listing. "warning" is the longest
#: severity name; the codepoint column is sized per file, since only tag characters
#: need more than six characters.
_SEVERITY_WIDTH = 7
_INDENT = 2
_GAP = 2


def escape(text: str) -> str:
    """Return ``text`` with everything unprintable rendered as ``<U+XXXX>``.

    Covers every codepoint in the tables plus any other non-printable character
    - notably U+001B, which would otherwise let a scanned file paint the
    terminal. A tab is left alone: it is neither invisible nor deceptive, and
    escaping it would turn every indented line into noise.
    """
    return "".join(_render_character(character) for character in text)


def _render_character(character: str) -> str:
    if character == "\t":
        return character
    if character.isprintable() and ord(character) not in charset.CHARSET:
        return character
    return f"<U+{ord(character):04X}>"


@dataclass(frozen=True, slots=True)
class Report:
    """Everything one run found. Rendering is a pure function of this."""

    findings: tuple[Finding, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()
    #: Files actually read and scanned. Skipped files are not counted.
    files_scanned: int = 0

    @property
    def has_findings(self) -> bool:
        """Whether anything was found at all, notices included."""
        return bool(self.findings)

    @property
    def has_actionable_findings(self) -> bool:
        """Whether anything was found that should fail a build.

        SPEC section 5: notices are printed and never change the exit code, so a
        report holding nothing but notices is not actionable.
        """
        return bool(self.errors or self.warnings)

    @property
    def errors(self) -> int:
        return self._count(charset.ERROR)

    @property
    def warnings(self) -> int:
        return self._count(charset.WARNING)

    @property
    def notices(self) -> int:
        return self._count(charset.NOTICE)

    def _count(self, severity: str) -> int:
        # The finding's own severity, not the table's: a variation selector in
        # a legitimate position is a notice even though class B is a warning.
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def files_with_findings(self) -> int:
        return len({f.path for f in self.findings})


# --- Human-readable ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Style:
    """ANSI styling, or nothing at all. SPEC section 8 output is colour-free
    unless stdout is a terminal; the caller decides, this only applies it."""

    enabled: bool = False

    def _wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text

    def path(self, text: str) -> str:
        return self._wrap("1", text)

    def position(self, text: str) -> str:
        return self._wrap("2", text)

    def severity(self, level: str, text: str) -> str:
        return self._wrap(_SEVERITY_COLOR.get(level, "0"), text)


#: Red for errors, yellow for warnings, dim for notices - a notice should not
#: draw the eye the way something that fails the build does.
_SEVERITY_COLOR: Mapping[str, str] = MappingProxyType(
    {charset.ERROR: "31", charset.WARNING: "33", charset.NOTICE: "2"}
)


def render_human(report: Report, *, color: bool = False) -> str:
    """Render ``report`` for a terminal."""
    style = _Style(color)
    lines: list[str] = []

    for path, group in _group_by_path(report.findings):
        lines.append(style.path(escape(path.as_posix())))
        position_width = max(len(_position(f)) for f in group)
        codepoint_width = max(len(f.char.escape) for f in group)
        context_indent = " " * (_INDENT + position_width + _GAP)
        for finding in group:
            lines.append(
                " " * _INDENT
                + style.position(_position(finding).ljust(position_width))
                + " " * _GAP
                + style.severity(
                    finding.severity,
                    finding.severity.ljust(_SEVERITY_WIDTH),
                )
                + " " * _GAP
                + finding.char.escape.ljust(codepoint_width)
                + " " * _GAP
                + finding.char.name
                + (f"{' ' * _GAP}({finding.note})" if finding.note else "")
            )
            if finding.line_text:
                lines.append(context_indent + escape(finding.line_text))
        lines.append("")

    if report.skipped:
        for skip in report.skipped:
            lines.append(
                f"{style.path(escape(skip.path.as_posix()))}"
                f"{' ' * _GAP}skipped: {skip.reason.value}"
            )
        lines.append("")

    lines.append(_summary(report))
    return "\n".join(lines) + "\n"


def _position(finding: Finding) -> str:
    """``line:column``, both 1-indexed (SPEC section 8)."""
    return f"{finding.line}:{finding.column}"


def _group_by_path(
    findings: Iterable[Finding],
) -> Iterator[tuple[Path, list[Finding]]]:
    """Group findings under one header per file, in the order files were seen."""
    groups: dict[Path, list[Finding]] = {}
    for finding in findings:
        groups.setdefault(finding.path, []).append(finding)
    return iter(groups.items())


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _summary(report: Report) -> str:
    parts = [f"{_plural(report.files_scanned, 'file')} scanned"]
    if report.has_findings:
        counts = [
            _plural(count, noun)
            for count, noun in (
                (report.errors, "error"),
                (report.warnings, "warning"),
                (report.notices, "notice"),
            )
            if count
        ]
        found = f"{report.files_with_findings} with findings: "
        parts.append(found + ", ".join(counts))
    else:
        parts.append("no findings")
    if report.skipped:
        parts.append(f"{len(report.skipped)} skipped")
    return ", ".join(parts)


# --- JSON --------------------------------------------------------------------


def render_json(report: Report) -> str:
    """Render ``report`` as the stable JSON object of SPEC section 8."""
    payload = {
        "version": JSON_VERSION,
        "findings": [_finding_json(f) for f in report.findings],
        "skipped": [
            {
                "path": escape(skip.path.as_posix()),
                "reason": skip.reason.value,
                "detail": escape(skip.detail),
            }
            for skip in report.skipped
        ],
        "summary": {
            "files_scanned": report.files_scanned,
            "files_with_findings": report.files_with_findings,
            "errors": report.errors,
            "warnings": report.warnings,
            "notices": report.notices,
            "skipped": len(report.skipped),
        },
    }
    return json.dumps(payload, indent=2) + "\n"


def _finding_json(finding: Finding) -> dict[str, object]:
    payload: dict[str, object] = {
        "path": escape(finding.path.as_posix()),
        "line": finding.line,
        "column": finding.column,
        "codepoint": finding.char.escape,
        "name": finding.char.name,
        "class": finding.char.char_class.value,
        "severity": finding.severity,
        "context": escape(finding.line_text),
    }
    # Only `fix` has notes, and only on some findings. Emitting an empty key on
    # every finding of every `scan` would be noise in the common case.
    if finding.note:
        payload["note"] = finding.note
    return payload

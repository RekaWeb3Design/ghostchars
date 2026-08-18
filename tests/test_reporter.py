"""Tests for output rendering (SPEC section 8).

The rule that matters most here: an invisible character must never reach the
terminal raw. The strongest form of that check is at the bottom of this file -
the reporter's own output is fed back through the scanner.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ghostchars import charset, reporter, scanner
from ghostchars.reporter import Report
from ghostchars.walker import SkippedFile, SkipReason


def findings(text: str, path: str = "mem.py") -> tuple[scanner.Finding, ...]:
    return tuple(scanner.scan_text(text, path=Path(path)))


def report(text: str, path: str = "mem.py", **kwargs) -> Report:
    return Report(findings=findings(text, path), files_scanned=1, **kwargs)


# --- escape() ----------------------------------------------------------------


def test_escape_renders_a_zero_width_space_as_its_codepoint():
    assert reporter.escape("a\u200bb") == "a<U+200B>b"


def test_escape_uses_the_full_codepoint_for_astral_characters():
    assert reporter.escape("x\U000e0041") == "x<U+E0041>"


def test_escape_leaves_ordinary_text_alone():
    text = 'if role != "user":  # \u00e9\U0001f600\u4e2d'
    assert reporter.escape(text) == text


def test_escape_keeps_tabs_but_escapes_other_control_characters():
    # A tab is visible enough as itself; ESC would repaint the terminal.
    assert reporter.escape("\tx") == "\tx"
    assert reporter.escape("\x1b[31mred") == "<U+001B>[31mred"


def test_escape_covers_every_codepoint_in_the_tables():
    for codepoint in charset.CHARSET:
        rendered = reporter.escape(chr(codepoint))
        assert rendered == f"<U+{codepoint:04X}>"
        assert chr(codepoint) not in rendered


# --- Human-readable output ---------------------------------------------------


def test_human_output_has_the_spec_shape():
    out = reporter.render_human(report('if role != "user\u202e":\n', "auth.py"))
    lines = out.splitlines()
    assert lines[0] == "auth.py"
    assert lines[1] == "  1:17  error    U+202E  RIGHT-TO-LEFT OVERRIDE"
    assert lines[2] == '        if role != "user<U+202E>":'


def test_human_output_is_1_indexed():
    out = reporter.render_human(report("\u200bx\n"))
    assert "  1:1  " in out


def test_human_output_groups_findings_under_one_path_header():
    out = reporter.render_human(report("a\u200b\nb\u00a0\n"))
    assert out.count("mem.py") == 1
    assert "U+200B" in out and "U+00A0" in out


def test_human_output_separates_files():
    combined = Report(
        findings=findings("a\u200b\n", "one.py") + findings("b\u00a0\n", "two.py"),
        files_scanned=2,
    )
    out = reporter.render_human(combined)
    assert out.index("one.py") < out.index("two.py")
    assert "\n\ntwo.py\n" in out


def test_human_output_renders_severity_per_class():
    out = reporter.render_human(report("\u202e\u00a0\n"))
    assert "error" in out
    assert "warning" in out


def test_human_summary_matches_the_spec_example():
    """One file of two has findings, one error and one warning - SPEC section 8."""
    combined = Report(
        findings=findings("a\u202e\nb\u00a0\n", "session.py"),
        files_scanned=2,
    )
    out = reporter.render_human(combined)
    assert out.splitlines()[-1] == (
        "2 files scanned, 1 with findings: 1 error, 1 warning"
    )


def test_human_summary_when_clean():
    out = reporter.render_human(Report(findings=(), files_scanned=1))
    assert out.strip() == "1 file scanned, no findings"


def test_human_summary_counts_skipped_files():
    skipped = (
        SkippedFile(Path("blob.bin"), SkipReason.BINARY, "null byte in the first 8 KB"),
    )
    out = reporter.render_human(Report(findings=(), files_scanned=1, skipped=skipped))
    assert "blob.bin  skipped: binary" in out
    assert out.splitlines()[-1] == "1 file scanned, no findings, 1 skipped"


def test_unreadable_files_are_a_notice_not_an_error():
    """SPEC section 7: unreadable is a documented skip."""
    skipped = (SkippedFile(Path("locked"), SkipReason.UNREADABLE, "Permission denied"),)
    rep = Report(findings=(), files_scanned=0, skipped=skipped)
    assert "skipped: unreadable" in reporter.render_human(rep)
    assert rep.has_findings is False
    assert rep.errors == 0


# --- Notices (SPEC section 5) ------------------------------------------------
#
# A notice is printed like anything else and never changes the exit code. The
# only source of one today is a variation selector in a position where it is
# doing its job: U+2705 followed by U+FE0F.

NOTICE_ONLY = f"shipped {chr(0x2705)}{chr(0xFE0F)}\n"
WARNING_ONLY = f"A{chr(0xFE0F)}\n"
ERROR_ONLY = f"x{chr(0x202E)}\n"


def test_a_notice_is_counted_apart_from_warnings():
    rep = report(NOTICE_ONLY, "notes.md")
    assert (rep.errors, rep.warnings, rep.notices) == (0, 0, 1)


def test_a_notice_is_still_a_finding_and_is_still_printed():
    rep = report(NOTICE_ONLY, "notes.md")
    assert rep.has_findings is True
    out = reporter.render_human(rep)
    assert "notes.md" in out
    assert "notice" in out
    assert "U+FE0F" in out


def test_a_notice_does_not_make_a_report_actionable():
    """The whole point: notices are reported, never acted on."""
    assert report(NOTICE_ONLY, "notes.md").has_actionable_findings is False


def test_a_warning_makes_a_report_actionable():
    assert report(WARNING_ONLY, "notes.md").has_actionable_findings is True


def test_an_error_makes_a_report_actionable():
    assert report(ERROR_ONLY, "a.py").has_actionable_findings is True


def test_a_clean_report_is_not_actionable():
    assert Report(files_scanned=1).has_actionable_findings is False


def test_one_warning_among_notices_still_makes_a_report_actionable():
    rep = report(NOTICE_ONLY + WARNING_ONLY, "notes.md")
    assert (rep.notices, rep.warnings) == (1, 1)
    assert rep.has_actionable_findings is True


def test_human_summary_counts_notices():
    rep = report(ERROR_ONLY + f"y{chr(0x00A0)}\n" + NOTICE_ONLY, "mixed.md")
    assert reporter.render_human(rep).splitlines()[-1] == (
        "1 file scanned, 1 with findings: 1 error, 1 warning, 1 notice"
    )


def test_human_summary_of_notices_alone():
    out = reporter.render_human(report(NOTICE_ONLY, "notes.md"))
    assert out.splitlines()[-1] == "1 file scanned, 1 with findings: 1 notice"


def test_human_output_uses_the_scanner_severity_not_the_table_severity():
    """The table says class B is a warning; context says this one is a notice."""
    (finding,) = findings(NOTICE_ONLY, "notes.md")
    assert finding.char.severity == "warning"
    assert finding.severity == "notice"
    line = reporter.render_human(report(NOTICE_ONLY, "notes.md")).splitlines()[1]
    assert "notice" in line
    assert "warning" not in line


def test_json_carries_the_context_severity():
    payload = json.loads(reporter.render_json(report(NOTICE_ONLY, "notes.md")))
    (finding,) = payload["findings"]
    assert finding["severity"] == "notice"
    assert finding["class"] == "B"
    assert payload["summary"]["notices"] == 1
    assert payload["summary"]["warnings"] == 0


def test_notices_are_styled_differently_from_warnings():
    notice = reporter.render_human(report(NOTICE_ONLY, "n.md"), color=True)
    warning = reporter.render_human(report(WARNING_ONLY, "n.md"), color=True)
    assert "\x1b[" in notice
    assert notice.splitlines()[1] != warning.splitlines()[1]


# --- Colour ------------------------------------------------------------------


def test_no_colour_by_default():
    assert "\x1b[" not in reporter.render_human(report("\u202e\n"))


def test_colour_when_asked_for():
    out = reporter.render_human(report("\u202e\n"), color=True)
    assert "\x1b[" in out
    # The escaped codepoint is still there, unbroken by the colour codes.
    assert "U+202E" in out


# --- JSON output -------------------------------------------------------------


def test_json_is_a_stable_object_with_version_findings_and_summary():
    payload = json.loads(reporter.render_json(report('x = "a\u00a0b"\n', "s.py")))
    assert payload["version"] == 1
    assert isinstance(payload["findings"], list)
    assert isinstance(payload["summary"], dict)


def test_json_finding_fields():
    payload = json.loads(reporter.render_json(report("if x\u202e:\n", "auth.py")))
    (finding,) = payload["findings"]
    assert finding == {
        "path": "auth.py",
        "line": 1,
        "column": 5,
        "codepoint": "U+202E",
        "name": "RIGHT-TO-LEFT OVERRIDE",
        "class": "A",
        "severity": "error",
        "context": "if x<U+202E>:",
    }


def test_json_summary_fields():
    combined = Report(
        findings=findings("x\u202e\n", "a.py") + findings("y\u00a0\n", "b.py"),
        files_scanned=3,
        skipped=(SkippedFile(Path("b.bin"), SkipReason.BINARY),),
    )
    payload = json.loads(reporter.render_json(combined))
    assert payload["summary"] == {
        "files_scanned": 3,
        "files_with_findings": 2,
        "errors": 1,
        "warnings": 1,
        "notices": 0,
        "skipped": 1,
    }
    assert payload["skipped"] == [{"path": "b.bin", "reason": "binary", "detail": ""}]


def test_json_paths_use_forward_slashes():
    rep = report("\u200b\n", "src/pkg/mod.py")
    assert json.loads(reporter.render_json(rep))["findings"][0]["path"] == (
        "src/pkg/mod.py"
    )


# --- The load-bearing invariant ----------------------------------------------

#: One line holding every codepoint the tables know about. The leading "x"
#: keeps U+FEFF away from offset 0, where it is a legitimate BOM.
EVERY_CHARACTER = "x" + "".join(chr(cp) for cp in sorted(charset.CHARSET))


@pytest.mark.parametrize("render", [reporter.render_human, reporter.render_json])
def test_output_contains_no_raw_invisible_characters(render):
    """Scan the reporter's own output with the scanner. It must come back clean."""
    source = f"value = '{EVERY_CHARACTER}'\n"
    rendered = render(report(source, "gauntlet.py"))

    # Sanity: the input really did contain every one of them.
    assert len(findings(source)) == len(charset.CHARSET)

    leaked = list(scanner.scan_text(rendered, path=Path("<output>")))
    assert leaked == [], [
        (f.line, f.column, f.char.escape, f.char.name) for f in leaked
    ]


def test_output_names_every_character_it_found():
    rendered = reporter.render_human(report(f"v = '{EVERY_CHARACTER}'\n"))
    for codepoint in charset.CHARSET:
        assert f"U+{codepoint:04X}" in rendered

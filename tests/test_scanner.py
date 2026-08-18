"""Tests for detection (SPEC section 8).

Expected line/column values are worked out by hand from tests/fixtures/README.md;
nothing here is derived from the scanner.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ghostchars import scanner, walker
from ghostchars.charset import Action, CharClass


def scan(path: Path) -> list[scanner.Finding]:
    (result,) = walker.walk([path])
    return list(scanner.scan_file(result))


def positions(findings) -> list[tuple[int, int, int]]:
    return [(f.line, f.column, f.char.codepoint) for f in findings]


# --- Nothing to find ---------------------------------------------------------


def test_clean_file_has_no_findings(fixtures: Path):
    assert scan(fixtures / "clean.py") == []


def test_plain_ascii_text_has_no_findings():
    text = "def f(x):\n\treturn x  # ok\r\n"
    assert list(scanner.scan_text(text, path=Path("mem.py"))) == []


# --- Positions ---------------------------------------------------------------


def test_crlf_file_reports_the_right_line_and_column(fixtures: Path):
    findings = scan(fixtures / "crlf.txt")
    assert positions(findings) == [(2, 7, 0x00A0)]
    # The line text is the line itself: no CR, no LF.
    assert findings[0].line_text == "value:\u00a0here"
    assert "\r" not in findings[0].line_text


def test_column_is_counted_in_codepoints_not_bytes_or_utf16(fixtures: Path):
    """Line 2 has a 4-byte emoji and two 3-byte CJK characters before U+200B.

    Codepoint column 10; a byte count gives 17, a UTF-16 count gives 11.
    """
    findings = scan(fixtures / "multibyte_col.py")
    assert positions(findings) == [(2, 10, 0x200B)]
    line = findings[0].line_text
    assert line.encode("utf-8").index(b"\xe2\x80\x8b") + 1 == 17
    assert len(line[:9].encode("utf-16-le")) // 2 + 1 == 11


def test_multiple_findings_on_one_line_are_reported_in_order(fixtures: Path):
    findings = scan(fixtures / "tags.txt")
    assert positions(findings) == [(1, 15, 0xE0041), (1, 16, 0xE0042)]


def test_line_numbers_are_one_indexed_from_the_first_line():
    text = "\u200b\nsecond\n\u200bthird\n"
    findings = list(scanner.scan_text(text, path=Path("mem.txt")))
    assert positions(findings) == [(1, 1, 0x200B), (3, 1, 0x200B)]


def test_line_text_is_the_whole_untruncated_line():
    text = "before \u00a0 after\n"
    (finding,) = scanner.scan_text(text, path=Path("mem.txt"))
    assert finding.line_text == "before \u00a0 after"


def test_findings_carry_the_scanned_path(fixtures: Path):
    path = fixtures / "feff_mid.txt"
    (finding,) = scan(path)
    assert finding.path == path


# --- The U+FEFF offset rule (read from charset.py, not hardcoded) ------------


def test_bom_at_offset_zero_is_not_a_finding(fixtures: Path):
    findings = scan(fixtures / "bom.py")
    assert 0xFEFF not in {f.char.codepoint for f in findings}


def test_scanning_continues_past_a_bom(fixtures: Path):
    assert positions(scan(fixtures / "bom.py")) == [(2, 6, 0x200B)]


def test_feff_elsewhere_is_a_finding(fixtures: Path):
    assert positions(scan(fixtures / "feff_mid.txt")) == [(1, 3, 0xFEFF)]


def test_feff_on_a_later_line_is_a_finding():
    text = "first\nsecond\ufeff\n"
    assert [(f.line, f.column) for f in scanner.scan_text(text, path=Path("m"))] == [
        (2, 7)
    ]


def test_only_the_very_first_character_is_exempt():
    """Column 2 of line 1 is not byte offset 0, so it is a finding."""
    text = "x\ufeff\n"
    assert [(f.line, f.column) for f in scanner.scan_text(text, path=Path("m"))] == [
        (1, 2)
    ]


def test_a_second_feff_immediately_after_the_bom_is_a_finding():
    text = "\ufeff\ufeffcontent\n"
    findings = list(scanner.scan_text(text, path=Path("m")))
    assert [(f.line, f.column) for f in findings] == [(1, 2)]


def test_the_exemption_comes_from_the_charset_table(monkeypatch):
    """Flip the table entry and the scanner must follow it."""
    import dataclasses

    from ghostchars import charset

    relaxed = dict(charset.CHARSET)
    relaxed[0xFEFF] = dataclasses.replace(
        charset.CHARSET[0xFEFF], exempt_at_offset_zero=False
    )
    monkeypatch.setattr(scanner.charset, "CHARSET", relaxed)
    text = "\ufeffcontent\n"
    assert [(f.line, f.column) for f in scanner.scan_text(text, path=Path("m"))] == [
        (1, 1)
    ]


def test_no_other_character_is_exempt_at_offset_zero():
    """A leading ZWSP is a finding; only U+FEFF gets the BOM exemption."""
    text = "\u200bcontent\n"
    assert [(f.line, f.column) for f in scanner.scan_text(text, path=Path("m"))] == [
        (1, 1)
    ]


# --- Finding contents --------------------------------------------------------


def test_finding_carries_the_charset_entry(fixtures: Path):
    (finding,) = scan(fixtures / "bidi.py")
    assert finding.line == 2
    assert finding.column == 17
    assert finding.char.codepoint == 0x202E
    assert finding.char.name == "RIGHT-TO-LEFT OVERRIDE"
    assert finding.char.char_class is CharClass.A
    assert finding.char.severity == "error"
    assert finding.char.action is Action.REPORT


def test_class_c_finding_is_a_warning(fixtures: Path):
    (finding,) = scan(fixtures / "crlf.txt")
    assert finding.char.char_class is CharClass.C
    assert finding.char.severity == "warning"


@pytest.mark.parametrize("codepoint", [0x0020, 0x0009, 0x000A, 0x000D])
def test_ascii_whitespace_is_never_a_finding(codepoint: int):
    text = f"a{chr(codepoint)}b\n"
    assert list(scanner.scan_text(text, path=Path("m"))) == []


def test_ordinary_unicode_text_is_not_a_finding():
    text = "# café 中文 \U0001f600\n"
    assert list(scanner.scan_text(text, path=Path("m"))) == []


def test_every_class_member_is_detected():
    """One synthetic line per codepoint: the scanner must find all of them."""
    from ghostchars import charset

    for codepoint in sorted(charset.CHARSET):
        text = "pad" + chr(codepoint) + "pad\n"
        (finding,) = scanner.scan_text(text, path=Path("m"))
        assert (finding.line, finding.column) == (1, 4), hex(codepoint)
        assert finding.char is charset.CHARSET[codepoint]


# --- Variation selectors: severity by context (SPEC section 2, Class B) -----
#
# The rule that exists because a blanket one failed: on a documentation repo
# every finding was a legitimate emoji presentation selector, the run exited 1,
# and not one of them was a real problem. Context lives here, in the scanner;
# charset.py stays context-free data.
#
# Every character below is built with chr(): nothing invisible is typed into
# this file, and every codepoint is named where it is introduced.

VS16 = chr(0xFE0F)  # VARIATION SELECTOR-16, the emoji presentation selector
VS1 = chr(0xFE00)
VS2 = chr(0xFE01)
VS3 = chr(0xFE02)
VS4 = chr(0xFE03)
EMOJI = chr(0x2705)  # WHITE HEAVY CHECK MARK - non-ASCII, and not in the tables
ZWSP = chr(0x200B)  # ZERO WIDTH SPACE - non-ASCII, and a class B finding


def severities(findings) -> list[tuple[int, int, str]]:
    return [(f.line, f.column, f.severity) for f in findings]


def scan_line(text: str) -> list:
    return list(scanner.scan_text(text, path=Path("m.md")))


# --- Notice: the selector is doing its job -----------------------------------


def test_the_real_world_case_is_all_notices(fixtures: Path):
    """emoji + VS16 in a docs file: correct typography, nothing to fix."""
    findings = scan(fixtures / "emoji_vs.md")
    assert severities(findings) == [(3, 12, "notice"), (4, 10, "notice")]
    assert all(f.char.codepoint == 0xFE0F for f in findings)


def test_a_selector_after_a_non_ascii_character_is_a_notice():
    (finding,) = scan_line(f"done {EMOJI}{VS16}\n")
    assert finding.severity == "notice"


def test_selectors_separated_by_text_are_each_judged_alone():
    text = f"{EMOJI}{VS16}a{EMOJI}{VS16}b{EMOJI}{VS16}\n"
    assert [f.severity for f in scan_line(text)] == ["notice"] * 3


def test_a_selector_after_a_zero_width_space_is_a_notice():
    """U+200B is non-ASCII. It is a finding in its own right, but it does not
    make the selector after it a warning as well."""
    assert severities(scan_line(f"a{ZWSP}{VS16}\n")) == [
        (1, 2, "warning"),
        (1, 3, "notice"),
    ]


# --- Warning: the selector has nothing to select a form of -------------------


def test_a_selector_after_an_ascii_character_is_a_warning():
    (finding,) = scan_line(f"A{VS16}\n")
    assert (finding.line, finding.column) == (1, 2)
    assert finding.severity == "warning"


def test_a_selector_at_the_start_of_a_line_is_a_warning():
    assert severities(scan_line(f"first\n{VS16}second\n")) == [(2, 1, "warning")]


def test_a_selector_at_the_very_start_of_the_file_is_a_warning():
    assert severities(scan_line(f"{VS16}x\n")) == [(1, 1, "warning")]


def test_a_selector_after_a_space_is_a_warning():
    """A space is ASCII: there is no character there to select a form of."""
    (finding,) = scan_line(f"done {VS16}\n")
    assert finding.severity == "warning"


# --- Error: three or more in a row, whatever precedes them -------------------


def test_three_consecutive_selectors_are_an_error():
    assert severities(scan_line(f"{EMOJI}{VS1}{VS2}{VS3}\n")) == [
        (1, 2, "error"),
        (1, 3, "error"),
        (1, 4, "error"),
    ]


def test_the_run_rule_outranks_the_preceding_character(fixtures: Path):
    findings = scan(fixtures / "vs_context.txt")
    assert severities(findings) == [
        (1, 2, "warning"),  # ASCII "A" before it
        (2, 1, "warning"),  # start of line
        (3, 2, "error"),  # a run of three, despite the ASCII "x" before it
        (3, 3, "error"),
        (3, 4, "error"),
    ]


def test_a_run_of_four_is_an_error_throughout():
    findings = scan_line(f"{EMOJI}{VS1}{VS2}{VS3}{VS4}\n")
    assert [f.severity for f in findings] == ["error"] * 4


def test_two_consecutive_selectors_are_not_a_run():
    """The threshold is three. The second selector follows the first, which is
    itself non-ASCII, so it is a notice too."""
    assert severities(scan_line(f"{EMOJI}{VS16}{VS16}\n")) == [
        (1, 2, "notice"),
        (1, 3, "notice"),
    ]


def test_a_run_does_not_span_a_line_break():
    """Two selectors on one line and one on the next are not three in a row."""
    findings = scan_line(f"{EMOJI}{VS1}{VS2}\n{EMOJI}{VS3}\n")
    assert [f.severity for f in findings] == ["notice"] * 3


def test_the_context_rule_applies_to_every_variation_selector():
    for codepoint in range(0xFE00, 0xFE0F + 1):
        selector = chr(codepoint)
        (notice,) = scan_line(f"{EMOJI}{selector}\n")
        (warning,) = scan_line(f"A{selector}\n")
        assert (notice.severity, warning.severity) == ("notice", "warning"), hex(
            codepoint
        )


# --- Everything else keeps the severity of its class -------------------------


def test_severity_of_a_non_selector_comes_straight_from_the_tables():
    for codepoint, expected in (
        (0x202E, "error"),  # class A, RIGHT-TO-LEFT OVERRIDE
        (0x200B, "warning"),  # class B, ZERO WIDTH SPACE
        (0x00A0, "warning"),  # class C, NO-BREAK SPACE
    ):
        (finding,) = scan_line(f"x{chr(codepoint)}y\n")
        assert finding.severity == expected
        assert finding.severity == finding.char.severity


def test_context_does_not_reach_any_other_character():
    """A class C character after an emoji is still a warning. Only variation
    selectors are context-sensitive."""
    (finding,) = scan_line(f"{EMOJI}{chr(0x00A0)}x\n")
    assert finding.severity == "warning"


def test_charset_severity_stays_context_free():
    """charset.py is data. Whatever the scanner decides about an occurrence,
    the table row for a variation selector is still a plain class B warning."""
    from ghostchars import charset

    for codepoint in charset.VARIATION_SELECTORS:
        assert charset.CHARSET[codepoint].severity == "warning"


# --- Skipped files -----------------------------------------------------------


def test_scan_file_on_a_skipped_file_yields_nothing(fixtures: Path):
    (result,) = walker.walk([fixtures / "binary.bin"])
    assert list(scanner.scan_file(result)) == []


def test_scanning_a_whole_directory(fixtures: Path):
    findings = list(scanner.scan(walker.walk([fixtures])))
    by_file: dict[str, list[tuple[int, int, int]]] = {}
    for finding in findings:
        by_file.setdefault(finding.path.name, []).append(
            (finding.line, finding.column, finding.char.codepoint)
        )
    assert by_file["bidi.py"] == [(2, 17, 0x202E)]
    assert by_file["crlf.txt"] == [(2, 7, 0x00A0)]
    assert by_file["feff_mid.txt"] == [(1, 3, 0xFEFF)]
    assert by_file["multibyte_col.py"] == [(2, 10, 0x200B)]
    assert by_file["bom.py"] == [(2, 6, 0x200B)]
    assert by_file["tags.txt"] == [(1, 15, 0xE0041), (1, 16, 0xE0042)]
    assert "clean.py" not in by_file
    assert "binary.bin" not in by_file
    assert "undecodable.bin" not in by_file

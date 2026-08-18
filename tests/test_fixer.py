"""Tests for `fix` (SPEC sections 3 and 10).

Two halves. The first is policy: which characters `fix` rewrites, which it
leaves for a human, and which flags move the line between them. The second is
SPEC section 10 - the guarantees about the *file*, every one of which is a way
this tool could silently corrupt a repository.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from ghostchars import charset, fixer, scanner
from ghostchars.walker import TextFile

# Characters, by their role in the policy rather than their names.
BIDI = "\u202e"  # class A, needs --fix-bidi
ZWSP = "\u200b"  # class B, removed by default
ZWNJ = "\u200c"  # class B, needs --fix-joiners
ZWJ = "\u200d"  # class B, needs --fix-joiners
VS16 = "\ufe0f"  # class B, never fixed
TAG = "\U000e0041"  # class B, removed by default
NBSP = "\u00a0"  # class C, replaced by default
BOM = "\ufeff"


def outcome(text: str, *, path: str | Path = "s.py", **flags: bool) -> fixer.FixResult:
    """Scan ``text`` and fix it, the way the CLI chains the two."""
    path = Path(path)
    findings = tuple(scanner.scan_text(text, path=path))
    return fixer.fix_text(text, findings, path=path, options=fixer.Options(**flags))


def codepoints(findings: tuple[scanner.Finding, ...]) -> list[str]:
    return [f.char.escape for f in findings]


# --- Default policy ----------------------------------------------------------


def test_class_b_remove_actions_are_applied_by_default():
    assert outcome(f"a{ZWSP}b\n").text == "ab\n"


def test_tag_characters_are_removed_by_default():
    assert outcome(f"a{TAG}b\n").text == "ab\n"


def test_class_c_is_replaced_with_a_space_by_default():
    assert outcome(f"x ={NBSP}1\n").text == "x = 1\n"


def test_every_class_c_character_becomes_u0020():
    for codepoint in sorted(charset.CLASS_C):
        assert outcome(f"a{chr(codepoint)}b\n").text == "a b\n"


def test_applied_and_remaining_partition_the_findings():
    result = outcome(f"a{ZWSP}b{BIDI}c\n")
    assert codepoints(result.applied) == ["U+200B"]
    assert codepoints(result.remaining) == ["U+202E"]


# --- Class A: --fix-bidi -----------------------------------------------------


def test_class_a_is_not_fixed_by_default():
    result = outcome(f'if role != "user{BIDI}":\n')
    assert result.text == f'if role != "user{BIDI}":\n'
    assert codepoints(result.remaining) == ["U+202E"]


def test_fix_bidi_removes_class_a():
    result = outcome(f'if role != "user{BIDI}":\n', fix_bidi=True)
    assert result.text == 'if role != "user":\n'
    assert result.remaining == ()


def test_fix_bidi_removes_every_class_a_character():
    for codepoint in sorted(charset.CLASS_A):
        assert outcome(f"a{chr(codepoint)}b\n", fix_bidi=True).text == "ab\n"


# --- Joiners: --fix-joiners --------------------------------------------------


def test_joiners_are_not_fixed_by_default():
    result = outcome(f"a{ZWJ}b\n")
    assert result.text == f"a{ZWJ}b\n"
    assert codepoints(result.remaining) == ["U+200D"]


def test_fix_joiners_removes_zwj_and_zwnj():
    assert outcome(f"a{ZWJ}b{ZWNJ}c\n", fix_joiners=True).text == "abc\n"


def test_fix_bidi_does_not_imply_fix_joiners():
    assert outcome(f"a{ZWJ}b\n", fix_bidi=True).text == f"a{ZWJ}b\n"


# --- Notices are never fixed -------------------------------------------------


def test_variation_selector_notice_is_never_fixed():
    text = f"emoji \u2764{VS16}\n"
    result = outcome(text, fix_bidi=True, fix_joiners=True, fix_in_strings=True)
    assert result.text == text
    assert [f.severity for f in result.remaining] == [charset.NOTICE]


def test_variation_selector_warning_is_reported_not_fixed():
    text = f"x{VS16}\n"
    result = outcome(text, fix_bidi=True, fix_joiners=True, fix_in_strings=True)
    assert result.text == text
    assert [f.severity for f in result.remaining] == [charset.WARNING]


def test_a_smuggling_run_of_selectors_is_an_error_and_still_not_fixed():
    text = f"x{VS16}{VS16}{VS16}\n"
    result = outcome(text, fix_bidi=True, fix_joiners=True)
    assert result.text == text
    assert {f.severity for f in result.remaining} == {charset.ERROR}


# --- U+FEFF at offset 0 ------------------------------------------------------


def test_a_leading_bom_is_preserved():
    assert outcome(f"{BOM}x = 1\n").text == f"{BOM}x = 1\n"


def test_u_feff_elsewhere_is_removed():
    assert outcome(f"x{BOM} = 1\n").text == "x = 1\n"


def test_a_leading_bom_survives_even_when_handed_a_finding_for_it():
    """The scanner never reports the BOM - but the fixer must refuse it anyway.

    This is the guarantee of SPEC section 10 stated where the rewriting happens,
    not two modules away.
    """
    text = f"{BOM}x = 1\n"
    forged = scanner.Finding(
        Path("s.py"), 1, 1, charset.CHARSET[0xFEFF], charset.WARNING, text.rstrip("\n")
    )
    result = fixer.fix_text(text, (forged,), path=Path("s.py"), options=fixer.Options())
    assert result.text == text
    assert result.applied == ()


# --- The string-literal heuristic (SPEC section 3) ---------------------------


def test_class_c_inside_a_double_quoted_string_is_not_fixed():
    result = outcome(f'x = "a{NBSP}b"\n')
    assert result.text == f'x = "a{NBSP}b"\n'
    assert codepoints(result.remaining) == ["U+00A0"]


def test_class_c_inside_a_single_quoted_string_is_not_fixed():
    assert outcome(f"x = 'a{NBSP}b'\n").text == f"x = 'a{NBSP}b'\n"


def test_a_skipped_string_finding_says_why():
    (finding,) = outcome(f'x = "a{NBSP}b"\n').remaining
    assert "string literal" in finding.note


def test_class_c_outside_a_string_is_fixed():
    assert outcome(f"# a{NBSP}comment\n").text == "# a comment\n"


def test_class_c_after_a_closed_string_is_fixed():
    assert outcome(f'x = "ok" +{NBSP}y\n').text == 'x = "ok" + y\n'


def test_an_escaped_quote_does_not_open_a_string():
    text = 'print("\\"")  # a' + NBSP + "b\n"
    assert outcome(text).text == 'print("\\"")  # a b\n'


def test_a_doubly_escaped_backslash_leaves_the_quote_counting():
    # The quote after \\ is a real quote: the backslash escaped a backslash.
    text = 'x = "a\\\\" +' + NBSP + "y\n"
    assert outcome(text).text == 'x = "a\\\\" + y\n'


def test_the_heuristic_is_per_line():
    text = f'x = "unclosed\ny ={NBSP}1\n'
    assert outcome(text).text == 'x = "unclosed\ny = 1\n'


def test_fix_in_strings_applies_class_c_inside_strings():
    result = outcome(f'x = "a{NBSP}b"\n', fix_in_strings=True)
    assert result.text == 'x = "a b"\n'
    assert result.remaining == ()


def test_the_heuristic_only_gates_class_c():
    """A zero-width space in a string is still removed: it is not typography."""
    assert outcome(f'x = "a{ZWSP}b"\n').text == 'x = "ab"\n'


# --- Report-only file types (SPEC section 3) ---------------------------------


@pytest.mark.parametrize("name", ["notes.md", "notes.markdown", "notes.txt", "app.po"])
def test_class_c_is_report_only_in_prose_and_locale_files(name: str):
    result = outcome(f"a{NBSP}b\n", path=name)
    assert result.text == f"a{NBSP}b\n"
    assert codepoints(result.remaining) == ["U+00A0"]


def test_prose_files_stay_report_only_even_with_fix_in_strings():
    assert outcome(f"a{NBSP}b\n", path="notes.md", fix_in_strings=True).text == (
        f"a{NBSP}b\n"
    )


def test_prose_files_still_have_class_b_removed():
    assert outcome(f"a{ZWSP}b\n", path="notes.md").text == "ab\n"


def test_the_suffix_test_is_case_insensitive():
    assert outcome(f"a{NBSP}b\n", path="NOTES.MD").text == f"a{NBSP}b\n"


def test_source_files_are_not_report_only():
    assert outcome(f"a{NBSP}b\n", path="s.py").text == "a b\n"


# --- Positions ---------------------------------------------------------------


def test_the_right_occurrence_is_replaced_on_a_line_with_several():
    assert outcome(f"a{NBSP}b{NBSP}c{ZWSP}d\n").text == "a b cd\n"


def test_multibyte_lines_keep_their_content():
    assert outcome(f"héllo{NBSP}wörld\n").text == "héllo wörld\n"


def test_a_finding_on_a_later_line_is_placed_correctly():
    assert outcome(f"one\ntwo\nthree{NBSP}x\n").text == "one\ntwo\nthree x\n"


# --- fix_file ----------------------------------------------------------------


def test_fix_file_takes_a_walker_result():
    text_file = TextFile(Path("s.py"), f"a{ZWSP}b\n")
    findings = tuple(scanner.scan_file(text_file))
    result = fixer.fix_file(text_file, findings, options=fixer.Options())
    assert result.text == "ab\n"
    assert result.path == Path("s.py")


def test_a_clean_file_is_unchanged():
    result = outcome("x = 1\n")
    assert result.changed is False
    assert result.applied == ()


# --- Diff --------------------------------------------------------------------


def test_diff_is_a_unified_diff_naming_the_file():
    text = f"x ={NBSP}1\n"
    result = outcome(text, path="src/s.py")
    body = fixer.diff(result)
    assert "--- a/src/s.py" in body
    assert "+++ b/src/s.py" in body
    assert "-x =<U+00A0>1" in body
    assert "+x = 1" in body


def test_diff_never_emits_the_raw_character():
    body = fixer.diff(outcome(f"x ={NBSP}1\n"))
    assert NBSP not in body


def test_diff_of_an_unchanged_file_is_empty():
    assert fixer.diff(outcome("x = 1\n")) == ""


# --- SPEC section 10: line endings -------------------------------------------


def written(tmp_path: Path, data: bytes, name: str = "s.py", **flags: bool) -> bytes:
    """Write ``data``, fix it as the CLI would, and read the bytes back."""
    path = tmp_path / name
    path.write_bytes(data)
    text = data.decode("utf-8")
    findings = tuple(scanner.scan_text(text, path=path))
    result = fixer.fix_text(text, findings, path=path, options=fixer.Options(**flags))
    fixer.write(result)
    return path.read_bytes()


def test_crlf_line_endings_are_preserved(tmp_path: Path):
    data = f"x ={NBSP}1\r\ny = 2\r\n".encode()
    assert written(tmp_path, data) == b"x = 1\r\ny = 2\r\n"


def test_lf_line_endings_are_not_turned_into_crlf(tmp_path: Path):
    data = f"x ={NBSP}1\ny = 2\n".encode()
    assert written(tmp_path, data) == b"x = 1\ny = 2\n"


def test_mixed_crlf_and_lf_stays_mixed(tmp_path: Path):
    data = f"a{NBSP}1\r\nb 2\nc{NBSP}3\r\nd 4\n".encode()
    assert written(tmp_path, data) == b"a 1\r\nb 2\nc 3\r\nd 4\n"


def test_a_lone_cr_is_not_a_line_ending_and_is_not_touched(tmp_path: Path):
    data = f"a\rb{NBSP}c\n".encode()
    assert written(tmp_path, data) == b"a\rb c\n"


# --- SPEC section 10: trailing newline ---------------------------------------


def test_a_trailing_newline_is_kept(tmp_path: Path):
    assert written(tmp_path, f"x ={NBSP}1\n".encode()) == b"x = 1\n"


def test_a_missing_trailing_newline_is_not_added(tmp_path: Path):
    assert written(tmp_path, f"x ={NBSP}1".encode()) == b"x = 1"


def test_a_missing_trailing_newline_on_a_crlf_file(tmp_path: Path):
    assert written(tmp_path, f"a\r\nx ={NBSP}1".encode()) == b"a\r\nx = 1"


def test_two_trailing_newlines_stay_two(tmp_path: Path):
    assert written(tmp_path, f"x ={NBSP}1\n\n".encode()) == b"x = 1\n\n"


# --- SPEC section 10: BOM ----------------------------------------------------


def test_a_leading_bom_is_still_there_afterwards(tmp_path: Path):
    data = f"{BOM}x ={NBSP}1\n".encode()
    assert written(tmp_path, data) == "\ufeffx = 1\n".encode()
    assert written(tmp_path, data).startswith(b"\xef\xbb\xbf")


def test_no_bom_is_added_to_a_file_without_one(tmp_path: Path):
    assert not written(tmp_path, f"x ={NBSP}1\n".encode()).startswith(b"\xef\xbb\xbf")


# --- SPEC section 10: permissions --------------------------------------------


def test_file_permissions_are_preserved(tmp_path: Path):
    path = tmp_path / "s.py"
    path.write_text(f"x ={NBSP}1\n", encoding="utf-8")
    os.chmod(path, 0o444)
    before = stat.S_IMODE(path.stat().st_mode)

    text = path.read_text(encoding="utf-8")
    findings = tuple(scanner.scan_text(text, path=path))
    fixer.write(fixer.fix_text(text, findings, path=path, options=fixer.Options()))

    assert path.read_bytes() == b"x = 1\n"
    assert stat.S_IMODE(path.stat().st_mode) == before
    os.chmod(path, 0o666)  # so tmp_path can be cleaned up on Windows


# --- SPEC section 10: atomic writes ------------------------------------------


def test_the_write_goes_through_a_temp_file_in_the_same_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "s.py"
    path.write_text(f"x ={NBSP}1\n", encoding="utf-8")
    calls: list[tuple[Path, Path]] = []
    real = os.replace

    def spy(src, dst, **kwargs):
        calls.append((Path(src), Path(dst)))
        return real(src, dst, **kwargs)

    monkeypatch.setattr(fixer.os, "replace", spy)
    fixer.write(outcome(path.read_text(encoding="utf-8"), path=path))

    assert len(calls) == 1
    source, destination = calls[0]
    assert destination == path
    assert source.parent == path.parent
    assert source != path
    assert path.read_bytes() == b"x = 1\n"


def test_a_failed_write_leaves_the_original_file_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "s.py"
    original = f"x ={NBSP}1\n".encode()
    path.write_bytes(original)

    def boom(src, dst, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(fixer.os, "replace", boom)
    with pytest.raises(OSError):
        fixer.write(outcome(path.read_text(encoding="utf-8"), path=path))

    assert path.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["s.py"]


# --- SPEC section 10: idempotence --------------------------------------------


def fix_once(path: Path, **flags: bool) -> None:
    text = path.read_text(encoding="utf-8")
    findings = tuple(scanner.scan_text(text, path=path))
    fixer.write(
        fixer.fix_text(text, findings, path=path, options=fixer.Options(**flags))
    )


def test_fixing_twice_produces_an_identical_file(tmp_path: Path):
    path = tmp_path / "s.py"
    path.write_text(
        f"{BOM}a{NBSP}b{ZWSP}c\r\nd{BIDI}e{ZWJ}f\ng{VS16}\r\n", encoding="utf-8"
    )
    fix_once(path)
    once = path.read_bytes()
    fix_once(path)
    assert path.read_bytes() == once


def test_fixing_twice_is_identical_with_every_flag_on(tmp_path: Path):
    path = tmp_path / "s.py"
    path.write_text(
        f"{BOM}a{NBSP}b{ZWSP}c\r\nd{BIDI}e{ZWJ}f\ng{VS16}{TAG}\n", encoding="utf-8"
    )
    flags = {"fix_bidi": True, "fix_joiners": True, "fix_in_strings": True}
    fix_once(path, **flags)
    once = path.read_bytes()
    fix_once(path, **flags)
    assert path.read_bytes() == once


def test_the_second_run_finds_nothing_left_to_apply(tmp_path: Path):
    path = tmp_path / "s.py"
    path.write_text(f"a{NBSP}b{ZWSP}c\n", encoding="utf-8")
    fix_once(path)
    text = path.read_text(encoding="utf-8")
    second = fixer.fix_text(
        text,
        tuple(scanner.scan_text(text, path=path)),
        path=path,
        options=fixer.Options(),
    )
    assert second.applied == ()
    assert second.changed is False


def test_write_does_nothing_when_there_is_nothing_to_change(tmp_path: Path):
    path = tmp_path / "s.py"
    path.write_text("x = 1\n", encoding="utf-8")
    before = path.stat().st_mtime_ns
    assert fixer.write(outcome("x = 1\n", path=path)) is False
    assert path.stat().st_mtime_ns == before

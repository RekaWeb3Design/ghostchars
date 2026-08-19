"""Tests for the command line (SPEC sections 4 and 5).

Only `scan` exists yet, and only the --json, --include, --exclude and --class
flags of SPEC section 4.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ghostchars import cli

BIDI = 'if role != "user\u202e":\n'
NBSP = "x =\u00a01\n"


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small tree, with the CWD moved into it so paths print relative."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text(BIDI, encoding="utf-8")
    (tmp_path / "src" / "app.min.js").write_text(NBSP, encoding="utf-8")
    (tmp_path / "clean.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- Exit codes (SPEC section 5) ---------------------------------------------


def test_clean_tree_exits_0(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "clean.py")
    assert code == 0
    assert "no findings" in out


def test_findings_exit_1(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "src/auth.py")
    assert code == 1
    assert "U+202E" in out


def test_missing_path_is_a_usage_error(tree: Path, capsys):
    code, _, err = run(capsys, "scan", "nope.py")
    assert code == 2
    assert "nope.py" in err


def test_unknown_flag_is_a_usage_error(tree: Path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["scan", "--nonsense"])
    assert exit_info.value.code == 2


def test_no_subcommand_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main([])
    assert exit_info.value.code == 2


def test_internal_error_exits_3(tree: Path, capsys, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(cli.walker, "walk", boom)
    code, _, err = run(capsys, "scan", ".")
    assert code == 3
    assert "internal error" in err.lower()


# --- Paths -------------------------------------------------------------------


def test_default_path_is_the_current_directory(tree: Path, capsys):
    code, out, _ = run(capsys, "scan")
    assert code == 1
    assert "src/auth.py" in out


def test_several_paths(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "src/auth.py", "clean.py")
    assert code == 1
    assert "2 files scanned" in out


def test_paths_print_with_forward_slashes(tree: Path, capsys):
    _, out, _ = run(capsys, "scan", "src/auth.py")
    assert "src/auth.py" in out
    assert "src\auth.py" not in out


# --- --class -----------------------------------------------------------------


def test_class_restricts_to_one_class(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", ".", "--class", "A")
    assert code == 1
    assert "U+202E" in out
    assert "U+00A0" not in out


def test_class_accepts_a_comma_separated_list(tree: Path, capsys):
    _, out, _ = run(capsys, "scan", ".", "--class", "A,C")
    assert "U+202E" in out
    assert "U+00A0" in out


def test_class_filtering_can_leave_a_clean_run(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "src/auth.py", "--class", "C")
    assert code == 0
    assert "no findings" in out


def test_unknown_class_is_a_usage_error(tree: Path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["scan", ".", "--class", "Z"])
    assert exit_info.value.code == 2


# --- --include / --exclude ---------------------------------------------------


def test_exclude_drops_matching_files(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", ".", "--exclude", "src/**")
    assert code == 0
    assert "1 file scanned" in out


def test_exclude_is_repeatable(tree: Path, capsys):
    code, _, _ = run(
        capsys, "scan", ".", "--exclude", "src/auth.py", "--exclude", "**/*.min.js"
    )
    assert code == 0


def test_include_restricts_to_matching_files(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", ".", "--include", "**/*.min.js")
    assert code == 1
    assert "1 file scanned" in out
    assert "U+00A0" in out


def test_exclude_wins_over_include(tree: Path, capsys):
    code, out, _ = run(
        capsys, "scan", ".", "--include", "src/**", "--exclude", "**/*.min.js"
    )
    assert code == 1
    assert "1 file scanned" in out
    assert "U+202E" in out


# --- --json ------------------------------------------------------------------


def test_json_output_parses_and_exits_1(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "src/auth.py", "--json")
    assert code == 1
    payload = json.loads(out)
    assert payload["version"] == 1
    assert payload["findings"][0]["path"] == "src/auth.py"
    assert payload["findings"][0]["codepoint"] == "U+202E"
    assert payload["summary"]["files_scanned"] == 1


def test_json_output_on_a_clean_tree(tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "clean.py", "--json")
    assert code == 0
    assert json.loads(out)["findings"] == []


# --- Colour ------------------------------------------------------------------


def test_no_colour_when_stdout_is_not_a_tty(tree: Path, capsys):
    _, out, _ = run(capsys, "scan", "src/auth.py")
    assert "\x1b[" not in out


def test_colour_when_stdout_is_a_tty(tree: Path, capsys, monkeypatch):
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    _, out, _ = run(capsys, "scan", "src/auth.py")
    assert "\x1b[" in out


def test_json_is_never_coloured(tree: Path, capsys, monkeypatch):
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    _, out, _ = run(capsys, "scan", "src/auth.py", "--json")
    assert "\x1b[" not in out
    json.loads(out)


# --- Skips are notices, not failures (SPEC section 7) ------------------------


def test_binary_file_is_skipped_without_affecting_the_exit_code(tree: Path, capsys):
    (tree / "blob.bin").write_bytes(b"ok\x00then")
    code, out, _ = run(capsys, "scan", "blob.bin")
    assert code == 0
    assert "skipped: binary" in out


def test_unreadable_file_is_skipped_without_affecting_the_exit_code(
    tree: Path, capsys, monkeypatch
):
    from ghostchars import walker

    def deny(self):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", deny)
    code, out, _ = run(capsys, "scan", "clean.py")
    assert code == 0
    assert "skipped: unreadable" in out
    assert walker.SkipReason.UNREADABLE.value == "unreadable"


# --- Notices never fail the build (SPEC section 5) ---------------------------
#
# The regression this section exists for: a documentation repository where
# every single finding was a legitimate emoji presentation selector, and the
# run still exited 1 with nothing wrong in it.

VS16 = chr(0xFE0F)
DOCS = (
    "# Notes\n"
    "\n"
    f"- Shipped {chr(0x2705)}{VS16} the parser\n"
    f"- Fixed {chr(0x26A0)}{VS16} the path\n"
)


def test_a_docs_file_of_emoji_selectors_exits_0(tree: Path, capsys):
    (tree / "notes.md").write_text(DOCS, encoding="utf-8")
    code, out, _ = run(capsys, "scan", "notes.md")
    assert code == 0
    assert out.splitlines()[-1].endswith("1 with findings: 2 notices")
    assert "warning" not in out
    assert "U+FE0F" in out


def test_notices_are_still_reported_in_json(tree: Path, capsys):
    (tree / "notes.md").write_text(DOCS, encoding="utf-8")
    code, out, _ = run(capsys, "scan", "notes.md", "--json")
    assert code == 0
    payload = json.loads(out)
    assert [f["severity"] for f in payload["findings"]] == ["notice", "notice"]
    assert payload["summary"]["notices"] == 2
    assert payload["summary"]["warnings"] == 0


def test_a_selector_with_ascii_before_it_still_exits_1(tree: Path, capsys):
    (tree / "smuggle.md").write_text(f"A{VS16}\n", encoding="utf-8")
    code, out, _ = run(capsys, "scan", "smuggle.md")
    assert code == 1
    assert "warning" in out


def test_a_run_of_selectors_still_exits_1(tree: Path, capsys):
    payload = "hi " + "".join(chr(cp) for cp in range(0xFE00, 0xFE03))
    (tree / "payload.md").write_text(payload + "\n", encoding="utf-8")
    code, out, _ = run(capsys, "scan", "payload.md")
    assert code == 1
    assert out.splitlines()[-1].endswith("1 with findings: 3 errors")


def test_one_warning_alongside_notices_exits_1(tree: Path, capsys):
    (tree / "mixed.md").write_text(DOCS + f"A{VS16}\n", encoding="utf-8")
    code, _, _ = run(capsys, "scan", "mixed.md")
    assert code == 1


def test_the_whole_tree_still_exits_1_for_real_findings(tree: Path, capsys):
    """Notices do not mask anything: the bidi file in the tree still fails."""
    (tree / "notes.md").write_text(DOCS, encoding="utf-8")
    code, _, _ = run(capsys, "scan")
    assert code == 1


# --- Binary extensions are skipped, not scanned (SPEC section 7) -------------


def test_a_png_is_skipped_even_when_its_bytes_would_decode(tree: Path, capsys):
    (tree / "logo.png").write_text(NBSP, encoding="utf-8")
    code, out, _ = run(capsys, "scan", "logo.png")
    assert code == 0
    assert "skipped: binary" in out
    assert "U+00A0" not in out


# --- The output invariant, end to end ----------------------------------------


def test_scan_output_never_contains_a_raw_invisible_character(tree: Path, capsys):
    from ghostchars import charset, scanner

    every = "x" + "".join(chr(cp) for cp in sorted(charset.CHARSET))
    (tree / "gauntlet.py").write_text(f"v = '{every}'\n", encoding="utf-8")

    _, out, _ = run(capsys, "scan", "gauntlet.py")
    assert list(scanner.scan_text(out, path=Path("<stdout>"))) == []

    _, json_out, _ = run(capsys, "scan", "gauntlet.py", "--json")
    assert list(scanner.scan_text(json_out, path=Path("<stdout>"))) == []


# --- Console encoding --------------------------------------------------------


class FakeConsole:
    """A stdout that can only hold one encoding, like a Windows console."""

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self.written: list[str] = []

    def write(self, text: str) -> int:
        text.encode(self.encoding)  # raises exactly as the real stream would
        self.written.append(text)
        return len(text)

    def isatty(self) -> bool:
        return False

    def flush(self) -> None:
        pass


def test_for_console_escapes_only_what_the_encoding_cannot_hold():
    assert cli._for_console("x\U0001f642", "utf-8") == "x\U0001f642"
    assert cli._for_console("x\U0001f642", "cp1252") == "x\\U0001f642"
    assert cli._for_console("caf\u00e9", "cp1252") == "caf\u00e9"


def test_output_survives_a_console_that_cannot_encode_a_context_line(
    tree: Path, monkeypatch
):
    """An emoji beside the finding must not cost the user the whole report."""
    (tree / "emoji.py").write_text("x = '\U0001f642\u200b'\n", encoding="utf-8")
    console = FakeConsole("cp1252")
    monkeypatch.setattr(cli.sys, "stdout", console)

    code = cli.main(["scan", "emoji.py"])
    out = "".join(console.written)

    assert code == 1
    assert "U+200B" in out
    assert "\\U0001f642" in out


# --- --config / --no-config and the allowlist (SPEC section 6) ---------------
#
# The `tree` fixture holds three files; a config written into it is a fourth,
# and it is scanned like anything else. The counts below include it.


def test_config_exclude_is_applied(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text('exclude = ["src/**"]\n', encoding="utf-8")
    code, out, _ = run(capsys, "scan", ".")
    assert code == 0
    assert "2 files scanned" in out


def test_no_config_ignores_the_file(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text('exclude = ["src/**"]\n', encoding="utf-8")
    code, out, _ = run(capsys, "scan", ".", "--no-config")
    assert code == 1
    assert "U+202E" in out


def test_explicit_config_is_used(tree: Path, capsys):
    (tree / "elsewhere.toml").write_text('exclude = ["src/**"]\n', encoding="utf-8")
    code, out, _ = run(capsys, "scan", ".", "--config", "elsewhere.toml")
    assert code == 0
    assert "2 files scanned" in out


def test_config_and_no_config_together_are_a_usage_error(tree: Path):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["scan", ".", "--config", "ghostchars.toml", "--no-config"])
    assert exit_info.value.code == 2


def test_cli_exclude_adds_to_the_config_exclude(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        'exclude = ["**/*.min.js"]\n', encoding="utf-8"
    )
    code, out, _ = run(capsys, "scan", ".", "--exclude", "src/auth.py")
    assert code == 0
    assert "2 files scanned" in out


def test_cli_include_adds_to_the_config_include(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        'include = ["src/auth.py"]\n', encoding="utf-8"
    )
    code, out, _ = run(capsys, "scan", ".", "--include", "**/*.min.js")
    assert code == 1
    assert "2 files scanned" in out
    assert "U+202E" in out
    assert "U+00A0" in out


def test_config_max_file_size_skips_a_large_file(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text("max-file-size = 4\n", encoding="utf-8")
    code, out, _ = run(capsys, "scan", ".")
    assert code == 0
    assert "too-large" in out


# --- The allowlist suppresses a finding entirely -----------------------------
#
# These scan `src/auth.py` alone: `app.min.js` carries an unrelated U+00A0 that
# would hold the run at exit 1 whatever the allowlist says about U+202E.


def test_allowed_codepoint_is_absent_from_output_counts_and_exit_code(
    tree: Path, capsys
):
    (tree / "ghostchars.toml").write_text(
        '[allow]\n"U+202E" = ["src/**"]\n', encoding="utf-8"
    )
    code, out, _ = run(capsys, "scan", "src/auth.py")
    assert code == 0
    assert "U+202E" not in out
    assert "no findings" in out


def test_allowed_codepoint_is_absent_from_json(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        '[allow]\n"U+202E" = ["src/**"]\n', encoding="utf-8"
    )
    code, out, _ = run(capsys, "scan", "src/auth.py", "--json")
    assert code == 0
    payload = json.loads(out)
    assert payload["findings"] == []
    assert payload["summary"]["errors"] == 0
    # The file was still scanned; only the finding is gone.
    assert payload["summary"]["files_scanned"] == 1


def test_the_allowlist_is_scoped_to_its_paths(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        '[allow]\n"U+202E" = ["docs/**"]\n', encoding="utf-8"
    )
    code, out, _ = run(capsys, "scan", "src/auth.py")
    assert code == 1
    assert "U+202E" in out


def test_allow_globs_are_relative_to_the_config_not_cwd(
    tree: Path, capsys, monkeypatch
):
    """Config at the root allows `src/**`; the scan runs from inside `src/`."""
    (tree / "ghostchars.toml").write_text(
        '[allow]\n"U+202E" = ["src/**"]\n', encoding="utf-8"
    )
    monkeypatch.chdir(tree / "src")
    code, out, _ = run(capsys, "scan", "auth.py")
    assert code == 0
    assert "U+202E" not in out


# --- Config errors are exit 2 with a message, never a traceback --------------


def test_malformed_config_is_a_usage_error(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text("exclude = [\n", encoding="utf-8")
    code, _, err = run(capsys, "scan", ".")
    assert code == 2
    assert "ghostchars.toml" in err
    assert "Traceback" not in err


def test_bad_codepoint_key_is_a_usage_error(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        '[allow]\n"U+ZZZZ" = ["src/**"]\n', encoding="utf-8"
    )
    code, _, err = run(capsys, "scan", ".")
    assert code == 2
    assert "U+ZZZZ" in err


def test_unknown_config_key_is_a_usage_error(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text("nonsense = 1\n", encoding="utf-8")
    code, _, err = run(capsys, "scan", ".")
    assert code == 2
    assert "nonsense" in err


def test_bad_max_file_size_is_a_usage_error(tree: Path, capsys):
    (tree / "ghostchars.toml").write_text(
        'max-file-size = "5 bananas"\n', encoding="utf-8"
    )
    code, _, err = run(capsys, "scan", ".")
    assert code == 2
    assert "max-file-size" in err


def test_a_missing_explicit_config_is_a_usage_error(tree: Path, capsys):
    code, _, err = run(capsys, "scan", ".", "--config", "nope.toml")
    assert code == 2
    assert "nope.toml" in err


# --- `fix` (SPEC sections 3, 4 and 10) ---------------------------------------

ZWSP = "a\u200bb\n"
JOINER = "a\u200db\n"
STRING_NBSP = 'x = "a\u00a0b"\n'


@pytest.fixture
def fixable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tree whose files cover one case each: fixable, flagged, report-only."""
    (tmp_path / "plain.py").write_text(NBSP, encoding="utf-8")
    (tmp_path / "zw.py").write_text(ZWSP, encoding="utf-8")
    (tmp_path / "bidi.py").write_text(BIDI, encoding="utf-8")
    (tmp_path / "joiner.py").write_text(JOINER, encoding="utf-8")
    (tmp_path / "notes.md").write_text(NBSP, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_fix_applies_class_b_and_class_c_by_default(fixable: Path, capsys):
    code, out, _ = run(capsys, "fix", "plain.py", "zw.py")
    assert code == 0
    assert read(fixable / "plain.py") == "x = 1\n"
    assert read(fixable / "zw.py") == "ab\n"
    assert "2 characters fixed in 2 files" in out


def test_fix_leaves_bidi_alone_and_exits_1(fixable: Path, capsys):
    code, out, _ = run(capsys, "fix", "bidi.py")
    assert code == 1
    assert read(fixable / "bidi.py") == BIDI
    assert "U+202E" in out
    assert "0 characters fixed in 0 files" in out


def test_fix_bidi_removes_it_and_exits_0(fixable: Path, capsys):
    code, _, _ = run(capsys, "fix", "bidi.py", "--fix-bidi")
    assert code == 0
    assert read(fixable / "bidi.py") == 'if role != "user":\n'


def test_fix_leaves_joiners_alone_without_the_flag(fixable: Path, capsys):
    code, out, _ = run(capsys, "fix", "joiner.py")
    assert code == 1
    assert read(fixable / "joiner.py") == JOINER
    assert "U+200D" in out


def test_fix_joiners_removes_them(fixable: Path, capsys):
    code, _, _ = run(capsys, "fix", "joiner.py", "--fix-joiners")
    assert code == 0
    assert read(fixable / "joiner.py") == "ab\n"


def test_fix_reports_class_c_in_a_string_instead_of_fixing_it(fixable: Path, capsys):
    (fixable / "s.py").write_text(STRING_NBSP, encoding="utf-8")
    code, out, _ = run(capsys, "fix", "s.py")
    assert code == 1
    assert read(fixable / "s.py") == STRING_NBSP
    assert "string literal" in out


def test_fix_in_strings_applies_it(fixable: Path, capsys):
    (fixable / "s.py").write_text(STRING_NBSP, encoding="utf-8")
    code, _, _ = run(capsys, "fix", "s.py", "--fix-in-strings")
    assert code == 0
    assert read(fixable / "s.py") == 'x = "a b"\n'


def test_fix_is_report_only_for_class_c_in_markdown(fixable: Path, capsys):
    code, _, _ = run(capsys, "fix", "notes.md")
    assert code == 1
    assert read(fixable / "notes.md") == NBSP


def test_fix_on_a_clean_tree_exits_0(fixable: Path, capsys):
    (fixable / "clean.py").write_text("x = 1\n", encoding="utf-8")
    code, out, _ = run(capsys, "fix", "clean.py")
    assert code == 0
    assert "0 characters fixed in 0 files" in out


def test_fix_only_reports_what_it_left_behind(fixable: Path, capsys):
    """A character `fix` removed must not also be reported: the work is done."""
    code, out, _ = run(capsys, "fix", "zw.py")
    assert code == 0
    assert "U+200B" not in out


def test_fix_respects_class_filtering(fixable: Path, capsys):
    run(capsys, "fix", "plain.py", "--class", "B")
    assert read(fixable / "plain.py") == NBSP


def test_fix_respects_exclude(fixable: Path, capsys):
    run(capsys, "fix", ".", "--exclude", "plain.py")
    assert read(fixable / "plain.py") == NBSP


def test_fix_json_output_is_valid_json_on_stdout(fixable: Path, capsys):
    code, out, err = run(capsys, "fix", "bidi.py", "--json")
    assert code == 1
    payload = json.loads(out)
    assert payload["findings"][0]["codepoint"] == "U+202E"
    assert "0 characters fixed" in err


# --- --diff ------------------------------------------------------------------


def test_diff_writes_nothing(fixable: Path, capsys):
    code, out, _ = run(capsys, "fix", "plain.py", "--diff")
    assert code == 0
    assert read(fixable / "plain.py") == NBSP
    assert "--- a/plain.py" in out
    assert "+x = 1" in out


def test_diff_puts_the_report_on_stderr(fixable: Path, capsys):
    _, out, err = run(capsys, "fix", "bidi.py", "plain.py", "--diff")
    assert "U+202E" in err
    assert "U+202E" not in out
    assert "nothing written" in err


def test_diff_of_a_clean_tree_prints_nothing_on_stdout(fixable: Path, capsys):
    (fixable / "clean.py").write_text("x = 1\n", encoding="utf-8")
    code, out, _ = run(capsys, "fix", "clean.py", "--diff")
    assert code == 0
    assert out == ""


def test_diff_never_emits_the_raw_character(fixable: Path, capsys):
    _, out, _ = run(capsys, "fix", "plain.py", "--diff")
    assert "\u00a0" not in out


# --- SPEC section 10, end to end ---------------------------------------------


def test_fix_through_the_cli_preserves_crlf_and_the_bom(fixable: Path, capsys):
    path = fixable / "w.py"
    path.write_bytes("\ufeffx =\u00a01\r\ny = 2\r\n".encode())
    code, _, _ = run(capsys, "fix", "w.py")
    assert code == 0
    assert path.read_bytes() == "\ufeffx = 1\r\ny = 2\r\n".encode()


def test_fix_through_the_cli_is_idempotent(fixable: Path, capsys):
    path = fixable / "w.py"
    path.write_bytes("\ufeffa\u00a0b\u200bc\r\nd\u202ee".encode())
    run(capsys, "fix", "w.py")
    once = path.read_bytes()
    run(capsys, "fix", "w.py")
    assert path.read_bytes() == once


def test_fix_does_not_touch_a_file_it_has_nothing_to_change(fixable: Path, capsys):
    path = fixable / "clean.py"
    path.write_text("x = 1\n", encoding="utf-8")
    before = path.stat().st_mtime_ns
    run(capsys, "fix", "clean.py")
    assert path.stat().st_mtime_ns == before


# --- --staged (SPEC section 4) ------------------------------------------------

HAS_GIT = shutil.which("git") is not None


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def staged_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with one staged finding and one unstaged one."""
    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "staged.py").write_text(BIDI, encoding="utf-8")
    (tmp_path / "unstaged.py").write_text(NBSP, encoding="utf-8")
    git(tmp_path, "add", "src/staged.py")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_scan_staged_reports_only_staged_files(staged_tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "--staged")
    assert code == 1
    assert "U+202E" in out
    assert "unstaged.py" not in out
    assert "1 file scanned" in out


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_scan_staged_exits_0_when_nothing_is_staged(staged_tree: Path, capsys):
    git(staged_tree, "reset", "-q")
    code, out, _ = run(capsys, "scan", "--staged")
    assert code == 0
    assert "no findings" in out


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_fix_staged_rewrites_only_staged_files(staged_tree: Path, capsys):
    (staged_tree / "src" / "fixable.py").write_text(NBSP, encoding="utf-8")
    git(staged_tree, "add", "src/fixable.py")
    run(capsys, "fix", "--staged")
    assert (staged_tree / "src" / "fixable.py").read_text(encoding="utf-8") == "x = 1\n"
    assert (staged_tree / "unstaged.py").read_text(encoding="utf-8") == NBSP


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_is_restricted_by_an_explicit_path(staged_tree: Path, capsys):
    (staged_tree / "other.py").write_text(NBSP, encoding="utf-8")
    git(staged_tree, "add", "other.py")
    code, out, _ = run(capsys, "scan", "--staged", "src")
    assert code == 1
    assert "staged.py" in out
    assert "other.py" not in out


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_still_honours_exclude(staged_tree: Path, capsys):
    code, out, _ = run(capsys, "scan", "--staged", "--exclude", "**/staged.py")
    assert code == 0
    assert "U+202E" not in out


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_from_a_subdirectory_stays_inside_it(
    staged_tree: Path, capsys, monkeypatch
):
    (staged_tree / "root.py").write_text(NBSP, encoding="utf-8")
    git(staged_tree, "add", "root.py")
    monkeypatch.chdir(staged_tree / "src")
    code, out, _ = run(capsys, "scan", "--staged")
    assert code == 1
    assert "root.py" not in out


def test_staged_outside_a_git_repository_is_a_usage_error(
    tmp_path: Path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    code, _, err = run(capsys, "scan", "--staged")
    assert code == 2
    assert "git repository" in err
    assert "Traceback" not in err

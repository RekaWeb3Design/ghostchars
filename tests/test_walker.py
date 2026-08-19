"""Tests for file traversal (SPEC section 7)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from ghostchars import walker
from ghostchars.walker import SkippedFile, SkipReason, TextFile

HAS_GIT = shutil.which("git") is not None


def walk(*paths: Path, **kwargs) -> list[TextFile | SkippedFile]:
    return list(walker.walk(paths, **kwargs))


def texts(results) -> dict[str, str]:
    return {r.path.name: r.text for r in results if isinstance(r, TextFile)}


def skips(results) -> dict[str, SkipReason]:
    return {r.path.name: r.reason for r in results if isinstance(r, SkippedFile)}


def make_repo(root: Path, gitignore: str = "") -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
    if gitignore:
        (root / ".gitignore").write_text(gitignore, encoding="utf-8")


# --- Decoding ----------------------------------------------------------------


def test_walking_a_single_file_yields_its_text(fixtures: Path):
    results = walk(fixtures / "clean.py")
    assert len(results) == 1
    assert isinstance(results[0], TextFile)
    assert results[0].path == fixtures / "clean.py"
    assert (
        results[0].text
        == "# an ordinary source file\ndef add(a, b):\n    return a + b\n"
    )


def test_crlf_line_endings_are_preserved_verbatim(fixtures: Path):
    (text,) = [r.text for r in walk(fixtures / "crlf.txt")]
    assert "\r\n" in text
    assert text.count("\r\n") == 3
    assert text == "first line\r\nvalue:\u00a0here\r\nthird line\r\n"


def test_a_bom_is_kept_in_the_decoded_text(fixtures: Path):
    """utf-8, not utf-8-sig: the scanner has to be able to see the BOM."""
    (text,) = [r.text for r in walk(fixtures / "bom.py")]
    assert text.startswith("\ufeff")


def test_undecodable_file_is_skipped_not_raised(fixtures: Path):
    results = walk(fixtures / "undecodable.bin")
    assert len(results) == 1
    assert isinstance(results[0], SkippedFile)
    assert results[0].reason is SkipReason.UNDECODABLE
    assert results[0].reason.value == "undecodable"


def test_walking_the_whole_fixture_directory(fixtures: Path):
    results = walk(fixtures)
    found = texts(results)
    assert {
        "clean.py",
        "crlf.txt",
        "bom.py",
        "feff_mid.txt",
        "multibyte_col.py",
        "bidi.py",
        "tags.txt",
    } <= set(found)
    assert skips(results)["undecodable.bin"] is SkipReason.UNDECODABLE
    assert skips(results)["binary.bin"] is SkipReason.BINARY


# --- Binary detection --------------------------------------------------------


def test_null_byte_in_first_8kb_is_binary(fixtures: Path):
    results = walk(fixtures / "binary.bin")
    assert skips(results) == {"binary.bin": SkipReason.BINARY}


def test_null_byte_after_8kb_is_not_binary(fixtures: Path):
    """SPEC section 7 scopes the sniff to the first 8 KB, so this one decodes."""
    results = walk(fixtures / "late_null.bin")
    assert not skips(results)
    assert texts(results)["late_null.bin"].endswith("\x00")


def test_binary_sniff_window_is_8kb():
    assert walker.BINARY_SNIFF_BYTES == 8 * 1024


def test_empty_file_is_not_binary(tmp_path: Path):
    (tmp_path / "empty.txt").write_bytes(b"")
    results = walk(tmp_path)
    assert texts(results) == {"empty.txt": ""}


# --- Binary by extension (SPEC section 7) ------------------------------------
#
# The point of the extension list is that the bytes are never read. Every file
# below is valid UTF-8 with no null byte, so the content sniff alone would let
# it through: only the name can be what skipped it.


@pytest.mark.parametrize("extension", sorted(walker.BINARY_EXTENSIONS))
def test_known_binary_extensions_are_skipped_without_reading(
    tmp_path: Path, extension: str
):
    name = f"asset{extension}"
    (tmp_path / name).write_text("plain text, no null byte\n", encoding="utf-8")
    results = walk(tmp_path)
    assert skips(results) == {name: SkipReason.BINARY}
    assert not texts(results)


def test_the_binary_extension_list_matches_the_spec():
    assert (
        frozenset(
            {
                ".png",
                ".jpg",
                ".jpeg",
                ".gif",
                ".webp",
                ".ico",
                ".pdf",
                ".zip",
                ".gz",
                ".woff",
                ".woff2",
                ".ttf",
                ".otf",
                ".mp4",
                ".mp3",
                ".wav",
                ".so",
                ".dll",
                ".dylib",
                ".exe",
            }
        )
        == walker.BINARY_EXTENSIONS
    )


@pytest.mark.parametrize("name", ["PHOTO.PNG", "Archive.Zip", "font.WOFF2"])
def test_binary_extensions_match_case_insensitively(tmp_path: Path, name: str):
    (tmp_path / name).write_text("text\n", encoding="utf-8")
    assert skips(walk(tmp_path)) == {name: SkipReason.BINARY}


def test_the_extension_check_comes_before_the_size_cap(tmp_path: Path):
    """Skipped before the file is stat-ed, let alone read."""
    (tmp_path / "big.png").write_bytes(b"x" * 4096)
    assert skips(walk(tmp_path, max_file_size=16)) == {"big.png": SkipReason.BINARY}


def test_an_explicitly_named_binary_file_is_still_skipped(tmp_path: Path):
    target = tmp_path / "logo.png"
    target.write_text("text\n", encoding="utf-8")
    assert skips(walk(target)) == {"logo.png": SkipReason.BINARY}


def test_only_the_final_suffix_counts(tmp_path: Path):
    for name in ("notes.png.md", "readme.pngx", "png", "plain.txt"):
        (tmp_path / name).write_text("text\n", encoding="utf-8")
    assert set(texts(walk(tmp_path))) == {
        "notes.png.md",
        "readme.pngx",
        "png",
        "plain.txt",
    }


def test_a_compound_suffix_is_matched_on_its_last_part(tmp_path: Path):
    (tmp_path / "archive.tar.gz").write_text("text\n", encoding="utf-8")
    assert skips(walk(tmp_path)) == {"archive.tar.gz": SkipReason.BINARY}


def test_the_null_byte_sniff_still_catches_unlisted_extensions(tmp_path: Path):
    """The extension list is an optimisation; content is still the fallback."""
    (tmp_path / "mystery.dat").write_bytes(b"header" + bytes(1) + b"payload")
    assert skips(walk(tmp_path)) == {"mystery.dat": SkipReason.BINARY}


def test_both_routes_report_the_same_reason(tmp_path: Path):
    (tmp_path / "a.png").write_text("text\n", encoding="utf-8")
    (tmp_path / "b.dat").write_bytes(bytes(1))
    reasons = {r.reason for r in walk(tmp_path) if isinstance(r, SkippedFile)}
    assert reasons == {SkipReason.BINARY}


def test_an_extension_skip_carries_a_detail(tmp_path: Path):
    (tmp_path / "a.png").write_text("text\n", encoding="utf-8")
    (skipped,) = walk(tmp_path)
    assert skipped.detail


# --- Size cap ----------------------------------------------------------------


def test_file_above_max_size_is_skipped_with_a_notice(tmp_path: Path):
    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * 2048)
    results = walk(tmp_path, max_file_size=1024)
    assert skips(results) == {"big.txt": SkipReason.TOO_LARGE}
    # A notice, not an error: the walk keeps going and nothing is raised.
    assert results[0].detail


def test_file_at_exactly_max_size_is_kept(tmp_path: Path):
    (tmp_path / "exact.txt").write_bytes(b"x" * 1024)
    results = walk(tmp_path, max_file_size=1024)
    assert set(texts(results)) == {"exact.txt"}


def test_default_max_file_size_is_5mb():
    assert walker.DEFAULT_MAX_FILE_SIZE == 5 * 1024 * 1024


# --- Hardcoded skip list -----------------------------------------------------


SKIP_DIRECTORIES = [
    ".git",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".venv",
    "vendor",
    ".ruff_cache",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
    ".next",
    ".nuxt",
    "coverage",
]


@pytest.mark.parametrize("directory", SKIP_DIRECTORIES)
def test_hardcoded_directories_are_always_skipped(tmp_path: Path, directory: str):
    (tmp_path / "kept.py").write_text("ok\n", encoding="utf-8")
    nested = tmp_path / directory / "deep"
    nested.mkdir(parents=True)
    (nested / "hidden.py").write_text("ignored\n", encoding="utf-8")
    results = walk(tmp_path)
    assert set(texts(results)) == {"kept.py"}
    assert not skips(results)


def test_skip_list_matches_the_spec():
    assert frozenset(SKIP_DIRECTORIES) == walker.SKIP_DIRECTORIES


def test_ds_store_is_skipped_by_name(tmp_path: Path):
    """The one entry in SPEC section 7's skip list that is a file."""
    (tmp_path / ".DS_Store").write_bytes(b"not source\n")
    (tmp_path / "kept.py").write_text("ok\n", encoding="utf-8")
    results = walk(tmp_path)
    assert set(texts(results)) == {"kept.py"}
    assert not skips(results)


def test_skip_file_list_matches_the_spec():
    assert frozenset({".DS_Store"}) == walker.SKIP_FILES


def test_an_explicitly_named_file_inside_a_skipped_directory_is_still_read(
    tmp_path: Path,
):
    vendored = tmp_path / "vendor" / "lib.py"
    vendored.parent.mkdir()
    vendored.write_text("explicit\n", encoding="utf-8")
    assert set(texts(walk(vendored))) == {"lib.py"}


# --- .gitignore --------------------------------------------------------------


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_gitignored_files_are_skipped_inside_a_repo(tmp_path: Path):
    make_repo(tmp_path, "ignored.py\nlogs/\n")
    (tmp_path / "kept.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("no\n", encoding="utf-8")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "run.txt").write_text("no\n", encoding="utf-8")
    assert set(texts(walk(tmp_path))) == {"kept.py", ".gitignore"}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_gitignore_can_be_turned_off(tmp_path: Path):
    make_repo(tmp_path, "ignored.py\n")
    (tmp_path / "kept.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("no\n", encoding="utf-8")
    found = set(texts(walk(tmp_path, respect_gitignore=False)))
    assert found == {"kept.py", "ignored.py", ".gitignore"}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_nested_gitignore_is_respected(tmp_path: Path):
    make_repo(tmp_path)
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / ".gitignore").write_text("*.gen.py\n", encoding="utf-8")
    (sub / "a.py").write_text("ok\n", encoding="utf-8")
    (sub / "b.gen.py").write_text("no\n", encoding="utf-8")
    assert set(texts(walk(sub))) == {"a.py", ".gitignore"}


def test_outside_a_git_repo_nothing_is_ignored(tmp_path: Path):
    (tmp_path / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("still read\n", encoding="utf-8")
    assert "ignored.py" in texts(walk(tmp_path))


# --- Ordering and errors -----------------------------------------------------


def test_results_are_deterministically_ordered(tmp_path: Path):
    for name in ("c.py", "a.py", "b.py"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "d.py").write_text("x\n", encoding="utf-8")
    names = [r.path.name for r in walk(tmp_path)]
    assert names == [*sorted(names[:3]), "d.py"]
    assert walk(tmp_path) == walk(tmp_path)


def test_missing_path_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        walk(tmp_path / "nope.py")


def test_duplicate_paths_are_yielded_once(fixtures: Path):
    results = walk(fixtures / "clean.py", fixtures / "clean.py")
    assert len(results) == 1


# --- Staged files (SPEC section 4) -------------------------------------------


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def commit(root: Path, message: str = "first") -> None:
    """Commit what is staged, without depending on the user's git identity."""
    git(
        root,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        message,
    )


def staged(cwd: Path) -> set[str]:
    return {p.name for p in walker.staged_files(cwd)}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_lists_what_is_staged(tmp_path: Path):
    make_repo(tmp_path)
    (tmp_path / "added.py").write_text("x\n", encoding="utf-8")
    (tmp_path / "untracked.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", "added.py")
    assert staged(tmp_path) == {"added.py"}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_returns_absolute_paths_that_exist(tmp_path: Path):
    make_repo(tmp_path)
    (tmp_path / "added.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", "added.py")
    (path,) = walker.staged_files(tmp_path)
    assert path.is_absolute()
    assert path.read_text(encoding="utf-8") == "x\n"


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_ignores_unstaged_changes(tmp_path: Path):
    make_repo(tmp_path)
    (tmp_path / "tracked.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", "tracked.py")
    commit(tmp_path)
    (tmp_path / "tracked.py").write_text("y\n", encoding="utf-8")
    assert staged(tmp_path) == set()


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_excludes_a_staged_deletion(tmp_path: Path):
    """--diff-filter=ACM: a deleted file has nothing left to scan."""
    make_repo(tmp_path)
    (tmp_path / "gone.py").write_text("x\n", encoding="utf-8")
    (tmp_path / "kept.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    commit(tmp_path)
    git(tmp_path, "rm", "-q", "gone.py")
    (tmp_path / "kept.py").write_text("y\n", encoding="utf-8")
    git(tmp_path, "add", "kept.py")
    assert staged(tmp_path) == {"kept.py"}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_is_empty_when_nothing_is_staged(tmp_path: Path):
    make_repo(tmp_path)
    (tmp_path / "untracked.py").write_text("x\n", encoding="utf-8")
    assert walker.staged_files(tmp_path) == []


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_are_repository_wide_from_a_subdirectory(tmp_path: Path):
    """git lists paths from the repository root, not the invocation directory."""
    make_repo(tmp_path)
    sub = tmp_path / "sub"
    sub.mkdir()
    (tmp_path / "root.py").write_text("x\n", encoding="utf-8")
    (sub / "leaf.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    assert staged(sub) == {"root.py", "leaf.py"}


@pytest.mark.skipif(not HAS_GIT, reason="git is not installed")
def test_staged_files_skips_a_staged_file_removed_from_the_worktree(tmp_path: Path):
    """Staged as an addition, then deleted without staging the deletion."""
    make_repo(tmp_path)
    (tmp_path / "vanished.py").write_text("x\n", encoding="utf-8")
    (tmp_path / "kept.py").write_text("x\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    (tmp_path / "vanished.py").unlink()
    assert staged(tmp_path) == {"kept.py"}


def test_staged_files_outside_a_repository_raises(tmp_path: Path):
    with pytest.raises(walker.GitError) as error:
        walker.staged_files(tmp_path)
    assert "git repository" in str(error.value)


def test_staged_files_raises_when_git_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(walker.shutil, "which", lambda _name: None)
    with pytest.raises(walker.GitError) as error:
        walker.staged_files(tmp_path)
    assert "git is not on PATH" in str(error.value)

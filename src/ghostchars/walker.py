"""File traversal (SPEC section 7).

Yields decodable text files from the given paths. Anything that cannot be
scanned - binary, oversized, undecodable, unreadable - comes back as a
``SkippedFile`` with a reason instead of raising, so one bad file never fails
the run.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

__all__ = [
    "BINARY_EXTENSIONS",
    "BINARY_SNIFF_BYTES",
    "DEFAULT_MAX_FILE_SIZE",
    "SKIP_DIRECTORIES",
    "SKIP_FILES",
    "GitError",
    "SkipReason",
    "SkippedFile",
    "TextFile",
    "WalkResult",
    "staged_files",
    "walk",
]

#: Null byte inside this window means the file is binary.
BINARY_SNIFF_BYTES = 8 * 1024

#: Files larger than this are skipped with a notice. Overridable per call; the
#: config key that will eventually feed it is SPEC section 6's `max-file-size`.
DEFAULT_MAX_FILE_SIZE = 5 * 1024 * 1024

#: Directory names never descended into, git repository or not. Caches, build
#: output, and vendored trees: none of it is source anybody reviews, and a
#: `.venv` or a `node_modules` alone can outweigh the repository it sits in.
SKIP_DIRECTORIES = frozenset(
    {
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
    }
)

#: File names never scanned. The skip list of SPEC section 7 is otherwise all
#: directories; this is the one entry that is a file.
SKIP_FILES = frozenset({".DS_Store"})

#: Suffixes that mean "binary" without reading a byte. This is an optimisation,
#: not the correctness rule - `BINARY_SNIFF_BYTES` below is still what decides
#: for everything not on this list, and nothing here is trusted to be the only
#: thing between a binary file and the scanner. What it buys is not reading
#: megabytes of image and archive data to reach the verdict the sniff would
#: have reached anyway. Compared case-insensitively.
BINARY_EXTENSIONS = frozenset(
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


class GitError(Exception):
    """Git was needed and could not answer.

    Only ``--staged`` raises this: everywhere else git is an optimisation and
    its absence simply means nothing is ignored. SPEC section 5 makes it exit
    code 2 - a request that cannot be honoured is a usage error, not a clean run.
    """


class SkipReason(Enum):
    """Why a file was not scanned. The value is what SPEC section 8 prints."""

    BINARY = "binary"
    TOO_LARGE = "too-large"
    UNDECODABLE = "undecodable"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class TextFile:
    """A file that decoded cleanly as UTF-8."""

    path: Path
    #: Decoded with plain ``utf-8``, never ``utf-8-sig``: a leading BOM stays in
    #: the text so the scanner can apply the U+FEFF offset rule itself.
    text: str


@dataclass(frozen=True, slots=True)
class SkippedFile:
    """A file that was found but not scanned."""

    path: Path
    reason: SkipReason
    detail: str = ""


WalkResult = TextFile | SkippedFile


def walk(
    paths: Iterable[str | os.PathLike[str]],
    *,
    max_file_size: int = DEFAULT_MAX_FILE_SIZE,
    respect_gitignore: bool = True,
) -> Iterator[WalkResult]:
    """Yield one result per file found under ``paths``.

    Directories are walked in sorted order. ``SKIP_DIRECTORIES`` and, inside a
    git repository, ``.gitignore`` apply to entries discovered by that walk; a
    file named explicitly on the command line is always read.

    Raises ``FileNotFoundError`` if a given path does not exist (SPEC section 5
    treats that as a usage error, exit code 2).
    """
    seen: set[Path] = set()
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            yield from _walk_directory(path, max_file_size, respect_gitignore, seen)
        elif path.is_file():
            yield from _visit(path, max_file_size, seen)
        else:
            raise FileNotFoundError(path)


def _walk_directory(
    root: Path,
    max_file_size: int,
    respect_gitignore: bool,
    seen: set[Path],
) -> Iterator[WalkResult]:
    ignores = _GitIgnore(root) if respect_gitignore else _GitIgnore(None)
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRECTORIES)
        candidates = [here / name for name in dirnames] + [
            here / name for name in sorted(filenames)
        ]
        ignored = ignores.ignored(candidates)
        dirnames[:] = [d for d in dirnames if (here / d) not in ignored]
        for name in sorted(filenames):
            child = here / name
            if name not in SKIP_FILES and child not in ignored:
                yield from _visit(child, max_file_size, seen)


def _visit(path: Path, max_file_size: int, seen: set[Path]) -> Iterator[WalkResult]:
    key = _identity(path)
    if key in seen:
        return
    seen.add(key)
    yield _read(path, max_file_size)


def _identity(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _read(path: Path, max_file_size: int) -> WalkResult:
    # By name first, before the file is opened or even stat-ed.
    suffix = path.suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        return SkippedFile(path, SkipReason.BINARY, f"{suffix} is a binary format")

    try:
        size = path.stat().st_size
        if size > max_file_size:
            return SkippedFile(
                path,
                SkipReason.TOO_LARGE,
                f"{size} bytes exceeds the {max_file_size} byte limit",
            )
        data = path.read_bytes()
    except OSError as exc:
        return SkippedFile(path, SkipReason.UNREADABLE, str(exc))

    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return SkippedFile(path, SkipReason.BINARY, "null byte in the first 8 KB")

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return SkippedFile(path, SkipReason.UNDECODABLE, str(exc))
    return TextFile(path, text)


class _GitIgnore:
    """`.gitignore` matching, delegated to git itself.

    Reimplementing gitignore semantics (anchoring, negation, `**`, per-directory
    files) would be its own source of bugs, and the core has no dependencies to
    do it with. If the path is not in a repository, or git is not installed,
    nothing is ignored.
    """

    def __init__(self, root: Path | None) -> None:
        self._repo: Path | None = _repo_root(root) if root is not None else None

    def ignored(self, paths: list[Path]) -> set[Path]:
        if self._repo is None or not paths:
            return set()
        relative: dict[str, Path] = {}
        for path in paths:
            try:
                relative[path.resolve().relative_to(self._repo).as_posix()] = path
            except (OSError, ValueError):
                continue
        if not relative:
            return set()
        result = _git(
            self._repo,
            "check-ignore",
            "-z",
            "--stdin",
            stdin="\0".join(relative).encode("utf-8"),
        )
        if result is None:
            return set()
        return {
            relative[name] for name in result.split("\0") if name and name in relative
        }


def _repo_root(path: Path) -> Path | None:
    output = _git(path, "rev-parse", "--show-toplevel")
    if not output:
        return None
    try:
        return Path(output.strip()).resolve()
    except OSError:
        return None


def _git(cwd: Path, *args: str, stdin: bytes | None = None) -> str | None:
    """Run a git command, returning stdout, or None if git could not answer."""
    try:
        # Fixed argv, no shell.
        completed = subprocess.run(
            ["git", "-C", str(cwd), *args],
            input=stdin,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None  # git is not installed
    if completed.returncode not in (0, 1):
        return None  # not a repository, or git refused
    return completed.stdout.decode("utf-8", errors="replace")


def staged_files(cwd: str | os.PathLike[str] | None = None) -> list[Path]:
    """The files git reports as staged, as absolute paths (SPEC section 4).

    ``git diff --cached --name-only --diff-filter=ACM``: added, copied and
    modified. Deletions and renames-away are excluded because there is no file
    left at that path to scan. Paths come back relative to the repository root,
    so the list is repository-wide however deep ``cwd`` sits.

    A staged path with nothing at it in the worktree - staged as an addition and
    then deleted - is left out rather than reported as unreadable: the pre-commit
    case must not fail on a file the user has already thrown away.

    Raises ``GitError`` if ``cwd`` is not inside a git repository, or if git is
    not installed.
    """
    here = Path.cwd() if cwd is None else Path(cwd)
    if shutil.which("git") is None:
        raise GitError("--staged needs git, and git is not on PATH")
    repo = _repo_root(here)
    if repo is None:
        raise GitError(f"--staged needs a git repository: {here} is not inside one")
    # -z on top of the documented command: NUL-separated output, so a filename
    # with a quote, a newline or a non-ASCII byte in it survives the round trip.
    output = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACM", "-z")
    if output is None:
        raise GitError(f"git could not list the staged files in {repo}")
    paths = [repo / name for name in output.split("\0") if name]
    return [path for path in paths if path.is_file()]

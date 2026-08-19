"""The command line (SPEC sections 4 and 5).

`scan` detects and reports. `fix` does the same and then rewrites what it is
allowed to rewrite, reporting whatever it left behind - so the listing `fix`
prints is the work still waiting for a human, not the work it did.

Exit codes are SPEC section 5: 0 clean (or `fix` resolved everything), 1
findings remain, 2 usage error, 3 internal error. Skipped files and `notice`
findings never change the code.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from . import config, fixer, reporter, scanner, walker
from .charset import CharClass

__all__ = ["main"]

_PROGRAM = "ghostchars"

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. Returns the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args, parser)
    except (config.ConfigError, walker.GitError) as exc:
        print(f"{_PROGRAM}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except FileNotFoundError as exc:
        print(f"{_PROGRAM}: no such file or directory: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print(f"{_PROGRAM}: interrupted", file=sys.stderr)
        return EXIT_INTERNAL
    except Exception as exc:  # the top-level backstop
        print(f"{_PROGRAM}: internal error: {exc!r}", file=sys.stderr)
        return EXIT_INTERNAL


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=_PROGRAM,
        description=(
            "Find invisible and deceptive Unicode characters in source files."
        ),
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    scan = subcommands.add_parser(
        "scan", help="Detect only. Never writes.", description="Detect only."
    )
    _add_common_arguments(scan)

    fix = subcommands.add_parser(
        "fix",
        help="Detect and rewrite files.",
        description=(
            "Detect and rewrite files. Bidirectional controls, joiners and "
            "variation selectors are reported rather than rewritten unless a "
            "flag below says otherwise."
        ),
    )
    _add_common_arguments(fix)
    fix.add_argument(
        "--fix-bidi",
        action="store_true",
        help="Also remove class A bidirectional controls.",
    )
    fix.add_argument(
        "--fix-joiners",
        action="store_true",
        help="Also remove U+200C and U+200D.",
    )
    fix.add_argument(
        "--fix-in-strings",
        action="store_true",
        help="Apply class C replacements inside apparent string literals.",
    )
    fix.add_argument(
        "--diff",
        action="store_true",
        help=(
            "Print a unified diff on stdout and write nothing. The report goes "
            "to stderr so that stdout is the diff alone."
        ),
    )
    return parser


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    """The flags SPEC section 4 marks as applying to both subcommands."""
    parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        metavar="PATH",
        help="Files or directories to process (default: the current directory).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable output on stdout.",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help=(
            "Only process files staged in git. Any PATH given alongside it "
            "narrows that set. Outside a git repository this is a usage error."
        ),
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="GLOB",
        help="Only process paths matching GLOB. Repeatable.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Skip paths matching GLOB. Repeatable, and wins over --include.",
    )
    configuration = parser.add_mutually_exclusive_group()
    configuration.add_argument(
        "--config",
        metavar="PATH",
        help="Use this config file instead of discovering one.",
    )
    configuration.add_argument(
        "--no-config",
        action="store_true",
        help="Ignore config files entirely.",
    )
    parser.add_argument(
        "--class",
        dest="classes",
        action="append",
        default=[],
        metavar="A,B,C",
        help="Restrict to the given character classes. Repeatable.",
    )


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    classes = _parse_classes(args.classes, parser)
    # SPEC section 6: config first, then the CLI on top. --include/--exclude add
    # to the config's lists; everything else on the command line replaces.
    settings = config.resolve(explicit=args.config, no_config=args.no_config).with_cli(
        include=args.include, exclude=args.exclude
    )
    fixing = args.command == "fix"
    options = (
        fixer.Options(
            fix_bidi=args.fix_bidi,
            fix_joiners=args.fix_joiners,
            fix_in_strings=args.fix_in_strings,
        )
        if fixing
        else fixer.Options()
    )

    findings: list[scanner.Finding] = []
    skipped: list[walker.SkippedFile] = []
    diffs: list[str] = []
    files_scanned = 0
    characters_fixed = 0
    files_changed = 0

    for result in walker.walk(_paths(args), max_file_size=settings.max_file_size):
        if not _selected(result.path, settings.include, settings.exclude):
            continue
        if isinstance(result, walker.SkippedFile):
            skipped.append(result)
            continue
        files_scanned += 1
        found = _findings(result, classes, settings)
        if not fixing:
            findings.extend(found)
            continue
        outcome = fixer.fix_file(result, found, options=options)
        # `fix` reports what it left behind: the applied findings are gone from
        # the file, and reporting them would fail a build over work already done.
        findings.extend(outcome.remaining)
        characters_fixed += len(outcome.applied)
        if outcome.changed:
            files_changed += 1
            if args.diff:
                diffs.append(fixer.diff(outcome))
            else:
                fixer.write(outcome)

    report = reporter.Report(
        findings=tuple(findings),
        skipped=tuple(skipped),
        files_scanned=files_scanned,
    )
    _emit(
        report,
        args,
        diffs="".join(diffs),
        fixed=characters_fixed,
        files_changed=files_changed,
        fixing=fixing,
    )
    # SPEC section 5: notices are printed like anything else but never change
    # the exit code, so a report holding nothing but them still exits 0.
    return EXIT_FINDINGS if report.has_actionable_findings else EXIT_CLEAN


def _paths(args: argparse.Namespace) -> list[str] | list[Path]:
    """What to walk: the given paths, or the staged files within them.

    ``--staged`` is a restriction, so a PATH given with it narrows the staged
    set rather than being ignored - and the default PATH of `.` makes a run from
    a subdirectory stay inside it, exactly as it does without the flag.
    """
    if not args.staged:
        return list(args.paths)
    return [path for path in walker.staged_files() if _under(path, args.paths)]


def _under(path: Path, roots: Sequence[str]) -> bool:
    """Is ``path`` one of ``roots``, or inside one of them?"""
    target = _absolute(path)
    for raw in roots:
        root = _absolute(Path(raw))
        if target == root or root in target.parents:
            return True
    return False


def _absolute(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _findings(
    result: walker.TextFile,
    classes: frozenset[CharClass],
    settings: config.Config,
) -> list[scanner.Finding]:
    return [
        finding
        for finding in scanner.scan_file(result)
        if finding.char.char_class in classes
        # An allowlisted character is gone: not printed, not counted, and
        # unable to reach the exit code (SPEC section 6).
        and not settings.allows(finding.char.codepoint, finding.path)
    ]


def _emit(
    report: reporter.Report,
    args: argparse.Namespace,
    *,
    diffs: str,
    fixed: int,
    files_changed: int,
    fixing: bool,
) -> None:
    """Print the run's output, honouring --json and --diff.

    `--diff` takes stdout for itself: a diff is for reading or piping as a diff,
    and interleaving a listing or a JSON document with it would ruin both. The
    report follows on stderr.
    """
    if fixing and args.diff:
        _write(diffs)
        _write(
            reporter.render_human(report)
            + _fix_summary(fixed, files_changed, wrote=False)
            + "\n",
            stream=sys.stderr,
        )
        return

    if args.json:
        _write(reporter.render_json(report))
        if fixing:
            _write(
                _fix_summary(fixed, files_changed, wrote=True) + "\n",
                stream=sys.stderr,
            )
        return

    text = reporter.render_human(report, color=_use_color())
    if fixing:
        text += _fix_summary(fixed, files_changed, wrote=True) + "\n"
    _write(text)


def _fix_summary(fixed: int, files_changed: int, *, wrote: bool) -> str:
    verb = "fixed" if wrote else "would be fixed"
    tail = "" if wrote else " (nothing written)"
    return (
        f"{_plural(fixed, 'character')} {verb} "
        f"in {_plural(files_changed, 'file')}{tail}"
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _write(text: str, *, stream: TextIO | None = None) -> None:
    """Write to a stream without ever failing on the console encoding.

    Context lines keep their *visible* non-ASCII - emoji, CJK - because that is
    the line the reviewer has to recognise. A Windows console is often cp1252 or
    similar, where those characters cannot be encoded at all, and one emoji must
    not cost the user the whole report (or turn a clean scan into exit 3).
    """
    stream = stream if stream is not None else sys.stdout
    encoding = getattr(stream, "encoding", None)
    if encoding:
        text = _for_console(text, encoding)
    stream.write(text)


def _for_console(text: str, encoding: str) -> str:
    """``text`` with anything ``encoding`` cannot hold replaced by its escape."""
    try:
        return text.encode(encoding, errors="backslashreplace").decode(encoding)
    except (LookupError, UnicodeDecodeError):
        return text


def _use_color() -> bool:
    """Colour only when stdout is a terminal (SPEC section 8)."""
    isatty = getattr(sys.stdout, "isatty", None)
    return bool(isatty and isatty())


def _parse_classes(
    values: Sequence[str], parser: argparse.ArgumentParser
) -> frozenset[CharClass]:
    """``--class A,C`` to a set of classes. No flag means all three."""
    if not values:
        return frozenset(CharClass)
    chosen: set[CharClass] = set()
    for value in values:
        for token in value.split(","):
            name = token.strip().upper()
            if not name:
                continue
            try:
                chosen.add(CharClass(name))
            except ValueError:
                parser.error(f"unknown character class {token!r}: choose from A, B, C")
    if not chosen:
        parser.error("--class needs at least one of A, B, C")
    return frozenset(chosen)


def _selected(path: Path, include: Sequence[str], exclude: Sequence[str]) -> bool:
    """Apply --include and --exclude. Exclude wins."""
    candidates = _match_candidates(path)
    if exclude and config.glob_matches(candidates, exclude):
        return False
    return not include or config.glob_matches(candidates, include)


def _match_candidates(path: Path) -> tuple[str, ...]:
    """The forms a glob may be written against: as walked, and CWD-relative."""
    walked = path.as_posix()
    try:
        relative = path.resolve().relative_to(Path.cwd()).as_posix()
    except (OSError, ValueError):
        return (walked,)
    return (walked, relative) if relative != walked else (walked,)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

# CLAUDE.md

Project context for Claude Code. Read `docs/SPEC.md` before implementing anything.

## What this is

`ghostchars` is a CLI that finds and removes invisible and deceptive Unicode
characters from source files. Three problem classes, in order of severity:

1. **Bidirectional control characters** — the Trojan Source attack class
   (CVE-2021-42574). Source code that renders one way to a human reviewer and
   compiles another way. This is a genuine security issue, not cosmetics.
2. **Zero-width and invisible characters** — break diffs, string comparisons,
   copy-paste, and CSV/JSON imports. Also used to smuggle instructions past
   human review.
3. **Non-ASCII whitespace** — NBSP and friends. Silently break parsers,
   shell scripts, and equality checks.

## Non-goals

Do not implement, and do not let scope drift toward:

- **AI watermark removal.** Claude's text watermark is a statistical pattern in
  token choice. Nothing is added to the text; there are no hidden characters to
  strip. A tool that claimed to remove it would be lying. This is stated in the
  README on purpose.
- Style or formatting changes. `ghostchars fix` must not reflow, reindent,
  reorder, or normalise anything outside its three character classes.
- Linting, secret scanning, or general static analysis.
- Removing AI-generated comments. Deferred, possibly forever — regex-based
  comment classification produces false positives that delete real docs.

## Stack and conventions

- Python 3.11+, standard library only for the core. `pytest` for tests.
  No runtime dependencies without asking first.
- `ruff` for lint and format. Type hints on all public functions.
- Package layout: `src/ghostchars/`, tests in `tests/`.
- Character tables live in exactly one module (`charset.py`) and are the single
  source of truth. Never inline a codepoint literal elsewhere in the code.

## Working rules

- **Tests before implementation for anything in `charset.py`.** The character
  tables are the correctness core of this project; a wrong codepoint is a silent
  data-corruption bug.
- Every fix operation must be byte-exact outside the targeted replacement.
  Preserve line endings, encoding, trailing newline state, and file permissions.
- Do not add a dependency, a config key, or a CLI flag that is not in
  `docs/SPEC.md`. If the spec is wrong or incomplete, say so and stop — do not
  improvise the design.
- Prefer one obvious implementation over an extensible abstraction. This tool is
  small and should stay small.
- No commit trailers or attribution footers in commit messages.

## Current state

Greenfield. Nothing implemented yet. First milestone is `scan` only —
detection, reporting, exit codes. `fix` comes after `scan` is correct and tested.

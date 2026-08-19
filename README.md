# ghostchars

Find and remove invisible Unicode characters from source code.

> **Status:** early development. Not yet released.

Source files pick up characters you cannot see. Some arrive by accident — pasted
from a web page, a word processor, a chat window. Some are put there on purpose.
Either way they break diffs, string comparisons, imports, and — in the worst
case — code review itself.

## What it finds

**Bidirectional controls.** The [Trojan Source](https://trojansource.codes/)
attack class (CVE-2021-42574). Characters like `U+202E RIGHT-TO-LEFT OVERRIDE`
make source code render one way to a human reviewer and compile another way.
Reported as errors, never removed silently.

**Zero-width and invisible characters.** `U+200B`, `U+FEFF` in the wrong place,
Unicode tag characters. They break equality checks and CSV imports, and they can
hide text from anyone reading a file.

**Non-ASCII whitespace.** `U+00A0` and its relatives look exactly like a space
and behave nothing like one.

## Install

```bash
pip install ghostchars      # not yet published; for now: pip install -e .
```

Python 3.11 or newer. No runtime dependencies.

## Usage

```bash
ghostchars scan                      # scan the current directory
ghostchars scan src/ docs/           # scan particular paths
ghostchars scan --staged             # only the files staged in git
ghostchars scan --json               # machine-readable, on stdout
ghostchars scan --class A            # bidirectional controls only

ghostchars fix src/                  # rewrite what is safe to rewrite
ghostchars fix --diff src/           # show the rewrite, write nothing
ghostchars fix --staged              # only the files staged in git
ghostchars fix --fix-bidi src/       # also remove bidirectional controls
```

`scan` never writes. What a scan looks like:

```
$ ghostchars scan
notes.md
  1:12  notice   U+FE0F  VARIATION SELECTOR-16
        - shipped ✅<U+FE0F> the parser

src/session.py
  1:17  error    U+202E  RIGHT-TO-LEFT OVERRIDE
        if user.is_admin<U+202E> and not revoked:
  2:14  warning  U+00A0  NO-BREAK SPACE
            name = "a<U+00A0>b"

2 files scanned, 2 with findings: 1 error, 1 warning, 1 notice
```

Line and column are 1-indexed, columns counted in codepoints. Offending
characters are always printed as their escape — a character that renders as
nothing is no use in a terminal.

`fix` reports what it *left behind*, not what it did, so its listing is the work
still waiting for a human:

```
$ ghostchars fix --diff config.py
--- a/config.py
+++ b/config.py
@@ -1 +1 @@
-TIMEOUT =<U+00A0>30  # seconds<U+200B>
+TIMEOUT = 30  # seconds
```

Outside its three character classes `fix` changes nothing: line endings,
encoding, a leading BOM, trailing newline state and permissions all survive
verbatim, writes are atomic, and running it twice produces the same file.

## Severities and exit codes

Every finding is an `error`, a `warning`, or a `notice`.

| Severity | Meaning | Exit code |
|---|---|---|
| `error` | Bidirectional controls, tag characters, three or more variation selectors in a row. An attack surface, not a typo. | 1 |
| `warning` | Zero-width characters and non-ASCII whitespace where they have no business being. | 1 |
| `notice` | Reported and never acted on: a variation selector doing its job after an emoji, and every skipped file — binary, oversized, undecodable, unreadable. | **0** |

Notices are printed in the listing, appear in `findings[]` in JSON output, and
are counted in the summary — they simply never fail a build. A run whose
findings are all notices exits 0.

| Code | Meaning |
|---|---|
| 0 | Clean, or all findings were notices, or `fix` resolved everything |
| 1 | Findings remain: at least one error or warning |
| 2 | Usage error — bad flag, unreadable config, `--staged` outside a git repository |
| 3 | Internal error |

So CI is just `ghostchars scan`.

## As a pre-commit hook

Add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/RekaWeb3Design/ghostchars
    rev: v0.1.0
    hooks:
      - id: ghostchars
```

`rev` is a tag in this repository — pin it to the latest release rather than to
a branch.

Then `pre-commit install`. The hook runs `ghostchars scan` on the files being
committed and blocks the commit on an error or a warning. It never rewrites
anything: `fix` edits source, and a hook that quietly edits source while you are
committing is a hook you cannot review.

To fix instead, run it yourself against the same set of files:

```bash
ghostchars fix --staged
```

## Configuration

`ghostchars.toml` in the repository root, or a `[tool.ghostchars]` table in
`pyproject.toml`. Discovery walks up from the current directory to the first
match; command-line flags win.

```toml
# ghostchars.toml
exclude = ["tests/fixtures/**", "locales/**", "**/*.min.js"]
max-file-size = "5MB"

[allow]
# Codepoints permitted in specific paths — the escape hatch for legitimate use.
"U+00A0" = ["docs/**/*.md", "src/i18n/**"]
"U+200D" = ["src/emoji/**"]
```

The same keys under `[tool.ghostchars]` and `[tool.ghostchars.allow]` if you
prefer `pyproject.toml`.

Globs resolve against the config file's directory, never the current one, so the
config means the same thing from any subdirectory. An allowlisted character is
suppressed *entirely* — absent from the listing, the JSON, and the counts, and
unable to reach the exit code. It is a statement that the character belongs
there, not a lowered severity.

`--include` and `--exclude` on the command line **add** to the config's lists
rather than replacing them; everything else replaces. `--no-config` ignores
config files altogether.

## Design principles

- **Report before removing.** Characters with legitimate uses — zero-width
  joiners in emoji sequences, ZWNJ in Persian and Indic scripts, BOMs at the
  start of a file — are reported, not deleted. You decide.
- **Legitimate use is not a finding worth failing over.** Where a character is
  usually doing its job, ghostchars says so and gets out of the way. A variation
  selector after an emoji is a `notice`: printed, never counted against the exit
  code. The same selector at the start of a line, or three of them in a row, is
  not typography, and those still fail the build.
- **Byte-exact otherwise.** `fix` preserves line endings, encoding, trailing
  newline state, and permissions. It is not a formatter and will not reflow
  your code.
- **Allowlists are first-class.** Locale files and test fixtures legitimately
  contain these characters. A tool that cannot be told this is unusable.

## Non-goals

**This does not remove AI watermarks, and no tool can.**

Anthropic's text watermark for Claude is a statistical pattern in which words
the model selects — the technique adapted from Google DeepMind's SynthID-Text.
Per [Anthropic's own description](https://www.anthropic.com/news/claude-text-watermark),
nothing is added to the text and there are no hidden characters. There is no
string, marker, or metadata to find. In generated code the watermark is weaker
still, because code usually admits only one correct token.

OpenAI has researched text watermarking but, as of August 2026, has not deployed
it in ChatGPT. The invisible characters people find in ChatGPT output and call a
"watermark" are formatting artefacts — real, worth cleaning up, and exactly what
this tool cleans up, but not a watermark.

If you arrived here looking for a watermark remover: the tools advertising that
capability are removing invisible characters and calling it something it is not.

Also out of scope: linting, secret scanning, formatting, and removing
AI-generated comments.

## License

MIT

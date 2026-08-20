# ghostchars — Technical Specification

Version 0.1.0. Status: **implemented; the §9 decisions are made.**

## 1. Purpose

Detect and optionally remove invisible, zero-width, and deceptive Unicode
characters from source trees. Designed to run in CI and as a pre-commit hook.

## 2. Character classes

Three classes with independent policies. All codepoints below are normative —
`charset.py` is the single source of truth and must match this table exactly.

### Class A — Bidirectional controls (severity: error)

Trojan Source attack surface. Reordering characters that make rendered source
differ from compiled source.

| Codepoint | Name |
|---|---|
| U+202A | LEFT-TO-RIGHT EMBEDDING |
| U+202B | RIGHT-TO-LEFT EMBEDDING |
| U+202C | POP DIRECTIONAL FORMATTING |
| U+202D | LEFT-TO-RIGHT OVERRIDE |
| U+202E | RIGHT-TO-LEFT OVERRIDE |
| U+2066 | LEFT-TO-RIGHT ISOLATE |
| U+2067 | RIGHT-TO-LEFT ISOLATE |
| U+2068 | FIRST STRONG ISOLATE |
| U+2069 | POP DIRECTIONAL ISOLATE |
| U+200E | LEFT-TO-RIGHT MARK |
| U+200F | RIGHT-TO-LEFT MARK |
| U+061C | ARABIC LETTER MARK |

**Policy:** always reported as `error`. **Never auto-fixed by default.** Their
presence may indicate a deliberate attack, and silently deleting them destroys
the evidence and may alter intended behaviour in genuinely RTL content. Removal
requires the explicit `--fix-bidi` flag.

### Class B — Zero-width and invisible (severity: warning, except where
noted below)

| Codepoint | Name | Default action |
|---|---|---|
| U+200B | ZERO WIDTH SPACE | remove |
| U+FEFF | ZERO WIDTH NO-BREAK SPACE | remove — **except at byte offset 0** |
| U+2060 | WORD JOINER | remove |
| U+180E | MONGOLIAN VOWEL SEPARATOR | remove |
| U+200C | ZERO WIDTH NON-JOINER | **report only** |
| U+200D | ZERO WIDTH JOINER | **report only** |
| U+FE00–U+FE0F | VARIATION SELECTORS | **report only**, severity by context |
| U+E0000–U+E007F | TAG CHARACTERS | remove |

Notes that matter:

- **U+FEFF at offset 0 is a legitimate BOM.** Removing it can break tooling that
  expects it. Only strip it elsewhere in the file.
- **U+200C / U+200D are semantically load-bearing.** ZWNJ is required in Persian,
  Arabic, and several Indic scripts; ZWJ builds emoji sequences (👨‍👩‍👧 is three
  emoji joined by U+200D). Blind removal corrupts real content. Report by
  default; removal only via `--fix-joiners`.
- **Variation selectors are usually doing their job.** A blanket rule here was
  tried and failed: on a documentation repository every single finding was a
  U+FE0F following an emoji, all of them correct emoji-presentation selectors,
  and the run exited 1 with no real problem in it. A tool that cannot be run on
  a docs repo without being wrong is a tool nobody runs. Severity is therefore
  decided by what precedes the selector, not by the selector itself:

  | Context | Severity | Affects exit code |
  |---|---|---|
  | Preceded by a non-ASCII character | `notice` | no |
  | At the start of a line, or preceded by an ASCII character | `warning` | yes |
  | Three or more consecutive variation selectors | `error` | yes |

  A selector after a non-ASCII character is selecting a presentation form for
  that character — the case it exists for. A selector with nothing before it, or
  with plain ASCII before it, has nothing to select a form of and no legitimate
  purpose there. Three or more in a row select nothing at all: that is a payload
  encoded in a character class that renders as nothing, and it is an error
  regardless of what precedes the run.

  This rule is **context**, not table data. It lives in `scanner.py`, which is
  the only module that can see a character's neighbours. `charset.py` stays
  context-free: it records the class and the default action, and nothing there
  knows what a codepoint sits next to.
- **Tag characters** have no legitimate use in source code and are the primary
  vector for invisible instruction smuggling. Safe to remove.

### Class C — Non-ASCII whitespace (severity: warning)

| Codepoint | Name | Default action |
|---|---|---|
| U+00A0 | NO-BREAK SPACE | → U+0020 |
| U+202F | NARROW NO-BREAK SPACE | → U+0020 |
| U+1680 | OGHAM SPACE MARK | → U+0020 |
| U+2000–U+200A | EN QUAD … HAIR SPACE | → U+0020 |
| U+205F | MEDIUM MATHEMATICAL SPACE | → U+0020 |
| U+3000 | IDEOGRAPHIC SPACE | → U+0020 |

### Range naming

Three rows above are ranges rather than single codepoints: U+FE00-U+FE0F,
U+E0000-U+E007F, and U+2000-U+200A. Each expands to one entry per codepoint,
and every entry is named with that character's own Unicode name -
`VARIATION SELECTOR-1`, `TAG SPACE`, `EN QUAD` - never with the collective name
of the range. The one exception is the tag block, where 31 codepoints (U+E0000
and U+E0002-U+E001F) are unassigned and so have no Unicode name; those are named
`TAG CHARACTER (unassigned)`.

## 3. Context sensitivity

**This is the main correctness risk in the project.**

Replacing U+00A0 inside a string literal changes program behaviour. Inside a
comment it does not. A naive whole-file regex is unsafe.

v0.1 approach — conservative, no parsing:

- `fix` operates on the whole file, **but** any Class C replacement occurring
  inside what looks like a quoted string is reported, not fixed, unless
  `--fix-in-strings` is passed.
- "Looks like a quoted string" is a deliberately crude heuristic (odd number of
  unescaped `"` or `'` earlier on the same logical line). It will have false
  positives. That is acceptable because the failure mode is *skipping a fix*,
  not *making a wrong one*.
- Markdown, plain text, and `.po`/locale files: Class C is report-only by
  default. NBSP is legitimate typography there.

Proper per-language parsing is explicitly out of scope for v0.1.

## 4. CLI surface

```
ghostchars scan [PATH...]     Detect only. Never writes.
ghostchars fix  [PATH...]     Detect and rewrite files.
```

Default PATH is `.`.

| Flag | Applies to | Effect |
|---|---|---|
| `--json` | both | Machine-readable output on stdout |
| `--staged` | both | Only git-staged files |
| `--config PATH` | both | Override config discovery |
| `--no-config` | both | Ignore config files entirely |
| `--include GLOB` | both | Repeatable |
| `--exclude GLOB` | both | Repeatable |
| `--class A,B,C` | both | Restrict to given classes |
| `--fix-bidi` | fix | Also remove Class A |
| `--fix-joiners` | fix | Also remove ZWNJ/ZWJ |
| `--fix-in-strings` | fix | Apply Class C inside string literals |
| `--diff` | fix | Print unified diff, write nothing |

## 5. Exit codes

| Code | Meaning |
|---|---|
| 0 | Clean, or `fix` completed with all findings resolved |
| 1 | Findings remain — an `error` or a `warning` (`scan` found one; `fix` left report-only items). Notices alone do **not** produce this code |
| 2 | Usage error — bad flag, unreadable config |
| 3 | Internal error |

CI usage is `ghostchars scan` with a non-zero exit failing the build.

### Severities

| Severity | Affects exit code |
|---|---|
| `error` | yes |
| `warning` | yes |
| `notice` | **no** |

A `notice` is a finding that is reported and never acted on. Notices are printed
in the human-readable listing and included in `findings[]` in JSON output
exactly like errors and warnings, and they are counted separately in the
summary — but they **never** change the exit code. A run whose findings are all
notices exits 0.

This is what makes the tool safe to adopt: the cases that are usually legitimate
stay visible without failing anyone's build. `notice` is also the severity of
every skip in section 7 — too-large, undecodable, unreadable, binary.

## 6. Configuration

`ghostchars.toml`, or a `[tool.ghostchars]` table in `pyproject.toml`.
Discovery walks up from CWD to the first match. CLI flags win over config.

```toml
[tool.ghostchars]
exclude = ["tests/fixtures/**", "locales/**", "**/*.min.js"]
max-file-size = "5MB"

[tool.ghostchars.allow]
# Codepoints permitted in specific paths — escape hatch for legitimate use
"U+00A0" = ["docs/**/*.md", "src/i18n/**"]
"U+200D" = ["src/emoji/**"]
```

An allowlist is mandatory for v0.1. Without it, the first real repository this
runs on drowns the user in false positives from locale files and test fixtures.

### Discovery

Walking up from CWD, each directory is tried in turn and the first match wins:

1. `ghostchars.toml` — keys at the top level, `[allow]` as a sub-table.
2. `pyproject.toml` containing a `[tool.ghostchars]` table.

A `pyproject.toml` with no `[tool.ghostchars]` table is not a match and does not
stop the walk: it belongs to some other tool and has said nothing about this one.
`--config PATH` replaces discovery entirely; the file is read as a top-level
config unless it is named `pyproject.toml`, in which case its `[tool.ghostchars]`
table is read. `--no-config` skips both and uses the defaults. The two flags are
mutually exclusive.

### Precedence

CLI flags override config, config overrides defaults — with one deliberate
exception:

- **`--include` and `--exclude` add to the config's lists rather than replacing
  them.** The common case is "also skip this one directory today", and replacing
  would silently discard the project's own exclusions — which for this tool
  means a wall of known-good findings from `locales/**`, not merely more output.
  A run that wants none of the project's globs has `--no-config`.
- Everything else on the command line replaces the config value outright.

### `max-file-size`

A byte count as a TOML integer, or a string: `"5MB"`, `"500KB"`, `"2 GB"`,
`"900b"`, or a bare `"1024"`. Units are binary (1KB = 1024 bytes), matched
case-insensitively, and a decimal is accepted (`"1.5MB"`). Must be greater
than 0.

### The allowlist

Keys are codepoints written `U+XXXX` (case-insensitive); values are lists of
path globs. A finding whose codepoint is allowed for its path is suppressed
**entirely**: absent from the listing, absent from the JSON `findings[]`, absent
from the summary counts, and unable to affect the exit code. It is a statement
that the character belongs there, not a lowered severity.

**Globs are relative to the config file's directory, never to CWD.** A config at
the repository root means the same thing whichever subdirectory the tool is run
from. A path outside that directory matches nothing.

Glob syntax throughout — `include`, `exclude`, and the allowlist alike — is
`fnmatch` with one addition: `**/` matches zero directories as well as several,
so `**/*.min.js` catches `app.min.js` at the root and `docs/**/*.md` catches
`docs/guide.md`.

### Errors

Every problem with a config file is a usage error: **exit code 2**, one line on
stderr naming the file and the problem, never a traceback. Malformed TOML, an
unparseable codepoint key such as `"U+ZZZZ"`, an unknown config key, a
`max-file-size` that is not a size, and a value of the wrong TOML type are all
in this class. A config that cannot be trusted is not a config to proceed on.

## 7. File traversal

- Respect `.gitignore` when inside a git repository.
- Always skip these directories: `.git/`, `node_modules/`, `__pycache__/`,
  `dist/`, `build/`, `.venv/`, `vendor/`, `.ruff_cache/`, `.pytest_cache/`,
  `.mypy_cache/`, `.tox/`, `.next/`, `.nuxt/`, `coverage/`.
- Always skip the file `.DS_Store`.
- Binary detection, in two steps:
  - **By extension, before any bytes are read.** A file whose suffix is a known
    binary format is skipped without opening it: `.png`, `.jpg`, `.jpeg`,
    `.gif`, `.webp`, `.ico`, `.pdf`, `.zip`, `.gz`, `.woff`, `.woff2`, `.ttf`,
    `.otf`, `.mp4`, `.mp3`, `.wav`, `.so`, `.dll`, `.dylib`, `.exe`. Matched
    case-insensitively. This is an optimisation, not a correctness rule: it
    stops the walker reading megabytes of image data to reach the same verdict.
  - **By content, for everything else.** Null byte within the first 8 KB → skip.
    The sniff remains the fallback and the general rule; the extension list is
    never the only thing standing between a binary file and the scanner.
- Files above `max-file-size` → skip with a notice, not an error.
- Decode as UTF-8; on `UnicodeDecodeError`, skip the file and report it as
  `skipped: undecodable` rather than failing the run.
- A file that cannot be read at all - permission denied, a broken symlink, an
  I/O error, a path that vanished mid-walk - is skipped and reported as
  `skipped: unreadable`, with the OS error as its detail. Like every other skip
  this is a notice, not an error: it does not fail the run and does not affect
  the exit code. One unreadable file in a tree must never stop the scan.

## 8. Output

Human-readable format. Offending characters must be rendered as their escape,
never emitted raw — printing an invisible character to a terminal is useless.

```
src/auth/session.py
  12:34  error    U+202E  RIGHT-TO-LEFT OVERRIDE
         if user.is_admin<U+202E> and not revoked:
  47:8   warning  U+00A0  NO-BREAK SPACE  (in string literal — not fixed)

2 files scanned, 1 with findings: 1 error, 1 warning
```

Line and column are 1-indexed, columns counted in Unicode codepoints.

JSON output is a stable object with `version`, `findings[]`, and `summary`.

## 9. Decisions

The three questions this section carried are settled as of v0.1.0. They are
kept here rather than deleted: each one is a fork the project can be pushed
back to, and the reasoning is what makes pushing back a deliberate act.

1. **Language: Python.** Chosen for the reason the question stated — the main
   distribution channel is `pre-commit`, which is Python-native, and a
   Python-native hook needs no extra toolchain in the repositories most likely
   to adopt this. `requires-python = ">=3.11"` is a promise, not a target
   floor: CI runs 3.11, 3.12 and 3.13 on Linux and Windows. The Node/`npx`
   alternative was not taken and would now be a rewrite.
2. **`fix` stays conservative.** Class A and the joiners remain report-only;
   removing them requires `--fix-bidi` or `--fix-joiners` explicitly. The
   acknowledged cost is real — `fix` alone does not produce a clean run on a
   file containing bidi controls — and it is accepted. A tool that rewrites
   source files in place should not delete the evidence of a possible attack,
   or alter genuinely RTL content, because someone typed the default command.
   The fix-by-default-with-`--safe` alternative was rejected.
3. **Exit codes stay as section 5 specifies.** Any `error` or `warning` exits
   1; a `notice` never does. The `notice` severity is what resolved this: the
   case that made an `--error-on` flag look necessary was a repository full of
   legitimate findings, and severities that do not fail a build answer it
   without a flag. `--error-on` is therefore **not implemented in v0.1.0**, and
   should only be added if a real adoption story needs it that `notice` cannot
   cover.

## 10. Guarantees

`fix` must never change:

- line endings (CRLF stays CRLF, mixed stays mixed)
- file encoding or the presence/absence of a leading BOM
- trailing newline state
- file permissions or ownership

Writes are atomic: temp file in the same directory, then `os.replace`.
Running `fix` twice must produce identical output the second time.

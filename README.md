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

## Usage

```bash
ghostchars scan .          # detect, exit 1 on errors and warnings
ghostchars fix .           # rewrite files
ghostchars scan --json .   # machine-readable
```

Runs as a pre-commit hook and in CI.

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

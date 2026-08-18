# Test fixtures

These files contain invisible characters on purpose. Editors will not show them
and some will silently strip them, so the exact contents are documented here in
escaped form. If a fixture ever needs to change, write it byte-by-byte rather
than typing into it.

Positions below are 1-indexed, columns counted in Unicode codepoints (SPEC §8).

| File | Contents | Expected |
|---|---|---|
| `clean.py` | ordinary LF source | no findings |
| `crlf.txt` | `first line<CRLF>value:<U+00A0>here<CRLF>third line<CRLF>` | 2:7 U+00A0 |
| `bom.py` | `<U+FEFF># module …<LF>x = 1<U+200B><LF>` | BOM at offset 0 is **not** a finding; 2:6 U+200B |
| `feff_mid.txt` | `id<U+FEFF>42<LF>` | 1:3 U+FEFF |
| `multibyte_col.py` | line 2 is `x = "<U+1F642><U+65E5><U+672C>"<U+200B>` | 2:10 U+200B — codepoint column 10, UTF-16 column 11, byte column 17 |
| `bidi.py` | `if role != "user<U+202E>":` on line 2 | 2:17 U+202E, class A / error |
| `tags.txt` | `prompt: ignore<U+E0041><U+E0042><LF>` | 1:15 and 1:16, class B tag characters |
| `emoji_vs.md` | line 3 `- Shipped <U+2705><U+FE0F> the new parser`, line 4 `- Fixed <U+26A0><U+FE0F> the warning path` | 3:12 and 4:10, both **notice** — a selector after a non-ASCII character is doing its job (SPEC §2 Class B). The real-world case: the whole file exits 0 |
| `vs_context.txt` | `A<U+FE0F> ascii before<LF><U+FE0F> start of line<LF>x<U+FE00><U+FE01><U+FE02> smuggled<LF>` | 1:2 warning (ASCII before), 2:1 warning (start of line), 3:2/3:3/3:4 **error** — a run of three, which outranks the ASCII rule |
| `undecodable.bin` | invalid UTF-8 (`\xff\xfe`), no null byte | skipped: undecodable |
| `binary.bin` | null byte within the first 8 KB | skipped: binary |
| `late_null.bin` | 9000 × `a` then a null byte | null is past the 8 KB sniff window, so **not** binary |

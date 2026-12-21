# Critiqued Draft of the Global Instructions (2026-12-07)

The compiled draft reviewed by the two critiques of `2026-12-07`, `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-astra.md` and `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-fable.md`. It is the first authored Shared Core and harness overlays, written on branch `global-instructions-redesign` on `2026-12-03`.

Retained so the line numbers and quotations in both critiques can be checked against the text they describe.

The four instruction files are the unedited output of `instructions/build_instructions.py --out <output directory>`, run with that draft's compiler on that draft's `instructions/shared-core.md` and `instructions/overlays/{claude,codex,gemini}.md`.

| File | Compiled from | Lines | Bytes | SHA-256 |
|---|---|---:|---:|---|
| `CLAUDE.md` | Shared Core + Claude overlay | 54 | 8,527 | `e13cf0d857d858df815522a54bbff49600eab3380dfac247a75ce42b509e162a` |
| `codex-developer-instructions.md` | Shared Core + Codex overlay | 57 | 9,022 | `ad4ed85bb0d1194002dba5c640bd104fdce457376817e61a012c27953dee5b07` |
| `AGENTS.md` | Codex overlay's `AGENTS.md` section, absent from the draft | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `GEMINI.md` | Shared Core + Gemini overlay | 40 | 6,725 | `cbbcf79b46d2173a7fbd9395a8e0a29c66506acc30ebefe481b4367d3f811e8d` |

In each non-empty file, lines 1–36 are the draft's Shared Core, line 37 is blank, and the overlay starts at line 38, so line N of an overlay is line N + 37 of its compiled file.

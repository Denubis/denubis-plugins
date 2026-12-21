# Pre-Redesign Global Instruction Snapshot (2026-12-07)

Verbatim byte-for-byte copies of the live `$HOME` global instruction files captured on `2026-12-07` immediately before installing the compiled Shared Core and harness overlays (`instructions/shared-core.md` + `instructions/overlays/{claude,codex,gemini}.md`).

Retained so practical behaviour and friction can be compared directly against the pre-redesign baseline, or restored if needed.

| File | Original live path | Lines | Bytes | SHA-256 |
|---|---|---:|---:|---|
| `CLAUDE.md` | `/home/brian/.claude/CLAUDE.md` | 175 | 15,368 | `64027420d409f288334fdcd14b723190f60821a527b54b8bba139f96343c4f82` |
| `AGENTS.md` | `/home/brian/.codex/AGENTS.md` | 197 | 17,056 | `8576b101dcc5f63b240152c75efd9253e53f128c0574649ad48bdc19efa9cfac` |
| `GEMINI.md` | `/home/brian/.gemini/GEMINI.md` | 18 | 2,471 | `34934191e3966bf10a09eebee817c3efde53e20b2bc95b848378c1ad9d484ef5` |

Note: pre-redesign `/home/brian/.codex/config.toml` contained no `developer_instructions` key; `instructions/build_instructions.py --install` also writes timestamped `.bak.<UTC-timestamp>` backups beside any existing live target on `$HOME`.

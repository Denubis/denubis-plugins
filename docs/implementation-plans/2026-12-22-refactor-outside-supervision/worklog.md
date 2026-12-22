# Worklog: refactoring outside supervision

Plan: [plan.md](plan.md).

## Baseline, 2026-12-22, `4b34a7c4`

- Strict lint over the whole tree: ruff check 33, ruff format 36 files, ty 141, complexipy 39,
  vulture 7. None is in the supervision package.
- ty with the four search paths of outcome 1 given on the command line: 82. Twelve of those are
  optional packages that are not installed (`docling`, `docling_core`, `pymupdf`,
  `pymupdf4llm`, `spacy`, `torch`). With the same paths in `pyproject.toml`: 122, because ty
  does not apply them to scripts that have a `# /// script` header.
- Supervision tests with all extras installed: 920 passed, 336 skipped, in 65 seconds. The
  skipped ones include every PostgreSQL case.
- `bats`: six files pass, 123 cases in about 40 seconds. `test_claude_ponytail.bats` and
  `test_codex_ponytail.bats` were not run at this commit.
- `test_codex_ponytail.bats` at `46000860`: 60 of 60 passed in an isolated run on 2026-12-22,
  and no process was left. The coordinating session reported this run.
- `shellcheck` over tracked shell scripts: one note, SC2086 at `claude-wrapper.sh:196`.
- Not run: the full suite, the PostgreSQL cases, live tests, and `claude plugin test`.

## 2026-12-22: checked and approved

- One Codex reviewer, the latest Astra at `medium`, checked both plans against the code. Its twelve
  findings were corrected, and the coordinating session confirmed the corrections at source.
- Brian approved both plans: "yes" (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:6b1d996f-39a7-4daa-86fd-7ef3f678ad53`). The approval covers
  supervision outcome 4's grant table and lint-rule entries, and tickets L10 and L11.

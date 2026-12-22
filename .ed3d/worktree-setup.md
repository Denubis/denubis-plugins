# Worktree setup

From the worktree root, install every member declared by
`pyproject.toml::tool.uv.workspace`, with its optional dependencies:

```fish
uv sync --all-packages --all-extras
```

Plain `uv sync` installs only the root project. Without `--all-extras`, the supervision
tests fail because `psycopg` is missing. Verify the shared environment and test
collection with:

```fish
uv run --frozen --all-packages pytest -q
```

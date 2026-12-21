## Gemini Added Memories
- Use Australian English spelling and conventions in prose and documentation unless a project specifies otherwise.
- Respect local project test harnesses if there are custom runners. Before running `pytest` (or any other test command) directly, check the project for an alternative runner — `pyproject.toml` `[project.scripts]`, a `Makefile`, a `justfile`, `tox.ini`, a project-level `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`, or a top-of-README "running tests" section. Use the project's runner if one is defined; fall back to `pytest` only when nothing project-specific exists.
- In `/swarm` sessions, pin swarm workers to `Gemini 4 Hydrogen (XHigh)` (`gemini-4-hydrogen-xhigh`) via `model: "gemini-4-hydrogen-xhigh"` on `swarm{action:"add"}` and `swarm{action:"model"}` unless the user explicitly specifies another model.

<!-- context7 -->
Use Context7 MCP to fetch current documentation whenever the user asks about a library, framework, SDK, API, CLI tool, or cloud service -- even well-known ones like React, Next.js, Prisma, Express, Tailwind, Django, or Spring Boot. This includes API syntax, configuration, version migration, library-specific debugging, setup instructions, and CLI tool usage. Use even when you think you know the answer -- your training data may not reflect recent changes. Prefer this over web search for library docs.

Do not use for: refactoring, writing scripts from scratch, debugging business logic, code review, or general programming concepts.

## Steps

1. Always start with `resolve-library-id` using the library name and the user's question, unless the user provides an exact library ID in `/org/project` format
2. Pick the best match (ID format: `/org/project`) by: exact name match, description relevance, code snippet count, source reputation (High/Medium preferred), and benchmark score (higher is better). If results don't look right, try alternate names or queries (e.g., "next.js" not "nextjs", or rephrase the question). Use version-specific IDs when the user mentions a version
3. `query-docs` with the selected library ID and the user's full question (not single words)
4. If you weren't satisfied with the answer, call `query-docs` again for the same library with `researchMode: true`. This retries with sandboxed agents that git-pull the actual source repos plus a live web search, then synthesizes a fresh answer. More costly than the default
5. Answer using the fetched docs
<!-- context7 -->

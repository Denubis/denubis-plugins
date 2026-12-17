# Verification, Supervisor-Asserted Context, and Red Flags

Detailed verification discipline, provenance controls, and red flags for the
`supervising-codex` skill.

## Verification pass

A fresh worker, never the doer that produced the draft, runs the verification pass, and
the supervisor evaluates its result against the repository. Hand that worker a full
checklist naming what to check — never an expected defect or outcome.

Read the entire output and verify every load-bearing claim against the artefact it claims
about, never against the doer's self-report:

- **Paths and line pins.** Open each cited file; a pin that does not resolve voids the
  claim it supports.
- **Quotes.** Run `grep -nF` on quoted phrases against the file they are attributed to.
- **Library and API claims.** Fetch the actual source or docs for version-sensitive
  parameters.
- **Claimed repo state.** Re-run tests and linters rather than transcribing reported
  counts.
- **Rulings carried.** Confirm every numbered human ruling appears intact and none was
  reopened.
- **Grepping gitignored workspaces.** `rg` skips gitignored paths silently, and
  `codex-prompts/` is gitignored; pass `--no-ignore` or name files explicitly so a check
  never returns a vacuous pass.

A defect found in verification is fixed in the copy that lands in tracked documentation,
with the fix disclosed to the human. The `codex-prompts/out/` original stays untouched.

## Supervisor-asserted context

Everything the supervisor stages into a prompt is a claim for the doer to doubt and for
reality to settle. Procedural rules against false absences:

- **Never report an absence from a check you have not seen succeed.** Feed a positive
  control first; a detector whose control does not fire is broken, not a pass.
- **A pass over an empty set is vacuous.** Zero findings across zero inputs proves
  nothing.
- **Search the code's vocabulary, not your own.** Prefer the tool's own interface
  (`--help`, runtime inspection) over brittle regexes over source.
- **When a check contradicts a plain reading, suspect the check first.**
- **Label staged findings by provenance.** Human rulings and frozen evidence are
  do-not-contradict. Anything the supervisor derived is **supervisor-asserted, verify
  before relying**, naming the exact command that produced it.
- **Human rulings are quoted with the question they answered.** Stage both, marking which
  words are the human's.

## Evidence freezing

Anything a committed document cites from `codex-prompts/` must be frozen first: copy the
cited files byte-for-byte into a dated directory beside the document, rewrite the citation
prefix, and register the directory in the project index in the same commit. Line numbers
in frozen snapshots are load-bearing; never edit them.

## Red flags

- "The worker's self-review found nothing, so this is done." Self-review is input, not a
  gate; the verification pass still runs.
- "The tests and hooks pass, so I'll accept it." Passing checks say nothing about whether
  the code is general, finished or aimed at the goal. Read the diff and run the
  acceptance gate in `SKILL.md`.
- "It only special-cases this one screen, and we can generalise later." Leftover special
  cases surface one at a time in later tasks. Have the refactor done before acceptance.
- "I've answered every prompt, so the worker is supervised." Compare the recent work with
  the goal and the `todo`, and steer it if they have parted.
- "The pin is probably fine." Unresolved pins void claims. Open the file.
- "I'll tidy the frozen snapshot." Frozen means byte-for-byte, forever.
- "This decision is obvious, the worker can just pick." Record an adopted default or take
  it to the human; workers decide neither.
- "I grepped and it wasn't there." One search proves nothing absent; follow the call chain
  or run a positive control.
- "I'll use `tmux send-keys` directly this once." Bypassing the supervision daemon/verbs
  breaks auditability and mandate guards; report the missing capability instead.
- "I'll bypass the epicycle gate by re-dispatching immediately." Re-dispatch on an
  unreviewed return is refused by `supervision-daemon`; record a `supervision_review`
  disposition first.
- "Context is at 22%, but this prompt is small." Below the 30% context floor on Codex,
  compact or respawn (`supervision_new`) unless the human explicitly rules otherwise.
- "I'll run `compact` on Claude." Claude refuses direct `compact` (`unsupported_capability`,
  `context = "unknown"`); send a handover prompt or respawn with `supervision_new`.
- "I'll approve `agy` remotely without a mandate or by sending keys." Remote `agy` approvals
  require an active cross-family mandate and execute only through `supervision-daemon`'s
  server-side 6-field `input_guard` bridge over `PreToolUse`/`PostToolUse` intake; out-of-scope
  or unmandated prompts escalate to the human.
- For a held `agy` request, read the call from the wake and use `approve` within the grant.
  Escalate uncovered requests to the human immediately.

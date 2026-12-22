import type { Register } from 'claude-code'

// What a session reads when it tries to start an agent in a worktree of
// Claude Code's own. It has to work in a repository without the skill too, and
// fit in 400 characters: Claude Code cuts the middle out of a longer refusal.
const REFUSAL = [
  'Agents here work in worktrees you create.',
  'If the agent will change files, create one at `.worktrees/<branch>` on a named branch (skill `denubis-plan-and-execute:using-git-worktrees`, or `git worktree add`), then start the agent again without `isolation`, with that path in its brief.',
  'An agent that only reads needs no worktree.',
  "If the agent's definition sets `isolation`, use another agent type.",
].join(' ')

// The bullet in the Agent tool's description that offers the option, in each
// wording Claude Code has sent. The words naming the copy are left open: Claude
// Code names it differently once a mod answers `vcs.isolate`. A line is taken
// out only if it is wholly one of these; any other text stays, and the refusal
// covers it.
const OFFERS = [
  /^- `isolation: "worktree"` gives the agent its own .+ \(auto-cleaned if unchanged\)\.$/,
  /^- With `isolation: "worktree"`, the worktree is automatically cleaned up if the agent makes no changes; otherwise .+ returned in the result\.$/,
]

const withoutOffer = (description: string) =>
  description
    .split('\n')
    .filter(line => !OFFERS.some(offer => offer.test(line)))
    .join('\n')

export const register: Register = on => {
  // Claude Code skips a hook that fails, and would then make the worktree: the
  // handler refuses in its place.
  on('vcs.isolate', { for: 'agent' }, () => ({ deny: REFUSAL })).catch(() => ({ deny: REFUSAL }))

  on('tool.describe', { tool: 'Agent' }, async (_, e, next) => {
    const described = await next(e)
    return { ...described, description: withoutOffer(described.description) }
  })
}

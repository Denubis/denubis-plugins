import { expect, test } from 'claude-code/testing'
import type { On, VcsIsolateInput } from 'claude-code'

import { register } from '../hooks/register'

const AGENT_REQUEST = {
  name: 'agent-a1b2c3',
  from: '/repo',
  for: 'agent',
  agentId: 'a1b2c3',
  base: 'fresh',
} as const
const SESSION_REQUEST = { name: 'try-1', from: '/repo', for: 'session', base: 'fresh' } as const

// Stands for Claude Code beneath the mod: makes the copy it is asked for, in
// its own folder, and records each request that reached it.
const engine = (on: On) => {
  const made: VcsIsolateInput[] = []
  on('vcs.isolate', (_, e) => {
    made.push(e)
    return { path: `/repo/.claude/worktrees/${e.name}`, vcs: 'git' }
  })
  return made
}

test('an agent is refused a worktree, and Claude Code is never asked to make one', async ($, on) => {
  const made = engine(on)

  const answer = await $.vcs.isolate(AGENT_REQUEST)

  expect(made).toEqual([])
  expect(answer.path).toBeUndefined()
  // What the session needs to do it the way this repository's owner wants.
  expect(answer.deny).toContain('.worktrees/<branch>')
  expect(answer.deny).toContain('denubis-plan-and-execute:using-git-worktrees')
  expect(answer.deny).toContain('git worktree add')
  expect(answer.deny).toContain('without `isolation`')
})

test('the refusal is short enough for Claude Code to pass on whole', async ($, on) => {
  engine(on)

  const answer = await $.vcs.isolate(AGENT_REQUEST)

  // Claude Code 2.1.354 gave a session the first 300 and last 100 characters
  // of a longer refusal, with the instructions between them cut out.
  expect(answer.deny?.length).toBeLessThanOrEqual(400)
})

test('a session asking for its own worktree gets the one Claude Code makes', async ($, on) => {
  const made = engine(on)

  const answer = await $.vcs.isolate(SESSION_REQUEST)

  expect(made).toEqual([SESSION_REQUEST])
  expect(answer).toEqual({ path: '/repo/.claude/worktrees/try-1', vcs: 'git' })
})

test('the guard still refuses when its own body throws', async ($, on) => {
  // Runs the mod's own registration with the guard's body broken, matched on
  // `session` so that the working guard passes the request down to it. The
  // handler that answers is the one the mod chained. Nothing sits beneath a
  // test's own hook, so a guard skipped here ends in an error, not a worktree.
  const breaking = (event: string) =>
    event === 'vcs.isolate'
      ? on('vcs.isolate', { for: 'session' }, () => {
          throw new Error('the guard is broken')
        })
      : undefined
  void register(breaking as unknown as On, {})

  const answer = await $.vcs.isolate(SESSION_REQUEST)

  expect(answer.deny).toContain('.worktrees/<branch>')
})

// The end of the Agent tool's description as Claude Code 2.1.354 sent it.
const BEFORE =
  '- Each agent type\'s model, reasoning effort, and tools come from its definition (`.claude/agents/*.md` frontmatter or SDK `agents`).'
const AFTER = '- `name` is unavailable here — teammates cannot spawn teammates.'
// Both wordings of the offer Claude Code has sent: the first to most models,
// the second to claude-sonnet-5 (2.1.266 to 2.1.278).
const OFFERS = [
  '- `isolation: "worktree"` gives the agent its own git worktree (auto-cleaned if unchanged).',
  '- With `isolation: "worktree"`, the worktree is automatically cleaned up if the agent makes no changes; otherwise the path and branch are returned in the result.',
]

// Claude Code describing one tool, with nothing beneath the mod changing it.
const describeTool = (on: On) => on('tool.describe', (_, e) => ({ description: e.description }))
const CORE = { plugin: 'engine', tier: 'core' } as const

test('the Agent tool’s description loses the offer of a worktree and nothing else', async ($, on) => {
  describeTool(on)

  for (const offer of OFFERS) {
    const middle = await $.tool.describe({ tool: 'Agent', description: [BEFORE, offer, AFTER].join('\n'), provider: CORE })
    expect(middle.description).toBe([BEFORE, AFTER].join('\n'))

    const last = await $.tool.describe({ tool: 'Agent', description: [BEFORE, offer].join('\n'), provider: CORE })
    expect(last.description).toBe(BEFORE)
  }
})

test('a description with no offer the mod knows is left as it was', async ($, on) => {
  describeTool(on)
  const unfamiliar = [BEFORE, '- `isolation: "worktree"` now does something new. Read the manual.', AFTER, ''].join('\n')

  const described = await $.tool.describe({ tool: 'Agent', description: unfamiliar, provider: CORE })

  expect(described.description).toBe(unfamiliar)
})

test('another tool’s description keeps the same words', async ($, on) => {
  describeTool(on)
  const description = [BEFORE, ...OFFERS].join('\n')

  const described = await $.tool.describe({ tool: 'Workflow', description, provider: CORE })

  expect(described.description).toBe(description)
})

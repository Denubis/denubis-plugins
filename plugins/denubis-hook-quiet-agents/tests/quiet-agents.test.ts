import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type {
  AgentInfo,
  On,
  PromptOrigin,
  PromptSubmitInput,
  SessionReceiveResult,
  SessionSendInput,
} from 'claude-code'

// The context an agent-started turn gets and the tidy section are prose for
// the model, so their wording is not checked: each must be present and must
// name TaskStop, the tool it sends the model to.
const NAMES_TASKSTOP = expect.stringContaining('TaskStop')

const NOTICE =
  '<task-notification>\n<task-id>a1</task-id>\n<status>completed</status>\n</task-notification>'

// The key NOTICE goes by under an origin kind: the kind and the FNV-1a hash
// (32 bits, over UTF-16 code units) of its first line, "<task-notification>",
// computed outside this module with Python.
const noticeKey = (kind: string): string => `${kind}:54808168`

type Entered = { text: string; context: readonly string[] | undefined }

// Stands for the engine beneath the plugin: records what entered.
const engineTakesPrompts = (on: On): Entered[] => {
  const entered: Entered[] = []
  on('prompt.submit', (_, e) => {
    entered.push({ text: e.text, context: e.context })
    return { text: e.text, context: e.context, origin: e.origin }
  })
  return entered
}

const notice = (text: string, origin: PromptSubmitInput['origin']): PromptSubmitInput => ({
  text,
  wait: false,
  origin,
  isMeta: true,
})

const typed = (text: string): PromptSubmitInput => ({ text, wait: false, origin: { kind: 'composer' } })

// A background task's notice is left alone (ADR
// 2026-12-07-bbs-task-notices-left-alone): never framed, and never muted as a
// repeat, so a monitor that reports the same line twenty minutes apart
// reports two events.
test('two identical background-task notices both pass as they came, with no context added', async ($, on) => {
  const entered = engineTakesPrompts(on)

  const first = await $.prompt.submit(notice(NOTICE, { kind: 'task-notification' }))
  const again = await $.prompt.submit({ ...notice(NOTICE, { kind: 'task-notification' }), context: ['earlier'] })

  expect(first.drop).toBeUndefined()
  expect(again.drop).toBeUndefined()
  expect(entered).toEqual([
    { text: NOTICE, context: undefined },
    { text: NOTICE, context: ['earlier'] },
  ])
})

// The ruling leaves another session's message, and an unstamped meta notice,
// muted on repeat.
for (const kind of ['peer-send-message', 'unclassified'] as const) {
  test(`two ${kind} notices alike but for whitespace: the first passes with the context, the repeat is muted`, async ($, on) => {
    const entered = engineTakesPrompts(on)

    const first = await $.prompt.submit(notice(NOTICE, { kind }))
    // The same body with its whitespace changed is the same notice.
    const repeat = await $.prompt.submit(notice(`  ${NOTICE.replaceAll('\n', '\n   ')}\n`, { kind }))

    expect(first.drop).toBeUndefined()
    expect(entered).toEqual([{ text: NOTICE, context: [NAMES_TASKSTOP] }])
    expect(repeat.drop).toBe(`quiet-agents: repeat notice from ${noticeKey(kind)}, muted`)
  })
}

test('a changed notice under the same key passes again with the context', async ($, on) => {
  const entered = engineTakesPrompts(on)
  const changed = NOTICE.replace('completed', 'failed')

  await $.prompt.submit(notice(NOTICE, { kind: 'peer-send-message' }))
  const second = await $.prompt.submit(notice(changed, { kind: 'peer-send-message' }))

  expect(second.drop).toBeUndefined()
  expect(entered).toEqual([
    { text: NOTICE, context: [NAMES_TASKSTOP] },
    { text: changed, context: [NAMES_TASKSTOP] },
  ])
})

test('the context is added after any context a hook above attached', async ($, on) => {
  const entered = engineTakesPrompts(on)

  await $.prompt.submit({ ...notice(NOTICE, { kind: 'peer-send-message' }), context: ['earlier'] })

  expect(entered).toEqual([{ text: NOTICE, context: ['earlier', NAMES_TASKSTOP] }])
})

test('a prompt the person typed is untouched, however often it repeats', async ($, on) => {
  const entered = engineTakesPrompts(on)

  const first = await $.prompt.submit(typed('carry on'))
  const again = await $.prompt.submit(typed('carry on'))

  expect(first.drop).toBeUndefined()
  expect(again.drop).toBeUndefined()
  expect(entered).toEqual([
    { text: 'carry on', context: undefined },
    { text: 'carry on', context: undefined },
  ])
})

test('unclassified is framed only when isMeta', async ($, on) => {
  const entered = engineTakesPrompts(on)

  await $.prompt.submit({ text: 'from a socket', wait: false, origin: { kind: 'unclassified' } })
  await $.prompt.submit(notice('idle', { kind: 'unclassified' }))

  expect(entered).toEqual([
    { text: 'from a socket', context: undefined },
    { text: 'idle', context: [NAMES_TASKSTOP] },
  ])
})

test('a notice the engine dropped is not remembered, so its repeat passes', async ($, on) => {
  const entered: string[] = []
  let isEngineDropping = true
  on('prompt.submit', (_, e) => {
    if (isEngineDropping) return { drop: 'a Stop stands' }
    entered.push(e.text)
    return { text: e.text, context: e.context, origin: e.origin }
  })

  const first = await $.prompt.submit(notice(NOTICE, { kind: 'peer-send-message' }))
  isEngineDropping = false
  const repeat = await $.prompt.submit(notice(NOTICE, { kind: 'peer-send-message' }))

  expect(first.drop).toBe('a Stop stands')
  expect(repeat.drop).toBeUndefined()
  expect(entered).toEqual([NOTICE])
})

const COMPOSE_INPUT = {
  model: 'claude-opus-5-5',
  promptModel: 'claude-opus-5-5',
  surfaces: ['terminal'],
  tools: [],
  outputStyle: null,
  traits: [],
} as const

test('a teammate’s render of the lead’s prompt gets no tidy section', async ($, on) => {
  on('prompt.compose', () => ({
    sections: [{ id: 'intro', text: 'You are Claude Code.', scope: 'shared' }],
  }))

  const { sections } = await $.prompt.compose({ ...COMPOSE_INPUT, traits: ['teammate'] })

  expect(sections).toEqual([{ id: 'intro', text: 'You are Claude Code.', scope: 'shared' }])
})

test('the composed system prompt ends with the tidy section', async ($, on) => {
  on('prompt.compose', () => ({
    sections: [{ id: 'intro', text: 'You are Claude Code.', scope: 'shared' }],
  }))

  const { sections } = await $.prompt.compose(COMPOSE_INPUT)

  expect(sections).toEqual([
    { id: 'intro', text: 'You are Claude Code.', scope: 'shared' },
    { id: 'quiet-agents:tidy', text: NAMES_TASKSTOP, scope: 'session' },
  ])
})

// session.receive and the sends: a teammate's report, its idle notice, and
// the main conversation's next message to it.

// The prefix is prose for the model, so its wording is not checked: the
// notice is queued whole, after one line in front of it that names TaskStop.
const escapeRegExp = (text: string): string => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const prefixed = (notice: string) =>
  expect.stringMatching(new RegExp(`^[^\\n]*TaskStop[^\\n]*\\n${escapeRegExp(notice)}$`))

// Consumed as SessionReceiveResult defines it: the hook answers
// `{ consumed: reason }` and the delivery is never queued. The reason is only
// logged, so its wording is not checked; a non-empty one does not rest on how
// the engine tests for it.
const expectConsumed = (result: SessionReceiveResult): void => {
  expect(result.consumed).toEqual(expect.any(String))
  expect(result.consumed).not.toBe('')
}

const researcherIdle =
  'quiet-agents: researcher went idle. The hook saw a message from researcher. It may not have appeared in this conversation yet.'
const helperIdle =
  'quiet-agents: helper went idle. The hook saw a message from helper. It may not have appeared in this conversation yet.'

const REPORT = 'Both mods are built.\n\nTests pass for each.'

const fromTeammate = (teammate: string, text: string) =>
  ({ origin: { kind: 'peer', teammate, isVerified: true }, text }) as const

const idleNotice = (from: string, result: unknown): string =>
  JSON.stringify({
    type: 'idle_notification',
    from,
    timestamp: '2026-10-24T03:05:20.937Z',
    idleReason: 'available',
    result,
  })

// The idle notice's `result` is the teammate's final turn text, not its
// report (agent-notice-log.jsonl lines 1-2), so it differs from REPORT here.
const IDLE = idleNotice('researcher', 'I built both mods, and each passes.')

// The main conversation's model sending through its SendMessage tool: no
// `agentId`, the main loop's.
const mainSends = (to: string, text: string): SessionSendInput => ({ to, text, origin: { kind: 'model' } })

const agent = (id: string, name: string, status: AgentInfo['status']): AgentInfo => ({
  id,
  name,
  description: `${name}'s task`,
  type: 'general-purpose',
  status,
})

// Stands for the engine beneath the plugin: records what was queued and the
// status line, delivers every send, and lists the agents given.
const engine = (on: On, agents: AgentInfo[] = []) => {
  const queued: string[] = []
  const statuses: (string | undefined)[] = []
  on('session.receive', (_, e) => {
    queued.push(e.text)
    return { text: e.text }
  })
  on('session.send', () => ({ isDelivered: true }))
  on('agent.list', () => ({ value: agents }))
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  return { queued, statuses }
}

// Records each of quiet-agents' writes to `$.state`, then lets it land.
const stateWrites = (on: On): string[] => {
  const writes: string[] = []
  on('state.set', { plugin: 'denubis-hook-quiet-agents' }, (_, e, next) => {
    writes.push(e.key)
    return next(e)
  })
  return writes
}

test('a report, then the idle notice: the notice is consumed and the teammate shown idle', async ($, on) => {
  const { queued, statuses } = engine(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  const result = await $.session.receive(fromTeammate('researcher', IDLE))

  expectConsumed(result)
  expect(queued).toEqual([REPORT])
  expect(statuses).toEqual(['agents idle: researcher'])
})

test('a second idle notice with no instruction between is consumed too', async ($, on) => {
  const { queued } = engine(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  const again = await $.session.receive(fromTeammate('researcher', IDLE))

  expectConsumed(again)
  expect(queued).toEqual([REPORT])
})

test('the status line names every idle teammate, sorted', async ($, on) => {
  const { statuses } = engine(on)

  await $.session.receive(fromTeammate('scout', REPORT))
  await $.session.receive(fromTeammate('scout', idleNotice('scout', 'done')))
  await $.session.receive(fromTeammate('helper', REPORT))
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))

  expect(statuses).toEqual(['agents idle: scout', 'agents idle: helper, scout'])
})

// `waiting` is "on background work it owns, on a plan's approval or, in a
// background subagent, on an Agent call alone" (AgentStatus), so its idle
// notice does not make it idle, whatever it waits on. Here a shell or a
// monitor it started is still running.
test('an agent waiting on its own background work is not shown idle, though its idle notice was consumed', async ($, on) => {
  const { queued, statuses } = engine(on, [agent('a1', 'shepherd', 'waiting')])

  await $.session.receive(fromTeammate('shepherd', REPORT))
  const result = await $.session.receive(fromTeammate('shepherd', idleNotice('shepherd', 'Watching the jobs.')))

  expectConsumed(result)
  expect(queued).toEqual([REPORT])
  expect(statuses).toEqual([undefined])
})

test('an idle notice with no report before it passes with the prefix', async ($, on) => {
  const { queued, statuses } = engine(on)

  const result = await $.session.receive(fromTeammate('researcher', IDLE))

  expect(result.consumed).toBeUndefined()
  expect(queued).toEqual([prefixed(IDLE)])
  expect(statuses).toEqual([])
})

test('a report, then a message to the teammate, then its idle notice: prefixed', async ($, on) => {
  const { queued } = engine(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  const sent = await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  const result = await $.session.receive(fromTeammate('researcher', IDLE))

  expect(sent.isDelivered).toBe(true)
  expect(result.consumed).toBeUndefined()
  expect(queued).toEqual([REPORT, prefixed(IDLE)])
})

test('a message to an idle teammate takes it off the status line', async ($, on) => {
  const { statuses } = engine(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.session.send(mainSends('researcher', 'Now fix the tests.'))

  expect(statuses).toEqual(['agents idle: researcher', undefined])
})

test('a message to another teammate leaves this one’s report standing', async ($, on) => {
  engine(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.send(mainSends('helper', 'Start on the docs.'))
  const result = await $.session.receive(fromTeammate('researcher', IDLE))

  expectConsumed(result)
})

test('a message addressed by the teammate’s agent id clears its report', async ($, on) => {
  const { queued } = engine(on, [agent('a-researcher-1f', 'researcher', 'idle')])

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.send(mainSends('a-researcher-1f', 'Now fix the tests.'))
  await $.session.receive(fromTeammate('researcher', IDLE))

  expect(queued).toEqual([REPORT, prefixed(IDLE)])
})

test('a SendMessage call with a structured message clears the report', async ($, on) => {
  const { queued } = engine(on)
  on('tool.call', () => ({ result: { success: true } }))

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.tool.call({
    tool: 'SendMessage',
    to: 'researcher',
    message: { type: 'plan_approval_response', request_id: 'r1', approve: true },
  })
  await $.session.receive(fromTeammate('researcher', IDLE))

  expect(queued).toEqual([REPORT, prefixed(IDLE)])
})

test('a SendMessage call from another agent’s loop leaves the report standing', async ($, on) => {
  engine(on)
  on('tool.call', () => ({ result: { success: true } }))

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.tool.call({ tool: 'SendMessage', to: 'researcher', message: 'ping', agentId: 'a-helper' })
  const result = await $.session.receive(fromTeammate('researcher', IDLE))

  expectConsumed(result)
})

// An agent's own send to the main conversation: its report, marked at the
// send. A subagent's report reaches the main conversation only when it is
// dequeued, after its idle notice was judged (agent-notice-log.jsonl,
// 2026-10-24: the notice at 22:59:24.29Z, the report at 22:59:24.99Z).

const agentSends = (agentId: string, to: string, text: string): SessionSendInput => ({
  to,
  text,
  origin: { kind: 'model' },
  agentId,
})

const PROBE_ID = 'a-live-probe-7c'
const PROBE_REPORT = 'live-probe report: 2+2 printed 4; task complete, nothing further.'
const PROBE_IDLE = idleNotice('live-probe', 'The probe ran.')

// Records each line the plugin logs, with where it goes.
const logLines = (on: On): { text: string; to: string }[] => {
  const lines: { text: string; to: string }[] = []
  on('ui.log', (_, e) => {
    lines.push({ text: e.text, to: e.to })
    return { value: undefined }
  })
  return lines
}

test('a subagent’s report sent to main, then its idle notice: the notice is consumed', async ($, on) => {
  const { queued, statuses } = engine(on, [agent(PROBE_ID, 'live-probe', 'running')])

  const sent = await $.session.send(agentSends(PROBE_ID, 'main', PROBE_REPORT))
  const result = await $.session.receive(fromTeammate('live-probe', PROBE_IDLE))

  expect(sent.isDelivered).toBe(true)
  expectConsumed(result)
  expect(queued).toEqual([])
  expect(statuses).toEqual(['agents idle: live-probe'])
})

test('a teammate’s report sent to team-lead is marked under its name in the team', async ($, on) => {
  const scout: AgentInfo = {
    id: 'a-scout-2',
    teammateId: 'scout@session-1',
    description: 'scout’s task',
    type: 'teammate',
    status: 'running',
  }
  engine(on, [scout])

  await $.session.send(agentSends('a-scout-2', 'team-lead', REPORT))
  const result = await $.session.receive(fromTeammate('scout', idleNotice('scout', 'done')))

  expectConsumed(result)
})

test('a send from one agent to another does not mark the sender', async ($, on) => {
  const { queued } = engine(on, [
    agent(PROBE_ID, 'live-probe', 'running'),
    agent('a-helper-3', 'helper', 'running'),
  ])

  await $.session.send(agentSends(PROBE_ID, 'helper', 'Over to you.'))
  const result = await $.session.receive(fromTeammate('live-probe', PROBE_IDLE))

  expect(result.consumed).toBeUndefined()
  expect(queued).toEqual([prefixed(PROBE_IDLE)])
})

test('a send to main from an agent the list cannot name marks nothing and says so in the debug log', async ($, on) => {
  const { queued } = engine(on, [agent('a-helper-3', 'helper', 'running')])
  const lines = logLines(on)

  await $.session.send(agentSends('a-gone-9', 'main', PROBE_REPORT))
  const result = await $.session.receive(fromTeammate('live-probe', PROBE_IDLE))

  expect(result.consumed).toBeUndefined()
  expect(queued).toEqual([prefixed(PROBE_IDLE)])
  expect(lines.map(line => line.to)).toEqual(['debug'])
  expect(lines[0]?.text).toContain('a-gone-9')
})

test('a report the engine did not deliver marks nothing', async ($, on) => {
  // The engine's stand-ins written out: engine() delivers every send.
  const queued: string[] = []
  on('session.receive', (_, e) => {
    queued.push(e.text)
    return { text: e.text }
  })
  on('session.send', () => ({ isDelivered: false, reason: 'nobody by that name' }))
  on('agent.list', () => ({ value: [agent(PROBE_ID, 'live-probe', 'running')] }))
  on('ui.status', () => ({ value: undefined }))

  const sent = await $.session.send(agentSends(PROBE_ID, 'main', PROBE_REPORT))
  const result = await $.session.receive(fromTeammate('live-probe', PROBE_IDLE))

  expect(sent.isDelivered).toBe(false)
  expect(result.consumed).toBeUndefined()
  expect(queued).toEqual([prefixed(PROBE_IDLE)])
})

test('a typed prompt can arrive before the teammate message appears', async ($, on) => {
  const { queued } = engine(on)
  const entered = engineTakesPrompts(on)
  const message = await $.session.receive(fromTeammate('researcher', REPORT))
  const idle = await $.session.receive(fromTeammate('researcher', IDLE))
  await $.prompt.submit(typed('What time is it?'))
  await $.prompt.submit(typed('And in Sydney?'))

  expect(message.consumed).toBeUndefined()
  expect(queued).toEqual([REPORT])
  expectConsumed(idle)
  expect(entered).toEqual([
    { text: 'What time is it?', context: ['quiet-agents: researcher went idle. The hook saw a message from researcher. It may not have appeared in this conversation yet.'] },
    { text: 'And in Sydney?', context: undefined },
  ])
  expect(idle.consumed).toBe('quiet-agents: researcher went idle. The hook saw a message from researcher. It may not have appeared in this conversation yet.')
})

test('consumed idle notices are named once, in the next prompt’s context', async ($, on) => {
  engine(on)
  const entered = engineTakesPrompts(on)

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.session.receive(fromTeammate('helper', REPORT))
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))
  await $.prompt.submit(typed('carry on'))
  await $.prompt.submit(typed('and then?'))

  expect(entered).toEqual([
    { text: 'carry on', context: ['quiet-agents: researcher, helper went idle. The hook saw a message from each agent. These messages may not have appeared in this conversation yet.'] },
    { text: 'and then?', context: undefined },
  ])
})

test('the next prompt does not name as idle an agent now waiting on its own background work', async ($, on) => {
  engine(on, [agent('a1', 'shepherd', 'waiting'), agent('a2', 'helper', 'idle')])
  const entered = engineTakesPrompts(on)

  await $.session.receive(fromTeammate('shepherd', REPORT))
  await $.session.receive(fromTeammate('shepherd', idleNotice('shepherd', 'Watching the jobs.')))
  await $.session.receive(fromTeammate('helper', REPORT))
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))
  await $.prompt.submit(typed('carry on'))

  expect(entered).toEqual([{ text: 'carry on', context: [helperIdle] }])
})

test('a prompt that did not enter leaves the names for the next one', async ($, on) => {
  engine(on)
  const entered: Entered[] = []
  let isEngineDropping = true
  on('prompt.submit', (_, e) => {
    if (isEngineDropping) return { drop: 'a Stop stands' }
    entered.push({ text: e.text, context: e.context })
    return { text: e.text, context: e.context, origin: e.origin }
  })

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.prompt.submit(typed('carry on'))
  isEngineDropping = false
  await $.prompt.submit(typed('carry on'))

  expect(entered).toEqual([{ text: 'carry on', context: [researcherIdle] }])
})

test('a muted repeat notice leaves the names for the next prompt', async ($, on) => {
  engine(on)
  const entered = engineTakesPrompts(on)

  await $.prompt.submit(notice(NOTICE, { kind: 'peer-send-message' }))
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  const muted = await $.prompt.submit(notice(NOTICE, { kind: 'peer-send-message' }))
  await $.prompt.submit(typed('carry on'))

  expect(muted.drop).toBe(`quiet-agents: repeat notice from ${noticeKey('peer-send-message')}, muted`)
  expect(entered).toEqual([
    { text: NOTICE, context: [NAMES_TASKSTOP] },
    { text: 'carry on', context: [researcherIdle] },
  ])
})

test('an idle notice is matched by the stamped teammate, not the `from` it claims', async ($, on) => {
  const { queued } = engine(on)
  const claimsResearcher = idleNotice('researcher', 'done')

  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('helper', claimsResearcher))

  expect(queued).toEqual([REPORT, prefixed(claimsResearcher)])
})

test('a delivery to a teammate’s own loop is untouched and writes no state', async ($, on) => {
  const { queued, statuses } = engine(on)
  const writes = stateWrites(on)

  await $.session.receive({ ...fromTeammate('researcher', REPORT), agentId: 'a-helper' })
  await $.session.receive({ ...fromTeammate('researcher', IDLE), agentId: 'a-helper' })
  expect(writes).toEqual([])

  // The next, to the main conversation, finds no report: it gets the prefix.
  await $.session.receive(fromTeammate('researcher', IDLE))
  expect(queued).toEqual([REPORT, IDLE, prefixed(IDLE)])
  expect(statuses).toEqual([])
})

// A teammate in a terminal pane of its own, as `$.agent.list()` lists one (its
// address is its id). Its deliveries are read from the team's inbox file, so
// they arrive unverified (agent-notice-log.jsonl, 2026-11-08T02:17Z: qz-fixer's
// report and idle notice).
const paneTeammate = (name: string): AgentInfo => ({
  id: `${name}@question-zone`,
  teammateId: `${name}@question-zone`,
  name,
  description: `${name}'s task`,
  type: 'teammate',
  status: 'idle',
})

const unverified = (teammate: string, text: string) =>
  ({ origin: { kind: 'peer', teammate, isVerified: false }, text }) as const

test('an unverified teammate this session lists: its report, then its idle notice, and the notice is consumed', async ($, on) => {
  const { queued, statuses } = engine(on, [paneTeammate('qz-fixer')])
  const idle = idleNotice('qz-fixer', 'Finding 1 is redone.')

  await $.session.receive(unverified('qz-fixer', REPORT))
  const result = await $.session.receive(unverified('qz-fixer', idle))

  expectConsumed(result)
  expect(queued).toEqual([REPORT])
  expect(statuses).toEqual(['agents idle: qz-fixer'])
})

test('an unverified name that is none of this session’s agents is left alone: untouched, and no state written', async ($, on) => {
  const { queued, statuses } = engine(on, [paneTeammate('qz-fixer')])
  const writes = stateWrites(on)

  await $.session.receive(unverified('researcher', REPORT))
  await $.session.receive(unverified('researcher', IDLE))
  expect(writes).toEqual([])

  await $.session.receive(fromTeammate('researcher', IDLE))
  expect(queued).toEqual([REPORT, IDLE, prefixed(IDLE)])
  expect(statuses).toEqual([])
})

test('a peer message that is not an idle notice passes unchanged', async ($, on) => {
  const { queued } = engine(on)
  const other = JSON.stringify({ type: 'shutdown_request', from: 'researcher' })

  await $.session.receive(fromTeammate('researcher', other))
  await $.session.receive(fromTeammate('researcher', '{"type":"idle_notification"'))
  await $.session.receive(fromTeammate('researcher', 'plain words, not JSON'))

  expect(queued).toEqual([other, '{"type":"idle_notification"', 'plain words, not JSON'])
})

test('a delivery from no teammate passes unchanged, idle-shaped or not', async ($, on) => {
  const { queued } = engine(on)

  await $.session.receive({ origin: { kind: 'peer' }, text: IDLE })
  await $.session.receive({
    origin: { kind: 'coordinator', teammate: 'team-lead', isVerified: true },
    text: IDLE,
  })
  await $.session.receive({ origin: { kind: 'unclassified' }, text: IDLE })

  expect(queued).toEqual([IDLE, IDLE, IDLE])
})

test('a value stored under the previous shape tag is declined', async ($, on) => {
  const { queued, statuses } = engine(on)
  const entered = engineTakesPrompts(on)
  // What the previous version kept has `nudged` names, not `nudgedIds`, so it
  // does not type under this contract: the seed is this contract's layout
  // under that version's tag. Under any other tag, the module must read it as
  // empty.
  on('state.get', { plugin: 'denubis-hook-quiet-agents', key: 'reports' }, () => ({
    value: {
      value: {
        shape: 'teammate-reports-4',
        value: {
          reported: { researcher: true },
          idle: ['researcher'],
          pending: ['researcher'],
          nudgedIds: [],
        },
      },
      version: 4,
    },
  }))

  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.prompt.submit(typed('carry on'))

  expect(queued).toEqual([prefixed(IDLE)])
  expect(entered).toEqual([{ text: 'carry on', context: undefined }])
  expect(statuses).toEqual([])
})

const AGENTS: AgentInfo[] = [
  agent('a1', 'researcher', 'idle'),
  agent('a2', 'helper', 'idle'),
  agent('a3', 'scout', 'completed'),
  agent('a4', 'tester', 'failed'),
  agent('a5', 'builder', 'running'),
]

const TURN_END = {
  answer: 'ok',
  durationMs: 5,
  isAborted: false,
  turnId: 't1',
  reason: 'answer',
} as const

// Which of the agents these tests list a reminder names, in this list's order.
const AGENT_NAMES = ['builder', 'drafter', 'helper', 'researcher', 'scout', 'shepherd', 'tester'] as const

const named = (text: string): string[] => AGENT_NAMES.filter(name => new RegExp(`\\b${name}\\b`).test(text))

// The question zone's tool, as denubis-hook-question-zone registers it: the
// tool the reminder sends the model to for any question to the person.
const QUESTION_ZONE_ASK = 'mcp__denubis-hook-question-zone__ask'

// The reminder is prose for the model, so its wording is not checked: it is
// the block that sends the model to TaskStop for the agents and to the
// question zone for any question.
const isReminder = (text: string): boolean => text.includes('TaskStop') && text.includes(QUESTION_ZONE_ASK)

type Reminder = { text: string; rodeOn: string }

// Stands for the engine at a turn's end: lists the agents given (the test
// changes the array between turns), ends each turn, then takes the next
// message, a prompt the person types, which a waiting reminder rides on. It
// records every prompt that entered, and each reminder in a prompt's context
// beside the prompt it rode on; while `drops.reason` is set it drops each
// prompt.
const NEXT = 'next'

const turnEngine = (on: On, agents: AgentInfo[]) => {
  const { queued, statuses } = engine(on, agents)
  const prompts: { text: string; origin: PromptOrigin }[] = []
  const reminders: Reminder[] = []
  const drops: { reason: string | undefined } = { reason: undefined }
  on('prompt.submit', (_, e) => {
    if (drops.reason !== undefined) return { drop: drops.reason }
    prompts.push({ text: e.text, origin: e.origin })
    reminders.push(...(e.context ?? []).filter(isReminder).map(text => ({ text, rodeOn: e.text })))
    return { text: e.text, context: e.context, origin: e.origin }
  })
  on('ui.log', () => ({ value: undefined }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  const endTurn = async ($: Engine, turnId: string, agentId?: string): Promise<void> => {
    await $.turn.complete({ ...TURN_END, turnId, ...(agentId === undefined ? {} : { agentId }) })
    await $.prompt.submit(typed(NEXT))
  }
  return { queued, statuses, prompts, reminders, endTurn, drops }
}

// A delivery's leading line and the delivery as it arrived.
const leadingLine = (text: string | undefined): { line: string; rest: string } => {
  const [line = '', ...rest] = (text ?? '').split('\n')
  return { line, rest: rest.join('\n') }
}

test('the main loop’s turn end shows the idle names with the done and failed counts', async ($, on) => {
  const agents = [...AGENTS]
  const { statuses, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await endTurn($, 't2')
  agents.splice(0, agents.length, agent('a5', 'builder', 'running'))
  await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  await endTurn($, 't3')
  await endTurn($, 't4', 'a5')

  // The first turn end names researcher and helper, the idle agents, so the
  // status line names them from then on.
  expect(statuses).toEqual([
    'agents idle: helper, researcher; 1 done, 1 failed',
    'agents idle: helper, researcher; 1 done, 1 failed',
    'agents idle: helper, researcher; 1 done, 1 failed',
    undefined,
    undefined,
  ])
})

test('the main loop’s turn end names each idle agent once, in a reminder on the next prompt', async ($, on) => {
  const { prompts, reminders, endTurn } = turnEngine(on, [
    { ...agent('a1', 'researcher', 'idle'), teammateId: 'researcher@quiet' },
    agent('a3', 'scout', 'completed'),
    agent('a4', 'tester', 'failed'),
    agent('a5', 'builder', 'running'),
    agent('a6', 'drafter', 'killed'),
  ])
  // researcher is idle on both sources; builder by its consumed notice alone.
  // scout, tester and drafter have ended, so none is named (ruled 2026-12-07).
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.session.receive(fromTeammate('builder', REPORT))
  await $.session.receive(fromTeammate('builder', idleNotice('builder', 'done')))

  await endTurn($, 't1')

  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['builder', 'researcher'], rodeOn: NEXT },
  ])
  // The person's prompt alone entered, as typed.
  expect(prompts).toEqual([{ text: NEXT, origin: { kind: 'composer' } }])
})

// Ruled 2026-12-07 (ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents): an
// agent that has ended cannot be stopped (TaskStop answers "Task … is not
// running (status: completed)"), so the reminder does not name one for a stop.
// drafter is idle by its consumed notice alone, and listed as stopped.
test('the reminder names no agent listed as completed, failed or killed; an idle one is still named', async ($, on) => {
  const { reminders, endTurn } = turnEngine(on, [
    agent('a1', 'researcher', 'idle'),
    agent('a3', 'scout', 'completed'),
    agent('a4', 'tester', 'failed'),
    agent('a6', 'drafter', 'killed'),
  ])
  await $.session.receive(fromTeammate('drafter', REPORT))
  await $.session.receive(fromTeammate('drafter', idleNotice('drafter', 'done')))

  await endTurn($, 't1')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher']])
})

test('a turn end submits no prompt; the reminder rides once, on the next prompt', async ($, on) => {
  const { prompts, reminders } = turnEngine(on, [agent('a3', 'scout', 'idle')])

  await $.turn.complete(TURN_END)
  await $.prompt.submit(typed('carry on'))
  await $.prompt.submit(typed('and then?'))

  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: 'carry on' },
  ])
  // The person's two prompts alone entered: none of the plugin's own.
  expect(prompts.map(p => p.text)).toEqual(['carry on', 'and then?'])
})

// Ruled 2026-11-15: no agent is named twice in one message.
test('an agent the riding reminder names is left out of the same prompt’s idle line; one idle since is still in it', async ($, on) => {
  engine(on, [agent('a1', 'researcher', 'idle'), agent('a2', 'helper', 'running')])
  const entered = engineTakesPrompts(on)
  on('ui.log', () => ({ value: undefined }))
  on('turn.complete', (_, e) => ({ text: e.answer }))

  // researcher's idle notice is taken out, then an answered turn end names it.
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.session.receive(fromTeammate('helper', REPORT))
  await $.turn.complete(TURN_END)
  // helper's idle notice is taken out after that turn end, so the reminder
  // does not name it, and a taken-out notice carries no reminder.
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))
  await $.prompt.submit(typed('carry on'))

  const context = entered.flatMap(prompt => prompt.context ?? [])
  expect(context.filter(isReminder).map(named)).toEqual([['researcher']])
  expect(context.filter(line => !isReminder(line))).toEqual([helperIdle])
})

test('an agent the reminder named on a delivery is left out of the next prompt’s idle line', async ($, on) => {
  const { queued } = engine(on, [agent('a1', 'researcher', 'idle'), agent('a2', 'helper', 'running')])
  const entered = engineTakesPrompts(on)
  on('ui.log', () => ({ value: undefined }))
  on('turn.complete', (_, e) => ({ text: e.answer }))

  // researcher's idle notice is taken out, then an answered turn end names it.
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  await $.turn.complete(TURN_END)
  // The reminder rides on helper's report, then helper's idle notice is taken out.
  await $.session.receive(fromTeammate('helper', REPORT))
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))
  await $.prompt.submit(typed('carry on'))

  const { line, rest } = leadingLine(queued.at(-1))
  expect(isReminder(line)).toBe(true)
  expect(named(line)).toEqual(['researcher'])
  expect(rest).toBe(REPORT)
  expect(entered).toEqual([{ text: 'carry on', context: [helperIdle] }])
})

test('the reminder rides once, as a leading line, on the next delivery to the main conversation', async ($, on) => {
  const { queued, reminders } = turnEngine(on, [
    agent('a3', 'scout', 'idle'),
    agent('a1', 'researcher', 'running'),
  ])

  await $.turn.complete(TURN_END)
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.prompt.submit(typed('carry on'))

  expect(queued).toHaveLength(1)
  const { line, rest } = leadingLine(queued[0])
  expect(isReminder(line)).toBe(true)
  expect(named(line)).toEqual(['scout'])
  expect(rest).toBe(REPORT)
  expect(reminders).toEqual([])
})

// Ruled 2026-11-15: "we shouldn't have double-reminders". An idle notice the
// plugin queues with its prompt to stop that agent does not also carry the
// reminder's prompt to stop it; the reminder still rides for the others it
// names, and waits for the next message for that agent.
test('an idle notice that prompts a stop of its agent carries no reminder naming that agent; the others ride on it', async ($, on) => {
  const { queued, reminders } = turnEngine(on, [
    agent('a1', 'researcher', 'idle'),
    agent('a3', 'scout', 'idle'),
  ])
  const firstAnswer = idleNotice('researcher', 'pong')
  const secondAnswer = idleNotice('researcher', 'pong again')

  // researcher answers by ending its turn, with no report sent, so its idle
  // notice is queued with the prefix; an answered turn end then names it and
  // scout. researcher wakes on its own and goes idle again.
  await $.session.receive(fromTeammate('researcher', firstAnswer))
  await $.turn.complete(TURN_END)
  await $.session.receive(fromTeammate('researcher', secondAnswer))
  await $.prompt.submit(typed('carry on'))

  expect(queued).toHaveLength(2)
  const { line, rest } = leadingLine(queued[1])
  expect(isReminder(line)).toBe(true)
  expect(named(line)).toEqual(['scout'])
  expect(rest).toEqual(prefixed(secondAnswer))
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['researcher'], rodeOn: 'carry on' },
  ])
})

test('a delivery not from an agent is queued as it came; the waiting reminder rides on the next prompt', async ($, on) => {
  const { queued, reminders } = turnEngine(on, [agent('a3', 'scout', 'idle')])

  await $.turn.complete(TURN_END)
  // The person's own words, from a Remote Control client and from Slack.
  await $.session.receive({ origin: { kind: 'bridge' }, text: 'How is it going?' })
  await $.session.receive({ origin: { kind: 'slack-ping' }, text: 'Any news?' })
  await $.prompt.submit(typed('carry on'))

  expect(queued).toEqual(['How is it going?', 'Any news?'])
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: 'carry on' },
  ])
})

test('a delivery taken out carries no reminder; the next message does', async ($, on) => {
  const { queued, reminders } = turnEngine(on, [
    agent('a3', 'scout', 'idle'),
    agent('a1', 'researcher', 'running'),
  ])
  await $.session.receive(fromTeammate('researcher', REPORT))

  await $.turn.complete(TURN_END)
  // The hook saw a message from researcher and takes out its idle notice.
  const result = await $.session.receive(fromTeammate('researcher', IDLE))
  await $.prompt.submit(typed('carry on'))

  expectConsumed(result)
  expect(queued).toEqual([REPORT])
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: 'carry on' },
  ])
})

test('a delivery taken out beneath the plugin leaves the reminder for the next message', async ($, on) => {
  // The engine's stand-ins written out: turnEngine's queues every delivery.
  on('agent.list', () => ({ value: [agent('a3', 'scout', 'idle'), agent('a1', 'researcher', 'running')] }))
  on('session.receive', () => ({ consumed: 'taken out beneath' }))
  on('ui.status', () => ({ value: undefined }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  const reminders: Reminder[] = []
  on('prompt.submit', (_, e) => {
    reminders.push(...(e.context ?? []).filter(isReminder).map(text => ({ text, rodeOn: e.text })))
    return { text: e.text, context: e.context, origin: e.origin }
  })

  await $.turn.complete(TURN_END)
  const result = await $.session.receive(fromTeammate('researcher', REPORT))
  await $.prompt.submit(typed('carry on'))

  expectConsumed(result)
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: 'carry on' },
  ])
})

test('an agent the main conversation messages before the reminder rides is left out of it', async ($, on) => {
  const { reminders } = turnEngine(on, [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle')])

  await $.turn.complete(TURN_END)
  await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  await $.prompt.submit(typed('carry on'))

  expect(reminders.map(r => named(r.text))).toEqual([['scout']])
})

test('an agent working again when the next message comes waits in the reminder until it stops again', async ($, on) => {
  const agents = [agent('a1', 'shepherd', 'idle')]
  const { reminders } = turnEngine(on, agents)

  await $.turn.complete(TURN_END)
  // Woken by its own background work before the person typed.
  agents.splice(0, agents.length, agent('a1', 'shepherd', 'running'))
  await $.prompt.submit(typed('carry on'))
  expect(reminders).toEqual([])

  agents.splice(0, agents.length, agent('a1', 'shepherd', 'idle'))
  await $.prompt.submit(typed('and then?'))
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['shepherd'], rodeOn: 'and then?' },
  ])
})

test('an agent named while idle that has ended when the next message comes is not named for a stop', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a2', 'helper', 'idle')]
  const { reminders } = turnEngine(on, agents)

  await $.turn.complete(TURN_END)
  // researcher's task ended before the person typed.
  agents.splice(0, 1, agent('a1', 'researcher', 'completed'))
  await $.prompt.submit(typed('carry on'))

  expect(reminders.map(r => named(r.text))).toEqual([['helper']])
})

test('an agent already named is not named again; a newcomer is named alone', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  // The next turn ends with the same agents still listed.
  await endTurn($, 't2')
  agents.push(agent('a2', 'helper', 'idle'))
  await endTurn($, 't3')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher', 'scout'], ['helper']])
})

test('an agent leaving those already named raises no reminder', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  // scout stopped, and dropped from the list.
  agents.splice(1, 1)
  await endTurn($, 't2')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher', 'scout']])
})

test('an agent that works and goes idle again on its own is not named again', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  // Woken by its own background work, with no message from the main
  // conversation: no agent is left to name at this end.
  agents.splice(0, agents.length, agent('a1', 'researcher', 'running'))
  await endTurn($, 't2')
  agents.splice(0, agents.length, agent('a1', 'researcher', 'idle'))
  await endTurn($, 't3')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher']])
})

test('a message from the main conversation lets an agent be named once more when it next stops', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  // One addressed by its name, one by its agent id.
  await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  await $.session.send(mainSends('a3', 'Check the fix.'))
  agents.splice(0, agents.length, agent('a1', 'researcher', 'running'), agent('a3', 'scout', 'running'))
  await endTurn($, 't2')
  agents.splice(0, agents.length, agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle'))
  await endTurn($, 't3')
  await endTurn($, 't4')

  expect(reminders.map(r => named(r.text))).toEqual([
    ['researcher', 'scout'],
    ['researcher', 'scout'],
  ])
})

test('a message to one named agent leaves the others kept', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  agents.splice(0, 1, agent('a1', 'researcher', 'running'))
  await endTurn($, 't2')
  agents.splice(0, 1, agent('a1', 'researcher', 'idle'))
  await endTurn($, 't3')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher', 'scout'], ['researcher']])
})

test('a named idle agent stays on the status line by name until the main conversation messages it', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle'), agent('a3', 'scout', 'completed')]
  const { statuses, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  expect(statuses.at(-1)).toBe('agents idle: researcher; 1 done')
  await endTurn($, 't2')
  expect(statuses.at(-1)).toBe('agents idle: researcher; 1 done')

  await $.session.send(mainSends('researcher', 'Now fix the tests.'))
  expect(statuses.at(-1)).toBe('agents: 1 done')
})

test('a prompt that did not enter leaves the reminder for the next one', async ($, on) => {
  const { statuses, reminders, endTurn, drops } = turnEngine(on, [agent('a1', 'researcher', 'idle')])

  drops.reason = 'a Stop stands'
  await endTurn($, 't1')
  expect(reminders).toEqual([])
  expect(statuses.at(-1)).toBe('agents idle: researcher')

  drops.reason = undefined
  await $.prompt.submit(typed('carry on'))
  await $.prompt.submit(typed('and then?'))
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['researcher'], rodeOn: 'carry on' },
  ])
})

test('a reminder still waiting outlasts the next turn end, and rides once', async ($, on) => {
  const { reminders, drops } = turnEngine(on, [agent('a1', 'researcher', 'idle')])

  await $.turn.complete({ ...TURN_END, turnId: 't1' })
  drops.reason = 'a Stop stands'
  await $.prompt.submit(typed('carry on'))
  await $.turn.complete({ ...TURN_END, turnId: 't2' })
  drops.reason = undefined
  await $.prompt.submit(typed('and then?'))
  await $.prompt.submit(typed('anything else?'))

  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['researcher'], rodeOn: 'and then?' },
  ])
})

test('a new agent under the name of one already named is named', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  agents.splice(0, agents.length, agent('a7', 'researcher', 'idle'))
  await endTurn($, 't2')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher'], ['researcher']])
})

// An agent a plugin started, as `$.agent.list()` lists it: `spawnedBy` names
// the plugin. The model did not start it.
const pluginAgent = (id: string, status: AgentInfo['status']): AgentInfo => ({
  id,
  description: 'Check a question for the person',
  type: 'denubis-hook-question-zone:checker',
  status,
  spawnedBy: 'denubis-hook-question-zone',
})

// Idle, not finished: a finished one has ended, and is not named for that
// alone (ruled 2026-12-07).
test('an idle agent a plugin started is not named in the reminder', async ($, on) => {
  const agents = [pluginAgent('a-check-1', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await endTurn($, 't1')
  expect(reminders).toEqual([])

  agents.push(agent('a3', 'scout', 'idle'))
  await endTurn($, 't2')
  expect(reminders.map(r => r.text.includes('a-check-1'))).toEqual([false])
  expect(reminders.map(r => named(r.text))).toEqual([['scout']])
})

test('a plugin’s agent whose idle notice was taken out is not named in the reminder either', async ($, on) => {
  const agents = [{ ...pluginAgent('a-check-1', 'running'), name: 'helper' }, agent('a3', 'scout', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)

  await $.session.receive(fromTeammate('helper', REPORT))
  await $.session.receive(fromTeammate('helper', idleNotice('helper', 'done')))
  await endTurn($, 't1')

  expect(reminders.map(r => named(r.text))).toEqual([['scout']])
})

test('a turn end with only working agents names no one', async ($, on) => {
  const { reminders, endTurn } = turnEngine(on, [agent('a5', 'builder', 'running')])

  await endTurn($, 't1')

  expect(reminders).toEqual([])
})

test('an agent waiting on its own background work is not named, and is named once when it is idle', async ($, on) => {
  const agents = [agent('a1', 'shepherd', 'waiting')]
  const { statuses, reminders, endTurn } = turnEngine(on, agents)
  await $.session.receive(fromTeammate('shepherd', REPORT))
  await $.session.receive(fromTeammate('shepherd', idleNotice('shepherd', 'Watching the jobs.')))

  await endTurn($, 't1')
  expect(reminders).toEqual([])
  expect(statuses.at(-1)).toBeUndefined()

  // Its shell or monitor ended and it has nothing left to wait on.
  agents.splice(0, agents.length, agent('a1', 'shepherd', 'idle'))
  await endTurn($, 't2')
  await endTurn($, 't3')
  expect(reminders.map(r => named(r.text))).toEqual([['shepherd']])
  expect(statuses.at(-1)).toBe('agents idle: shepherd')
})

test('an idle teammate no longer listed leaves the status line and the next reminder', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle')]
  const { statuses, reminders, endTurn } = turnEngine(on, agents)
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))

  await endTurn($, 't1')
  // Stopped, and dropped from the list; another idle agent is listed.
  agents.splice(0, agents.length, agent('a3', 'scout', 'idle'))
  await endTurn($, 't2')

  expect(reminders.map(r => named(r.text))).toEqual([['researcher'], ['scout']])
  expect(statuses.at(-1)).toBe('agents idle: scout')
})

test('a subagent’s turn end names no one and writes no state', async ($, on) => {
  const { reminders, endTurn } = turnEngine(on, [agent('a1', 'researcher', 'idle')])
  const writes = stateWrites(on)

  await endTurn($, 't1', 'a5')
  expect(reminders).toEqual([])
  expect(writes).toEqual([])

  // The same agents at the main loop's end are named: the subagent's end
  // recorded nothing.
  await endTurn($, 't2')
  expect(reminders.map(r => named(r.text))).toEqual([['researcher']])
})

test('a turn end whose agent list fails keeps the idle names and the record, so no second reminder follows', async ($, on) => {
  // The engine's stand-ins written out: turnEngine's list cannot fail.
  // builder is idle by its consumed notice alone, its roster word still
  // `running`, so only the idle names can keep it on the status line.
  let isListing = true
  on('agent.list', () => {
    if (!isListing) throw new Error('the roster is unreadable')
    return { value: [agent('a5', 'builder', 'running')] }
  })
  on('session.receive', (_, e) => ({ text: e.text }))
  const statuses: (string | undefined)[] = []
  on('ui.status', (_, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('ui.log', () => ({ value: undefined }))
  const reminders: string[] = []
  on('prompt.submit', (_, e) => {
    reminders.push(...(e.context ?? []).filter(isReminder))
    return { text: e.text, context: e.context, origin: e.origin }
  })
  on('turn.complete', (_, e) => ({ text: e.answer }))
  const endTurn = async (turnId: string): Promise<void> => {
    await $.turn.complete({ ...TURN_END, turnId })
    await $.prompt.submit(typed(NEXT))
  }
  await $.session.receive(fromTeammate('builder', REPORT))
  await $.session.receive(fromTeammate('builder', idleNotice('builder', 'done')))

  await endTurn('t1')
  isListing = false
  await endTurn('t2')
  isListing = true
  await endTurn('t3')

  expect(reminders.map(named)).toEqual([['builder']])
  expect(statuses.at(-1)).toBe('agents idle: builder')
})

test('/tidy stops each idle, done or failed agent and says what was refused', async ($, on) => {
  const asked: (string | undefined)[] = []
  on('command.register', () => ({ value: { command: 'tidy' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('agent.list', () => ({ value: AGENTS }))
  on('tool.call', (_, e) => {
    if (e.tool !== 'TaskStop') return { deny: 'only TaskStop in this test' }
    asked.push(e.task_id)
    if (e.task_id === 'a2') return { deny: 'the person said no' }
    if (e.task_id === 'a4') return { isError: true, result: undefined, text: 'no such task' }
    return { result: { message: 'stopped', task_id: e.task_id ?? '', task_type: 'local_agent' } }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const { text } = await $.command.run({
    command: 'tidy',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 80 },
  })

  expect(asked).toEqual(['a1', 'a2', 'a3', 'a4'])
  expect(text).toContain('Stopped: researcher (a1), scout (a3)')
  expect(text).toContain('Refused: helper (a2): the person said no')
  expect(text).toContain('Failed: tester (a4): no such task')
  expect(text).not.toContain('builder')
})

test('/tidy leaves a finished agent a plugin started alone', async ($, on) => {
  const asked: (string | undefined)[] = []
  on('command.register', () => ({ value: { command: 'tidy' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('agent.list', () => ({ value: [pluginAgent('a-check-1', 'completed'), agent('a3', 'scout', 'completed')] }))
  on('tool.call', (_, e) => {
    if (e.tool !== 'TaskStop') return { deny: 'only TaskStop in this test' }
    asked.push(e.task_id)
    return { result: { message: 'stopped', task_id: e.task_id ?? '', task_type: 'local_agent' } }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({
    command: 'tidy',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 80 },
  })

  expect(asked).toEqual(['a3'])
})

test('/tidy with nothing to stop says so and calls no tool', async ($, on) => {
  on('command.register', () => ({ value: { command: 'tidy' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('agent.list', () => ({ value: [agent('a5', 'builder', 'running')] }))
  on('tool.call', () => ({ deny: 'no tool should be called' }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const { text } = await $.command.run({
    command: 'tidy',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 80 },
  })

  expect(text).toBe('quiet-agents: no idle, completed or failed agents to stop.')
})

// The person's `/quiet-agents` command, as typed at the prompt.
const COMMAND_RUN = {
  origin: { kind: 'composer' },
  presentation: { isFullscreen: false, columns: 80 },
} as const

const quietAgentsCommand = (on: On): void => {
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
}

const quietAgents = async ($: Engine, args: string): Promise<string> => {
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const { text } = await $.command.run({ command: 'quiet-agents', args, ...COMMAND_RUN })
  return text ?? ''
}

test('a muted agent’s idle notice after its report is taken out, as an unmuted one’s is, and the status line shows it muted', async ($, on) => {
  const { queued, statuses } = engine(on, [agent('a1', 'shepherd', 'idle')])
  quietAgentsCommand(on)

  const text = await quietAgents($, 'mute shepherd')
  await $.session.receive(fromTeammate('shepherd', REPORT))
  const result = await $.session.receive(fromTeammate('shepherd', idleNotice('shepherd', 'Watching the jobs.')))

  expect(text).toContain('shepherd')
  expectConsumed(result)
  expect(queued).toEqual([REPORT])
  expect(statuses.at(-1)).toBe('agents muted: shepherd')
})

// Ruled 2026-11-15: a mute silences only the naming of the agent, never a
// delivery. An agent that answers by ending its turn sends no report; its
// answer is only in the idle notice's `result`.
test('a muted agent that answers by ending its turn, with no report sent, has its idle notice queued whole behind one line', async ($, on) => {
  const { queued } = engine(on, [agent('a1', 'shepherd', 'idle')])
  quietAgentsCommand(on)
  const answer = idleNotice('shepherd', 'pong')

  await quietAgents($, 'mute shepherd')
  const result = await $.session.receive(fromTeammate('shepherd', answer))

  expect(result.consumed).toBeUndefined()
  expect(queued).toHaveLength(1)
  expect(leadingLine(queued[0]).rest).toBe(answer)
})

// The person, 2026-11-15: "we just don't want the nag. we're musting *this
// nag*". Reading "this nag" as every prompt to stop the agent is the
// assistant's: so a muted agent's queued notice gives the model no prompt to
// stop it; an unmuted agent's still does.
test('a muted agent’s queued idle notice carries no instruction to stop it; an unmuted one’s does', async ($, on) => {
  const { queued } = engine(on, [agent('a1', 'shepherd', 'idle'), agent('a2', 'researcher', 'idle')])
  quietAgentsCommand(on)
  const mutedAnswer = idleNotice('shepherd', 'pong')
  const answer = idleNotice('researcher', 'pong')

  await quietAgents($, 'mute shepherd')
  await $.session.receive(fromTeammate('shepherd', mutedAnswer))
  await $.session.receive(fromTeammate('researcher', answer))

  expect(queued).toHaveLength(2)
  const muted = leadingLine(queued[0])
  expect(muted.rest).toBe(mutedAnswer)
  expect(muted.line.includes('TaskStop')).toBe(false)
  expect(queued[1]).toEqual(prefixed(answer))
})

test('a muted agent’s own messages still come through', async ($, on) => {
  const { queued } = engine(on, [agent('a1', 'shepherd', 'idle')])
  quietAgentsCommand(on)

  await quietAgents($, 'mute shepherd')
  await $.session.receive(fromTeammate('shepherd', REPORT))

  expect(queued).toEqual([REPORT])
})

test('the next prompt’s idle line leaves out a muted agent', async ($, on) => {
  engine(on, [agent('a1', 'shepherd', 'idle')])
  quietAgentsCommand(on)
  const entered = engineTakesPrompts(on)

  await $.session.receive(fromTeammate('shepherd', REPORT))
  await $.session.receive(fromTeammate('shepherd', idleNotice('shepherd', 'Watching the jobs.')))
  await quietAgents($, 'mute shepherd')
  await $.prompt.submit(typed('carry on'))

  expect(entered).toEqual([{ text: 'carry on', context: undefined }])
})

test('a muted agent is left out of the reminder, and is named once after it is unmuted', async ($, on) => {
  const agents = [agent('a1', 'shepherd', 'idle'), agent('a3', 'scout', 'idle')]
  const { statuses, reminders, endTurn } = turnEngine(on, agents)
  quietAgentsCommand(on)

  await quietAgents($, 'mute shepherd')
  await endTurn($, 't1')
  expect(reminders.map(r => named(r.text))).toEqual([['scout']])
  expect(statuses.at(-1)).toBe('agents idle: scout; muted: shepherd')

  await quietAgents($, 'unmute shepherd')
  await endTurn($, 't2')
  await endTurn($, 't3')
  expect(reminders.map(r => named(r.text))).toEqual([['scout'], ['shepherd']])
  expect(statuses.at(-1)).toBe('agents idle: scout, shepherd')
})

test('an agent muted while its reminder waits is left out of it until it is unmuted', async ($, on) => {
  const { reminders } = turnEngine(on, [agent('a1', 'shepherd', 'idle'), agent('a3', 'scout', 'idle')])
  quietAgentsCommand(on)

  await $.turn.complete(TURN_END)
  await quietAgents($, 'mute shepherd')
  await $.prompt.submit(typed('carry on'))
  expect(reminders.map(r => named(r.text))).toEqual([['scout']])

  await quietAgents($, 'unmute shepherd')
  await $.prompt.submit(typed('and then?'))
  await $.prompt.submit(typed('anything else?'))
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: 'carry on' },
    { names: ['shepherd'], rodeOn: 'and then?' },
  ])
})

test('a mute is tied to the agent, not its name, and ends once the agent leaves the list', async ($, on) => {
  const agents = [agent('a1', 'shepherd', 'idle')]
  const { reminders, endTurn } = turnEngine(on, agents)
  quietAgentsCommand(on)

  await quietAgents($, 'mute shepherd')
  await endTurn($, 't1')
  // Stopped and dropped from the list, then a new agent under its name.
  agents.splice(0, agents.length)
  await endTurn($, 't2')
  agents.push(agent('a7', 'shepherd', 'idle'))
  await endTurn($, 't3')
  // The first agent resumed under its own id: its mute ended when it left.
  agents.splice(0, agents.length, agent('a1', 'shepherd', 'idle'))
  await endTurn($, 't4')

  expect(reminders.map(r => named(r.text))).toEqual([['shepherd'], ['shepherd']])
})

test('a mute ends when the agent is stopped, so the agent resumed under its id is named and not shown muted', async ($, on) => {
  const agents = [agent('a1', 'shepherd', 'idle'), agent('a3', 'scout', 'idle')]
  const { statuses, reminders, endTurn } = turnEngine(on, agents)
  quietAgentsCommand(on)

  await quietAgents($, 'mute shepherd')
  await endTurn($, 't1')
  // Stopped: still listed, as `killed`.
  agents.splice(0, 1, agent('a1', 'shepherd', 'killed'))
  await endTurn($, 't2')
  // Resumed under its own id, and idle again.
  agents.splice(0, 1, agent('a1', 'shepherd', 'idle'))
  await endTurn($, 't3')

  expect(reminders.map(r => named(r.text))).toEqual([['scout'], ['shepherd']])
  expect(statuses.at(-1)).toBe('agents idle: scout, shepherd')
})

test('muting a name no agent has mutes nothing; mute alone lists the muted agents', async ($, on) => {
  const { statuses } = engine(on, [agent('a1', 'shepherd', 'idle'), agent('a2', 'helper', 'idle')])
  quietAgentsCommand(on)

  const unknown = await quietAgents($, 'mute nobody')
  const before = await quietAgents($, 'mute')
  await quietAgents($, 'mute shepherd')
  const after = await quietAgents($, 'mute')

  expect(unknown).toContain('nobody')
  expect(statuses).toEqual(['agents muted: shepherd'])
  expect(before).not.toContain('shepherd')
  expect(after).toContain('shepherd')
  expect(after).not.toContain('helper')
})

test('the command without a known subcommand names its subcommands and changes nothing', async ($, on) => {
  const { statuses } = engine(on, [agent('a1', 'shepherd', 'idle')])
  quietAgentsCommand(on)

  const text = await quietAgents($, 'shush shepherd')

  expect(text).toContain('mute')
  expect(text).toContain('unmute')
  expect(statuses).toEqual([])
})

test('/tidy leaves a muted agent alone', async ($, on) => {
  const asked: (string | undefined)[] = []
  quietAgentsCommand(on)
  on('agent.list', () => ({ value: AGENTS }))
  on('ui.status', () => ({ value: undefined }))
  on('tool.call', (_, e) => {
    if (e.tool !== 'TaskStop') return { deny: 'only TaskStop in this test' }
    asked.push(e.task_id)
    return { result: { message: 'stopped', task_id: e.task_id ?? '', task_type: 'local_agent' } }
  })

  await quietAgents($, 'mute researcher')
  await $.command.run({ command: 'tidy', args: '', ...COMMAND_RUN })

  expect(asked).toEqual(['a2', 'a3', 'a4'])
})

test('a turn the person interrupted or an error ended names no one; the next answered turn does', async ($, on) => {
  const { reminders, endTurn } = turnEngine(on, [agent('a3', 'scout', 'idle')])

  await $.turn.complete({ ...TURN_END, turnId: 't1', reason: 'aborted', isAborted: true })
  await $.turn.complete({ ...TURN_END, turnId: 't2', reason: 'error' })
  await $.prompt.submit(typed(NEXT))
  expect(reminders).toEqual([])

  await endTurn($, 't3')
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['scout'], rodeOn: NEXT },
  ])
})

test('a refused turn names no one either; each unanswered end still sets the status line', async ($, on) => {
  // scout, ended, is counted; researcher, idle, is the agent to name.
  const { statuses, reminders, endTurn } = turnEngine(on, [
    agent('a3', 'scout', 'completed'),
    agent('a1', 'researcher', 'idle'),
  ])

  await $.turn.complete({
    ...TURN_END,
    turnId: 't1',
    reason: 'refusal',
    refusal: { category: null, explanation: null },
  })
  await $.turn.complete({ ...TURN_END, turnId: 't2', reason: 'aborted', isAborted: true })
  await $.turn.complete({ ...TURN_END, turnId: 't3', reason: 'error' })
  await $.prompt.submit(typed(NEXT))
  expect(reminders).toEqual([])
  expect(statuses).toEqual(['agents: 1 done', 'agents: 1 done', 'agents: 1 done'])

  await endTurn($, 't4')
  expect(reminders.map(r => ({ names: named(r.text), rodeOn: r.rodeOn }))).toEqual([
    { names: ['researcher'], rodeOn: NEXT },
  ])
})

test('an unanswered turn end still drops a stopped teammate from the status line', async ($, on) => {
  const agents = [agent('a1', 'researcher', 'idle')]
  const { statuses, reminders, endTurn } = turnEngine(on, agents)
  await $.session.receive(fromTeammate('researcher', REPORT))
  await $.session.receive(fromTeammate('researcher', IDLE))
  // Stopped, and dropped from the list; a finished subagent and an idle
  // agent are listed.
  agents.splice(0, agents.length, agent('a3', 'scout', 'completed'), agent('a2', 'helper', 'idle'))

  await $.turn.complete({ ...TURN_END, turnId: 't1', reason: 'aborted', isAborted: true })
  expect(statuses.at(-1)).toBe('agents: 1 done')
  await $.prompt.submit(typed(NEXT))
  expect(reminders).toEqual([])

  // The unanswered end recorded no names: the next answered end names the
  // idle one.
  await endTurn($, 't2')
  expect(reminders.map(r => named(r.text))).toEqual([['helper']])
})

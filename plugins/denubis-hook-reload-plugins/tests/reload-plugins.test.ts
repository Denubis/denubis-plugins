import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { register } from '../hooks/register'

const NOW = Date.parse('2026-12-24T00:12:31.123Z')
const LONG_AGO = '2026-12-23T00:00:00.000Z'
const JUST_NOW = '2026-12-24T00:12:31.000Z'
const HOME = '/home/someone'
const FOLDER = `${HOME}/.claude/plugins/reload`
const REQUEST = `${FOLDER}/request.json`
const SESSION = 'aaaa-1111'
const PID = 4242
const STARTED = { cwd: '/repo', surface: 'terminal', isInteractive: true } as const

const fileOf = (session: string, folder = FOLDER) => `${folder}/sessions/${session}.json`
const request = (id: string, requested_at: string) => JSON.stringify({ id, requested_at })

// Stands for Claude Code beneath the plugin: its files, its session, and
// `/reload-plugins`. A test decides how the command answers; until it does, the
// command is queued behind a turn.
const engine = (on: On, files: Map<string, string>, variables: Record<string, string> = { HOME }) => {
  const clock = mock.clock(on, { now: NOW })
  mock.env(on, variables)
  const session: { id: string; variables: Record<string, string> } = {
    id: SESSION,
    variables: { CLAUDE_PID: String(PID) },
  }
  const runs: { command: string; args: string }[] = []
  const shown: { status: string | undefined } = { status: undefined }
  const disk = { isWritable: true }
  const failIfReadOnly = (call: string, path: string) => {
    if (!disk.isWritable) throw new Error(`$.fs.${call} ${path} failed: EROFS`)
  }
  let settle: { answer: (text: string) => void; refuseToRun: () => void } | undefined

  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.end', (_, e) => ({ sessionId: e.sessionId }))
  on('session.id', () => ({ value: session.id }))
  on('session.cwd', () => ({ value: '/repo' }))
  on('process.hookEnv', () => ({ value: session.variables }))
  on('fs.read', (_, e) => {
    const text = files.get(e.path)
    if (text === undefined) throw new Error(`$.fs.read ${e.path} failed: ENOENT`)
    return { value: text }
  })
  on('fs.exists', (_, e) => ({ value: files.has(e.path) }))
  on('fs.write', (_, e) => {
    failIfReadOnly('write', e.path)
    files.set(e.path, e.text)
    return { value: undefined }
  })
  on('fs.remove', (_, e) => {
    failIfReadOnly('remove', e.path)
    if (!files.delete(e.path)) throw new Error(`$.fs.remove ${e.path} failed: ENOENT`)
    return { value: undefined }
  })
  on('ui.status', (_, e) => {
    shown.status = e.text
    return { value: undefined }
  })
  on('command.run', (_, e) => {
    runs.push({ command: e.command, args: e.args })
    return new Promise<{ text: string }>((resolve, reject) => {
      settle = { answer: text => resolve({ text }), refuseToRun: () => reject(new Error('not run')) }
    })
  })
  return {
    clock,
    session,
    runs,
    shown,
    disk,
    answer: (text: string) => settle?.answer(text),
    refuseToRun: () => settle?.refuseToRun(),
    state: (id = SESSION, folder = FOLDER): unknown => {
      const text = files.get(fileOf(id, folder))
      return text === undefined ? undefined : JSON.parse(text)
    },
  }
}

const file = (request_id: string | null, state: string, detail = '', session_id = SESSION) => ({
  session_id,
  pid: PID,
  cwd: '/repo',
  request_id,
  state,
  detail,
})

test('a session that starts before any request says it runs the installed versions', async ($, on) => {
  const { clock, runs, state } = engine(on, new Map())

  await $.session.start(STARTED)
  await clock.advance(3_000)

  expect(state()).toEqual(file(null, 'reloaded'))
  expect(runs).toEqual([])
})

test('a session that starts after a request has loaded its versions and does not reload', async ($, on) => {
  const { clock, runs, state } = engine(on, new Map([[REQUEST, request('r1', LONG_AGO)]]))

  await $.session.start(STARTED)
  await clock.advance(3_000)

  expect(state()).toEqual(file('r1', 'reloaded'))
  expect(runs).toEqual([])
})

test('a request less than a minute old at the start is run once more', async ($, on) => {
  const { clock, runs, state } = engine(on, new Map([[REQUEST, request('r1', JUST_NOW)]]))

  await $.session.start(STARTED)
  await clock.advance(1_000)

  expect(runs).toEqual([{ command: 'reload-plugins', args: '' }])
  expect(state()).toEqual(file('r1', 'waiting'))
})

test('a new request runs the command once, and the session waits', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, shown, state } = engine(on, files)
  await $.session.start(STARTED)
  await clock.advance(5_000)

  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(30_000)

  expect(runs).toEqual([{ command: 'reload-plugins', args: '' }])
  expect(state()).toEqual(file('r1', 'waiting'))
  expect(shown.status).toBeUndefined()
})

test('the copy that starts after the reload confirms it', async ($, on) => {
  const files = new Map([
    [REQUEST, request('r1', JUST_NOW)],
    [fileOf(SESSION), JSON.stringify(file('r1', 'waiting'))],
  ])
  const { clock, runs, state } = engine(on, files)

  await $.session.start(STARTED)
  await clock.advance(3_000)

  expect(state()).toEqual(file('r1', 'reloaded'))
  expect(runs).toEqual([])
})

test('a file left by a killed process is no proof of a reload', async ($, on) => {
  const files = new Map([
    [REQUEST, request('r1', JUST_NOW)],
    [fileOf(SESSION), JSON.stringify({ ...file('r1', 'waiting'), pid: 999 })],
  ])
  const { clock, runs, state } = engine(on, files)

  await $.session.start(STARTED)
  await clock.advance(1_000)

  expect(runs.length).toBe(1)
  expect(state()).toEqual(file('r1', 'waiting'))
})

test('without process ids, a file with none is no proof either', async ($, on) => {
  const files = new Map([
    [REQUEST, request('r1', JUST_NOW)],
    [fileOf(SESSION), JSON.stringify({ ...file('r1', 'waiting'), pid: null })],
  ])
  const { clock, session, runs, state } = engine(on, files)
  session.variables = {}

  await $.session.start(STARTED)
  await clock.advance(1_000)

  expect(runs.length).toBe(1)
  expect(state()).toEqual({ ...file('r1', 'waiting'), pid: null })
})

test('a refusal is reported in the words of Claude Code, and the person is told what to type', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, shown, state, answer } = engine(on, files)
  await $.session.start(STARTED)
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)

  answer('This reload changes MCP tools. Run /reload-plugins --force to apply.')
  await clock.advance(5_000)

  expect(state()).toEqual(file('r1', 'refused', 'This reload changes MCP tools. Run /reload-plugins --force to apply.'))
  expect(shown.status).toContain('Type /reload-plugins --force')
  expect(shown.status).toContain('This reload changes MCP tools.')
  expect(runs.length).toBe(1)
})

test('a command Claude Code did not run is reported with the reason', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, shown, state, refuseToRun } = engine(on, files)
  await $.session.start(STARTED)
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)

  refuseToRun()
  await clock.advance(5_000)

  expect(state()).toEqual({ ...file('r1', 'refused'), detail: expect.stringContaining('command.run') })
  expect(shown.status).toContain('Type /reload-plugins:')
  expect(runs.length).toBe(1)
})

test('after a refusal, the next request is tried and the old advice goes', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, shown, state, answer } = engine(on, files)
  await $.session.start(STARTED)
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)
  answer('No.')
  await clock.advance(5_000)

  files.set(REQUEST, request('r2', JUST_NOW))
  await clock.advance(1_000)

  expect(runs.length).toBe(2)
  expect(state()).toEqual(file('r2', 'waiting'))
  expect(shown.status).toBeUndefined()
})

test('a session that changes its id moves its file', async ($, on) => {
  const files = new Map([[REQUEST, request('r1', LONG_AGO)]])
  const { clock, session, state } = engine(on, files)
  await $.session.start(STARTED)

  session.id = 'bbbb-2222'
  await clock.advance(1_000)

  expect(state()).toBeUndefined()
  expect(state('bbbb-2222')).toEqual(file('r1', 'reloaded', '', 'bbbb-2222'))
})

test('a session that ends takes its file away for good', async ($, on) => {
  const { clock, state } = engine(on, new Map())
  await $.session.start(STARTED)
  expect(state()).toEqual(file(null, 'reloaded'))

  await $.session.end({ reason: 'prompt_input_exit', sessionId: SESSION, resume: { id: SESSION } })
  await clock.advance(5_000)

  expect(state()).toBeUndefined()
})

test('a session cleared in place goes on answering requests', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, session, runs, state } = engine(on, files)
  await $.session.start(STARTED)

  await $.session.end({ reason: 'clear', sessionId: SESSION, resume: { id: SESSION } })
  session.id = 'bbbb-2222'
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)

  expect(runs.length).toBe(1)
  expect(state()).toBeUndefined()
  expect(state('bbbb-2222')).toEqual(file('r1', 'waiting', '', 'bbbb-2222'))
})

test('an answer that cannot be written does not stop the reload, and is written once it can be', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, disk, state } = engine(on, files)
  await $.session.start(STARTED)

  disk.isWritable = false
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(5_000)
  expect(runs).toEqual([{ command: 'reload-plugins', args: '' }])
  expect(state()).toEqual(file(null, 'reloaded'))

  disk.isWritable = true
  await clock.advance(1_000)
  expect(state()).toEqual(file('r1', 'waiting'))
  expect(runs.length).toBe(1)
})

test('a session whose first write fails answers a later request', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs, disk, state } = engine(on, files)
  disk.isWritable = false
  await $.session.start(STARTED)
  expect(state()).toBeUndefined()

  disk.isWritable = true
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)

  expect(runs.length).toBe(1)
  expect(state()).toEqual(file('r1', 'waiting'))
})

test('a session that changes its id while its file cannot be changed moves it once it can', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, session, disk, state } = engine(on, files)
  await $.session.start(STARTED)

  disk.isWritable = false
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)
  session.id = 'bbbb-2222'
  await clock.advance(1_000)
  expect(state()).toEqual(file(null, 'reloaded'))

  disk.isWritable = true
  await clock.advance(1_000)
  expect(state()).toBeUndefined()
  expect(state('bbbb-2222')).toEqual(file('r1', 'waiting', '', 'bbbb-2222'))
})

test('a session ends even when its file cannot be removed', async ($, on) => {
  const { disk } = engine(on, new Map())
  await $.session.start(STARTED)

  disk.isWritable = false
  const ended = await $.session.end({ reason: 'prompt_input_exit', sessionId: SESSION, resume: { id: SESSION } })

  expect(ended).toEqual({ sessionId: SESSION })
})

test('a run with nobody at the prompt is left alone', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs } = engine(on, files)

  await $.session.start({ cwd: '/repo', surface: null, isInteractive: false })
  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(5_000)

  expect([...files.keys()]).toEqual([REQUEST])
  expect(runs).toEqual([])
})

test('the files are in the configuration folder the session uses', async ($, on) => {
  const { state } = engine(on, new Map(), { HOME, CLAUDE_CONFIG_DIR: '/srv/claude-work' })

  await $.session.start(STARTED)

  expect(state(SESSION, '/srv/claude-work/plugins/reload')).toEqual(file(null, 'reloaded'))
  expect(state()).toBeUndefined()
})

test('a request file that cannot be understood starts nothing, and the next good one does', async ($, on) => {
  const files = new Map<string, string>()
  const { clock, runs } = engine(on, files)
  await $.session.start(STARTED)

  files.set(REQUEST, '{"id": "r1", "requ')
  await clock.advance(2_000)
  files.set(REQUEST, '{"other": true}')
  await clock.advance(2_000)
  expect(runs).toEqual([])

  files.set(REQUEST, request('r1', JUST_NOW))
  await clock.advance(1_000)
  expect(runs.length).toBe(1)
})

// `claude plugin test` cannot raise `plugin.register`, the event of Claude Code
// loading one plugin, at a start and at a reload. These tests call the module's
// own hooks on a session made here, with one look for each call of `look`.
const sessionThatHearsLoads = async () => {
  type Hook = (engine: unknown, event: unknown, next: unknown) => Promise<unknown>
  const hooks = new Map<string, Hook>()
  void register(((event: string, ...rest: unknown[]) => hooks.set(event, rest.at(-1) as Hook)) as unknown as On, {})
  const files = new Map<string, string>()
  const runs: { command: string; args: string }[] = []
  const shown: { status: string | undefined } = { status: undefined }
  let settle = (_: { text: string }) => {}
  let tick = () => {}
  const engine = {
    env: { get: async (name: string) => (name === 'HOME' ? HOME : undefined) },
    process: { hookEnv: async () => ({ CLAUDE_PID: String(PID) }) },
    session: { id: async () => SESSION, cwd: async () => '/repo' },
    clock: {
      now: async () => NOW,
      every: (_: number, look: () => void) => {
        tick = look
        return { cancel: () => {} }
      },
    },
    fs: {
      read: async (path: string) => files.get(path) ?? Promise.reject(new Error('ENOENT')),
      write: async (path: string, text: string) => void files.set(path, text),
    },
    command: {
      run: (input: { command: string; args: string }) => {
        runs.push(input)
        return new Promise(resolve => (settle = resolve))
      },
    },
    ui: { status: (text: string | undefined) => (shown.status = text) },
  }
  const settled = async () => {
    for (let step = 0; step < 50; step += 1) await undefined
  }
  await hooks.get('session.start')?.(engine, STARTED, async () => ({ cwd: '/repo' }))
  return {
    runs,
    shown,
    state: (): unknown => JSON.parse(files.get(fileOf(SESSION)) ?? 'null'),
    loadPlugin: () => hooks.get('plugin.register')?.(engine, { name: 'sample' }, async () => ({ allow: true })),
    look: async () => {
      tick()
      await settled()
    },
    request: (id: string) => files.set(REQUEST, request(id, JUST_NOW)),
    answer: async (text: string) => {
      settle({ text })
      await settled()
    },
  }
}

test('the running copy confirms the reload once it has heard a plugin load', async () => {
  const { shown, state, loadPlugin, look, request, answer } = await sessionThatHearsLoads()
  request('r1')
  await look()
  expect(state()).toEqual(file('r1', 'waiting'))

  expect(await loadPlugin()).toEqual({ allow: true })
  await answer('Reloaded: 1 plugin')
  await look()

  expect(state()).toEqual(file('r1', 'reloaded'))
  expect(shown.status).toBeUndefined()
})

// A queued /reload-plugins reads the installed versions when it runs, which is
// after both requests.
test('a second request during the wait is covered by the same reload', async () => {
  const { runs, state, loadPlugin, look, request, answer } = await sessionThatHearsLoads()
  request('r1')
  await look()
  request('r2')
  await look()
  expect(state()).toEqual(file('r2', 'waiting'))

  await loadPlugin()
  await answer('Reloaded: 1 plugin')
  await look()

  expect(state()).toEqual(file('r2', 'reloaded'))
  expect(runs).toEqual([{ command: 'reload-plugins', args: '' }])
})

test('neither the answer nor an earlier load is proof of a reload', async () => {
  const { state, loadPlugin, look, request, answer } = await sessionThatHearsLoads()
  await loadPlugin()
  request('r1')
  await look()

  await answer('Reloaded: 1 plugin')
  await look()

  expect(state()).toEqual(file('r1', 'refused', 'Reloaded: 1 plugin'))
})

test('a person who reloads by hand after a refusal clears it', async () => {
  const { shown, state, loadPlugin, look, request, answer } = await sessionThatHearsLoads()
  request('r1')
  await look()
  await answer('No.')
  expect(state()).toEqual(file('r1', 'refused', 'No.'))
  expect(shown.status).toContain('No.')

  await loadPlugin()
  await look()

  expect(state()).toEqual(file('r1', 'reloaded'))
  expect(shown.status).toBeUndefined()
})

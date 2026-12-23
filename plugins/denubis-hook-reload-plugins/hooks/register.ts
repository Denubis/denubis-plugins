import type { Register } from 'claude-code'

const LOOK_EVERY_MS = 1_000

// Claude Code loads the plugins shortly before it starts this module. A request
// older than this at that moment was made before the load; a younger one may
// have been made after it.
const LOADED_WITHIN_MS = 60_000

type Answer = {
  // The newest request this session has acted on; null before the first.
  request_id: string | null
  state: 'reloaded' | 'waiting' | 'refused'
  // Claude Code's own words after a refusal, otherwise empty.
  detail: string
}

const field = (value: unknown, name: string): unknown =>
  typeof value === 'object' && value !== null ? (value as Record<string, unknown>)[name] : undefined

export const register: Register = on => {
  // Two things prove a reload, and the command's answer is neither. If this
  // plugin changed, a new copy of this module starts. If it did not, this copy
  // stays and hears Claude Code load the other plugins again; a refused reload
  // loads none.
  let hasHeardLoad = false
  on('plugin.register', (_, e, next) => {
    hasHeardLoad = true
    return next(e)
  })

  let leave = async () => {}

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    if (!e.isInteractive) return started

    const configuration = (await $.env.get('CLAUDE_CONFIG_DIR')) || `${await $.env.get('HOME')}/.claude`
    const folder = `${configuration}/plugins/reload`
    const pid = Number((await $.process.hookEnv()).CLAUDE_PID) || null
    const fileOf = (session: string) => `${folder}/sessions/${session}.json`

    // A file that is missing or half written reads as nothing; the next look
    // reads it again.
    const readJson = async (path: string): Promise<unknown> => {
      try {
        return JSON.parse(await $.fs.read(path))
      } catch {
        return undefined
      }
    }
    const readRequest = async () => {
      const request = await readJson(`${folder}/request.json`)
      const id = field(request, 'id')
      return typeof id === 'string' ? { id, madeAt: Date.parse(String(field(request, 'requested_at'))) } : undefined
    }

    let answer: Answer = { request_id: null, state: 'reloaded', detail: '' }
    // The session whose file may exist, whatever it holds, and the session whose
    // file holds the present answer. They differ after a failed write.
    let fileFor: string | undefined
    let writtenFor: string | undefined
    let hasLeft = false

    const forget = async () => {
      if (fileFor === undefined) return
      const path = fileOf(fileFor)
      if (await $.fs.exists(path)) await $.fs.remove(path)
      fileFor = undefined
    }
    const write = async () => {
      const session_id = await $.session.id()
      const text = JSON.stringify({ session_id, pid, cwd: await $.session.cwd(), ...answer })
      try {
        if (fileFor !== session_id) await forget()
        if (hasLeft) return
        fileFor = session_id
        await $.fs.write(fileOf(session_id), text)
        writtenFor = session_id
      } catch {
        // A full disk, or a folder that cannot be written. The error is dropped:
        // the file only reports the reload, which must go on, and the next look
        // writes again.
        writtenFor = undefined
      }
    }
    const report = async (latest: Answer, advice?: string) => {
      answer = latest
      $.ui.status(advice)
      await write()
    }

    let isRunning = false
    const reload = async () => {
      isRunning = true
      const { detail, type } = await $.command.run({ command: 'reload-plugins', args: '' }).then(
        ({ text }) => ({ detail: text ?? '', type: '/reload-plugins --force' }),
        error => ({ detail: String(error), type: '/reload-plugins' }),
      )
      isRunning = false
      if (hasHeardLoad) return
      await report(
        { ...answer, state: 'refused', detail },
        `Type ${type}: plugins were updated and this session still has the old ones. Claude Code said: ${detail}`,
      )
    }

    const look = async () => {
      const request = await readRequest()
      if (request !== undefined && request.id !== answer.request_id) {
        hasHeardLoad = false
        await report({ request_id: request.id, state: 'waiting', detail: '' })
        if (!isRunning) void reload()
      } else if (hasHeardLoad && answer.state !== 'reloaded') {
        await report({ ...answer, state: 'reloaded', detail: '' })
      } else if (writtenFor !== (await $.session.id())) {
        await write()
      }
    }

    const request = await readRequest()
    if (request !== undefined) {
      const left = await readJson(fileOf(await $.session.id()))
      const hasAsked = pid !== null && field(left, 'pid') === pid && field(left, 'request_id') === request.id
      if (hasAsked || (await $.clock.now()) - request.madeAt > LOADED_WITHIN_MS) {
        answer = { ...answer, request_id: request.id }
      }
    }
    await report(answer)
    const timer = $.clock.every(LOOK_EVERY_MS, () => void look())
    leave = async () => {
      hasLeft = true
      timer.cancel()
      await forget()
    }
    return started
  })

  on('session.end', async (_, e, next) => {
    // The process goes on after these two, under another session id. If the file
    // cannot be removed, Claude Code skips this hook and ends the session.
    if (e.reason !== 'clear' && e.reason !== 'resume') await leave()
    return next(e)
  })
}

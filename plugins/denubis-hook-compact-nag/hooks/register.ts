import { atom, read, update } from 'claude-code'
import type { EngineInterface, ModelUsage, Register } from 'claude-code'

import type { CompactNagLoop, CompactionPoint } from '../types'

// The notes are timed from the point at which Claude Code compacts by itself.
// The mod never compacts on a threshold: a session compacts when it says it is
// ready.
//
// The first note comes LEAD tokens before that point, or a quarter of the way
// back from it in a small window; another follows at each quarter of the lead,
// and the second half of the lead is urgent. Of 348 handovers by main sessions
// from 10 November to 10 December 2026, 95% took at most 35,308 tokens from the
// first note to ready_to_compact; ADR
// 2026-12-22-bbs-compact-nag-follows-the-real-compaction-point has the sums.
const LEAD = 45_000

// How much a conversation grows before the mod asks for that point again. It can
// move while a session runs: one session reported 967,000 as it started and
// 367,000 after its first request. Asking makes no request and took 7 to 13 ms on
// a 380,000-token conversation.
const ASK_EVERY = 10_000

// What Claude Code 2.1.354 keeps free below its compaction window. Used only to
// place a point it does not report.
const RESERVE = 33_000

// This repository's agent files set `autoCompactWindow: 500000`, and Claude Code
// reports only the main conversation's point. Where the session's window is
// larger, such a subagent compacts first (ADR 2026-11-10-bbs-own-agents-compact-at-half).
const AGENT_POINT = 500_000 - RESERVE

// How long after its own compaction the mod waits before resuming the
// session. A message already waiting when a compaction ends (a supervisor's,
// say) takes the first turn: of 69 first turns that were not the resume after
// the mod's own compactions in this machine's transcripts of 15 to 23 November
// 2026, 46 began within 0.8 seconds (at most 0.755), one after 6.9, and 22
// after 10 or more. Once one has, a resume is no longer true and is not sent.
const RESUME_AFTER_MS = 2_000

const MAIN = 'main'
const TOOL_NAME = 'ready_to_compact'
// Spelled whole: the tool.call matcher must be a literal the engine can read.
const TOOL = 'mcp__denubis-hook-compact-nag__ready_to_compact'

// Change the tag when CompactNagLoop's fields change: a reload then reads an
// older stored value as empty instead of misreading it.
const loops = atom(
  { plugin: 'denubis-hook-compact-nag', key: 'loops' } as const,
  {} as Record<string, CompactNagLoop>,
  { shape: 'loops-3' },
)

// Main-loop turns begun since this module loaded: a resume goes out only if
// none began between the compaction's return and the resume. A turn begun
// before that return is not seen (whether a waiting message's can is unproven;
// see ADR 2026-11-24-bbs-compact-nag-compaction-is-not-a-pause). A reload
// starts the count over, and ends the wait for a resume with it.
let mainTurnsBegun = 0

const keyOf = (agentId: string | undefined) => agentId ?? MAIN

const fresh = (now: number): CompactNagLoop => ({ tokens: 0, cycleStart: now })

const say = (text: string) => ({
  type: 'user' as const,
  content: [{ type: 'text' as const, text }],
})

// How many quarters of the lead a conversation that compacts at `point` has used:
// below 0, it is not due a note yet; it gets one for each stage it reaches.
const stageOf = (tokens: number, point: CompactionPoint) => {
  const lead = Math.min(LEAD, point.tokens / 4)
  return Math.floor((tokens - (point.tokens - lead)) / (lead / 4))
}

const k = (tokens: number) => `${Math.round(tokens / 1_000)}k`

const isUrgent = (tokens: number, point: CompactionPoint) => stageOf(tokens, point) >= 2

const opening = (tokens: number, point: CompactionPoint) => {
  const limit = point.isReported
    ? `Claude Code compacts this conversation by itself at ${k(point.tokens)}`
    : `it has room for about ${k(point.tokens)}`
  return isUrgent(tokens, point)
    ? `[compact-nag] URGENT: context is at ${k(tokens)} tokens and ${limit}. Take on no more work and hand over now, the todo and worklog first.`
    : `[compact-nag] Context is at ${k(tokens)} tokens and ${limit}. What is not written down by then is lost.`
}

// Named in full in both notes, so that a session in a worktree starts no second file.
const QUESTIONS_FILE = '`.notes/project_open-questions.md` in the main checkout, unless the project names another'

const mainNag = (tokens: number, point: CompactionPoint) =>
  [
    opening(tokens, point),
    'Finish the step you are on, start nothing new, and hand over. Bring up to date what your work changed:',
    '1. The documentation your changes affect.',
    '2. Decision records, for rulings the person has already made.',
    '3. The todo and any plan: done, in progress, next.',
    `4. The one open-questions file: ${QUESTIONS_FILE}.`,
    '   It holds only questions still open. Move an answered one to a decision record or the document that owns the fact,',
    '   then remove it. Keep no second list of questions in a todo, worklog or worktree.',
    "5. Your worklog in the main checkout's `.notes/` (no approval needed): what you did, the evidence, the exact next step.",
    "Write what needs the person's approval as a proposal or an open question; do not apply it.",
    `Then call ${TOOL} with \`brief\` (what the compaction summary must keep and drop, and what your next self`,
    're-reads first) and `saved` (the files you updated). The session compacts when that turn ends, then carries on by itself.',
  ].join('\n')

const agentNag = (tokens: number, point: CompactionPoint) =>
  [
    opening(tokens, point),
    'Best: finish now and report back. If you must go on, hand over first:',
    '1. Bring the files your task gave you up to date, any todo, plan or documentation among them.',
    '2. Write what you did, your findings with evidence, and the exact next step to the file your task names, or else to',
    "   your own worklog in the main checkout's `.notes/` (no approval needed).",
    '3. Add any question for the person, with what it blocks and the evidence, to the one open-questions file, and name it',
    `   in your report. The file is ${QUESTIONS_FILE}.`,
    '   If you need the answer before you can go on, end your turn there. Report the rest for whoever dispatched you to',
    '   record: rulings, any question listed as open that you found already answered, and documentation your task did not',
    '   give you.',
    `Then call ${TOOL} with \`brief\` (what your compaction summary must keep) and \`saved\` (the files you updated).`,
    'Your brief is used when Claude Code compacts you.',
  ].join('\n')

const heardFrom = (agentId: string, tokens: number, point: CompactionPoint) =>
  `[compact-nag] Subagent ${agentId} is at ${k(tokens)} tokens of about ${k(point.tokens)} and was told to ${
    isUrgent(tokens, point) ? 'hand over urgently' : 'prepare for compaction'
  }. This plugin cannot compact it; consider telling it to finish. Rulings, answered questions and shared documentation it reports are yours to record; check any question it files for an existing answer.`

// Instructions for a compaction: the person's own words first, then the
// loop's brief and its handover files.
const instructionsFor = (loop: CompactNagLoop | undefined, typed?: string) => {
  const parts = [typed, loop?.brief]
  if (loop?.saved?.length)
    parts.push(
      `Handover files, which the session must re-read first after this compaction: ${loop.saved.join(', ')}.`,
    )
  const text = parts.filter(part => part !== undefined && part.trim() !== '').join('\n\n')
  return text === '' ? undefined : text
}

// The turn the mod gives the main session once its own compaction is done:
// back to its handover files, its own brief and the reply it handed over
// with, without waiting for the person.
const resumeNote = (loop: CompactNagLoop | undefined) =>
  [
    '[compact-nag] This session has just been compacted at its own request. Carry on from your handover.',
    loop?.saved?.length ? `Re-read these files first: ${loop.saved.join(', ')}.` : undefined,
    'Then take the next step they name. If that step waits on the person, say what it needs and stop.',
    loop?.brief ? `The brief you wrote for this compaction:\n\n${loop.brief}` : undefined,
    loop?.handoverReply?.trim() ? `Your reply when you handed over:\n\n${loop.handoverReply.trim()}` : undefined,
  ]
    .filter(line => line !== undefined)
    .join('\n')

const tokensOf = (usage: ModelUsage) =>
  usage.input_tokens +
  usage.cache_read_input_tokens +
  usage.cache_creation_input_tokens +
  usage.output_tokens

// Where a loop compacts. Claude Code reports the main conversation's point, and
// none while automatic compaction is off; the point is then placed as if it were
// on, so the notes still come before the window fills.
async function askPoint($: EngineInterface, agentId: string | undefined, askedAt: number): Promise<CompactionPoint> {
  const { context } = await $.session.usage({ breakdown: 'summary' })
  const reported = context.breakdown?.autoCompactThreshold
  const session = reported ?? (context.breakdown?.rawMaxTokens ?? context.window) - RESERVE
  const tokens = agentId === undefined ? session : Math.min(session, AGENT_POINT)
  return { tokens, isReported: tokens === reported, askedAt }
}

// Records one loop's fill after a model request; nags when due.
async function measure($: EngineInterface, agentId: string | undefined, usage: ModelUsage) {
  const key = keyOf(agentId)
  const tokens = tokensOf(usage)
  const known = (await read($, loops))[key]?.point
  const point = known !== undefined && tokens < known.askedAt + ASK_EVERY ? known : await askPoint($, agentId, tokens)
  const stage = stageOf(tokens, point)
  const now = await $.clock.now()
  let isDue = false
  await update($, loops, all => {
    const loop = all[key] ?? fresh(now)
    isDue =
      stage >= 0 &&
      loop.isReady !== true &&
      (loop.lastNagTokens === undefined || stage > stageOf(loop.lastNagTokens, point))
    const nagged = isDue ? { lastNagTokens: tokens, nagAt: loop.nagAt ?? now } : {}
    return { ...all, [key]: { ...loop, tokens, point, ...nagged } }
  })
  if (!isDue) return
  if (agentId === undefined) {
    await $.session.append({ message: say(mainNag(tokens, point)) })
    $.ui.status(`context ${k(tokens)} of ${k(point.tokens)}: handover asked`)
    return
  }
  await $.session.append({ message: say(agentNag(tokens, point)), agentId })
  // The main conversation hears of it too, so whoever dispatched the
  // subagent can tell it to wrap up.
  await $.session.append({ message: say(heardFrom(agentId, tokens, point)) })
}

async function resetLoop($: EngineInterface, key: string) {
  const now = await $.clock.now()
  await update($, loops, all => ({ ...all, [key]: fresh(now) }))
}

async function compactMain($: EngineInterface) {
  const loop = (await read($, loops))[MAIN]
  const instructions = instructionsFor(loop)
  let turnsAtCompaction: number
  try {
    const result = await $.session.compact(instructions === undefined ? {} : { instructions })
    if (result.skip !== undefined) {
      $.ui.log(`compact-nag: compaction skipped: ${result.skip}`)
      return
    }
    turnsAtCompaction = mainTurnsBegun
    await resetLoop($, MAIN)
    $.ui.status(undefined)
  } catch (error) {
    // Rejects while a turn runs (a prompt queued during the last one); the
    // record stays as it is, so the next turn's end tries again.
    $.ui.log(`compact-nag: compaction deferred: ${String(error)}`)
    return
  }
  $.clock.after(RESUME_AFTER_MS, () => resume($, loop, turnsAtCompaction))
}

// The turn the mod gives the main session after its own compaction, sent only
// while it is true: no other turn has begun since the compaction.
function resume($: EngineInterface, loop: CompactNagLoop | undefined, turnsAtCompaction: number) {
  if (mainTurnsBegun !== turnsAtCompaction) {
    $.ui.log('compact-nag: no resume prompt: another turn began after the compaction')
    return
  }
  // Not awaited: it resolves only as its own turn starts, once the session is idle.
  void $.prompt.submit({ text: resumeNote(loop) }).then(
    result => {
      if (result.drop !== undefined) $.ui.log(`compact-nag: the resume prompt was dropped: ${result.drop}`)
    },
    (error: unknown) => $.ui.log(`compact-nag: could not send the resume prompt: ${String(error)}`),
  )
}

const stringList = (value: unknown) =>
  Array.isArray(value) && value.every(item => typeof item === 'string' && item.trim() !== '')
    ? (value as string[])
    : undefined

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.tool.register({
      name: TOOL_NAME,
      description: [
        'Say you are ready to compact, after bringing your handover files up to date. `brief`:',
        'your own instructions for the compaction summary. `saved`: the paths of the files you',
        'updated; each must have changed since the context reminder. In the main session,',
        'compaction runs when this turn ends.',
      ].join(' '),
      inputSchema: {
        type: 'object',
        properties: {
          brief: {
            type: 'string',
            description:
              'What the compaction summary must keep verbatim, what it may drop, and what your next self should re-read first.',
          },
          saved: {
            type: 'array',
            items: { type: 'string' },
            description: 'Paths of the files you updated: documentation, decision records, todo or plan, open questions, worklog.',
          },
        },
        required: ['brief', 'saved'],
      },
      isDeferred: false,
    })
    await $.command.register({
      name: 'compact-nag',
      description: 'Show context fill and handover state per loop (main and subagents)',
    })
    return started
  })

  on('turn.start', (_, e, next) => {
    if (e.agentId === undefined) mainTurnsBegun += 1
    return next(e)
  })

  on('turn.step', async function* ($, e, next) {
    const result = yield* next(e)
    if (result.usage !== null) {
      try {
        await measure($, e.agentId, result.usage)
      } catch (error) {
        $.ui.log(`compact-nag: could not measure context: ${String(error)}`)
      }
    }
    return result
  })

  on('tool.call', { tool: TOOL }, async ($, e) => {
    const key = keyOf(e.agentId)
    const brief = 'brief' in e && typeof e.brief === 'string' ? e.brief.trim() : ''
    const saved = 'saved' in e ? stringList(e.saved) : undefined
    if (brief === '' || saved === undefined || saved.length === 0)
      return { result: 'Not accepted: give a non-empty `brief` and at least one path in `saved`.' }

    const now = await $.clock.now()
    const loop = (await read($, loops))[key] ?? fresh(now)
    const since = loop.nagAt ?? loop.cycleStart
    const stale: string[] = []
    for (const path of saved) {
      const stat = await $.fs.stat(path).catch(() => undefined)
      if (stat === undefined) stale.push(`${path} (missing)`)
      else if (stat.mtimeMs < since) stale.push(`${path} (not changed since the reminder)`)
    }
    if (stale.length > 0)
      return {
        result: `Not accepted. Update these first, then call again: ${stale.join('; ')}.`,
      }

    await update($, loops, all => ({
      ...all,
      [key]: { ...(all[key] ?? loop), brief, saved, isReady: true },
    }))
    return {
      result:
        key === MAIN
          ? 'Accepted. This session compacts with your brief when this turn ends, then carries on by itself. Finish your reply now; start no new work. End the reply by saying that you are being compacted at your own request and will carry on by yourself, so nobody needs to nudge you.'
          : 'Accepted. Your brief is kept for when Claude Code compacts you. Finish and report back if you can.',
    }
  })

  // Main loop, at each stop: compact once the session said it is ready
  // (between turns, the only time a mod can); close to the compaction point
  // and not ready, leave an urgent note it reads at its next turn.
  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    if (e.agentId !== undefined || e.isAborted) return done
    const loop = (await read($, loops))[MAIN]
    if (loop?.isReady === true) {
      // The first stop after the session said it is ready ends its handover
      // turn: keep that reply for the resume prompt, however late the
      // compaction runs.
      if (loop.handoverReply === undefined)
        await update($, loops, all => {
          const current = all[MAIN]
          return current === undefined ? all : { ...all, [MAIN]: { ...current, handoverReply: e.answer } }
        })
      $.clock.after(500, () => void compactMain($))
      return done
    }
    if (loop?.point !== undefined && isUrgent(loop.tokens, loop.point)) {
      await $.session.append({ message: say(mainNag(loop.tokens, loop.point)) })
      $.ui.status(`context ${k(loop.tokens)} of ${k(loop.point.tokens)}: handover overdue`)
    }
    return done
  })

  // Every other compaction (/compact, Claude Code's own, a subagent's) gets
  // the loop's brief; a compaction that stands starts a new cycle.
  on('session.compact', async ($, e, next) => {
    const key = keyOf(e.agentId)
    const loop = (await read($, loops))[key]
    const instructions = instructionsFor(loop, e.instructions)
    const result = await next(instructions === undefined ? e : { ...e, instructions })
    if (e.trigger !== 'precompute' && result.skip === undefined) await resetLoop($, key)
    return result
  })

  on('command.run', { command: 'compact-nag' }, async $ => {
    const all = await read($, loops)
    const rows = Object.entries(all).map(([key, loop]) => {
      const state = loop.isReady === true ? 'ready' : loop.nagAt !== undefined ? 'nagged' : 'ok'
      const files = loop.saved?.length ? ` saved: ${loop.saved.join(', ')}` : ''
      const of = loop.point === undefined ? '' : ` of ${k(loop.point.tokens)}${loop.point.isReported ? '' : ' (estimated)'}`
      return `${key}: ${k(loop.tokens)}${of} ${state}${files}`
    })
    const head = `each conversation: its context, of the point where Claude Code compacts it; first note ${k(LEAD)} before that point (a quarter of it in a small window), urgent in the last half of that; compaction only when a session is ready`
    return { text: [head, ...(rows.length ? rows : ['no model requests measured yet'])].join('\n') }
  })
}

/** Where Claude Code compacts a conversation by itself, as the mod last asked. */
export type CompactionPoint = {
  /** The token count at which it compacts. */
  tokens: number
  /** Claude Code reported this figure; otherwise the mod placed it. */
  isReported: boolean
  /** The conversation's fill when the mod asked, in tokens. */
  askedAt: number
}

/**
 * One model loop's handover record: the main conversation (key `main`) or a
 * subagent (key: its agent id). Reset when that loop compacts.
 */
export type CompactNagLoop = {
  /** Context fill at the loop's last model request, in tokens. */
  tokens: number
  /** Where this loop compacts; absent before its first request of the cycle. */
  point?: CompactionPoint
  /** When this compaction cycle began (ms since the epoch). */
  cycleStart: number
  /** When the first nag of this cycle went out (ms since the epoch). */
  nagAt?: number
  /** The fill the last nag was sent at, in tokens. */
  lastNagTokens?: number
  /** The session's own instructions for its compaction summary. */
  brief?: string
  /** Handover files the session said it updated. */
  saved?: string[]
  /** The session called ready_to_compact and was accepted. */
  isReady?: boolean
  /** The final reply of the turn in which the session said it is ready. */
  handoverReply?: string
}

declare module 'claude-code' {
  interface PluginState {
    'denubis-hook-compact-nag': { loops: Shaped<Record<string, CompactNagLoop>> }
  }
}

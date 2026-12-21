// One question for the person: the background a reader needs to answer it,
// and the question itself. Both are stored trimmed.
export type QuestionZoneEntry = {
  context: string
  question: string
  // A failed or incomplete search for an earlier answer permits asking, with
  // this warning shown to the person.
  historyWarning?: string
  // A search for an answer the person already gave is running, or waiting to
  // start, for this queued entry, which has not been taken into the prompt
  // box. The search's end acts on the entry only while this holds; taking the
  // entry clears it for good.
  isSearching?: boolean
}

// Every question not yet answered.
export type QuestionZoneQueue = {
  // Entries being read for clarity, in the order asked; each leaves when its
  // read ends: for the end of `waiting` if it passed, else for good.
  checking: readonly QuestionZoneEntry[]
  // The queue, in the order reads passed; the head is the next the band
  // hands over. A search may still run for an entry here.
  waiting: readonly QuestionZoneEntry[]
  // Entries the band put into the prompt box that the person has not yet
  // sent, in the order taken. The person's next prompt settles them: an entry
  // whose quoted question it carries is answered and leaves; the rest go back
  // to the head of `waiting`, in this order. Taking an entry first returns any
  // here to the head of `waiting`, so it holds at most one.
  taken: readonly QuestionZoneEntry[]
}

declare module 'claude-code' {
  interface PluginState {
    'denubis-hook-question-zone': {
      queue: Shaped<QuestionZoneQueue>
      phoneNoted: Shaped<readonly string[]>
    }
  }

  // The inputs of the two tools the plugin registers, as their schemas give
  // them, so a `tool.call` hook's `e` narrows on the tool's name.
  interface McpToolInputs {
    'mcp__denubis-hook-question-zone__ask': { context: string; question: string }
    'mcp__denubis-hook-question-zone__withdraw': { question: string }
  }
}

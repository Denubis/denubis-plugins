# question-zone

A Claude Code mod (a plugin built from a hooks module) that keeps the model's questions for
you out of the chat. Each question waits in a queue above the prompt, and you answer when you
are ready. Before you see a question, a fresh reader checks that it makes sense by itself.
While it waits, a search looks for an answer that you already gave.

In Codex, which has its own question box, the plugin does only the search:
[In Codex](#in-codex).

## Install

For Claude Code:

```text
/plugin install denubis-hook-question-zone@denubis-plugins
```

For Codex:

```bash
codex plugin add denubis-hook-question-zone@denubis-plugins
```

Then start `codex`, open `/hooks`, and trust the plugin's hook. Look at `/hooks` again after an
update. The [repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md)
explains how to add the marketplace first.

Claude Code must be a version that loads mods. Codex must be 0.169.0 or later with hooks
enabled, with a running app-server daemon and a Terra model, and it needs
[`uv`](https://docs.astral.sh/uv/). The search reads past chats with the `cc-search-chats`
command, which must be on the `PATH`.

## Answer a question

One line above the prompt says how many questions wait for you and how many are being
checked. When there are none, nothing is shown.

1. With the prompt box empty, press `1`, or press the button **Take the next question into the
   prompt box**. The first question appears in the box, quoted, with its context:

   ```text
   > The team is choosing a day next week for a one-hour planning meeting.
   >
   > Would you prefer Tuesday morning or Thursday morning for the meeting?

   ```

2. Type your answer and send it. You can write above or below the quote, and cut the context.

Leave the quoted question itself as it is: that is how the plugin knows which question you
answered. If you change or delete it, the question goes back to the front of the queue.
If the box already holds something, it is left alone, and a message asks you to send or
clear that first. One question is taken at a time. If you clear the box and take another, the
first goes back to the front of the queue.

Only a prompt that you send at the terminal answers a question. If you answer from a phone or
another Remote Control client, the model reads your message, but the question stays in the
queue until the model withdraws it or you answer it at the terminal.

After you answer, the model is given the place in the transcript that holds your answer: the
file, the line, the record's id and its time. It can then cite your words in a decision
record. The place reaches the model with its next request, after its first tool call or in the
next turn. If the record cannot be found within 30 seconds, the model is told so, and gets only
the record's id.

To hear what is still open, ask the model where things stand. It then describes each open
decision in plain words. At other times it does not mention waiting questions. When a phone is
attached to the session, the model also states the first waiting question's decision in the
chat, once, after the search for that question has ended. The question stays in the queue.

## What happens to a question

**The model asks** with the `ask` tool (`mcp__denubis-hook-question-zone__ask`), which takes a
`context` and one `question`. Only the main session can ask: a subagent or a teammate is
refused. The model goes on with its work. The `withdraw` tool
(`mcp__denubis-hook-question-zone__withdraw`) removes a question that the model no longer
needs.

**A reader checks it.** A subagent that has not seen the conversation, and has no tools, looks
for unexplained terms, missing references and more than one question. A clear question joins
the queue. An unclear one goes back to the model to be rewritten, and you see nothing. If the
check cannot run, the question does not join the queue. The model tells you once what stopped
the check, and asks again after you say that it is fixed.

**A search looks for your earlier answer.** It starts when the question joins the queue, so it
never delays it. A question that only asks you to approve something the model is about to do,
such as a commit or a push, is not searched. The search reads the project's decision records
(`docs/architecture/decisions/` and `docs/decisions/`) and your past chats, and only your own
words count as an answer.

- If it finds one, the question leaves the queue, and the model gets your words and where they
  are.
- If the search fails, or could not read everything and found no answer, the question stays,
  with a warning. You see the warning above the prompt when the question is first in the
  queue, and above the quote when you take it.
- If it finds nothing, the question stays as it is.

Once you have taken a question into the prompt box, the search changes nothing, even if the
question goes back to the queue.

Both checks run on Sonnet at `xhigh` effort. The search brings the chat index up to date first,
unless the index is under five minutes old. Both keep your instruction files and follow the
session's permission rules.

When a check has something to tell the model and no turn is running, the plugin sends one
short prompt to start a turn: `question-zone: read this plugin's notes about questions you
asked.` It first waits up to five minutes for the other checks to end, so that one prompt
covers them all.

## In Codex

The plugin acts when Codex shows a question from its `request_user_input_async` tool. A search
like the one above runs in the background, on the latest Terra model at `xhigh` effort. It
cannot hold, change, answer or close the question: that stays in Codex's own box for you,
whether or not you ever answer it. Several questions that Codex shows together get one search.

- **An earlier answer** reaches the session at its next request, or with your next message. The
  model is told to show it to you and let you confirm or change it, and not to take it as
  approval. It is passed on only when the quoted words are found, as words that you typed, in
  the cited row of the original transcript; otherwise you get a warning. Text that you pasted
  or quoted does not count. The answer can arrive after you have answered in the box.
- **A search that failed or was incomplete** gives a warning with the reason. Codex shows it as
  a count on the status line: press F2 to read it. An earlier answer can come with a warning
  about what was not searched. A search that finished also gives a warning if its temporary
  session could not be released; its result still stands.
- **Nothing found** gives no message. Nor does a question that only asks you to approve
  something the model is about to do.

The search stops with a warning after 150 seconds, or when it needs a permission, which it is
never given. It runs in a temporary Codex session that is not kept. The plugin itself saves
nothing.

## Limits

- In Claude Code, no code compares the words that the search reports with the record that it
  names. In Codex, that comparison is made.
- A search that fails after you have taken the question leaves no warning.
- Some chat files hold records that `cc-search-chats` cannot read. The search does not see
  what is in them.
- A question whose text holds characters that the prompt box drops, those that a terminal
  draws as nothing, does not match its quote when you send it. It goes back to the queue each
  time. Ask the model to withdraw it and ask again.
- The checks need a free subagent. When Claude Code already runs as many as it allows
  (`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`), a question waits and is tried again every 15
  seconds. The plugin knows that refusal only by its wording, so a Claude Code version that
  words it differently sends the question back to the model.
- In Claude Code, neither check has a time limit, and searches run one at a time. A search that
  never ends holds back the rest until the plugin is loaded again. `/reload-plugins` alone does
  not do that, because it keeps a plugin like this one running when its code has not changed:
  turn the plugin off and on in `/plugin`.
- The queue survives a reload of the plugin, and starts empty in a new session.
- In Codex, a question written in the chat, or asked with the synchronous
  `request_user_input` tool, is not searched.
- In Codex, only answers given in its question box can be cited from Codex chats. Codex records
  a prompt that you type exactly like one that another agent types into its terminal.
- In Codex, a Claude Code prompt from before June 2026 cannot be cited, because it carries no
  mark that a person typed it.
- In Codex, an answer that a supervising agent types into the question box may be cited as
  yours.
- Inside the Codex sandbox the chat index cannot be brought up to date. The search then uses
  the index as it is, and a warning says that newer chats were not searched.

## Repair

- **A question says that its search could not finish.** You can still answer it. To see what is
  wrong with the chat index, run `cc-search-chats index --status --json`.
- **The model says that the clarity check could not run.** Fix what it names, and tell the
  model.
- **Codex shows a warning.** You can still answer the question. If the warning says that the
  daemon is unavailable or cannot be reached, check that `codex app-server daemon version`
  reports a running one.
- **Codex shows no search result and no warning.** Usually the search found nothing. If it
  never shows either, check in `/hooks` that the hook is trusted, and that `uv` is on the
  `PATH`.

## For maintainers

```bash
claude plugin validate plugins/denubis-hook-question-zone
claude plugin test plugins/denubis-hook-question-zone
uv run --frozen --all-packages pytest -q tests/test_question_zone_codex.py
```

To type-check the mod, first load this folder once with `claude --plugin-dir`. Claude Code then
writes the types that `tsconfig.json` extends, and keeps them out of git.
`QUESTION_ZONE_CODEX_SOCKET` points the Codex hook at another app-server socket for a test.

The rules above follow these decisions:
[questions go in the question zone](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-08-bbs-questions-go-in-question-zone.md),
[a failed search warns](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-10-bbs-history-failure-warns.md),
[the index may be five minutes old](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-18-bbs-question-check-index-debounce.md),
[the search runs after the question is queued](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-23-bbs-question-search-runs-after-queueing.md),
[in Codex it runs after the question is shown](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-24-bbs-codex-question-search-runs-after-showing.md) and
[a phone gets the question in chat](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-11-bbs-phone-questions-in-chat.md).

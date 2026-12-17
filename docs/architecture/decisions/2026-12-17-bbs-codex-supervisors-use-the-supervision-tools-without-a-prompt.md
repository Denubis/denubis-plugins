# ADR 2026-12-17-bbs-codex-supervisors-use-the-supervision-tools-without-a-prompt — A Codex supervisor uses the supervision tools without Codex asking the human

**Status:** Accepted (2026-12-17). Records a human ruling.

## Authority evidence

Asked "Should the plugin let a Codex supervisor use the supervision tools without Codex
asking you each time?", Brian answered at 2026-12-17T03:20:01Z: "yes!" The question stated
the cost: a Codex session could also start, stop and instruct workers without a prompt.

```sh
sed -n '7643p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Context

Codex asks the human before it runs a tool from a plugin's server unless the tool is
marked read-only or the server's configuration approves it
([Codex source](https://github.com/openai/codex/blob/main/codex-rs/core/src/mcp_tool_call.rs),
read 2026-12-17). A live Codex supervisor stopped at that prompt, so every `approve`
would have interrupted the human it stands in for.

## Decision

1. The plugin's Codex server configuration sets `default_tools_approval_mode = "approve"`.
2. Tools are labelled for what they do. Only those that change nothing are marked
   read-only, and no acting tool is labelled harmless to avoid a prompt.

## Consequences

Codex no longer stands between its supervisor and `bind`, `spawn`, `send` or `retire`.
The human's grant, its folder limit and its expiry are still checked by the daemon on
every `approve`.

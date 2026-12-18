# Park Voice Bridge MVP (Temporary Audio-to-Audio Prototype over `supervision-daemon`)

**Status:** Current design

## Purpose

Enable Brian to walk in the park and hold an **audio-to-audio** voice conversation from a phone browser over Tailscale with any live Antigravity (`agy`) session already registered in `supervision-daemon` (`/tmp/denubis-supervision-<uid>/hub.sock`), while hearing and answering pending tool-approval prompts known to `hub.sock` by voice in the same stream.

Because Brian already has `agy` web remote control running for visual/text interaction, this prototype intentionally avoids building a web chat client, transcript browser, or approval-card dashboard. It adds reusable, backwards-compatible `hub.sock` primitives to `denubis-supervision` and a minimal temporary audio-only bridge under `experiments/voice-bridge/` where `gemini-live-1` acts strictly as a thin voice receptionist (no codebase context). Access is restricted strictly to Brian's Tailnet via `tailscale serve` (loopback bind, no extra PIN or login form).

## Authority Sources

| Decision or instruction | Exact source | Resolver | Resolution condition |
|---|---|---|---|
| Voice-in-park MVP scope: phone browser over Tailscale, target registered `agy` via `hub.sock`, `gemini-live-1` with `NON_BLOCKING` tools + `WHEN_IDLE`/`INTERRUPT` (not `gemini-live-duplex-1`), thin receptionist with no codebase context, approvals wired into same interface | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript_full.jsonl:1` (`step_index: 0`, `USER_EXPLICIT`, `2026-12-18T00:13:03Z`) | `sed -n '1p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript_full.jsonl` | Selects the single untruncated initial `USER_INPUT` record containing the MVP specification |
| Select Option B (`hub.sock`-only temporary prototype in `brian-ed3d-plugins`, without modifying `permission-queue` now) | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl:59` (`step_index: 58`, `USER_EXPLICIT`, `2026-12-18T00:18:49Z`) | `sed -n '59p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl` | Selects the single `USER_INPUT` record: `"b please? and temporary prototype, I just want to talk to sessions in the park."` |
| Audio-to-audio only (no custom web remote-control/chat UI; `agy` web remote control is already running) | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl:87` (`step_index: 86`, `USER_EXPLICIT`, `2026-12-18T00:20:37Z`) | `sed -n '87p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl` | Selects the single `USER_INPUT` record: `"and honestly, i've got agy web remote control going. I just need audio-audio"` |
| Tailnet-only access without a separate PIN/login form (clarifying ADR 0020's original verbatim `"of course this will route only on tailscale so that should be fine"`) | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl:124` (`step_index: 123`, `USER_EXPLICIT`, `2026-12-18T00:29:37Z`) | `sed -n '124p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl` | Selects the single `USER_INPUT` record rejecting a PIN on the tailnet |
| Implementation worker selection: supervise Codex `gpt-6.3-astra` at `medium` effort (satisfying ADR 0006) | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl:97` (`step_index: 96`, `USER_EXPLICIT`, `2026-12-18T00:25:14Z`) | `sed -n '97p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl` | Selects the single `USER_INPUT` record: `"please supervise astra 6.3 medium as this work goes?"` |
| Reject excluding `experiments/voice-bridge` from root `ty`/`ruff` (requiring ADR 0032 root lint standards across workspace members) and accept design for supervised Codex implementation planning | `/home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl:142` (`step_index: 141`, `USER_EXPLICIT`, `2026-12-18T00:33:49Z`) | `sed -n '142p' /home/brian/.gemini/antigravity-cli/brain/541a1dda-c04f-4dd4-902f-40f0f531a45d/.system_generated/logs/transcript.jsonl` | Selects the single `USER_INPUT` record rejecting `ty`/`ruff` exclusion and authorising supervised Codex implementation planning |
| Workspace members carry root lint standards via `[tool.uv.workspace]` and single `scripts/lint.sh` runner | `docs/architecture/decisions/0032-pep-723-scripts-and-workspace-members-carry-the-root-lint-standards.md` | `cc-search-chats resolve ccchat:v1:claude:f30676a7-e08c-43cb-86f8-9dc704202a5a:uuid:1bde0255-f1f5-47ce-9a42-b7753d54c228 --reference-only --json` | Resolves ADR 0032 root lint standards ruling |
| Approvals answerable from both surface and pane; first answer wins; server-only `agy` input guard; single-action decisions only | `docs/architecture/decisions/0012-approvals-answerable-from-the-surface-and-the-pane.md` | `sed -n '680p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f919e797-d858-4463-b37f-90a764516ed6.jsonl` and `sed -n '2264p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl` | Resolves ADR 0012 human rulings |
| Human surface runs outside byobu, Tailscale-only, durable and simple | `docs/architecture/decisions/0020-the-human-surface-runs-outside-byobu-reachable-over-ssh-durable-simple-tailscale-only.md` | `sed -n '1006p;1019p;1033p;1047p;1063p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f919e797-d858-4463-b37f-90a764516ed6.jsonl` | Resolves ADR 0020 human rulings |
| Prototype-to-private-repo boundary for `permission-queue` | `docs/architecture/decisions/0034-permission-queue-leaves-the-plugins-repository-for-its-own-private-repository.md` | `cc-search-chats resolve ccchat:v1:claude:f30676a7-e08c-43cb-86f8-9dc704202a5a:uuid:96dd5369-5171-4fa7-8b33-21d514158a23 --reference-only --json` | Resolves ADR 0034 private-repo promotion ruling |
| `denubis-supervision` is the shared installable library in this plugin; `permission-queue` owns production daemon deployment and depends on it, never the reverse | `docs/architecture/decisions/0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md` | `sed -n '1561p;1571p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/3d3778b3-cc7f-4fd5-9aaa-8bc5704aeb29.jsonl` | Resolves ADR 0040 human rulings |
| Single v1 supervision core, zero AI terminal scraping, RAM-only `agy` CSRF tokens, single-action approvals (standing grants banned per `docs/architecture/plugins/denubis-external-agents/0-context.md:69-70`) | `docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md` | `sed -n '346p' /home/brian/.gemini/antigravity-cli/brain/cc454af0-b088-4122-9481-3118d89c0cb9/.system_generated/logs/transcript.jsonl` | Resolves ADR 2026-12-06 acceptance |

## Universe of discourse

```mermaid
flowchart LR
    Phone["Phone Browser (Minimal AudioWorklet Page)"]
    TS["tailscale serve (Tailnet-only HTTPS/WSS)"]
    VB["experiments/voice-bridge (aiohttp + google-genai)"]
    GL["Gemini Live API (gemini-live-1)"]
    Hub["supervision-daemon (hub.sock)"]
    Agy["Registered agy Sessions (agentapi + tmux)"]
    Sup["Bound Supervised Workers (Claude / Codex / agy)"]
    Tr["~/.gemini/antigravity-cli/brain/.../transcript_full.jsonl"]

    Phone <-->|"Tailnet HTTPS + WSS PCM audio"| TS
    TS <-->|"127.0.0.1 HTTP/WS"| VB
    VB <-->|"PCM audio + NON_BLOCKING tools"| GL
    VB <-->|"NDJSON RPC over Unix socket"| Hub
    Hub -->|"agentapi send-message & agy_input_guard"| Agy
    Hub <-->|"HeldPermission / Codex RPC / agy_input_guard"| Sup
    Hub -->|"Read-only reply extraction"| Tr
```

- **Actors:**
  - **Human operator (Brian):** Speaks and listens from a phone browser on his tailnet; uses existing `agy` web remote control or tmux panes whenever visual inspection, complex approval review, or `ask_question` widget selection is needed.
- **Systems and components:**
  - **`denubis-supervision`** (`plugins/denubis-external-agents/src/denubis_supervision/`): Shared library + daemon engine owning `hub.sock`, `EphemeralSecretStore` (RAM-only `agy` CSRF tokens), `AgyAdapter`, `AgyApprovalCoordinator`, `HeldPermissionCoordinator`, `CodexAdapter`, and `agy_input_guard`.
  - **`experiments/voice-bridge/`:** Temporary prototype asyncio audio-relay server and minimal single-file mobile audio page (connection indicator + Mute/Talk button), isolated from `denubis-supervision`'s zero-dependency runtime.
  - **`gemini-live-1` (Google Gemini Live API, `v1beta`):** Bidirectional audio-to-audio receptionist with `NON_BLOCKING` async tool declarations.
  - **Tailscale Serve:** Terminates Tailnet-only HTTPS (`https://<host>.<tailnet>.ts.net`) forwarding to `127.0.0.1:<port>`, providing both the access boundary and the Secure Context mobile browsers require for `getUserMedia` / `AudioWorklet`.
  - **Registered `agy` sessions & bound supervised workers:** Live processes already registered on `hub.sock`.
- **Downstream consumers that must remain unbroken:**
  - `permission-queue` (`permission-queue-supervision-daemon.service` and `AgySupervisionBridge`) consuming `denubis-supervision` and calling `list_pending_agy_approvals` / `human_answer_agy_approval`.
  - Existing `supervision-ctl`, Claude/Codex MCP tools, and hooks (`agy_hook.py`, `agy_approver_intake.py`, `supervision-claude.py`, `supervision-codex.py`).
- **Explicit exclusions:**
  - Visual web chat client, transcript log viewer, text-input composer, or approval-card web dashboard (`agy` web remote control already covers visual control).
  - Separate PIN/login UI on top of Tailscale.
  - Standalone (unbound) Claude and Codex sessions tracked only by `permission-queue`'s private board.
  - Edits to `/home/brian/people/Brian/permission-queue` or `/home/brian/people/Brian/approver`.
  - Remotely answering `agy`'s interactive `ask_question` TUI widget (`agy agentapi --help` exposes only `get-conversation-metadata`, `new-conversation`, and `send-message`; no answer-question endpoint exists).
  - Standing approval grants (`allow_always`, `accept_for_session`), `gemini-live-duplex-1`, permanent systemd units, or giving `gemini-live-1` codebase/file access.

## Current state

Observed in `brian-ed3d-plugins` on `2026-12-18`:

1. **Live `agy` registration and secrets already work:** `scripts/agy_hook.py` (`SessionStart`) registers every tmux `agy` session on `hub.sock` with `endpoint_addr` (`localhost:<port>`), `vendor_session_id` (conversation ID), `tmux_pane`, and RAM-only `antigravity_csrf_token` (`daemon.py:242-287`). Live `supervision_ctl.py status` on `/tmp/denubis-supervision-1000/hub.sock` showed 4 active `agy` presences alongside Claude/Codex presences and 2 active supervision edges. `_UnixNDJSONServer` (`daemon.py:154-165`) is a `ThreadingUnixStreamServer`, so blocking long-poll RPCs do not stall concurrent RPCs.
2. **Stop hooks reach `supervision-daemon` and wake `_event_cond`, but no presence-scoped event query exists yet:** `scripts/agy_hook.py` (`Stop`) calls `record_event(kind="stop", ...)` for both bound and unbound `agy` presences. `schema.py:299` defines `events.edge_id` as nullable (`UUID REFERENCES ...`), and `service.py:4253-4255` notifies `self._event_cond` on every non-silent created event (`continuationActive=True` stops are stored `silent=True` / `wake_suppressed=True` at `service.py:3932, 3941, 4094-4095`). However, `SupervisionStore`, `InMemoryStore` (`service.py:889-926`), and `PostgresStore` (`service.py:1818-1848`) only implement `list_events_for_edge(...)`, not `list_events_for_presence(...)`.
3. **Unbound `agy` approvals drop as `noop` and several approval transitions do not notify `_event_cond`:**
   - `scripts/agy_approver_intake.py` already forwards every `agy` `PreToolUse` and `PostToolUse` (bound or unbound) to `hub.sock`, but `service.py:5118-5120` returns `{"bound": False, "action": "noop"}` whenever `edge_id is None`, before `coordinator.moved_on(...)` (`:5129`).
   - `AgyPendingToolCall.edge_id` (`adapters/agy.py:69`) is typed `str`; `AgyApprovalCoordinator.open_call` (`:190-191`) ties `awaiting_dialog` to `covered`.
   - `service.py:5160-5161` (bound unmandated `mark_escalated`), `report_agy_post_tool_use` (`:5163-5180`), Claude hold retirement/expiry (`:4895, 4963, 4985`), and Codex native `serverRequest/resolved` (`adapters/codex.py:1519-1533, 1268-1295`) do not currently notify `self._event_cond`.
4. **`CodexAdapter.approve` has no `human_override` path:** `CodexAdapter.approve` (`adapters/codex.py:2858-2892`) unconditionally validates an `approval_mandate` and `_check_affirmable`; listing pending requests non-blockingly is available via `CodexAdapter.recorded_requests(presence)` (`:2368-2377`). Both `AgyAdapter.approve` (`adapters/agy.py:763-769, 829-835`) and `CodexAdapter.approve` (`adapters/codex.py:2904-2910`) return `status="refused"` on stale/closed approvals.
5. **No edge-free `agy` chat or reply-read RPC exists:** `_rpc_handlers` (`service.py:5988-6041`) has no RPC to message an arbitrary registered `agy` presence or wait on presence events. `AgyAdapter._send_agentapi_message` (`adapters/agy.py:457-484`) sends `--title` agent messages rather than `--as-user`, and `AgyAdapter.tail` (`:602-609`) only returns `get-conversation-metadata`. `SupervisionClient` (`client.py:24-26, 92-97`) defaults `io_timeout = 5.0` and caps responses at `1 MiB` outside `{"tail_edge", "inspect_edge", "record_approval"}`.
6. **Observed `agy` transcript format & unverified probes:** Inspecting `transcript.jsonl:58` vs `transcript_full.jsonl:58` confirms `transcript.jsonl` truncates long `content` fields while `transcript_full.jsonl` holds untruncated records. Assistant replies have `type == "PLANNER_RESPONSE"`, `source == "MODEL"`, and non-empty `content`; tool-only turns omit `content` and carry `tool_calls` (`{"name", "args"}`, no `tool_call_id`) followed by `"type": "GENERIC"` tool-result steps (`transcript_full.jsonl:60-61`). Two external details are **unverified** and probed first in Phase 1: (a) whether `agy agentapi send-message --as-user` (documented as `"only available to sidecars"`) succeeds under daemon LS+CSRF env, and (b) the exact recorded shape of an `ask_question` tool call and its pending/answered transition in `transcript_full.jsonl`.
7. **External Gemini Live API constraints (documented `ai.google.dev`, verified `2026-12-18`):** `google-genai` SDK (`http_options={"api_version": "v1beta"}`) connects via `client.aio.live.connect(model="gemini-live-1", config=LiveConnectConfig(...))`. Audio input is `audio/pcm;rate=16000`; output is 24 kHz PCM. Async tools declare `behavior="NON_BLOCKING"` and resolve via `session.send_tool_response(function_responses=[FunctionResponse(..., scheduling="WHEN_IDLE" | "INTERRUPT" | "SILENT")])`. Extended thinking levels (`LOW`, `MEDIUM`, `HIGH`) reject explicit `scheduling` with WebSocket close code `1007`, so thinking stays minimal/disabled. `SessionResumptionConfig(handle=...)` preserves context across periodic resets (handles valid up to 24 h; transparent resumption is not supported on `gemini-live-1`, so the server reconnects explicitly on `go_away`/close).
8. **Lint & live-daemon operational boundaries:** Per ADR 0032, `scripts/lint_report.py:70-76` runs `uv run --frozen --all-packages ty check`, `ruff check`, `ruff format`, `complexipy`, and `vulture` uniformly across all `[tool.uv.workspace].members` (`pyproject.toml:29-35`) with no per-member exclusions. Separately, the workstation's live `/tmp/denubis-supervision-1000/hub.sock` is owned by `permission-queue-supervision-daemon.service` running `permission-queue`'s pinned `denubis-supervision` package (ADR 0040).

## Goals and non-goals

### Goals
- **G1 — Audio-to-audio conversation with any registered `agy` session:** List, select, and switch among live `agy` presences on `hub.sock` by voice, speak prompts, check status, and hear concise spoken summaries of new assistant replies.
- **G2 — Voice approval answering over `hub.sock`:** Hear and approve/decline pending tool approvals for unbound `agy` sessions, bound escalated `agy` sessions, and any bound supervised Claude/Codex workers visible on `hub.sock` in the same audio stream (after explicit spoken readback of session, tool, command/path, and approver reason).
- **G3 — First-answer-wins & safety boundaries:** Preserve ADR 0012 (tmux pane, `agy` web remote control, or voice first answer wins; loser retires cleanly), single-action decisions only (no `allow_always`), RAM-only CSRF tokens, and Tailnet-only exposure (`127.0.0.1` + `tailscale serve`, no PIN friction).
- **G4 — Low active cost, near-zero idle cost, park resilience:** Use `gemini-live-1` with minimal thinking, `NON_BLOCKING` tools, mic-mute gating (zero PCM sent while muted), immediate `barge_in` playback flush, `session_resumption` across Live API resets, and browser WebSocket auto-reconnect on flaky mobile signal.
- **G5 — Clean prototype quarantine & uniform root standards:** Keep `denubis-supervision` zero-dependency and wire-compatible with `permission-queue`; place the prototype in `experiments/voice-bridge/` as a standard `uv` workspace member under root `pyproject.toml` so `scripts/lint.sh` (`ruff`, `ty`, `complexipy`, `vulture`) and `uv run pytest` check it uniformly per ADR 0032 with zero exclusions.

### Non-goals
- Building a web chat UI, transcript log, text composer, approval-card dashboard, or login/PIN form.
- Merging or replacing `permission-queue`'s TUI board or reading standalone Claude/Codex sessions outside `hub.sock`.
- Spawning new `agy` sessions from voice in MVP (target already-running registered sessions only).
- Answering `agy` `ask_question` TUI widgets remotely (detect and announce only).
- Adding voice dependencies to `plugins/denubis-external-agents/pyproject.toml` or root `[project].dependencies`.

## Design

### Component 1 — Reusable `hub.sock` primitives in `denubis-supervision`

All daemon changes live in `plugins/denubis-external-agents/src/denubis_supervision/` (stdlib-only, zero new runtime dependencies).

#### 1.1 Unbound `agy` approval tracking, `CodexAdapter` human override, and `_event_cond` coverage
- **Unbound `agy` calls (`adapters/agy.py`, `service.py`):**
  - Relax `AgyPendingToolCall.edge_id` from `str` to `str | None`. In `AgyAdapter._validate_open_call`, narrow `call.edge_id` to `str` before calling `_validate_approval_mandate` when `not human_override` (refusing any non-human approval when `edge_id is None`).
  - Add an explicit `awaiting_dialog: bool` parameter to `AgyApprovalCoordinator.open_call` (defaulting to `covered` for backwards compatibility).
  - In `SupervisionService.report_agy_pre_tool_use`:
    - Always run `coordinator.moved_on(resolved_presence, conversation_id, tool_call_id)` inside `self._binding_lock(resolved_presence)` **before** unbound `allow`/`deny` returns `{"bound": False, "action": "noop"}`, so a subsequent tool call in the same turn clears any earlier unbound `ask` whose `PostToolUse` was missed.
    - When `edge_id is None` and `effective_decision == "ask"`: open `AgyPendingToolCall` with `edge_id=None`, `escalated_to_human=True`, and `awaiting_dialog = not forced`. If forced (`force_ask`), notify `self._event_cond.notify_all()` immediately; if not forced, start `_watch_agy_ask_dialog` so `awaiting_dialog` flips to `False` and notifies `self._event_cond` **only** if `check_agy_dialog_open(pane_id)` observes a real native dialog.
  - Backwards compatibility with `permission-queue`: `list_pending_agy_approvals` adds optional `include_unbound: bool = False`. Default `False` excludes `edge_id is None` items, preserving the exact existing wire response for `permission-queue`'s `AgySupervisionBridge`.
  - `_handle_human_answer_agy_approval` accepts `edge_id=None` when `call.escalated_to_human` is true, reusing the existing 6-field `send_guarded_agy_decision` (`1` or `Escape`).
- **`CodexAdapter.approve` human override (`adapters/codex.py`):**
  - Add `human_override: bool = False` to `CodexAdapter.approve`. When `human_override=True`, bypass `_validate_approval_mandate` and `_check_affirmable` while preserving single-action `accept`/`decline` enforcement, presence/thread ownership checks, and `_USER_INPUT_METHOD` refusal (`can_answer=False`).
  - Listing/fingerprinting Codex approvals uses non-blocking `CodexAdapter.recorded_requests(presence)` (never `pending_approvals`, avoiding network/socket stalls inside `_event_cond`).
- **Complete `_event_cond.notify_all()` coverage:**
  - Notify `self._event_cond` on **every** approval open/settle/clear transition: bound unmandated `mark_escalated` (`service.py:5160`), unbound `open_call` / `_watch_agy_ask_dialog` flip, `report_agy_post_tool_use` clear, `human_answer_approval`, Claude hold retirement/expiry (`_await_held_permission`, `_handle_retire_held_permission`, `hold_permission_request` expiry), and Codex native `serverRequest/resolved` (wire a lightweight `on_approval_change` callback from `CodexSocketWatcher._finish_request` into `SupervisionService`).
- **Presence-scoped event query (`service.py`):**
  - Add `list_events_for_presence(presence_id, *, kinds=None, after_event_id=None, wake_only=True, limit=50)` to `SupervisionStore`, `InMemoryStore`, and `PostgresStore`. Filtering `wake_only=True` excludes `wake_suppressed` / `continuationActive=True` stops so intermediate continuations never trigger false turn-completion wakes. No PostgreSQL schema migration is required (querying recent rows for one `presence_id` on `events` works against existing `schema_migrations` without breaking `PostgresStore.ping_database`).

#### 1.2 New additive `hub.sock` RPC verbs

| Method | Parameters | Behavior & return shape |
|---|---|---|
| `send_presence_message` | `presence_id: str`, `content: str` | Validates live `agy` presence + RAM-only CSRF token. Snapshots current highest `step_index` in `transcript_full.jsonl` (or `-1`) and latest non-silent `event_id` for `presence_id` (`baseline_event_id`, or `None`). Invokes `agy agentapi send-message --as-user` (falling back to `--title "human:voice"` only if Phase 1 live probe proves `--as-user` is unavailable outside sidecars). Returns `{ok, presence_id, conversation_id, baseline_step_index, baseline_event_id, delivery_mode}`. |
| `read_presence_replies` | `presence_id: str`, `after_step_index: int \| None = None`, `limit: int = 10` | Resolves `conversation_id` from the registered `agy` presence and reads `~/.gemini/antigravity-cli/brain/<conversation_id>/.system_generated/logs/transcript_full.jsonl` (falling back to `transcript.jsonl` only if absent, setting `truncated: True`). When `after_step_index` is provided, returns replies in forward chronological order (`step_index > after_step_index`, capped at `limit`); when `None`, returns the last `limit` replies (tail order). `replies` are `PLANNER_RESPONSE` (`source == "MODEL"`) records with non-empty `content`. `pending_questions` are detected per Phase 1's probed `ask_question` transcript shape (trailing `ask_question` tool call with no following `GENERIC` tool-result step). Returns `{presence_id, conversation_id, latest_step_index, truncated, replies: [{step_index, created_at, content}], pending_questions: [{step_index, questions}]}`. Registered in `SupervisionClient`'s `MAX_LARGE_RESPONSE_BYTES` allowlist (`client.py:94-96`). |
| `wait_presence_event` | `presence_id: str \| None = None`, `after_event_id: str \| None = None`, `approval_fingerprint: str \| None = None`, `timeout: float = 25.0` | Blocks on `self._event_cond` until (a) `list_events_for_presence(presence_id, kinds=("stop", "error"), after_event_id=after_event_id, wake_only=True)` finds a new event, OR (b) the canonical digest of open human approvals differs from `approval_fingerprint`, OR (c) `timeout` expires. Returns `{timed_out, event, approval_fingerprint, approvals_changed}`. Callers pass `io_timeout = timeout + 5.0` on `SupervisionClient.call`. |
| `list_human_approvals` | `presence_id: str \| None = None` | Returns `{pending: [...], approval_fingerprint: str}` across: (1) open `agy` calls with `escalated_to_human=True` (bound and unbound, excluding `awaiting_dialog=True`); (2) open bound Claude `HeldPermissionCoordinator` requests; (3) open bound Codex `recorded_requests(presence)`. Each item carries `{request_id, harness, presence_id, edge_id, project, pane_id, tool_name, summary, command_or_path, approver_reason, age_seconds, can_answer}` (`can_answer=False` for unanswerable items such as Codex `item/tool/requestUserInput`). |
| `human_answer_approval` | `harness: str`, `presence_id: str`, `request_id: str`, `decision: "accept" \| "decline"`, `reason: str \| None = None` | Single-action only (rejects any other decision with `REFUSED`). Requires `presence_id` so non-globally-unique Codex JSON-RPC IDs (`1`, `2`, …) are unambiguously routed. Routes `agy` → `AgyAdapter.approve(..., human_override=True)`, `claude` → `HeldPermissionCoordinator.resolve(request_id, decision="allow" \| "deny", reason=...)`, `codex` → `CodexAdapter.approve(..., human_override=True)`. Notifies `self._event_cond`. Maps stale/closed `status="refused"` (from `agy`/`codex`) and non-pending Claude states to `{settled: False, status: "already_settled", message: ...}` without side effects. |

*(Consumer note: `experiments/voice-bridge` is the primary consumer of all five new RPCs; `SupervisionClient` unit/integration tests verify them directly in Phase 1.)*

---

### Component 2 — Temporary Audio-to-Audio Prototype (`experiments/voice-bridge/`)

Packaged under `experiments/voice-bridge/` as a standard `uv` workspace member added to root `pyproject.toml`'s `[tool.uv.workspace].members`, `[tool.pytest.ini_options].testpaths`, and `[tool.vulture].paths`. Its `experiments/voice-bridge/pyproject.toml` declares `requires-python = ">=3.14"`, dependencies `google-genai` and `aiohttp`, a `voice-bridge` console entry point (`uv run --package voice-bridge voice-bridge`), and an explicit comment/header per ADR 0032 stating that root `pyproject.toml` governs its `ruff`, `ty`, `complexipy`, and `vulture` standards with zero exclusions. No runtime dependency is added to `plugins/denubis-external-agents/pyproject.toml` (`denubis-supervision` stays zero-dependency) or root `[project].dependencies`.

#### 2.1 Network, TLS, and Secrets Boundary
- **Bind address:** `127.0.0.1:8765` by default (refuses non-loopback bind unless explicitly overridden).
- **Tailscale-only access (no PIN):** Exposed solely on Brian's tailnet via `tailscale serve --bg http://127.0.0.1:8765` (MagicDNS TLS). Tailscale handles both Tailnet access control and the HTTPS Secure Context required by mobile Safari/Chrome for `getUserMedia` and `AudioWorklet`.
- **Secrets loading:** Reads `GEMINI_API_KEY` from process environment or gitignored repo-root `.env` (never committed).
- **Single-operator audio relay:** One active browser WebSocket owns the Gemini Live audio stream at a time; a fresh reconnect cleanly replaces any stale socket while preserving active target `presence_id`, in-flight `send_to_session` waits, and approval-dedup state.

#### 2.2 `gemini-live-1` Receptionist Configuration & Tool Loop
- **Client & Model:** `genai.Client(http_options={"api_version": "v1beta"})`, connecting to `model="gemini-live-1"`.
- **Config:**
  - `response_modalities=["AUDIO"]`, prebuilt voice (e.g., `Kore` or `--voice`).
  - Minimal thinking (`thinking_config=ThinkingConfig(thinking_level="MINIMAL")`, omitting legacy `thinking_budget`) so `FunctionResponse.scheduling` (`WHEN_IDLE` / `INTERRUPT`) works without WebSocket `1007` errors and active cost stays ~$0.005/min in + ~$0.018/min out.
  - `session_resumption=SessionResumptionConfig(handle=last_handle)` to survive Live API resets seamlessly during long walks.
- **System instruction contract:**
  - Thin receptionist only: never invent codebase facts; relay user instructions to the target `agy` session via tools; speak concise summaries of replies and offer details only when asked.
  - **Approval safety rail:** Never call `answer_approval` without first speaking the target session/project, tool name, exact command or file path, and approver reason, and hearing an explicit spoken yes/no from Brian. For long or ambiguous commands, note that Brian can also inspect/answer it in `agy` web remote control.
  - If `read_presence_replies` reports `pending_questions` (`ask_question` tool call), read the question and options aloud and tell Brian to answer it in `agy` web remote control or the tmux pane.
- **Tool declarations (all `behavior="NON_BLOCKING"`, consumed by `gemini-live-1`):**
  1. `list_sessions()` → calls `hub.sock` `status`, filters live `agy` presences, maintains a short-handle table (`#1`, `#2`, … → `presence_id`), returns concise labels via `FunctionResponse(scheduling="WHEN_IDLE")`.
  2. `select_session(session_ref)` → resolves short label / project name to `presence_id`, pins active target, fetches latest reply via `read_presence_replies(presence_id, after_step_index=None, limit=1)`, returns via `scheduling="WHEN_IDLE"`.
  3. `send_to_session(message)` → calls `send_presence_message(target, message)` capturing `(baseline_step_index, baseline_event_id)`, then runs an async loop calling `wait_presence_event(presence_id=target, after_event_id=baseline_event_id, timeout=25.0)` (up to 10-minute ceiling). On each 25 s timeout tick, calls `read_presence_replies(target, after_step_index=baseline_step_index)` so a stalled `ask_question` turn is detected and reported without waiting for `Stop`. When `Stop` arrives, reads untruncated new replies via `read_presence_replies(target, after_step_index=baseline_step_index)` and resolves the open `FunctionCall.id` via `FunctionResponse(scheduling="WHEN_IDLE")`.
  4. `check_session_status()` → returns whether a turn is in flight, latest reply excerpt, and pending approval count (`scheduling="WHEN_IDLE"`).
  5. `list_pending_approvals()` → calls `list_human_approvals()`, refreshes the bridge's approval handle map (`short_id` / `request_id` → `(harness, presence_id, request_id)`), and returns items via `scheduling="WHEN_IDLE"`.
  6. `answer_approval(approval_ref, decision)` → resolves `approval_ref` via the bridge's approval handle map to `(harness, presence_id, request_id)`, calls `human_answer_approval(harness, presence_id, request_id, decision)` (`accept`/`decline` only), and returns settlement status (`scheduling="WHEN_IDLE"`).

#### 2.3 Unsolicited Approval Voice Pump
A background asyncio task calls `list_human_approvals()` for initial `(pending, approval_fingerprint)` and loops on `wait_presence_event(approval_fingerprint=..., timeout=25.0)`:
- **New approval detected:** Refreshes `list_human_approvals()` (updating the bridge's `(harness, presence_id, request_id)` handle map), deduplicates by `(harness, presence_id, request_id)`, and injects a concise notification into `gemini-live-1` via `session.send_client_content(turns=[Content(role="user", parts=[Part(text="[APPROVAL REQUEST #N] ...")])], turn_complete=True)` so Gemini announces it mid-turn without waiting for `Stop`.
- **Approval settled elsewhere (tmux pane or `agy` web remote control):** Removed from the deduplication set; any subsequent voice answer returns `already_settled` cleanly without side effects (ADR 0012).

#### 2.4 Minimal Phone Audio Page (`experiments/voice-bridge/static/index.html`)
Zero build toolchain — one tiny HTML file with inline ES module JS + `AudioWorklet`:
- **Controls only:** Connection status indicator (`connected` / `reconnecting` / `hub offline`) and one large thumb-friendly **Mute / Talk** button (starts muted; while muted, zero mic PCM frames are sent so idle token spend is near-zero).
- **Audio pipeline:**
  - Capture: `getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}})` → `AudioWorklet` packing 16 kHz Int16 mono PCM binary frames over `/ws`.
  - Playback: Incoming 24 kHz Int16 mono PCM binary frames fed to a playback `AudioWorklet` ring buffer; receiving `{"type": "barge_in"}` (emitted on `server_content.interrupted`) flushes the ring buffer immediately.
  - Reconnect: Exponential backoff (1 s → 10 s) on mobile network drops, re-attaching audio to the existing server-side bridge state.

#### 2.5 Live `hub.sock` Operational Path for UAT (ADR 0040)
Because `permission-queue-supervision-daemon.service` owns the workstation's live `/tmp/denubis-supervision-1000/hub.sock` and currently loads `denubis-supervision` via an editable install pointing at this repository's `main` checkout:
- Automated Phase 1 and Phase 2 tests (and pre-rollout smoke verification) run against an isolated test `SupervisionDaemon` socket (`--socket /tmp/...`).
- Before live park UAT against Brian's real registered `agy` sessions on `/tmp/denubis-supervision-1000/hub.sock`, obtain Brian's explicit approval for the deployment/restart sequence (either merging/updating the `main` checkout that `permission-queue-supervision-daemon.service` imports and restarting the user service, or an explicitly approved temporary daemon switch) rather than assuming `plugin-refresh` alone swaps the running code.

## Failure and recovery

| Failure mode | Observable behavior | Recovery & safety invariant |
|---|---|---|
| `agy agentapi send-message --as-user` rejected outside sidecar | Phase 1 live probe returns non-zero exit / auth error | Record exact CLI error; fall back to `agy agentapi send-message --title "human:voice"` and surface `delivery_mode` in RPC result. |
| `supervision-daemon` down or restarted | `hub.sock` returns `service_unavailable` or new `daemon_epoch` | Status indicator shows `hub offline`; Gemini reports daemon unavailable; approvals fail closed; recovers automatically once `hub.sock` returns. |
| Gemini Live `go_away` or WebSocket drop | Server receives `go_away` notice or socket close | Server reconnects to `gemini-live-1` with latest `session_resumption` handle; active target `presence_id`, in-flight `send_to_session` wait, and approval pump survive in Python and re-bind cleanly. |
| Phone cellular/Tailscale drop while walking | Browser WebSocket closes | Browser displays `reconnecting` and retries `/ws` with exponential backoff (1 s → 10 s); active target session and approval watcher survive on the workstation. |
| Approval answered in tmux pane / `agy` web remote control before voice arrives | `agy_input_guard` sees dialog closed or `PostToolUse` cleared call; Claude/Codex sees settled | `human_answer_approval` maps refusal/non-pending to `already_settled` without side effects; Gemini confirms it was already handled (ADR 0012). |
| Unbound `agy` file tool returns bare `"allow"` (no dialog opens) | `report_agy_pre_tool_use` sees non-forced `"ask"` | `awaiting_dialog=True` keeps it hidden until `check_agy_dialog_open` confirms a real dialog; `PostToolUse` or subsequent tool `moved_on` clears it silently. |
| `agy` calls `ask_question` TUI widget | Turn pauses without `Stop` | `send_to_session`'s 25 s timeout tick calls `read_presence_replies`, detects trailing `ask_question`, reads question/options aloud, and directs Brian to `agy` web remote control or tmux pane. |
| Missing `GEMINI_API_KEY` | Startup fails fast with clear error | Never starts a half-configured relay. |

## Decisions

1. **Prototype in `experiments/voice-bridge/` + shared primitives in `denubis-supervision` (Option B):**
   - *Viable alternative:* Build directly inside `/home/brian/people/Brian/permission-queue` (Option A).
   - *Evidence & choice:* Brian selected Option B (`transcript.jsonl:59`). Reusable daemon/adapter primitives belong in `denubis-supervision` under ADR 0040 regardless, while quarantining the prototype server in `experiments/voice-bridge/` keeps `denubis-supervision` zero-dependency and leaves a clean promotion path to `permission-queue` (matching ADR 0030 → ADR 0034).
   - *Invalidation condition:* If Brian later wants standalone Claude/Codex approvals from `permission-queue`'s board announced in the same voice stream, promote `experiments/voice-bridge/` into `permission-queue`.

2. **Pure audio-to-audio phone shell over Tailnet without a separate PIN:**
   - *Viable alternative:* Build a combined voice + visual chat/approval-card mobile app gated by an extra login PIN.
   - *Evidence & choice:* Brian already runs `agy` web remote control (`transcript.jsonl:87`) and explicitly rejected adding a PIN on his tailnet (`transcript.jsonl:124`, consistent with his verbatim words in ADR 0020: `"of course this will route only on tailscale so that should be fine"`). Binding `127.0.0.1` + `tailscale serve` provides both Tailnet isolation and mobile HTTPS Secure Context with zero extra UI friction.

3. **Server-side Gemini Live relay (`aiohttp` + `google-genai`) rather than browser-direct Live API:**
   - *Viable alternative:* Browser-direct Live API with ephemeral tokens + REST tool callbacks.
   - *Evidence & choice:* Server relay keeps `GEMINI_API_KEY` off the phone, runs `NON_BLOCKING` `hub.sock` waits and unsolicited approval injection on one persistent event loop (surviving mobile reconnects), and needs only one `wss://` endpoint behind `tailscale serve`.

4. **Backwards-compatible opt-in for unbound `agy` approvals & unified human-override path:**
   - *Choice:* Keep `list_pending_agy_approvals(include_unbound=False)` as the default; add `list_human_approvals` and `human_answer_approval(harness, presence_id, request_id, decision)` with `human_override=True` on both `AgyAdapter.approve` and `CodexAdapter.approve`.
   - *Evidence:* `permission-queue`'s `AgySupervisionBridge` expects bound edges on `list_pending_agy_approvals`; Codex JSON-RPC request IDs are per-server integers requiring `presence_id` disambiguation, and escalated Codex approvals have no covering mandate.

5. **Read `transcript_full.jsonl` instead of `transcript.jsonl`:**
   - *Evidence:* Observed live (`transcript.jsonl:58`) that `transcript.jsonl` truncates long `PLANNER_RESPONSE.content` fields.

## Acceptance criteria

- **PVB-1 (Unbound `agy` approval lifecycle & zero false prompts):**
  - *Pass:* A forced `ask` (`force_ask`) on an unbound `agy` presence appears in `list_human_approvals`, is answerable once via `human_answer_approval` through `agy_input_guard`, and disappears after settlement, `PostToolUse`, `Stop`, or a subsequent tool's `moved_on`. A non-forced file tool whose native dialog never opens never appears in `list_human_approvals`.
  - *Failure:* Any unbound `ask` (`edge_id=None`) leaks into default `list_pending_agy_approvals()`, a native-allowed file tool triggers a phantom prompt, or a standing decision (`allow_always`) is accepted.
- **PVB-2 (Bound supervised approvals, Codex `human_override` & ADR 0012 first-answer-wins):**
  - *Pass:* Open bound Claude (`HeldPermissionCoordinator`), bound escalated `agy`, and bound Codex (`recorded_requests`) approvals — including unmandated/out-of-scope Codex requests — appear in `list_human_approvals` and settle once via `human_answer_approval(harness, presence_id, request_id, decision)`. Two Codex workers sharing JSON-RPC ID `1` route cleanly by `presence_id`. If answered first at the pane or `agy` web remote control, a subsequent voice answer returns `{settled: False, status: "already_settled"}` with zero duplicate keystrokes or hook mutations.
  - *Failure:* Escalated Codex approval fails with `MANDATE_VIOLATION`, Codex ID collision routes to wrong worker, duplicate keystroke is sent after dialog closes, or stale approval stays listed after native settlement.
- **PVB-3 (`agy` send-as-user, `baseline_event_id` & reply extraction):**
  - *Pass:* Phase 1 live probes establish (a) whether `agy agentapi send-message --as-user` works under daemon env (or selects `--title "human:voice"`) and (b) exact `ask_question` transcript shape. `send_presence_message` returns `(baseline_step_index, baseline_event_id)` without leaking CSRF tokens. `read_presence_replies` returns full untruncated `PLANNER_RESPONSE.content` from `transcript_full.jsonl` (forward after `after_step_index`; tail when `None`), flags `truncated: True` only on `transcript.jsonl` fallback, omits tool-only turns, and detects trailing `ask_question`.
  - *Failure:* Truncated reply returned when `transcript_full.jsonl` exists, CSRF token exposed, or tool-only turns emit empty replies.
- **PVB-4 (Event-driven wake across all approval & stop transitions):**
  - *Pass:* `list_events_for_presence` filters out `wake_suppressed` (`continuationActive=True`) stops. `wait_presence_event` blocks on `self._event_cond` and wakes within <500 ms on unbound `agy` `Stop`, unbound/bound `agy` approval open/clear, Claude hold open/retire/expire, and Codex approval open/`serverRequest/resolved`; returns `timed_out: True` cleanly on timeout.
  - *Failure:* Requires active `edge_id`, wakes on `continuationActive=True` stops, misses native pane retirement on any harness, or busy-polls.
- **PVB-5 (Loopback containment & tailnet-only binding):**
  - *Pass:* `voice-bridge` binds `127.0.0.1` by default, refuses non-loopback bind without explicit override, loads `GEMINI_API_KEY` from env/`.env`, and fails fast if `GEMINI_API_KEY` is missing.
  - *Failure:* Server binds `0.0.0.0` by default or starts without `GEMINI_API_KEY`.
- **PVB-6 (`gemini-live-1` non-blocking tools, session routing, unsolicited approvals & resilience):**
  - *Pass:* Automated tests with fake `hub.sock` + fake Live session prove: (a) `list_sessions`, `select_session`, `check_session_status`, `send_to_session`, `list_pending_approvals`, and `answer_approval` run `NON_BLOCKING` with `scheduling="WHEN_IDLE"` and minimal thinking (`thinking_level="MINIMAL"`, no `thinking_budget`); (b) mid-turn approvals inject via `send_client_content` and resolve via `(harness, presence_id, request_id)` map; (c) 25 s timeout tick in `send_to_session` detects pending `ask_question`; (d) `go_away`/disconnect reconnects via `session_resumption` handle preserving active target and approval state; (e) `server_content.interrupted` emits `{"type": "barge_in"}` to the browser; (f) client audio module sends zero PCM frames while muted and retries `/ws` with backoff on drop.
  - *Failure:* Voice loop freezes while `agy` runs, mid-turn approval waits for `Stop`, `1007` thinking/scheduling conflict, reconnect drops active target/approval map, or barge-in/mute fails.
- **PVB-7a (Phase 1 `denubis-supervision` regression & zero-dep isolation):**
  - *Pass:* Existing `denubis-supervision` pytest suite and `scripts/lint.sh` pass with zero new runtime dependencies in `plugins/denubis-external-agents/pyproject.toml` or root `[project].dependencies`.
  - *Failure:* Any existing supervision test fails or third-party dependencies leak into `denubis-supervision`.
- **PVB-7b (Phase 2 `experiments/voice-bridge` workspace membership & ADR 0032 lint gate):**
  - *Pass:* `experiments/voice-bridge` is a `[tool.uv.workspace]` member whose tests run under root `uv run pytest`, and root `scripts/lint.sh` (`ruff check`, `ruff format`, `ty check --all-packages`, `complexipy`, `vulture`) passes cleanly over all `experiments/voice-bridge/` files with zero exclusions in `[tool.ty.src]` or `[tool.ruff]`.
  - *Failure:* Any exclusion added to root `ty`/`ruff`/`complexipy` for `experiments/voice-bridge/`, any lint finding in its files, or voice dependencies leaking into `denubis-supervision`.
- **PVB-8 (Phone-over-Tailscale audio-to-audio park UAT — human judgment):**
  - *Pass:* After live `hub.sock` runs Phase 1 RPCs (§2.5), Brian opens the `tailscale serve` HTTPS URL on his phone (no PIN), taps to unmute, lists/selects a live `agy` session by voice, speaks a prompt, mutes while waiting, hears the reply clearly with working barge-in, and approves/declines a real tool prompt by voice.
  - *Failure:* Mic blocked by mobile browser, echo feedback loop, unintelligible summaries, or unusable latency/dropouts on a real walk.

## Implementation phases

| Phase | Coherent usable outcome | Dependencies | Criteria owned | Resulting usable state |
|---|---|---|---|---|
| **Phase 1 — `denubis-supervision` `hub.sock` primitives & live probes** | Live probes for `agy agentapi send-message --as-user` and `ask_question` transcript shape; unbound `agy` approval tracking (`include_unbound=False` default); `CodexAdapter.approve(human_override=True)`; complete `_event_cond` notification coverage; `list_events_for_presence`; `send_presence_message`, `read_presence_replies`, `wait_presence_event`, `list_human_approvals`, `human_answer_approval` + tests | None | PVB-1, PVB-2, PVB-3, PVB-4, PVB-7a | Any registered `agy` session can be messaged, awaited, read from `transcript_full.jsonl`, and have `hub.sock` approvals (unbound/bound `agy`, bound Claude/Codex) answered via `SupervisionClient`, with `permission-queue` compatibility intact |
| **Phase 2 — `experiments/voice-bridge/` audio-to-audio server, minimal `AudioWorklet` page & park UAT** | `experiments/voice-bridge/` uv workspace member (`aiohttp` + `google-genai`, ADR 0032 root lint standards, loopback bind, `.env` loading), `gemini-live-1` `NON_BLOCKING` tools + unsolicited approval pump + `session_resumption`, minimal single-file HTML/JS `AudioWorklet` page (status + Mute/Talk + `barge_in` flush + reconnect), automated tests under root `uv run pytest`, live `hub.sock` rollout (§2.5), and Brian's real phone UAT | Phase 1 | PVB-5, PVB-6, PVB-7b, PVB-8 | Brian can walk in the park speaking audio-to-audio with live `agy` sessions and answering `hub.sock` approvals from his phone browser over Tailscale |

## Verification and human judgment

- **Automated / deterministic verification:**
  - `uv run pytest` covering all new `denubis-supervision` RPCs, unbound `agy` dialog gating, `CodexAdapter.approve(human_override=True)`, per-presence Codex ID disambiguation, complete `_event_cond` notifications, ADR 0012 race conditions (`already_settled`), `transcript_full.jsonl` parsing, and unchanged `permission-queue` wire compatibility (`list_pending_agy_approvals` default).
  - `uv run pytest` covering all `experiments/voice-bridge/` tests (loopback binding, `.env` loading, all 6 `NON_BLOCKING` tools (`WHEN_IDLE`), 25 s `ask_question` tick, `go_away` session resumption, unsolicited approval deduplication, `barge_in` frame forwarding, and browser audio mute/reconnect logic).
  - `scripts/lint.sh` (ruff, ty, complexipy, vulture) clean across all touched files in both `denubis-supervision` and `experiments/voice-bridge/` with zero exclusions.
  - Phase 1 live probes recording observed behavior of `agy agentapi send-message --as-user` and `ask_question` in `transcript_full.jsonl`.
- **Human judgment reserved for UAT (Phase 2):**
  - Real phone browser over Tailscale (`tailscale serve` HTTPS, no PIN): microphone permission, earbud/speaker echo cancellation outdoors, barge-in responsiveness, spoken summary conciseness, and voice-only approval ergonomics during a walk.

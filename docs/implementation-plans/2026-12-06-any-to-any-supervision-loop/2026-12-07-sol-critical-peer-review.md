**Phases 2 and 3 cannot run as written against `167b9b3e`.** The required PostgreSQL path fails during ordinary presence lookup. Beyond that shared blocker, all three cells with an `agy` worker lack a working dispatch path, both cross-family cells with a Claude worker lack a held approval path, and `supervision_review_pass` runs a synchronous headless command instead of the review lifecycle specified by AC-08. The earlier live probes exercised real harnesses against `InMemoryStore`.

Paths beginning `src/`, `hooks/` or `scripts/` below are relative to `plugins/denubis-external-agents/` at feature-branch commit `167b9b3e`. The remediation plan, implementation plan and worklog are in `docs/implementation-plans/2026-12-06-any-to-any-supervision-loop/` in the main checkout.

## Findings

### 1. PostgreSQL presence lookup blocks the matrix before adapter verification

**Disputed claim and locator.** Phase 2 (`remediation-plan.md:30`) and Phase 3 (`:51`) require real PostgreSQL. The failure is in `src/denubis_supervision/service.py:586–603`, reached through `handle_request` at `:2426–2458`. Deployment selection is in `daemon.py:226–244` and the sibling `permission-queue/systemd/denubis-supervision.service:14–15`.

**Verbatim quotes.**

```text
                "(%s IS NOT NULL AND vendor_session_id = %s) OR "
        else InMemoryStore()
Environment=AGENT_RECORD_DSN=dbname=agent_record
```

**Mechanism and contradiction.** Each `%s` is a separate parameter. The parameter in `IS NOT NULL` has no type context, even though the next parameter is compared to a text column. On local PostgreSQL 18.7, a read-only `psql` extended-protocol `SELECT` with the same predicate failed with `could not determine data type of parameter $1`. Adding explicit text casts to the two null-check parameters returned `session-a`. The installed psycopg source registers the unknown-OID string dumper as its default. MCP caller resolution, hook event correlation and bind-by-pane all reach this lookup. The service catches protocol and parameter errors, but this database exception escapes before the daemon writes its response.

The default deployment has an earlier blocker on this host. `psql -X -w -d agent_record` reported that the database does not exist, and a catalog query confirmed its absence on the inspected local instance. The daemon assumes migrations have already run. With no effective DSN, the core launcher chooses memory. The schema test can fall back to `dbname=postgres`, creates its own throwaway schema, and passes explicit presence IDs in its event round-trip. The three live scripts independently confirm their use of memory. Gate 1 even supplies `TMUX_PANE` to a direct stdio MCP subprocess, bypassing the installed `agy` launcher.

**Concrete consequence and required fix.** Fix the shared lookup and exercise it through the real socket with vendor-session-only, pane-only and combined metadata. Give Phases 2–5 an explicit migrated DSN/schema and prove the backend by reading its rows. The matrix must fail setup if it falls back to memory. [Presence lookup](../../../plugins/denubis-external-agents/src/denubis_supervision/service.py) · [Gate 1 script](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/scratch/gate1_live_codex.py:35) · [Gate 2 script](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/scratch/gate2_live_agy.py:34) · [Gate 3 script](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/scratch/gate3_live_claude.py:35)

### 2. The production review pass cannot satisfy AC-08, and the `agy` timeout is real

**Disputed claim and locator.** `remediation-plan.md:59` and `plan.md:208` require a live review pass with provenance and a receiving supervisor wake. The production call is in `src/denubis_supervision/service.py:2286–2330`, `review_pass.py:374–459,493–559` and `mcp_server.py:393–412,451–475`.

**Verbatim quotes.**

```text
    needs_pane = execute_review is not None or bind_edge is not None
    ok = content_ok and (provenance.ok if provenance is not None else True)
    timeout: float = 300.0,
```

**Mechanism and contradiction.** The service supplies neither callback that enables the pane path. The default path runs a headless reviewer synchronously and produces text, a return code and stderr. It supplies no `quotes` list, so the provenance gate accepts successful text with `provenance=None`. It creates no bound review edge, structured return or Stop-driven wake. The role check depends on a resolved caller with an active review edge, which this path never creates. The tests that demonstrate pane teardown and provenance inject fake callbacks. The default-runner test explicitly expects `pane_id is None`. The worklog’s low-effort text results at `:109–118` fit that implementation.

The original `agy` transcript records `gpt-6.2-sol` at `xhigh` in the call at line 722 and `timed out after 3m0s: context deadline exceeded` at line 723. The MCP server’s 600-second setting is for its connection to the hub. The reviewer subprocess can run for 300 seconds, and the stdio server handles requests serially while it waits. Antigravity documents a separate 180-second tool deadline when `timeoutSeconds` is unset, as it is in `mcp_config.json`. The transcript establishes the client deadline, with no evidence about when the underlying reviewer stopped. [Original timeout](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl:723) · [Antigravity MCP timeouts](https://antigravity.google/docs/mcp/#mcp-server-timeouts)

**Concrete consequence and required fix.** Make the one-call entry point start a bound, role-scoped review and return promptly with an identifier. Collect the structured return, verify each finding’s path, line and quote, wake the receiving supervisor and verify teardown. Exercise that path from all three hosts, including a review that outlasts the observed client deadline. A finite `timeoutSeconds` may help a diagnostic run once verified on `1.5.25`. It leaves the AC-08 lifecycle gap open.

### 3. All three `agy` worker cells lack the credentials needed for delivery

**Disputed claim and locator.** `remediation-plan.md:36–39,53–57` expects `spawn`/`bind` → `send` → `stop`. `scripts/agy_hook.py:151–174`, `adapters/agy.py:130–185,256–281,317–321` and `service.py:1575–1594,2381–2387` govern that path.

**Verbatim quotes.**

```text
        "endpoint_addr": os.environ.get("ANTIGRAVITY_LS_ADDRESS"),
        if not ls_addr or not conv_id or not csrf_token:
```

**Mechanism and contradiction.** Gate 2 observed an actual conversation ID with a null endpoint and no RAM token (`worklog.md:173–176`, transcript `:614`). The hook is the only wired credential intake for that worker. With its observed data, the service skips delivery and leaves the dispatch `intended`, while a direct adapter call would refuse before invoking `agentapi`. `steer`, direct LS wake and live metadata lookup depend on the same missing data. `wait --once` can notify a supervisor about an event the hub already received. It supplies no worker transport. The Gate 2 script starts the conversation by supplying an initial prompt itself.

**Concrete consequence and required fix.** All three `→ agy` cells stop at dispatch. Establish a supported registration path for the *target pane’s* endpoint and RAM-only credential, or establish a supported alternative transport on the pinned harness version. A Phase 2 probe must show a confirmed dispatch producing a worker turn, with endpoint and credential ownership tied to that pane. Keep AC-04’s 43-column `agy` check open until that path works.

### 4. Claude’s production approval hook never enters the held-request lifecycle

**Disputed claim and locator.** `remediation-plan.md:40–43,55–57` expects held allow/deny and immediate native pane-Yes retirement. The relevant paths are `hooks/supervision-claude.py:203–280`, `service.py:1749–1818,2354–2362`, `daemon.py:95–140` and `adapters/claude.py:210–286,592–660`.

**Verbatim quotes.**

```text
    result = _send_ndjson_once("record_event", params, io_timeout=io_timeout)
                message=f"stale or retired request_id: {request_id}",
```

**Mechanism and contradiction.** The daemon shares a coordinator with the adapter, but the hook invokes ordinary `record_event`. That function stores and returns an event immediately. It neither creates a pending coordinator entry nor waits for its decision. The hook prints decision JSON only when the response contains `decision`. `ClaudeAdapter.approve()` therefore finds no live request. `PostToolUse` and `PostToolUseFailure` also just post generic events, and the deployment wrapper does not connect `claude_state` to retirement. The adapter test calls `coordinator.register_pending(...)` and `retire_on_native_answer(...)` itself. Gate 3 launched Claude with an explicit `--plugin-dir`, waited for its hook-populated presence and called `adapter.send` directly.

**Concrete consequence and required fix.** `agy → Claude` and `Codex → Claude` cannot authorise or decline the held prompt through the exposed API. Wire one correlated hook RPC to register, expose, hold and settle the exact pending request. Wire the registry transition and completion hooks to retire that request. Verify allow, deny, expiry, and native Yes followed by a second identical request through the installed path. The outside-checkout case needs an affirmative scope refusal and a separate denial test. [Claude approval test](../../../tests/test_supervision_claude_adapter.py) · [Gate 3 send](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/scratch/gate3_live_claude.py:77)

### 5. The matrix assumes caller identity and worker readiness that its entry points do not establish

**Disputed claim and locator.** The MCP/CLI `bind` and `spawn` sequences at `remediation-plan.md:53–57` rely on `mcp_server.py:285–373`, `cli.py:17–42,103–115`, `service.py:1228–1276,1931–2021,2077–2181`, and the Codex and Claude `SessionStart` hooks.

**Verbatim quotes.**

```text
    bind_p.add_argument("--instance-id", required=True)
        return self.store.create_presence(record)
```

**Mechanism and contradiction.** MCP can infer the harness from the launcher or `clientInfo`, and can resolve a registered caller from a vendor session ID or inherited `TMUX_PANE`. Harness identity alone supplies neither a presence nor a window. Codex’s `CODEX_THREAD_ID` participates in harness inference but is absent from the MCP vendor-ID fallback. Its `SessionStart` posts `record_event` rather than registering a standalone Codex presence. With an inherited pane, MCP spawn/bind can synthesise a caller presence, but that record lacks a usable Codex endpoint. With neither pane nor known presence, implicit bind refuses and spawn passes an empty target window. CLI bind requires both UUIDs, offers no caller discovery or `start_supervisor` command, and has no approval-mandate arguments. CLI `review-pass` also needs a caller ID to resolve the supervisor harness.

For Claude workers, `supervision_spawn` returns a provisional presence UUID with no inbox endpoint. The Claude startup hook inserts a separate row containing the socket. An edge bound to the returned UUID remains attached to the provisional row. Binding by pane in the interval before startup registration has the same result. `send` then leaves the dispatch `intended`, and Claude’s events can resolve to the other presence.

**Concrete consequence and required fix.** Add a reliable caller lookup for MCP and CLI and establish one worker presence that becomes ready when its hook supplies the endpoint. Require the matrix to bind via each harness’s normal entry point with the true supervisor and worker identities. A fixture-supplied UUID should prove only the lower-level service path.

### 6. The wake and approval-refusal cells can produce misleading successes

**Disputed claim and locator.** `remediation-plan.md:39,51–57`, `service.py:1165–1210,1423–1520,1804–1873,2361`, `hooks.json:3–16` and `tests/test_supervision_daemon.py:1322–1410` cover live wakes and refused approvals.

**Verbatim quotes.**

```text
            "record_event": lambda p: self.record_event(**p),
                else ev.get("delivered_to_supervisor_at") is None
```

**Mechanism and contradiction.** Event recording signals the wait condition. Direct idle push is called only from the asynchronous adapter callback, currently wired for Codex. A Claude or `agy` hook event can wake an already-running waiter or be pulled at the supervisor’s next Stop. It does not itself deliver an idle wake. Also, a wait without `--after-event-id` can return an existing undelivered event and leaves it undelivered. The unit test uses the first event’s ID as the cursor for the subsequent Stop. `agy` registers only SessionStart and Stop, so the Phase 0 gate for visibility of an outstanding native `agy` permission prompt remains open.

There is a separate approval mismatch. Gate 2 calls `AgyAdapter.approve()` directly and observes `unsupported_capability`. The MCP route first checks the mandate. With a valid cross-family mandate targeting `agy`, `_execute_live_approval` returns without invoking an adapter, then `record_approval_decision` writes an `accept` or `decline` audit row. With a missing mandate, the call fails for the mandate. Neither path demonstrates the specified unsupported-capability refusal.

**Concrete consequence and required fix.** Require a cursor and a newly observed event for each wait probe, with separate evidence that the idle harness receives the background-task notification. Wire or explicitly qualify idle delivery for hook-originated events. Test `agy` native prompt visibility separately from the remote approval refusal. The public approval API must reject unsupported execution without an accept/decline audit row. Phase 3 should require such rows only where a decision was actually executed.

### 7. A successful Codex `new` leaves the edge pointing to the old thread, and compact has no public route

**Disputed claim and locator.** `remediation-plan.md:32–35` requires live `new` and `compact` under AC-05. See `adapters/codex.py:1139–1156,1575–1640,1739–1760`, `service.py:1609–1615,2204–2212,2339–2375`, the CLI parser and the MCP tool map.

**Verbatim quotes.**

```text
                "thread_id": next(iter(new_ids)),
        return _adapter_result_to_dict(result)
```

**Mechanism and contradiction.** The adapter can identify the new loaded thread. The service returns its result without updating the bound presence or moving the watcher to the new thread. The next `send` or `inspect` prefers the stored old thread ID. When that ID is absent and two threads remain loaded, the adapter’s discovery path refuses ambiguity. The adapter also implements compact, but CLI, MCP and daemon RPC expose no compact operation. The earlier direct vendor probe at `worklog.md:21` established the vendor operations, while the adapter test verifies the ID returned by `new`.

**Concrete consequence and required fix.** After `new`, verify that the same edge dispatches to, inspects and receives a Stop from the newly loaded thread. Update the presence and watcher as part of the successful transition. Expose capability-checked compact and test it through the supervisor’s real entry point.

### 8. Phase 1 conflates permission prompts, launcher validation and installed-version drift

**Disputed claim and locator.** `remediation-plan.md:15–24,73–74`, `mcp_config.json:4–8`, `plugin.json:1–3`, `mcp_server.py:20–239,440–441`, `/home/brian/.gemini/config/hooks.json:3–9` and `worklog.md:193,198`.

**Verbatim quotes.**

```text
	"matcher": "run_command|read_file|write_file|edit_file",
        "exec uv run --project \"$PLUGIN_ROOT\" --python \">=3.14\" supervision-mcp --harness agy"
  "name": "denubis-external-agents"
```

**Mechanism and contradiction.** The named global approver hook’s matcher excludes `call_mcp_tool`. The server advertises zero tool annotations. MCP treats annotations as optional hints, and the Antigravity permission rules describe a separate decision on the MCP target. The transcript at line 687 confirms the reported failure after selecting “for this session”. It does not show which permission key was saved, whether both calls resolved to the same key, or which policy made the second decision. The settings snapshot inspected after the timeout already contained five exact `mcp(...)` allows, including `supervision_review_pass`. That snapshot cannot establish the settings used by the earlier call or be used as-is to prove session persistence. [Antigravity permissions](https://antigravity.google/docs/cli-permissions) · [MCP 2025-03-26 tool schema](https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/schema/2025-03-26/schema.ts)

The archived validator output at line 652 exited `0` with three warnings. It says `$PLUGIN_ROOT` is passed as-is by MCP config, `.mcp.json` is Claude’s filename, and the versionless Antigravity manifest is omitted from marketplace listing. Here `/bin/sh -c` expands `$PLUGIN_ROOT` if the child environment contains it. The warning alone does not establish launch failure, and the successful `supervision_spawn` at transcript line 726 proves the server was reachable in that run. Initially the installed manifest and launcher matched the worktree while its CLI, daemon, service and MCP source differed, including missing `wait` and `retire`. At **16:53:21 AEDT** those inspected files matched after the installed files had been refreshed at about **16:51:56**. The comparison identifies on-disk contents only. [Validator output](/home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl:652)

**Concrete consequence and required fix.** In a fresh `agy 1.5.25` session, pin the loaded plugin and capture the effective permission target and decision for two identical calls across turns, then for a different tool. Control the pre-existing exact allows during that probe. Check launcher startup from a different cwd with the actual child environment, record all validator warnings, and verify the tool set served by the running process. Accurate annotations are useful metadata. A successful annotated call under a permanent allow rule would leave the session-grant question unresolved.

### 9. The review gate checks supplied strings and return ordinals, leaving AC-08 and AC-13 partially enforced

**Disputed claim and locator.** Design `:293–296,301`, `plan.md:131,207` and `service.py:1535–1549,1659–1733,929–944`.

**Verbatim quotes.**

```text
        if ret["artifact_manifest_sha256"] != artifact_manifest_sha256:
            if int(ret["review_round"]) > cap:
```

**Mechanism and contradiction.** The digest comparison checks the review caller’s string against the worker’s stored string. It never checks the current artefact, so a stale but matching digest can release changed files. The rejection gate checks for non-blank text, counts returns rather than rejection decisions, and updates an existing disposition unconditionally. A third ordinal sets `halted` and returns `escalated=True`, but it neither locks the dispatch against further disposition changes nor sends an escalation to Brian. The existing test asserts those fields on three pre-constructed returns.

**Concrete consequence and required fix.** Add two acceptance sequences before UAT. Change an artefact after its return and show release refused against the current revision. Then drive three actual rejection decisions and show a durable halt and a human-visible escalation. Require a resolvable requirement or failing check as rejection evidence. Preserve the existing plan-edge refusal and pending-return gate.

### 10. Restart isolation is tested as a manual method call

**Disputed claim and locator.** AC-11 at design `:299` and ADR 0039 `:63–67` require instance-bound authority to expire on supervisor restart. See `service.py:1228–1276,1302–1335,2347–2350` and the provider startup hooks.

**Verbatim quotes.**

```text
            "restart_supervisor": lambda p: self.restart_supervisor(**p),
        return self.store.create_presence(record)
```

**Mechanism and contradiction.** The explicit RPC retires the selected supervisor’s edges. A real Claude or `agy` startup inserts a new presence and does not retire the previous instance. Codex startup posts an event. Edge validity checks retirement and daemon epoch, with no check that the owning supervisor instance still exists in the original pane. An old edge can therefore remain actionable through a supervisor restart while the daemon stays up.

**Concrete consequence and required fix.** Tie expiry to the actual instance lifecycle and test it with two real supervisors on one daemon. Restart A, show that its old edge returns `edge_expired` and B still operates, then restart the daemon and show both old sets expired with history retained.

### 11. Phases 4 and 5 omit deployment and acceptance checks that can change the result

**Disputed claim and locator.** `remediation-plan.md:63–75`, `tests/test_supervision_schema.py:112–124,382–409`, `permission-queue/pyproject.toml:130–131` and `plan.md:187,195–201`.

**Verbatim quotes.**

> `for dsn in ("dbname=agent_record", "dbname=postgres"):`
> `denubis-supervision = { path = "../brian-ed3d-plugins/.worktrees/any-to-any-supervision/plugins/denubis-external-agents", editable = true }`

**Mechanism and contradiction.** The current schema test opportunistically connects and writes a throwaway schema whenever psycopg and a local database are available. Gating only the new matrix module leaves the default suite dependent on host state. The sibling deployment still imports from the feature worktree, so future cleanup can break fresh installs even after the plugin branch lands. The original plan also names ADR 0040 among the records to repoint. Its pinned version still describes the old classifier path-load as current at `:35–40` and lacks the superseding link, even though the sibling classifier now imports the shared package directly.

**Concrete consequence and required fix.** Give every live test an explicit gate and report executed, skipped and failed cases separately. Verify the two-repository deployment against a retained dependency reference before cleanup. Carry AC-03’s installed daemon-down hook checks, AC-04’s `agy` 43-column run, AC-10’s recipient-side wake assertion and AC-12’s ADR repointing into the final evidence checklist. Reserve the three UAT scenarios for the human observations that remain after those checks. The inspected worktree does contain the November experiment summary and has removed the named October plan files. [Sibling dependency](/home/brian/people/Brian/permission-queue/pyproject.toml:130) · [ADR 0040](../../architecture/decisions/0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md)

## Files and commands inspected

- **Plans and records:** `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md`, the named `remediation-plan.md`, `plan.md`, `worklog.md` and `todo.md`, `docs/audits/2026-12-06-any-to-any-supervision-loop-review.md`, `docs/review-rubrics/instruction-control.md`, ADRs 0011, 0039, 0040 and `2026-12-06-bbs-any-to-any-supervision-core.md`, `CLAUDE.md` in both checkouts, and the project-notes inventory, open questions and supervision handover.
- **Implementation:** `mcp_config.json`, `.mcp.json`, `codex-mcp.json`, `plugin.json`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, the plugin and workspace `pyproject.toml` files, `src/denubis_supervision/{mcp_server,daemon,service,schema,client,cli,review_pass,tmux}.py`, `adapters/{agy,claude,codex}.py`, `hooks.json`, `hooks/{claude-hooks,codex-hooks}.json`, `hooks/supervision-{claude,codex}.py`, `scripts/agy_hook.py`, and `skills/supervising-codex/SKILL.md`. Test excerpts came from `tests/test_supervision_{schema,daemon,mcp,review_pass,review_gate,claude_adapter,codex_adapter}.py` and `tests/test_antigravity_plugins.py`.
- **Deployment and live evidence:** `permission-queue` at `5f4e6b5c40e92734da131d64bcfaf82f639f933a`, including `pyproject.toml`, `systemd/denubis-supervision.service`, `src/permission_queue/supervision_daemon.py` and relevant source references. Compared the installed `agy` plugin files itemised in finding 8, checked `/home/brian/.gemini/config/{hooks,mcp_config}.json` and `/home/brian/.gemini/antigravity-cli/settings.json`, and inspected `scratch/gate{1_live_codex,2_live_agy,3_live_claude}.py` and `.system_generated/logs/transcript.jsonl` in Antigravity session `72fff05e-8764-479c-9c7b-8914ecefcdaa`. Also checked the earlier timeout record in session `8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`.
- **Read-only checks:** `git --no-optional-locks rev-parse HEAD` in the feature worktree returned `167b9b3e58505b28b342f2820d49c65a90da7dfd`. Path-scoped `git status --porcelain=v1` and `git diff --name-only 167b9b3e` showed no plugin changes. Used `nl -ba`, `sed -n`, `rg`, `grep -nF`, `git grep -nF`, `git ls-files`, `git worktree list --porcelain`, `cmp -s`, `sha256sum`, `diff -u`, `stat` and `wc -c`. The pinned package `git grep -nF capture-pane` had zero hits, with matches in the legacy script as a positive control. The skill measured **9,392 bytes**. Used `psql -X -w -d agent_record` for the database existence check and `psql -X -w -d postgres` with `SELECT` and `\bind` for the catalog and predicate checks. No database objects were created.

I did not launch harnesses, run the matrix, repeat the interactive approval, run validators or pytest, or inspect the Antigravity binary’s permission implementation. The in-flight MCP process’s loaded revision, the exact cause of the repeated session prompt, and live behaviour after the installed files were refreshed remain unverified. No files were edited.

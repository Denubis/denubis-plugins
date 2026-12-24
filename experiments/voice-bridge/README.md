# Park Voice Bridge

Speak to one selected agy session and handle human approvals on the page. Run from the repository root with uv, Python 3.14+ and Node for
the browser tests. These examples use fish.

## Isolated smoke test

Use a dedicated shell. Keep every process on the same private socket. The
automated tests use a temporary daemon, synthetic credentials and fake Gemini
transport. They exercise audio, tool calls and HTTP responses without billing.

```fish
uv sync --all-packages --all-extras --locked
uv run --no-sync pytest -q experiments/voice-bridge/tests
uv run --package voice-bridge voice-bridge --help
```

For a manual local check, create a private directory and start an empty daemon.
Use a short path to fit the Unix socket limit. Keep this shell at the repository
root while using the relative path.

```fish
set probe (mktemp -d ./.voice-probe.XXXXXXXX)
set -x DENUBIS_SUPERVISION_SOCKET "$probe/hub.sock"
uv run --package denubis-supervision supervision-daemon --in-memory --socket "$DENUBIS_SUPERVISION_SOCKET" &
set daemon_pid $last_pid
```

Once the socket exists, verify a responding daemon and an empty presence list.
Stop if either check fails or the socket is unexpected. Without `--no-auto-caller`,
running these from an agent session adds that session to the list.

```fish
uv run --package denubis-supervision supervision-ctl --socket "$DENUBIS_SUPERVISION_SOCKET" --no-auto-caller ping
uv run --package denubis-supervision supervision-ctl --socket "$DENUBIS_SUPERVISION_SOCKET" --no-auto-caller status
```

For a page-only check, start the bridge with a dummy key. In a second shell,
compare the response with the source. Do not tap Talk during this check.

```fish
env GEMINI_API_KEY=page-only uv run --package voice-bridge voice-bridge --socket "$DENUBIS_SUPERVISION_SOCKET"
```

```fish
curl --fail --silent http://127.0.0.1:8765/ | cmp - experiments/voice-bridge/static/index.html
```

## Start a voice session

Stop the page-only server with Ctrl-C. Obtain approval for billed Gemini use
and a disposable agy target. Register that target on the isolated daemon and
check its presence, project and conversation before sending anything. Use the
same absolute socket path for any process launched from a different directory.

Supply `GEMINI_API_KEY` in the server process environment. If absent, the bridge
reads just that key from the current repository root's Git-ignored `.env`.
Check `git check-ignore .env` first. An empty process key prevents startup.
Keep the key off the phone. Gemini receives audio and selected session updates. Approval cards and decisions stay out of the voice relay.

```fish
uv run --package voice-bridge voice-bridge --socket "$DENUBIS_SUPERVISION_SOCKET"
```

| Option | Default | What it sets |
|---|---|---|
| `--host`, `--port` | `127.0.0.1`, `8765` | Where the server listens. A host that is not loopback is refused without `--allow-non-loopback` |
| `--origin` | `http://127.0.0.1:8765` | The one address the page may be opened from. It does not follow `--port`, so change both together |
| `--socket` | `DENUBIS_SUPERVISION_SOCKET`, else the live socket | The supervision daemon to use |
| `--voice` | `Kore` | The Gemini voice |
| `--language` | `en-AU` | The speech language. `--language ""` omits it |

Open the origin's exact URL: from any other, such as `localhost`, the page loads but
cannot connect. Keep loopback binding. The most recent browser takes over audio. The
bridge connects to the hub when the page opens. Gemini starts on the first **Talk** and
survives browser disconnects until the server stops.

1. Choose a window and pane. Check the recent messages and any waiting questions.
   Use **Refresh** to reload sessions, messages and approvals.
2. Tap **Talk**, allow microphone access and wait for **Listening**. Dictate a
   harmless prompt. **Mute** stops microphone frames while preserving playback.
   A network drop retries with delays of up to 10 seconds.
3. Check each approval's window, project, tool, command or path and reason.
   Click **Approve** or **Decline**. The first answer wins. A new card can
   chime softly once audio is unlocked. For non-answerable items and question
   widgets, use agy web remote control or the tmux pane.
4. On **Hub offline**, check the daemon. The bridge rechecks the selected
   conversation and open requests before resuming. Old approval labels and
   interrupted turn cursors expire. After a restart, verify registration,
   bindings and credentials. Check uncertain sends or answers in the pane
   before acting again. Native activity can make reply attribution ambiguous.
   If Live rejects setup (1007) or the relay fails, the connected phone shows
   **Relay stopped**, releases the microphone and stops retrying. The server
   refuses new audio connections with HTTP 503. Check the server log, correct
   the problem and restart the bridge before tapping **Talk** again.

## Tailnet rollout and teardown

Stop the isolated run first. The live daemon runs the supervision code from the
[main checkout](../permission-queue/README.md), so a change in a worktree does not
reach it. Confirm that checkout's revision, the socket owner, active work, current
epoch and rollback path. Get approval for deployment and any restart. Verify a fresh ping,
status, registration, read, bounded wait, approvals and a harmless send and
decision on the authorised target before using the live socket.

With approval, inspect existing Serve routes and tailnet access. Only on a free
default HTTPS listener, run `tailscale serve --bg http://127.0.0.1:8765`. Keep
Funnel disabled. There is no PIN. Anyone with route access can operate the
bridge. In a fresh shell use the verified live socket and set `serve_origin` to
the printed HTTPS origin without a trailing slash.

```fish
uv run --package voice-bridge voice-bridge --socket "$live_socket" --origin "$serve_origin"
```

Open that HTTPS URL on the phone. Check secure microphone access, playback,
interruption, a brief dropout and separate harmless accept and decline requests.

Close the page and stop the bridge with Ctrl-C. For the isolated run, stop only
the daemon started above, wait for socket removal and delete its private files.

```fish
kill -TERM $daemon_pid
wait $daemon_pid
test ! -e "$probe/hub.sock"; and rm -f "$probe/hub.sock.lock"; and rmdir "$probe"
set -e DENUBIS_SUPERVISION_SOCKET
```

After live use, remove only the route created for this trial. Use
`tailscale serve --https=443 off` only for the previously free default listener.
Compare Serve status with the original routes, verify loopback closure and
restore the agreed daemon state. Preserve other sessions and listeners.

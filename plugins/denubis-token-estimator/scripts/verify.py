#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["denubis-agent-logs"]
#
# [tool.uv.sources]
# denubis-agent-logs = { path = "agent_logs", editable = true }
# ///
"""The counting rules of the token/word estimator, and a check of them on live logs.

docs/DESIGN.md states the method. A run counts the live logs, prints how large each
population is, and says PASS or FAIL for what must hold of any logs. The report has five
nodes: Claude output, Codex output, Claude words, Codex words, and attribution.

This script encodes OUR assumptions. An auditor must not trust it: re-running it only
repeats our reasoning. docs/AUDIT-BRIEF.md asks for independent probes instead.

Usage:
  uv run --script verify.py          # human report
  uv run --script verify.py --json   # machine-readable results for an external auditor

Read-only. Standard library plus this plugin's own `denubis-agent-logs` library
(`scripts/agent_logs`), which the inline metadata above installs. Reads
$CLAUDE_CONFIG_DIR/projects (default ~/.claude/projects) and $CODEX_HOME/sessions
(default ~/.codex/sessions). Claude lines and files it cannot read are counted on
stderr; the Codex pass skips an unreadable file or line silently.
"""

from __future__ import annotations

import collections
import json
import re
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypedDict

from denubis_agent_logs.claude import (
    SUBAGENT_DIRECTORY,
    TranscriptFile,
    text_blocks,
    transcript_files,
    usage_record,
)
from denubis_agent_logs.records import ReadReport, iter_records, summarise
from denubis_agent_logs.roots import claude_projects_root, codex_sessions_root
from denubis_agent_logs.timestamps import parse_timestamp

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

CLAUDE_ROOT = claude_projects_root()
CODEX_ROOT = codex_sessions_root()
LARGEST_KEEP = 10  # retained original-word blocks listed for hand-checking
# Every Claude line either pass counts carries one of these; others are not parsed.
_CLAUDE_NEEDLES = (b'"assistant"', b'"user"')


# People-roots are NOT hardcoded. They come from ~/.token-estimator (TOML) as a
# top-level `roots = [...]` array of absolute people-dir paths. Absent that file,
# the tool scopes to one local directory (target_dir or cwd) — so it works out of
# the box on "the project I'm in" without any global config.
def load_roots(target_dir=None):
    cfg = Path.home() / ".token-estimator"
    if cfg.exists():
        try:
            roots = (tomllib.loads(cfg.read_text(encoding="utf-8")) or {}).get("roots")
            if roots:
                return [str(Path(r).expanduser().resolve()) for r in roots]
        except OSError, tomllib.TOMLDecodeError:
            pass
    return [str(Path(target_dir).resolve() if target_dir else Path.cwd())]


ROOTS = load_roots()

# Machine-emitted wrapper tags (node 3). Exclusion is an ALLOW-LIST of machine tags,
# NOT "text starts with '<'": humans paste <p>/<div>/<style> as genuine content.
MACHINE_TAGS = {
    "system-reminder",
    "command-name",
    "command-message",
    "command-args",
    "command-stdout",
    "command-stderr",
    "local-command-stdout",
    "local-command-stderr",
    "local-command-caveat",
    "task-notification",
    "teammate-message",
    "bash-input",
    "bash-stdout",
    "bash-stderr",
    "user-prompt-submit-hook",
}
_LEAD_TAG = re.compile(r"^\s*<([a-zA-Z][\w-]*)")

# Named machine lines that are not tags (node 3). Claude Code prints this line, alone,
# before the <teammate-message> wrapper when another session delivers mail; the human
# wrote none of it. The key must be the whole first line: a human sentence that begins
# the same way but carries its message on the same line is kept. Observed 2026-10-12
# in 1,677 main-thread user records, every one followed by a <teammate-message> tag.
CLAUDE_MACHINE_LINES = {
    "Another Claude session sent a message:": "another-claude-session",
}
# Whole-block boilerplate Claude Code writes when the human presses Escape. Matched
# against the stripped block, so an interrupt followed by human words is kept. Observed
# 2026-10-12: 4,188 blocks, every one exactly one of these two strings.
CLAUDE_MACHINE_BLOCKS = {
    "[Request interrupted by user]",
    "[Request interrupted by user for tool use]",
}
# Structural flags on a user record that mark it as injected rather than typed.
# `isCompactSummary` is the automatic continuation summary written after compaction
# (observed 2026-10-12 on 512 records, each paired with `isVisibleInTranscriptOnly`).
CLAUDE_MACHINE_RECORD_FLAGS = ("isSidechain", "isMeta", "isCompactSummary")

# Claude Code wraps a large paste as <pasted_content id="…">…</pasted_content id="…">
# (the closing tag repeats the attribute). Words inside are pasted material; words
# outside are the human's own authorship. An unclosed wrapper runs to the end of text.
_PASTED = re.compile(
    r"<pasted_content\b[^>]*>(.*?)(?:</pasted_content\b[^>]*>|\Z)", re.DOTALL
)
# Claude Code's builtin "You should know" side agent pre-fills the prompt with this
# header and a Markdown blockquote of its note; the human submits it, often with their
# own words after the quote. The quoted note is forwarded agent text, counted as pasted.
# Observed 2026-10-12 on 30 records (prompt source typed or queued, origin human).
_SIDE_AGENT_NOTE = re.compile(
    r"^[ \t]*Here is a note offered by a side agent:[ \t]*\n\s*((?:^>.*\n?)+)",
    re.MULTILINE,
)


def claude_user_excluded(record):
    """Return the structural reason a main-thread user record is not a human turn."""
    if "toolUseResult" in record:
        return "toolUseResult"
    for flag in CLAUDE_MACHINE_RECORD_FLAGS:
        if record.get(flag) is True:
            return flag
    return None


def claude_machine_marker(text):
    """Return the named machine marker a Claude user text block matches, else None."""
    tag = lead_tag(text)
    if tag in MACHINE_TAGS:
        return tag
    stripped = text.strip()
    if stripped in CLAUDE_MACHINE_BLOCKS:
        return stripped
    first_line = stripped.split("\n", 1)[0].strip()
    return CLAUDE_MACHINE_LINES.get(first_line)


def split_pasted(text):
    """Split a human text block into (original, pasted).

    Pasted text is the paste wrapper's body and the blockquote of a forwarded
    side-agent note; everything else is the human's own authorship.
    """
    pasted = []

    def take(match):
        pasted.append(match.group(1))
        return " "

    original = _PASTED.sub(take, text)
    original = _SIDE_AGENT_NOTE.sub(take, original)
    return original, " ".join(pasted)


# Codex root-thread user-input machine markers (node 4), derived by signature-inspecting
# the live stream. Same allow-list discipline as node 3: machine is a NAMED set, not
# "starts with <" or "starts with #" — human prompts use markdown headings
# such as "# Claude ...", and pasted markup — both are kept.
CODEX_MACHINE_TAGS = {
    "turn_aborted",  # "<turn_aborted> The user interrupted ..." boilerplate
    "skill",  # injected SKILL.md contents
    "subagent_notification",  # subagent JSON status payloads
    "environment_context",  # injected cwd/shell/env block
    "user_instructions",  # injected instruction wrapper (defensive)
}


def codex_machine_marker(tx):
    s = tx.lstrip()
    if s.startswith("# AGENTS.md"):
        return "#AGENTS.md"  # session-opener, not the human's
    m = _LEAD_TAG.match(s)
    if m and m.group(1).lower() in CODEX_MACHINE_TAGS:
        return m.group(1).lower()
    return None


# BASELINES are point-in-time snapshots; absolute counts drift UP as logs accrue.
# Only the ratios (share %) should stay roughly constant. Recorded for reference.
BASELINE = {
    # 2026-06-18 snapshot; method, not the absolute, is audited
    "node1_share_pct": 20.2,
    "node3_human_blocks": 22_049,
    "node4_turns": 1_351,
    "node4_words": 108_027,  # pinned 2026-06-18; no dedup (see node 4)
}
# Node 4 was unpinned; now re-derived from the live stream by signature inspection.
# The prior session's number is kept only as a historical contrast.
PRIOR_NODE4_UNRECONCILED = {
    "turns": 1_294,
    "words": 103_413,
}  # last session, superseded


def pct(a, b):
    return (a / b * 100.0) if b else 0.0


def claude_files():
    return [
        transcript.path
        for transcript in transcript_files(CLAUDE_ROOT, include_subagents=True)
    ]


def claude_transcripts():
    """Every Claude transcript, marked as a subagent's by its own path.

    A transcript is a subagent's when a directory on its path is named
    ``subagents``. The mark is taken from each path rather than from discovery, so
    the transcripts follow whatever ``claude_files`` returns.
    """
    return [
        TranscriptFile(path, SUBAGENT_DIRECTORY in path.parts[:-1])
        for path in claude_files()
    ]


def iter_claude_records(report):
    """Yield ``(transcript, record)`` for each assistant or user line of every file.

    Torn lines and unreadable files are skipped and counted in ``report``.
    """
    for transcript in claude_transcripts():
        for record in iter_records([transcript.path], report, needles=_CLAUDE_NEEDLES):
            yield transcript, record


def codex_files():
    return list(CODEX_ROOT.rglob("rollout-*.jsonl")) if CODEX_ROOT.exists() else []


def attribute(cwd, roots=None):
    """Default derivation (no mapper). Returns (person, project, subdir)."""
    if not cwd:
        return ("(no-cwd)", "(no-cwd)", "")
    best = None
    for r in roots if roots is not None else ROOTS:
        if (cwd == r or cwd.startswith(r + "/")) and (
            best is None or len(r) > len(best)
        ):
            best = r
    if best is None:
        return ("(unrooted)", cwd, "")
    rem = cwd[len(best) :].lstrip("/")
    if rem == "":
        return ("(unrooted)", cwd, "")
    segs = rem.split("/")
    if len(segs) == 1:
        return (segs[0], "(person-root)", "")
    return (segs[0], segs[1], "/".join(segs[2:]))


def lead_tag(text):
    m = _LEAD_TAG.match(text)
    return m.group(1).lower() if m else None


def _display_path(fp):
    try:
        return str(fp.relative_to(CLAUDE_ROOT))
    except ValueError:
        return str(fp)


# ---------------------------------------------------------------- Claude pass
def _crossing_reason(leaves, places):
    """Say what the logs show of a message recorded in several projects, if anything.

    Claude Code stamps each record with the session's folder at that moment. When a
    session is carried on in a new one, its records are copied there under their old
    uuids, and the copies can name the new session's folder.
    """
    by_file = collections.defaultdict(set)
    by_record = collections.defaultdict(set)
    for cwd, path, uid in places:
        leaf = attribute(cwd)[:2]
        by_file[path].add(leaf)
        by_record[uid].add(leaf)
    if leaves in by_file.values():
        return "the session changed folder during the message"
    by_record.pop(None, None)
    if leaves in by_record.values():
        return "a copy of the record names another folder"
    return None


class _ClaudeAudit:
    """Running node 1, 3 and 5 state for one pass over the Claude transcripts."""

    def __init__(self):
        # node1/5: per message.id -> max out, occurrences (main/sub), and the cwd,
        # file and uuid of every record
        self.out_max = collections.defaultdict(int)
        self.in_main = collections.defaultdict(bool)
        self.in_sub = collections.defaultdict(bool)
        self.places = collections.defaultdict(list)
        # node3
        self.blocks = 0
        self.words = 0
        self.pasted_words = 0
        self.pasted_blocks = 0
        self.seen_uuid = set()
        self.wrap_hist = collections.Counter()
        self.record_drop_hist = collections.Counter()
        # Largest retained original-word blocks: pastes made before the paste wrapper
        # existed are indistinguishable from typing, so these are the hand-check list.
        self.largest = []

    def add_assistant(self, usage, path, uid):
        mid, out = usage.message_id, usage.output_tokens
        if usage.is_main:
            self.in_main[mid] = True
        else:
            self.in_sub[mid] = True
        self.places[mid].append((usage.cwd, path, uid))
        self.out_max[mid] = max(self.out_max[mid], out)

    def add_user(self, record, path):
        uid = record.get("uuid")
        if uid in self.seen_uuid:
            return
        self.seen_uuid.add(uid)
        dropped = claude_user_excluded(record)
        if dropped:
            self.record_drop_hist[dropped] += 1
            return
        for text in text_blocks(record):
            self._add_text(text, path, uid)

    def _add_text(self, tx, path, uid):
        if not tx or not tx.strip():
            return
        marker = claude_machine_marker(tx)
        if marker:
            self.wrap_hist[marker] += 1
            return
        original, pasted = split_pasted(tx)
        self.blocks += 1
        own = len(original.split())
        self.words += own
        if pasted.strip():
            self.pasted_blocks += 1
            self.pasted_words += len(pasted.split())
        if own:
            self.largest.append(
                (own, " ".join(original.split()[:8]), _display_path(path), uid)
            )
            if len(self.largest) > LARGEST_KEEP * 4:
                self.largest.sort(reverse=True)
                del self.largest[LARGEST_KEEP:]

    def _cross_attribution(self):
        """node 5: count the ids recorded in two projects, and say why each one is."""
        people = projects = 0
        reasons = collections.Counter()
        unexplained = []
        for mid, places in self.places.items():
            leaves = {attribute(cwd)[:2] for cwd in {cwd for cwd, _, _ in places}}
            if len(leaves) == 1:
                continue
            projects += 1
            people += len({person for person, _ in leaves}) > 1
            reason = _crossing_reason(leaves, places)
            if reason is None:
                unexplained.append(mid)
            else:
                reasons[reason] += 1
        return {
            "cross_person": people,
            "cross_person_project": projects,
            "crossing_reasons": dict(reasons),
            "unexplained_crossings": unexplained,
        }

    def _largest_rows(self):
        return [
            {"words": n, "lead": lead, "file": file, "uuid": uid}
            for n, lead, file, uid in sorted(self.largest, reverse=True)[:LARGEST_KEEP]
        ]

    def result(self):
        out_max, in_main, in_sub = self.out_max, self.in_main, self.in_sub
        ids = set(out_max)
        main_tok = sum(out_max[i] for i in ids if in_main[i])
        sub_tok = sum(out_max[i] for i in ids if in_main[i] is False and in_sub[i])
        cross_part = sum(1 for i in ids if in_main[i] and in_sub[i])
        return {
            "distinct_ids": len(ids),
            "main_tok": main_tok,
            "sub_tok": sub_tok,
            "share": pct(sub_tok, main_tok + sub_tok),
            "cross_partition": cross_part,
            "node3_blocks": self.blocks,
            "node3_words": self.words,
            "node3_pasted_blocks": self.pasted_blocks,
            "node3_pasted_words": self.pasted_words,
            "node3_largest": self._largest_rows(),
            "wrap_hist": dict(self.wrap_hist),
            "record_drop_hist": dict(self.record_drop_hist),
            **self._cross_attribution(),
        }


def claude_pass(report=None):
    """One pass: node 1 (tokens/origin), node 5 (cwd/id), node 3 (human words).

    Lines and files that could not be read are counted in ``report`` when given.
    """
    audit = _ClaudeAudit()
    records = iter_claude_records(ReadReport() if report is None else report)
    for transcript, record in records:
        kind = record.data.get("type")
        if kind == "assistant":
            usage = usage_record(record, transcript)
            if usage is not None:
                audit.add_assistant(usage, transcript.path, record.data.get("uuid"))
        elif kind == "user" and not transcript.is_subagent:
            audit.add_user(record.data, transcript.path)
    return audit.result()


# ----------------------------------------------------------------- Codex pass
type CounterStart = Literal["next", "zero", "earlier", "unexplained"]

# How the report names the start of a stretch: for a thread's first response, then for
# every later one that does not simply go on from the reading before it.
FIRST_START = {
    "zero": "opened at zero",
    "next": "opened at the parent's count",
    "earlier": "opened at the parent's count",
}
LATER_START = {
    "zero": "restarted from zero",
    "earlier": "went back to an earlier count",
}
# A copied log is written as its file is opened, before any model has answered. Seen on
# 2026-12-24: copies at most 0.33 seconds after opening, first answers at least 1.6.
COPY_SPAN = timedelta(seconds=1)


class Counts(NamedTuple):
    """One token_count event: a thread's counter just after a response has ended.

    ``output`` and ``total`` are running sums of the output and of every token;
    ``response`` is the output of the response that has just ended.
    """

    output: int
    response: int
    total: int


class Reading(NamedTuple):
    """The counts at one line of a rollout file."""

    line: int
    when: datetime | None
    counts: Counts


class UserText(NamedTuple):
    """The text of a user message at one line of a rollout file."""

    line: int
    when: datetime | None
    text: str


class Response(NamedTuple):
    """Output that a thread produced itself, and where its counter stood before it."""

    when: datetime | None
    output: int
    start: CounterStart


class CodexRollout(TypedDict):
    """What one rollout file records about its thread, before anything is counted.

    ``kind`` is ``sub`` for a subagent. A resumed thread can have several files, all
    with its ``id``.
    """

    id: str
    parent: str | None
    kind: Literal["main", "sub"]
    cwd: str | None
    opened: datetime | None
    readings: list[Reading]
    user_texts: list[UserText]
    file: str


class CountedRollout(CodexRollout):
    """A rollout with what its own thread did in it.

    The first ``copied`` readings repeat the parent's log. ``responses`` and
    ``user_texts`` leave out that copy.
    """

    copied: int
    responses: list[Response]


def _codex_records(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield each readable line's number and record; none if the file will not open."""
    try:
        fh = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return
    with fh:
        for seq, line in enumerate(fh):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            yield seq, record


def _counts(payload) -> Counts | None:
    """Return the counts that a token_count event carries, if it has any."""
    match payload:
        case {
            "type": "token_count",
            "info": {
                "total_token_usage": {
                    "output_tokens": int(output),
                    "total_tokens": int(total),
                },
                "last_token_usage": {"output_tokens": int(response)},
            },
        }:
            return Counts(output, response, total)
    return None


def _codex_user_text(payload) -> str:
    """Return the text of a user message, or an empty string for any other item."""
    if payload.get("type") != "message" or payload.get("role") != "user":
        return ""
    return "\n".join(
        item["text"]
        for item in payload.get("content") or []
        if isinstance(item, dict) and item.get("text")
    )


def read_codex_rollout(path: Path) -> CodexRollout | None:
    """Read one rollout file, or return None if it never names its thread."""
    session: dict[str, Any] = {}
    opened = None
    readings: list[Reading] = []
    user_texts: list[UserText] = []
    for seq, record in _codex_records(path):
        payload = record.get("payload") or {}
        when = parse_timestamp(record.get("timestamp"))
        match record.get("type"):
            case "session_meta" if session.get("id") is None:
                session, opened = payload, when
            case "response_item":
                text = _codex_user_text(payload)
                if text:
                    user_texts.append(UserText(seq, when, text))
            case "event_msg":
                counts = _counts(payload)
                if counts is not None:
                    readings.append(Reading(seq, when, counts))
    if not session.get("id"):
        return None
    return {
        "id": session["id"],
        "parent": session.get("parent_thread_id") or session.get("forked_from_id"),
        "kind": "sub" if isinstance(session.get("source"), dict) else "main",
        "cwd": session.get("cwd"),
        "opened": opened,
        "readings": readings,
        "user_texts": user_texts,
        "file": str(path),
    }


class _ThreadCounter:
    """Where one thread's running output has stood, reading by reading."""

    def __init__(self, parent_outputs: Iterable[int]) -> None:
        self.held = {0, *parent_outputs}
        self.taken: set[Counts] = set()
        self.last: Counts | None = None

    def advance(self, reading: Reading) -> Response:
        """Take the next reading, and return the output that it adds.

        ``output - response`` is where the counter stood when the response began. The
        growth is measured from there if the thread or its parent has held that count.
        If neither has, readings may be missing, and the growth is measured from the
        reading before if that is lower. A reading that the thread has already taken is
        a repeat: Codex writes one before the next response, also of an older count that
        the thread goes back to.
        """
        counts, last = reading.counts, self.last
        self.last = counts
        if counts in self.taken:
            return Response(reading.when, 0, "next" if counts == last else "earlier")
        began = counts.output - counts.response
        base = began
        if last is not None and began not in self.held:
            base = min(began, last.output)
        start = self._start(began, last)
        self.taken.add(counts)
        self.held.add(counts.output)
        return Response(reading.when, counts.output - base, start)

    def _start(self, began: int, last: Counts | None) -> CounterStart:
        if last is not None and began == last.output:
            return "next"
        if began == 0:
            return "zero"
        return "earlier" if began in self.held else "unexplained"


def _copied_readings(rollout: CodexRollout, parent_files: list[CodexRollout]) -> int:
    """Count the leading readings that repeat what the parent's log held at the time.

    They are matched in the parent's order, each to a reading of its own. A thread that
    types a prompt after the copy can repeat the last copied reading, and that repeat
    has no partner in the parent's log.
    """
    opened = rollout["opened"]
    held = (
        reading.counts
        for parent in parent_files
        for reading in parent["readings"]
        if opened is None or reading.when is None or reading.when <= opened
    )
    # Looking for a reading in the iterator uses it up as far as the match.
    return sum(
        1 for _ in takewhile(lambda each: each.counts in held, rollout["readings"])
    )


def count_codex_thread(
    files: list[CodexRollout], parent_files: list[CodexRollout]
) -> list[CountedRollout]:
    """Work out what one thread itself did in each of its files.

    ``files`` are in the order they were opened and make one series. A file may open
    with a copy of the parent's log. The copy moves the counter on, but its output and
    words are the parent's.
    """
    counter = _ThreadCounter(
        reading.counts.output
        for rollout in parent_files
        for reading in rollout["readings"]
    )
    counted: list[CountedRollout] = []
    for rollout in files:
        readings = rollout["readings"]
        copied = _copied_readings(rollout, parent_files)
        copy_end = readings[copied - 1].line if copied else -1
        responses = [counter.advance(reading) for reading in readings]
        counted.append(
            {
                **rollout,
                "copied": copied,
                "responses": responses[copied:],
                "user_texts": [
                    text for text in rollout["user_texts"] if text.line > copy_end
                ],
            }
        )
    return counted


def codex_rollouts() -> list[CountedRollout]:
    """Return every rollout file, with what its own thread did in it."""
    rollouts = [
        rollout
        for path in codex_files()
        if (rollout := read_codex_rollout(path)) is not None
    ]
    undated = datetime.min.replace(tzinfo=UTC)
    rollouts.sort(key=lambda rollout: (rollout["opened"] or undated, rollout["file"]))
    threads: dict[str | None, list[CodexRollout]] = collections.defaultdict(list)
    for rollout in rollouts:
        threads[rollout["id"]].append(rollout)
    return [
        counted
        for files in threads.values()
        for counted in count_codex_thread(files, threads.get(files[0]["parent"], []))
    ]


def _codex_human_words(mains: list[CountedRollout]) -> dict[str, Any]:
    """node 4: count the turns and words a human typed, and name what was left out."""
    n_turns = 0
    n_words = 0
    excl_hist = collections.Counter()
    for rollout in mains:
        for item in rollout["user_texts"]:
            marker = codex_machine_marker(item.text)
            if marker:
                excl_hist[marker] += 1
                continue
            n_turns += 1
            n_words += len(item.text.split())
    return {
        "node4_turns": n_turns,
        "node4_words": n_words,
        "node4_excl": dict(excl_hist),
    }


def _counter_starts(rollouts: list[CountedRollout]) -> dict[str, Any]:
    """node 2: say how each stretch of a thread's counter began."""
    responses = collections.defaultdict(list)
    for rollout in rollouts:
        responses[rollout["id"]].extend(rollout["responses"])
    starts = collections.Counter()
    unexplained = []
    for thread, series in responses.items():
        for place, response in enumerate(series):
            name = (LATER_START if place else FIRST_START).get(response.start)
            if name is not None:
                starts[name] += 1
        if any(response.start == "unexplained" for response in series):
            unexplained.append(thread)
    return {"counter_starts": dict(starts), "unexplained_starts": unexplained}


def _copy_is_doubtful(rollout: CountedRollout) -> bool:
    """Say whether the clock and the parent's log disagree on what a file copied."""
    opened = rollout["opened"]
    if rollout["parent"] is None or opened is None:
        return False
    at_opening = takewhile(
        lambda reading: reading.when is not None and reading.when - opened < COPY_SPAN,
        rollout["readings"],
    )
    return sum(1 for _ in at_opening) != rollout["copied"]


def codex_pass():
    """node 2 (tokens) + node 4 (human words), over every rollout file."""
    rollouts = codex_rollouts()
    mains = [rollout for rollout in rollouts if rollout["kind"] == "main"]
    subs = [rollout for rollout in rollouts if rollout["kind"] == "sub"]
    main_tok, sub_tok = (
        sum(response.output for rollout in kind for response in rollout["responses"])
        for kind in (mains, subs)
    )
    files = collections.Counter(rollout["id"] for rollout in rollouts)
    return {
        "files": len(rollouts),
        "n_main": len({rollout["id"] for rollout in mains}),
        "n_sub": len({rollout["id"] for rollout in subs}),
        "resumed_threads": sum(1 for count in files.values() if count > 1),
        "main_tok": main_tok,
        "sub_tok": sub_tok,
        "share": pct(sub_tok, main_tok + sub_tok),
        **_counter_starts(rollouts),
        "doubtful_copies": [
            rollout["id"] for rollout in rollouts if _copy_is_doubtful(rollout)
        ],
        **_codex_human_words(mains),
    }


# --------------------------------------------------------------------- report
def checks(claude, codex):
    """Return what must hold of any corpus, however it grows.

    Each check holds when the logs account for every id, and so no id is listed.
    """
    return {
        "every counter start explained": not codex["unexplained_starts"],
        "copies agree with the clock": not codex["doubtful_copies"],
        "every crossing id explained": not claude["unexplained_crossings"],
    }


def inv(held, name, detail):
    return f"  [{'PASS' if held[name] else '**FAIL**'}] {name:<34} {detail}"


def base(name, computed, prior):
    delta = ""
    if isinstance(prior, (int, float)) and isinstance(computed, (int, float)):
        d = computed - prior
        delta = f"  (snapshot {prior}, Δ{'+' if d >= 0 else ''}{round(d, 2)})"
    return f"  [base] {name:<34} {computed}{delta}"


def main():
    want_json = "--json" in sys.argv
    sys.stderr.write("scanning Claude logs (one pass)...\n")
    report = ReadReport()
    c = claude_pass(report)
    sys.stderr.write(summarise("Claude", report))
    sys.stderr.write("scanning Codex logs (one pass)...\n")
    x = codex_pass()
    held = checks(c, x)

    if want_json:
        print(
            json.dumps(
                {
                    "claude": c,
                    "codex": x,
                    "checks": held,
                    "baseline": BASELINE,
                    "prior_node4_unreconciled": PRIOR_NODE4_UNRECONCILED,
                },
                indent=2,
            )
        )
        return

    print("=" * 78)
    print("AUDIT VERIFY — headline numbers re-derived from the live logs")
    print(
        "[PASS/FAIL] = structural invariant (must hold).  "
        "[base] = point-in-time (drifts up)."
    )
    print("=" * 78)

    print("\nNODE 1 — Claude output tokens (origin-based dedup)")
    print(base("subagent share %", round(c["share"], 1), BASELINE["node1_share_pct"]))
    print(
        f"        main={c['main_tok']:,}  sub={c['sub_tok']:,}  "
        f"ids={c['distinct_ids']:,}  cross-partition={c['cross_partition']}"
    )

    print("\nNODE 2 — Codex output tokens (one series per thread, copies left out)")
    print(
        inv(
            held,
            "every counter start explained",
            f"{x['counter_starts']}; unexplained={x['unexplained_starts']}",
        )
    )
    print(
        inv(
            held,
            "copies agree with the clock",
            f"in doubt={x['doubtful_copies']}",
        )
    )
    print(
        f"        main={x['main_tok']:,}  sub={x['sub_tok']:,}  "
        f"subagent share={x['share']:.1f}%"
    )
    print(
        f"        {x['n_main']} root and {x['n_sub']} subagent threads in "
        f"{x['files']} files; {x['resumed_threads']} resumed in a further file"
    )

    print("\nNODE 3 — Claude human words")
    print(base("human blocks", c["node3_blocks"], BASELINE["node3_human_blocks"]))
    print(
        f"        original words={c['node3_words']:,}   pasted words="
        f"{c['node3_pasted_words']:,} in {c['node3_pasted_blocks']:,} blocks"
    )
    print(f"        machine blocks dropped: {c['wrap_hist']}")
    print(f"        injected records dropped: {c['record_drop_hist']}")
    print(
        "        largest retained original blocks (hand-check: pastes older than the"
        " paste wrapper look like typing):"
    )
    for row in c["node3_largest"]:
        print(f"          {row['words']:>7,}  {row['lead'][:48]!r:52} {row['file']}")

    print(
        "\nNODE 4 — Codex human words "
        "(re-derived; exclusion set from signature inspection)"
    )
    print(base("human turns", x["node4_turns"], BASELINE["node4_turns"]))
    print(base("human words", x["node4_words"], BASELINE["node4_words"]))
    print(f"        machine excluded: {x['node4_excl']}")
    print(
        "        KEPT as human (audit these): markdown-heading prompts (# Claude ...),"
    )
    print(
        "        pasted agent output (●…) and terminal pastes "
        "— owner's explicit choice."
    )
    print("        (prior session's unreproduced 1,294/103,413 now superseded.)")

    print("\nNODE 5 — attribution reconciliation")
    print(
        inv(
            held,
            "every crossing id explained",
            f"{c['crossing_reasons']}; unexplained={c['unexplained_crossings']}",
        )
    )
    print(
        f"        {c['cross_person']} of {c['distinct_ids']:,} ids are recorded under "
        f"two people and {c['cross_person_project']} under two projects; each is "
        "counted once,\n        in the folder of its largest record"
    )

    print("\n" + "=" * 78)
    print("Re-running this only re-checks OUR arithmetic and encodes OUR assumptions.")
    print(
        "To audit the METHOD, attack the assumptions in docs/AUDIT-BRIEF.md with your"
    )
    print("own probes — that is how node 2 (and now node 4) were caught.")


if __name__ == "__main__":
    main()

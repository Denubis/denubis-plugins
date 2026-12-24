#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["denubis-agent-logs"]
#
# [tool.uv.sources]
# denubis-agent-logs = { path = "agent_logs", editable = true }
#
# [tool.ty.environment]
# python-version = "3.14"
# root = ["."]  # resolve the sibling modules, as uv run does
# ///
"""Token/word estimator — per project, rolled up from the directory (via the
.token-estimator mapper), optionally broken down by month.

Reuses the audited methodology in verify.py as the single source of truth
(origin dedup, machine-tag allow-lists, replay-aware Codex counters) and the mapper in
mapper.py for directory rollup. Claude transcripts are read and deduplicated through
this plugin's `denubis-agent-logs` library (`scripts/agent_logs`), which the inline
metadata above installs. People-roots come from ~/.token-estimator (else the
target/local directory) — see verify.load_roots.

Usage (run with `uv run --script estimate.py ...`):
  estimate.py --dir .                 # project of a directory (cwd)
  estimate.py --dir <path> --month    # ... broken down by month
  estimate.py --dir <path> --start <ISO> --end <ISO>
  estimate.py --person Jodie          # every project for a person
  estimate.py --person Jodie --month  # ... with month rows
  estimate.py --all                   # every person/project (rollup)
  estimate.py --dir <path> --csv out.csv
"""

from __future__ import annotations

import argparse
import collections
import csv
import sys
from datetime import UTC
from pathlib import Path

from denubis_agent_logs.claude import deduplicate, text_blocks, usage_record
from denubis_agent_logs.records import ReadReport, summarise

sys.path.insert(0, str(Path(__file__).parent))
import mapper as M
import verify as V


def make_attr(roots):
    """Build mapper-aware attribution bound to a specific roots list."""
    aliases = M.load(roots)
    return lambda cwd: M.attribute(cwd, aliases, lambda c: V.attribute(c, roots))


# leaf key = (source, person, project, month)
#   -> [main_tok, sub_tok, human_words, pasted_words]
# human_words are the human's own authorship; pasted_words are text the human
# submitted but did not write (paste wrapper bodies, forwarded side-agent notes).
SLOTS = 4


def _blank():
    return [0] * SLOTS


def _add(total, values):
    """Add one row of the four counts to another in place."""
    for i in range(SLOTS):
        total[i] += values[i]


def _remember_claude_user(human_by_uuid, record):
    uid = record.get("uuid")
    when = V.parse_timestamp(record.get("timestamp"))
    previous = human_by_uuid.get(uid)
    if previous is None or (
        when is not None and (previous[0] is None or when < previous[0])
    ):
        human_by_uuid[uid] = (
            when,
            record.get("cwd"),
            text_blocks(record),
        )


def _human_words(blocks):
    """Return the (own, pasted) words in one human turn's text blocks."""
    own = pasted_words = 0
    for text in blocks:
        if text and text.strip() and not V.claude_machine_marker(text):
            original, pasted = V.split_pasted(text)
            own += len(original.split())
            pasted_words += len(pasted.split())
    return own, pasted_words


def _add_claude_human_words(leaves, attr, human_by_uuid, start, end):
    for when, cwd, blocks in human_by_uuid.values():
        if not _within(when, start, end):
            continue
        person, project, _ = attr(cwd)
        month = "(window)" if start is not None else _month(when)
        words, pasted_words = _human_words(blocks)
        if words or pasted_words:
            _add(
                leaves[("claude", person, project, month)],
                [0, 0, words, pasted_words],
            )


def _claude_usage(human_by_uuid, report):
    """Yield the usage of every countable assistant record in the Claude transcripts.

    The same single pass remembers each retained main-thread human turn in
    ``human_by_uuid``, so the map is complete once the generator is exhausted.
    """
    for transcript, record in V.iter_claude_records(report):
        kind = record.data.get("type")
        if kind == "assistant":
            usage = usage_record(record, transcript)
            if usage is not None:
                yield usage
        elif (
            kind == "user"
            and not transcript.is_subagent
            and not V.claude_user_excluded(record.data)
        ):
            _remember_claude_user(human_by_uuid, record.data)


def collect_claude(leaves, attr, *, start=None, end=None, report=None):
    """Add Claude output tokens and human words to ``leaves``.

    Output is counted once per message under the audited rule that
    ``denubis_agent_logs.claude.deduplicate`` implements: the maximum output per
    message id, main when any record of it is main, at the origin of the counted
    partition, attributed to the working directory of the record holding that maximum.
    A window and a month both take the message at its origin, and a human turn at its
    earliest timestamp. Lines and files that could not be read are counted in
    ``report``.
    """
    human_by_uuid = {}
    usage = _claude_usage(human_by_uuid, ReadReport() if report is None else report)
    messages = deduplicate(usage)
    _add_claude_human_words(leaves, attr, human_by_uuid, start, end)
    for message in messages:
        if not _within(message.origin, start, end):
            continue
        peak = message.peak
        person, project, _ = attr(peak.cwd)
        month = "(window)" if start is not None else _month(message.origin)
        leaves[("claude", person, project, month)][0 if message.is_main else 1] += (
            peak.output_tokens
        )


def _within(when, start, end):
    """Return whether ``when`` falls in ``[start, end)``; all time if start is None."""
    return start is None or (when is not None and start <= when < end)


def _month(when):
    """Return the calendar month of ``when`` in UTC."""
    return when.astimezone(UTC).strftime("%Y-%m") if when is not None else "(no-date)"


def collect_codex(leaves, attr, *, start=None, end=None):
    """Add Codex output tokens and human words to ``leaves``.

    Each response and each typed turn counts at its own time, in the working directory
    of the file that records it. A month is therefore what an exact window of that
    calendar month in UTC holds.
    """
    for rollout in V.codex_rollouts():
        person, project, _ = attr(rollout["cwd"])
        slot = 1 if rollout["kind"] == "sub" else 0
        counted = [(each.when, slot, each.output) for each in rollout["responses"]]
        if rollout["kind"] == "main":
            counted += [
                (each.when, 2, len(each.text.split()))
                for each in rollout["user_texts"]
                if not V.codex_machine_marker(each.text)
            ]
        for when, column, amount in counted:
            if amount and _within(when, start, end):
                month = "(window)" if start is not None else _month(when)
                leaves[("codex", person, project, month)][column] += amount


def rollup(leaves, keep_month=False):
    """Collapse leaves to (person, project[, month]) totals."""
    agg = collections.defaultdict(_blank)
    for (_src, person, project, month), v in leaves.items():
        k = (person, project) + ((month,) if keep_month else ())
        _add(agg[k], v)
    return agg


def fmt(n):
    return f"{n:,}"


def share(m, s):
    return (s / (m + s) * 100) if (m + s) else 0


def print_project(leaves, person, project, by_month):
    rows = rollup(leaves, keep_month=True)
    months = sorted(m for (pe, pr, m) in rows if pe == person and pr == project)
    tot = _blank()
    width = 82
    print(
        f"\n{'=' * width}\n{person} / {project}"
        f"{'  (by month)' if by_month else ''}\n{'=' * width}"
    )
    print(
        f"{'month':<12}{'main_tok':>14}{'sub_tok':>12}{'sub%':>6}"
        f"{'own_words':>12}{'pasted':>10}"
    )
    print("-" * width)
    for m in months:
        v = rows[(person, project, m)]
        _add(tot, v)
        if by_month:
            print(
                f"{m:<12}{fmt(v[0]):>14}{fmt(v[1]):>12}"
                f"{share(v[0], v[1]):>5.0f}%{fmt(v[2]):>12}{fmt(v[3]):>10}"
            )
    print("-" * width)
    print(
        f"{'TOTAL':<12}{fmt(tot[0]):>14}{fmt(tot[1]):>12}"
        f"{share(tot[0], tot[1]):>5.0f}%{fmt(tot[2]):>12}{fmt(tot[3]):>10}"
    )
    print(
        f"\n  output tokens: {fmt(tot[0] + tot[1])} "
        f"({share(tot[0], tot[1]):.0f}% subagent)   "
        f"human words: {fmt(tot[2])} own + {fmt(tot[3])} pasted"
    )


def _person_cells(v):
    return (
        f"{fmt(v[0]):>13}{fmt(v[1]):>11}"
        f"{share(v[0], v[1]):>5.0f}%{fmt(v[2]):>11}{fmt(v[3]):>9}"
    )


def print_person(leaves, person, by_month):
    projects = {pr: v for (pe, pr), v in rollup(leaves).items() if pe == person}
    months = sorted(
        (project, month, v)
        for (pe, project, month), v in rollup(leaves, keep_month=True).items()
        if pe == person
    )
    gt = _blank()
    print(f"\n{'=' * 72}\n{person} — all projects\n{'=' * 72}")
    print(
        f"{'project':<40}{'main_tok':>13}{'sub_tok':>11}{'sub%':>6}"
        f"{'own_words':>11}{'pasted':>9}"
    )
    for project, total in sorted(projects.items()):
        _add(gt, total)
        print(f"\n{project:<40}{_person_cells(total)}")
        if not by_month:
            continue
        for pr, month, v in months:
            if pr == project:
                print(f"   {month:<37}{_person_cells(v)}")
    print(f"\n{'=' * 72}")
    print(
        f"{person} TOTAL: {fmt(gt[0] + gt[1])} output tokens "
        f"({share(gt[0], gt[1]):.0f}% subagent), "
        f"{fmt(gt[2])} own human words + {fmt(gt[3])} pasted"
    )


def write_csv(leaves, path):
    with Path(path).open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "source",
                "person",
                "project",
                "month",
                "main_tok",
                "sub_tok",
                "human_words",
                "pasted_words",
            ]
        )
        for (src, person, project, month), v in sorted(leaves.items()):
            w.writerow([src, person, project, month, *v[:SLOTS]])
    print(f"[csv] wrote {path}", file=sys.stderr)


def _window_timestamp(value):
    # The shared parser returns None both for text that is not ISO 8601 and for a
    # timestamp without an offset, which names no single instant.
    parsed = V.parse_timestamp(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(
            "must be an ISO 8601 timestamp with a UTC offset or Z"
        )
    return parsed


def parse_args(argv=None):
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument(
        "--dir", help="estimate the project this directory rolls up to (default: cwd)"
    )
    g.add_argument("--person")
    g.add_argument("--all", action="store_true")
    ap.add_argument("--month", action="store_true", help="break down by month")
    ap.add_argument(
        "--start",
        type=_window_timestamp,
        help="inclusive ISO 8601 window start (requires --end)",
    )
    ap.add_argument(
        "--end",
        type=_window_timestamp,
        help="exclusive ISO 8601 window end (requires --start)",
    )
    ap.add_argument("--csv", dest="csv_out")
    args = ap.parse_args(argv)
    if (args.start is None) != (args.end is None):
        ap.error("--start and --end must be provided together")
    if args.start is not None and args.start >= args.end:
        ap.error("--start must be earlier than --end")
    if args.start is not None and args.month:
        ap.error("--month cannot be combined with an exact window")
    return args


def main(argv=None):
    args = parse_args(argv)

    # Roots: ~/.token-estimator if present, else the target/local directory. In --dir
    # mode the directory itself seeds the fallback root, so a config-less run still
    # attributes that tree correctly.
    target = args.dir if args.dir else (None if (args.person or args.all) else ".")
    roots = V.load_roots(target)
    attr = make_attr(roots)
    sys.stderr.write(f"roots: {roots}\n")
    if args.start is not None:
        sys.stderr.write(
            f"window: [{args.start.isoformat()}, {args.end.isoformat()})\n"
        )

    leaves = collections.defaultdict(_blank)
    sys.stderr.write("scanning Claude logs...\n")
    report = ReadReport()
    collect_claude(leaves, attr, start=args.start, end=args.end, report=report)
    sys.stderr.write(summarise("Claude", report))
    sys.stderr.write("scanning Codex logs...\n")
    collect_codex(leaves, attr, start=args.start, end=args.end)

    if args.csv_out:
        write_csv(leaves, args.csv_out)

    if args.person:
        print_person(leaves, args.person, args.month)
    elif args.all:
        agg = rollup(leaves)
        for person, project in sorted(agg):
            m, s, w, p = agg[(person, project)]
            print(
                f"{person:<16}{project:<36}{fmt(m + s):>14} tok  "
                f"{fmt(w):>10} own words  {fmt(p):>9} pasted"
            )
    else:
        d = str(Path(args.dir or ".").resolve())
        person, project, _ = attr(d)
        print(f"(resolved {d}\n      -> {person} / {project})")
        print_project(leaves, person, project, args.month)


if __name__ == "__main__":
    main()

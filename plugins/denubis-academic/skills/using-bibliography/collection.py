#!/usr/bin/env python3
"""List, create, rename, trash, or restore a Zotero collection.

Read-only listing (trashed rows marked):
    uv run collection.py --list "<collection name or key>" [--library "<library>"]

Writes, each a preview until `--apply` is added with the flag the preview
printed (design 2026-10-12, ADR 0029; Zotero 10 only; never `DELETE`):
    uv run collection.py --create NAME [--parent <name or key>]
        --apply --expect-library ID [--expect-parent KEY]        (create class)
    uv run collection.py --rename KEY NAME   --apply --expect-version N  (modify)
    uv run collection.py --trash KEY         --apply --expect-version N  (modify)
    uv run collection.py --restore KEY [--descendants K1,K2,...]
                                             --apply --expect-version N  (modify)

The listing is Zotero's own stock local API (`/collections/<key>/items`,
`includeTrashed=1`, paginated to the end), so what it prints is what Zotero
holds, trash included. Names are resolved through zotero-api-plus
`/api/plus/libraries`, the same resolver `copy_item.py`, `fetch.py` and
`update_item.py --list` use: an ambiguous name is an error listing the
candidate keys and their parents, and a bare eight-character key is accepted
as given. `--library` defaults to My Library.

Trash semantics: Zotero trashes a collection's descendants with it, but
restores non-recursively, and its collection listings exclude the trash
(server_localAPI.js:993-995, collection.js:776, read 2026-10-12). So `--trash`
lists the descendants while they are still live, verifies each by direct key
read afterwards, and prints the exact `--restore KEY --descendants ...`
command; `--restore` clears `deleted` on the parent and then on each listed
descendant, shallowest first, and without `--descendants` restores the parent
only and says the descendants are unknown.
"""

# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# [tool.ty.environment]
# python-version = "3.11"
# root = ["."]  # resolve the sibling modules, as uv run does
# ///

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import write_gate
import zotero_auth
from copy_item import (
    ResolutionError,
    find_collection,
    find_library,
    get_libraries,
    library_id,
    probe_api_plus,
)
from zotero_local_api import (
    LibraryQueryError,
    StockWriteUnavailable,
    create_objects,
    get_collection_items,
    get_subcollections,
    object_version,
    read_object,
    require_stock_writes,
    summarise_collection,
    write_object,
)

_KEY_RE = re.compile(r"^[A-Z0-9]{8}$")

DESCENDANTS_UNKNOWN = (
    "descendants unknown: Zotero's collection listings exclude the trash; pass "
    "--descendants from the trash output or restore them in Zotero"
)


# --- Functional core (pure, unit-tested) ------------------------------------


def resolve_collection(library: dict, spec: str) -> str:
    """The collection key for `spec` within one zotero-api-plus library record.

    A bare eight-character key is returned as given, so a key Zotero printed
    (or an ambiguous-name error listed) can be used directly. Otherwise the
    name is matched exactly, case-insensitively; more than one match is an
    error that names every candidate key with its parent key.
    """
    spec = spec.strip()
    if _KEY_RE.match(spec):
        return spec
    try:
        _name, key = find_collection(library, spec)
    except ResolutionError as error:
        raise ResolutionError(
            str(error).replace("--to-collection-key", "the key")
        ) from None
    if key is None:
        raise ResolutionError("a collection name or key is required")
    return key


def render_rows(rows: list[dict]) -> str:
    """One line per parent item plus a total line."""
    lines = []
    for row in rows:
        cells = [
            row["key"],
            row["citekey"] or "(no citekey)",
            row["title"] or "(untitled)",
        ]
        if row["in_trash"]:
            cells.append("[in trash]")
        attachments = row["attachments"]
        names = ", ".join(
            a["filename"] + (" [in trash]" if a["in_trash"] else "")
            for a in attachments
        )
        cells.append(
            f"attachments: {len(attachments)}" + (f" ({names})" if names else "")
        )
        lines.append("  ".join(cells))
    trashed = sum(1 for row in rows if row["in_trash"])
    noun = "item" if len(rows) == 1 else "items"
    lines.append(f"{len(rows)} {noun} ({trashed} in trash)")
    return "\n".join(lines)


def collection_deleted(envelope: dict) -> bool:
    return bool((envelope.get("data") or {}).get("deleted"))


def order_by_depth(descendants: dict[str, dict], root: str) -> list[str]:
    """Descendant keys shallowest first, by walking `parentCollection` up to
    `root` through the given envelopes (a key whose chain leaves the known
    set is treated as deepest, so it is still restored, last)."""

    def depth(key: str) -> int:
        steps = 0
        current = key
        while current != root and steps <= len(descendants):
            parent = (descendants.get(current, {}).get("data") or {}).get(
                "parentCollection"
            )
            if not parent:
                return len(descendants) + 1
            current = parent
            steps += 1
        return steps

    return sorted(descendants, key=lambda k: (depth(k), k))


# --- Imperative shell -------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    verbs = parser.add_mutually_exclusive_group(required=True)
    verbs.add_argument(
        "--list",
        metavar="COLLECTION",
        help="list every item of the collection (name or key), trash marked",
    )
    verbs.add_argument("--create", metavar="NAME", help="create a collection")
    verbs.add_argument(
        "--rename", nargs=2, metavar=("KEY", "NAME"), help="rename a collection"
    )
    verbs.add_argument("--trash", metavar="KEY", help="move a collection to the trash")
    verbs.add_argument(
        "--restore", metavar="KEY", help="bring a collection back from the trash"
    )
    parser.add_argument(
        "--parent",
        metavar="COLLECTION",
        help="with --create: the parent collection (name or key); omit for top level",
    )
    parser.add_argument(
        "--descendants",
        metavar="K1,K2,...",
        help="with --restore: descendant collection keys from the trash output",
    )
    parser.add_argument(
        "--library",
        help="library holding the collection: name, numeric groupID, or 'My Library'",
    )
    write_gate.add_gate_arguments(parser, "create", "modify")
    return parser


def list_collection(spec: str, library_spec: str | None) -> int:
    probe_api_plus()
    try:
        library = find_library(get_libraries(), library_spec)
        key = resolve_collection(library, spec)
    except ResolutionError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    try:
        items = get_collection_items(library, key, include_trashed=True)
    except LibraryQueryError as error:
        print(f"Error: cannot list collection items: {error}", file=sys.stderr)
        return 1
    rows = summarise_collection(items)
    print(f"{spec} ({key}) in {library.get('name')}", flush=True)
    print(render_rows(rows), flush=True)
    return 0


def _finish(*, accepted: bool, verified: bool | None, reason: str | None = None) -> int:
    """Print the report line and return its exit code."""
    line, code = write_gate.report(accepted=accepted, verified=verified, reason=reason)
    print(line, flush=True)
    return code


def _stop_before_write(
    args: argparse.Namespace, cls: write_gate.OperationClass, current: dict
) -> int | None:
    """The exit code of a preview or a refused apply; None when the write may go."""
    if not args.apply:
        print(
            "\nPreview only (no write). To apply exactly this change:\n  "
            + write_gate.format_apply_command(sys.argv, current),
            flush=True,
        )
        return 0
    refusal = write_gate.state_refusal(
        write_gate.expected_from_args(args, cls), current
    )
    if refusal:
        print(f"  {refusal}\n  Re-run the preview and copy its apply command.")
        return _finish(accepted=False, verified=None, reason=refusal)
    return None


def _read_back(library: dict, key: str) -> dict | None:
    """The object after a write; None, with the error printed, when unreadable."""
    try:
        return read_object(library, "collections", key)
    except LibraryQueryError as error:
        print(f"Error: {error}", file=sys.stderr)
        return None


def _deleted_label(envelope: dict) -> str:
    return "true" if collection_deleted(envelope) else "false"


def create_collection(args: argparse.Namespace, library: dict) -> int:
    parent_key = resolve_collection(library, args.parent) if args.parent else None
    body = {"name": args.create, "parentCollection": parent_key or False}
    target_id = library_id(library)
    current: dict = {"parent": parent_key} if parent_key else {}
    current["library"] = target_id

    print("=== create collection ===", flush=True)
    print(f"  payload: {json.dumps(body)}", flush=True)
    print(f"  library: {library.get('name')} (libraryID {target_id})", flush=True)
    if parent_key:
        names = {c.get("key"): c.get("name") for c in library.get("collections", [])}
        print(f"  parent:  {names.get(parent_key, '?')} ({parent_key})", flush=True)
    stopped = _stop_before_write(args, "create", current)
    if stopped is not None:
        return stopped

    try:
        outcome = create_objects(library, "collections", [body])
    except LibraryQueryError as error:
        return _finish(accepted=False, verified=None, reason=str(error))
    key = _created_key(outcome)
    if key is None:
        return _finish(
            accepted=False, verified=None, reason=f"Zotero reported {outcome}"
        )
    print(f"  key: {key}", flush=True)
    problems = _created_problems(_read_back(library, key), body)
    return _finish(
        accepted=True, verified=not problems, reason="; ".join(problems) or None
    )


def _created_key(outcome: dict) -> str | None:
    successful = outcome.get("successful") or {}
    for entry in successful.values():
        if isinstance(entry, dict):
            key = entry.get("key") or (entry.get("data") or {}).get("key")
            if key:
                return key
    return None


def _created_problems(back: dict | None, body: dict) -> list[str]:
    """Where the collection read back differs from the one that was sent."""
    if back is None:
        return ["read-back failed"]
    data = back.get("data") or {}
    problems = []
    if data.get("name") != body["name"]:
        problems.append(f"name is {data.get('name')!r}")
    if (data.get("parentCollection") or False) != body["parentCollection"]:
        problems.append(f"parentCollection is {data.get('parentCollection')!r}")
    return problems


def rename_collection(args: argparse.Namespace, library: dict) -> int:
    key, name = args.rename
    envelope = read_object(library, "collections", key)
    data = envelope.get("data") or {}
    version = object_version(key, envelope)
    print("=== rename collection ===", flush=True)
    print(f"  key:     {key}", flush=True)
    print(f"  library: {library.get('name')}", flush=True)
    print(f"  name:    {data.get('name')!r}  ->  {name!r}", flush=True)
    print(f"  version: {version}", flush=True)
    stopped = _stop_before_write(args, "modify", {"version": version})
    if stopped is not None:
        return stopped
    result = write_object(library, "collections", key, {"name": name}, version)
    if result.status != "accepted":
        return _finish(accepted=False, verified=None, reason=_describe(result))
    back = _read_back(library, key)
    now = back.get("data", {}).get("name") if back else None
    return _finish(
        accepted=True,
        verified=now == name,
        reason=None if now == name else f"read-back name is {now!r}",
    )


def _describe(result) -> str:
    if result.status == "conflict" and result.current:
        cur = result.current
        return (
            f"conflict (412): Zotero now holds version {cur.get('version')}, "
            f"deleted={(cur.get('data') or {}).get('deleted', False)}, "
            f"name={(cur.get('data') or {}).get('name')!r}"
        )
    return f"{result.status}: {result.body}"


def descendant_collections(library: dict, key: str) -> list[dict]:
    """Every live descendant, depth first, through the sub-collection listing."""
    out: list[dict] = []
    for child in get_subcollections(library, key):
        out.append(child)
        out.extend(descendant_collections(library, child.get("key", "")))
    return out


def _still_live(library: dict, keys: list[str]) -> list[str]:
    """The keys that a read-back does not show in the trash."""
    live = []
    for key in keys:
        back = _read_back(library, key)
        if back is None or not collection_deleted(back):
            live.append(key)
    return live


def _restore_command(key: str, descendants: list[str], library: str | None) -> str:
    """The command that brings a trashed collection and its descendants back."""
    command = [sys.argv[0], "--restore", key]
    if descendants:
        command += ["--descendants", ",".join(descendants)]
    if library:
        command += ["--library", library]
    return "uv run " + shlex.join(command)


def trash_collection(args: argparse.Namespace, library: dict) -> int:
    key = args.trash
    envelope = read_object(library, "collections", key)
    data = envelope.get("data") or {}
    version = object_version(key, envelope)
    try:
        descendants = descendant_collections(library, key)
    except LibraryQueryError as error:
        raise LibraryQueryError(f"cannot list descendants: {error}") from error
    print("=== trash collection ===", flush=True)
    print(f"  key:     {key}", flush=True)
    print(f"  name:    {data.get('name')}", flush=True)
    print(f"  library: {library.get('name')}", flush=True)
    print(f"  items:   {(envelope.get('meta') or {}).get('numItems', '?')}", flush=True)
    print(f"  descendants: {len(descendants)} (they are trashed with it)", flush=True)
    for child in descendants:
        cdata = child.get("data") or {}
        print(
            f"    {child.get('key')}  {cdata.get('name')}  "
            f"(parent {cdata.get('parentCollection')})",
            flush=True,
        )
    print(f"  deleted: {_deleted_label(envelope)}", flush=True)
    print(f"  version: {version}", flush=True)
    if collection_deleted(envelope):
        print("\n  No change: the collection is already in the trash.", flush=True)
        return 0
    stopped = _stop_before_write(args, "modify", {"version": version})
    if stopped is not None:
        return stopped

    result = write_object(library, "collections", key, {"deleted": True}, version)
    if result.status != "accepted":
        return _finish(accepted=False, verified=None, reason=_describe(result))
    descendant_keys = [c.get("key", "") for c in descendants]
    live = _still_live(library, [key, *descendant_keys])
    print(
        "  To bring it back (Zotero restores non-recursively; the helper "
        "restores the listed descendants):\n    "
        + _restore_command(key, descendant_keys, args.library),
        flush=True,
    )
    return _finish(
        accepted=True,
        verified=not live,
        reason=f"read-back shows not in the trash: {', '.join(live)}" if live else None,
    )


def _restore_descendants(library: dict, versions: dict[str, int]) -> list[str]:
    """Clear `deleted` on each descendant; the writes Zotero did not accept."""
    problems = []
    for key, version in versions.items():
        result = write_object(library, "collections", key, {"deleted": False}, version)
        if result.status != "accepted":
            problems.append(f"{key}: {_describe(result)}")
    return problems


def _restored_problems(
    library: dict, key: str, descendants: list[str], items_before: int | None
) -> list[str]:
    """Read every restored collection back: still trashed, or membership changed."""
    problems = []
    for check_key in [key, *descendants]:
        back = _read_back(library, check_key)
        if back is None or collection_deleted(back):
            problems.append(f"{check_key} still in the trash")
        elif check_key == key:
            items_after = (back.get("meta") or {}).get("numItems")
            print(f"  items:   {items_after} (was {items_before})", flush=True)
            if items_after != items_before:
                problems.append(
                    f"item membership changed: {items_before} -> {items_after}"
                )
    return problems


def restore_collection(args: argparse.Namespace, library: dict) -> int:
    key = args.restore
    envelope = read_object(library, "collections", key)
    version = object_version(key, envelope)
    listed = [k.strip() for k in (args.descendants or "").split(",") if k.strip()]
    descendants = {dkey: read_object(library, "collections", dkey) for dkey in listed}
    # Every version is known before the first write, shallowest descendant first.
    versions = {
        dkey: object_version(dkey, descendants[dkey])
        for dkey in order_by_depth(descendants, key)
    }
    items_before = (envelope.get("meta") or {}).get("numItems")
    print("=== restore collection ===", flush=True)
    print(f"  key:     {key}", flush=True)
    print(f"  name:    {(envelope.get('data') or {}).get('name')}", flush=True)
    print(f"  library: {library.get('name')}", flush=True)
    print(f"  items:   {(envelope.get('meta') or {}).get('numItems', '?')}", flush=True)
    print(f"  deleted: {_deleted_label(envelope)}", flush=True)
    print(f"  version: {version}", flush=True)
    if versions:
        print("  descendants to restore after it, shallowest first:", flush=True)
    else:
        print(f"  {DESCENDANTS_UNKNOWN}", flush=True)
    for dkey, dversion in versions.items():
        print(
            f"    {dkey}  {(descendants[dkey].get('data') or {}).get('name')}  "
            f"deleted={_deleted_label(descendants[dkey])}  version {dversion}",
            flush=True,
        )
    if not collection_deleted(envelope) and not versions:
        print("\n  No change: the collection is not in the trash.", flush=True)
        return 0
    stopped = _stop_before_write(args, "modify", {"version": version})
    if stopped is not None:
        return stopped

    result = write_object(library, "collections", key, {"deleted": False}, version)
    if result.status != "accepted":
        return _finish(accepted=False, verified=None, reason=_describe(result))
    problems = _restore_descendants(library, versions)
    problems += _restored_problems(library, key, list(versions), items_before)
    if not versions:
        print(f"  {DESCENDANTS_UNKNOWN}", flush=True)
    return _finish(
        accepted=True, verified=not problems, reason="; ".join(problems) or None
    )


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    if args.list:
        return list_collection(args.list, args.library)

    cls = "create" if args.create else "modify"
    foreign = write_gate.foreign_expectations(args, cls)
    if foreign:
        parser.error(f"this verb does not take {' '.join(foreign)}")
    required = ["--expect-version"]
    if cls == "create":
        required = ["--expect-library"] + (["--expect-parent"] if args.parent else [])
    missing = write_gate.missing_expectations(args, required)
    if missing:
        parser.error(f"--apply requires {' '.join(missing)} from the preview")

    try:
        require_stock_writes()
    except StockWriteUnavailable as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    probe_api_plus()
    try:
        library = find_library(get_libraries(), args.library)
    except ResolutionError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    verb = next(
        handler
        for flag, handler in (
            (args.create, create_collection),
            (args.rename, rename_collection),
            (args.trash, trash_collection),
            (args.restore, restore_collection),
        )
        if flag
    )
    try:
        return verb(args, library)
    except ResolutionError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except LibraryQueryError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except zotero_auth.AuthorizationError as exc:
        # Zotero answered the authorisation request with a denial or a rate
        # limit. Retrying only re-prompts, so report it and stop.
        sys.exit(str(exc))

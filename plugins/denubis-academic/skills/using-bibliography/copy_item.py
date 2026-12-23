#!/usr/bin/env python3
"""Copy an item, with its attachments, between Zotero libraries via the
zotero-api-plus local API (POST /api/plus/copy-item).

Zotero exposes no headless cross-library copy: the capability lives only in
CollectionTree._copyItem(), which needs a UI targetTreeRow. zotero-api-plus
wraps the underlying primitives; this script is the consumer, so nobody has to
hand-roll the HTTP call.

The brittle step is the same one fetch.py exists to remove: turning a human
library name into the numeric id the endpoint needs. Note that copy-item takes a
**targetLibraryID** (a Zotero libraryID), NOT the groupID that add-item-by-id and
create-collection take. They are different number spaces, and mixing them is the
mistake this module's resolution exists to prevent.

Usage (find the source item's key — read-only):
    uv run copy_item.py --find "Game Theoretic"

Usage (resolve + preview only, NO write):
    uv run copy_item.py --key ABCD1234 --to "My Library"

Usage (perform the copy, gated behind --copy):
    uv run copy_item.py --key ABCD1234 --from "2025-MQ-Teaching-the-Unknown" \
        --to "My Library" --copy

Source selection:
  --key         the Zotero item key to copy (see --find).
  --from        source library: name, numeric groupID, or "My Library".
                Omit to let the endpoint sweep My Library then each group.

Target selection:
  --to              target library: name, numeric groupID, or "My Library".
  --to-collection   collection name within the target library. The endpoint
                    NEVER creates a collection; an unknown name is an error.
  --to-collection-key   explicit key (bypasses name resolution when ambiguous).

The copy is idempotent by design: if the target already holds a linked
counterpart it is returned rather than duplicated, and any attachment it lacks
is topped up. Re-running after a partial copy repairs it.

Endpoint contract read from ~/people/Brian/zotero-api-plus/src/addon.ts and
utils/copy-item.ts, not transcribed from documentation.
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
import sys
from dataclasses import dataclass, replace

import httpx

# Zotero 10 authenticates every local-API write in the base class each endpoint
# inherits, so every POST here goes out through zotero_auth.post, which attaches
# the credentials. Zotero 7-9 are unaffected: no server ID header means no
# credential headers, and the request is what it always was.
import zotero_auth
from zotero_connection import LOCAL_API, PLUS_API, list_libraries, read_banner
from zotero_local_api import creator_name

COPY_ITEM_ENDPOINT = f"{PLUS_API}/copy-item"

# Attachment statuses the endpoint reports, per utils/copy-item.ts. Only
# "copied" and "imported" mean bytes landed in the target.
SUCCESS_STATUSES = ("copied", "imported")


# --- Functional core (pure, unit-tested) ------------------------------------


class ResolutionError(Exception):
    """A library or collection name could not be resolved unambiguously."""


class CopyError(Exception):
    """copy-item returned an error or an unparseable response."""


@dataclass(frozen=True)
class CopyTarget:
    library_name: str
    library_id: int  # a Zotero libraryID, NOT a groupID
    collection_name: str | None
    collection_key: str | None  # None => library root


@dataclass(frozen=True)
class ItemSearch:
    """What --find found, and the libraries whose search failed.

    An empty `hits` means that no item matched only when `failed_libraries` is
    empty too.
    """

    hits: list[dict]
    failed_libraries: list[str]
    any_answered: bool


@dataclass(frozen=True)
class LookupMode:
    """Which libraries a lookup may find, and the words for its errors."""

    groups_only: bool
    id_fields: tuple[str, ...]  # the ids a number may be, tried in order
    listed_ids: tuple[str, ...]  # the ids shown beside each available library
    no_user_library: str
    unknown_number: str
    unknown_name: str
    ambiguous_name: str
    no_libraries: str


ANY_LIBRARY = LookupMode(
    groups_only=False,
    # groupID first: the two number spaces overlap, and a groupID is the number
    # the caller most often has to hand.
    id_fields=("groupID", "libraryID"),
    listed_ids=("libraryID", "groupID"),
    no_user_library="No user library ('My Library') in /libraries.",
    unknown_number="No library with groupID or libraryID {number}. "
    "Available: {available}",
    unknown_name="No library named {spec!r}. Available: {available}",
    ambiguous_name="Library name {spec!r} is ambiguous ({count} matches, "
    "libraryIDs {ids}). Pass the numeric id instead.",
    no_libraries="(no libraries)",
)
GROUPS_ONLY = LookupMode(
    groups_only=True,
    id_fields=("groupID",),
    listed_ids=("groupID",),
    no_user_library="No user library ('My Library') in the /libraries response.",
    unknown_number="No group with ID {number}. Available: {available}",
    unknown_name="No group named {spec!r}. Available groups: {available}",
    ambiguous_name="Group name {spec!r} is ambiguous ({count} matches, "
    "groupIDs {ids}). Pass the numeric groupID instead.",
    no_libraries="(no group libraries)",
)


def _listing(libraries: list[dict], mode: LookupMode) -> str:
    """The available libraries, for an error message."""
    entries = []
    for lib in libraries:
        ids = [f"{f} {lib[f]}" for f in mode.listed_ids if lib.get(f) is not None]
        entries.append(f"{lib.get('name')!r} ({', '.join(ids)})")
    return ", ".join(entries) or mode.no_libraries


def _user_library(libraries: list[dict], mode: LookupMode) -> dict:
    for lib in libraries:
        if lib.get("type") == "user":
            return lib
    raise ResolutionError(mode.no_user_library)


def _library_by_number(libraries: list[dict], number: int, mode: LookupMode) -> dict:
    for id_field in mode.id_fields:
        for lib in libraries:
            if lib.get(id_field) == number:
                return lib
    available = _listing(libraries, mode)
    raise ResolutionError(
        mode.unknown_number.format(number=number, available=available)
    )


def _library_by_name(libraries: list[dict], spec: str, mode: LookupMode) -> dict:
    wanted = spec.strip().lower()
    matches = [lib for lib in libraries if lib.get("name", "").lower() == wanted]
    if not matches:
        available = _listing(libraries, mode)
        raise ResolutionError(mode.unknown_name.format(spec=spec, available=available))
    if len(matches) > 1:
        ids = [match.get(mode.listed_ids[0]) for match in matches]
        raise ResolutionError(
            mode.ambiguous_name.format(spec=spec, count=len(matches), ids=ids)
        )
    return matches[0]


def find_library(
    libraries: list[dict], spec: str | None, mode: LookupMode = ANY_LIBRARY
) -> dict:
    """Resolve `spec` to one library dict from a /libraries response.

    None or "My Library" => the user library, in either mode. Otherwise a digit
    string is matched against the mode's ids, and anything else is an exact
    (case-insensitive) name match, among the libraries the mode allows.
    """
    if spec is None or spec.strip().lower() == "my library":
        return _user_library(libraries, mode)
    if mode.groups_only:
        libraries = [lib for lib in libraries if lib.get("type") == "group"]
    if spec.strip().isdigit():
        return _library_by_number(libraries, int(spec), mode)
    return _library_by_name(libraries, spec, mode)


def library_id(library: dict) -> int:
    """The Zotero libraryID of one record from a /libraries response."""
    value = library.get("libraryID")
    if not isinstance(value, int):
        raise ResolutionError(
            f"Library {library.get('name')!r} has no usable libraryID: {value!r}"
        )
    return value


def find_collection(lib: dict, collection: str | None) -> tuple[str | None, str | None]:
    """Resolve a collection name within one library to (name, key).

    (None, None) when none is requested. A name matching more than one
    collection is an error, because sub-collections may share a name.
    """
    if collection is None:
        return (None, None)
    target = collection.strip().lower()
    cols = lib.get("collections", [])
    matches = [c for c in cols if c.get("name", "").lower() == target]
    if not matches:
        avail = sorted(c.get("name", "") for c in cols)
        raise ResolutionError(
            f"No collection named {collection!r} in {lib.get('name')!r}. "
            f"Available: {avail}"
        )
    if len(matches) > 1:
        detail = [
            {"key": c.get("key"), "parentKey": c.get("parentKey")} for c in matches
        ]
        raise ResolutionError(
            f"Collection name {collection!r} is ambiguous in {lib.get('name')!r} "
            f"({len(matches)} matches: {detail}). Pass --to-collection-key."
        )
    c = matches[0]
    return (c.get("name"), c.get("key"))


def resolve_copy_target(
    libraries: list[dict], *, to: str | None, collection: str | None
) -> CopyTarget:
    """Resolve a human target library + collection to the numeric libraryID and
    collectionKey that copy-item needs."""
    lib = find_library(libraries, to)
    target_id = library_id(lib)
    cname, ckey = find_collection(lib, collection)
    return CopyTarget(
        library_name=lib.get("name", ""),
        library_id=target_id,
        collection_name=cname,
        collection_key=ckey,
    )


def build_copy_payload(
    *,
    key: str,
    source_library_id: int | None,
    target: CopyTarget,
) -> dict:
    """Build the copy-item request body. Optional fields are omitted rather than
    sent as null, because the endpoint distinguishes absent from invalid."""
    payload: dict = {"key": key, "targetLibraryID": target.library_id}
    if source_library_id is not None:
        payload["libraryID"] = source_library_id
    if target.collection_key is not None:
        payload["targetCollectionKey"] = target.collection_key
    return payload


def parse_copy_response(status_code: int, body: str, content_type: str) -> dict:
    """Interpret a copy-item HTTP response per the addon.ts contract.

    200 returns {ok, key, created, attachments}. Structured failures return
    JSON {ok:false, code, message}; item/library resolution failures return
    plain text (404/400) without a code. Both are surfaced verbatim.
    """
    if status_code == 200:
        try:
            return json.loads(body)
        except json.JSONDecodeError as e:
            raise CopyError(
                f"copy-item returned 200 but the body was not JSON "
                f"({content_type}): {body[:200]!r}"
            ) from e
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        raise CopyError(f"copy-item failed ({status_code}): {body.strip()}") from None
    code = parsed.get("code", "?")
    message = parsed.get("message", body.strip())
    raise CopyError(f"copy-item failed ({status_code} {code}): {message}")


def summarise_attachments(response: dict) -> dict[str, int]:
    """Count attachment results by status, preserving first-seen order."""
    counts: dict[str, int] = {}
    for att in response.get("attachments", []) or []:
        status = att.get("status", "?")
        counts[status] = counts.get(status, 0) + 1
    return counts


def copy_succeeded(response: dict) -> bool:
    """True when the parent landed AND no attachment failed.

    A copy whose parent exists but whose attachments partially failed is
    reported as a partial rather than a success, because ruling 6 makes a
    partial copy a normal outcome that a re-run tops up.
    """
    if not response.get("ok") or response.get("key") is None:
        return False
    counts = summarise_attachments(response)
    return all(s in SUCCESS_STATUSES or s == "already-present" for s in counts)


# --- Imperative shell (HTTP) ------------------------------------------------


def probe_api_plus() -> None:
    """Confirm zotero-api-plus answers at all; exit with the install hint if not.

    Shared by every helper that resolves library and collection names through
    `/api/plus/libraries` (ruling of 2026-10-12, ADR 0029), including the ones
    whose writes then go to the stock API.
    """
    read_banner(
        httpx.get,
        PLUS_API,
        name="zotero-api-plus",
        hint="Start Zotero with the zotero-api-plus plugin installed.",
        require_ok=True,
    )


def probe_copy_item() -> None:
    """Confirm the endpoint exists. An empty body yields 400 when present and
    Zotero's generic 404 when the installed build predates it.

    The probe is itself a POST, so on Zotero 10 it is credentialed like any
    other write — an unauthenticated probe would answer 428 and the 400/404
    distinction above would no longer hold. That also means the one-time
    Zotero authorisation prompt appears here, during a command that writes
    nothing, rather than partway through a copy.
    """
    probe_api_plus()
    try:
        r = zotero_auth.post(COPY_ITEM_ENDPOINT, json={}, timeout=5)
    except Exception as e:
        sys.exit(f"copy-item probe failed: {e}")
    if r.status_code == 404:
        sys.exit(
            "copy-item is not in the installed zotero-api-plus build (404).\n"
            "Build and install a version that registers /api/plus/copy-item."
        )


def get_libraries() -> list[dict]:
    return list_libraries(httpx.get, timeout=15)


def _search_library(library: dict, query: str) -> list[dict] | None:
    """One library's item envelopes for `query`; None when the request failed."""
    path = (
        "users/0"
        if library.get("type") == "user"
        else f"groups/{library.get('groupID')}"
    )
    try:
        r = httpx.get(
            f"{LOCAL_API}/{path}/items",
            params={"q": query, "qmode": "fields", "format": "json", "limit": 25},
            timeout=20,
        )
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def _hit(library: dict, data: dict) -> dict:
    """The fields --find prints for one item."""
    creators = data.get("creators") or []
    return {
        "key": data.get("key"),
        "libraryID": library.get("libraryID"),
        "library": library.get("name"),
        "itemType": data.get("itemType"),
        "creator": (creator_name(creators[0]) if creators else "") or "?",
        "date": (data.get("date") or "")[:4],
        "title": data.get("title", ""),
    }


def search_every_library(query: str) -> ItemSearch:
    """Search every library for `query` via the stock local API.

    qmode=fields searches item data fields (ADR 0001). It does not set
    noChildren, so attachments arrive beside parents and are filtered here.
    """
    hits: list[dict] = []
    failed: list[str] = []
    any_answered = False
    for library in get_libraries():
        items = _search_library(library, query)
        if items is None:
            failed.append(str(library.get("name")))
            continue
        any_answered = True
        for item in items:
            data = item.get("data", {})
            if data.get("itemType") not in ("attachment", "note", "annotation"):
                hits.append(_hit(library, data))
    return ItemSearch(hits, failed, any_answered)


def warn_failed_libraries(found: ItemSearch) -> None:
    """Name on stderr each library that could not be searched."""
    if not found.failed_libraries:
        return
    names = ", ".join(repr(name) for name in found.failed_libraries)
    if found.any_answered:
        message = (
            f"warning: could not search {names}. A paper missing from this result "
            "may be there, so its absence is not confirmed."
        )
    else:
        message = (
            f"No library could be searched ({names}), so this result is "
            "inconclusive, not a confirmed absence."
        )
    print(message, file=sys.stderr, flush=True)


def find_items(query: str) -> list[dict]:
    """The hits of search_every_library, with any failed library on stderr."""
    found = search_every_library(query)
    warn_failed_libraries(found)
    return found.hits


def copy_item(payload: dict) -> dict:
    r = zotero_auth.post(COPY_ITEM_ENDPOINT, json=payload, timeout=120)
    return parse_copy_response(r.status_code, r.text, r.headers.get("content-type", ""))


def _print_plan(payload: dict, target: CopyTarget, source_label: str) -> None:
    print("=== copy plan ===", flush=True)
    print(f"  source item: {payload['key']} (from {source_label})", flush=True)
    print(
        f"  target:      {target.library_name} (libraryID {target.library_id})",
        flush=True,
    )
    if target.collection_key:
        label = target.collection_name or "(explicit key)"
        print(f"  collection:  {label} (key {target.collection_key})", flush=True)
    else:
        print("  collection:  (library root)", flush=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--find", help="Search all libraries and print item keys.")
    parser.add_argument("--key", help="Zotero item key of the item to copy.")
    parser.add_argument(
        "--from",
        dest="source",
        help="Source library: name, groupID, or 'My Library'. Omit to sweep.",
    )
    parser.add_argument("--to", help="Target library: name, groupID, or 'My Library'.")
    parser.add_argument("--to-collection", help="Target collection name.")
    parser.add_argument("--to-collection-key", help="Explicit target collection key.")
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Perform the copy. Without it, only resolves and previews.",
    )
    return parser


def _print_hits(hits: list[dict]) -> None:
    for hit in hits:
        print(
            f"  key={hit['key']} | libraryID={hit['libraryID']:<4} "
            f"| {hit['library'][:32]:32} | {hit['creator'][:16]:16} "
            f"{hit['date']:5} | {hit['title'][:52]}",
            flush=True,
        )


def _plan_copy(
    args: argparse.Namespace, libraries: list[dict]
) -> tuple[dict, CopyTarget, str]:
    """Resolve the options to (request body, target, label for the source)."""
    target = resolve_copy_target(libraries, to=args.to, collection=args.to_collection)
    if args.to_collection_key is not None:
        target = replace(target, collection_key=args.to_collection_key)
    source_library_id = None
    source_label = "any library (sweep)"
    if args.source is not None:
        source = find_library(libraries, args.source)
        source_library_id = library_id(source)
        source_label = f"{source.get('name')} (libraryID {source_library_id})"
    payload = build_copy_payload(
        key=args.key, source_library_id=source_library_id, target=target
    )
    return payload, target, source_label


def _print_result(result: dict) -> None:
    print("\n=== result ===", flush=True)
    print(
        f"  target item: {result.get('key')} "
        f"({'created' if result.get('created') else 'reused existing counterpart'})",
        flush=True,
    )
    attachments = result.get("attachments", []) or []
    if not attachments:
        print("  attachments: (none on the source)", flush=True)
    for att in attachments:
        line = f"  attachment {att.get('key')}: {att.get('status')}"
        if att.get("message"):
            line += f" — {att['message']}"
        print(line, flush=True)

    counts = summarise_attachments(result)
    if counts:
        print(f"\n  summary: {counts}", flush=True)
    if not copy_succeeded(result):
        print(
            "\n  PARTIAL: at least one attachment did not land. Re-running tops up\n"
            "  what failed without duplicating what succeeded.",
            flush=True,
        )


def main() -> int:
    args = _build_parser().parse_args()

    if args.find:
        found = search_every_library(args.find)
        warn_failed_libraries(found)
        _print_hits(found.hits)
        return 1 if found.failed_libraries and not found.any_answered else 0

    if not args.key or not args.to:
        sys.exit("Both --key and --to are required (or use --find to locate a key).")
    if args.to_collection and args.to_collection_key:
        sys.exit("Pass either --to-collection or --to-collection-key, not both.")

    probe_copy_item()
    try:
        payload, target, source_label = _plan_copy(args, get_libraries())
    except ResolutionError as e:
        sys.exit(f"Resolution failed: {e}")
    _print_plan(payload, target, source_label)

    if not args.copy:
        print(
            "\nPreview only (no write). Re-run with --copy to perform it.\n"
            "The copy is idempotent: an existing linked counterpart is returned\n"
            "and any missing attachment topped up, never duplicated.",
            flush=True,
        )
        return 0

    try:
        result = copy_item(payload)
    except CopyError as e:
        sys.exit(f"\n{e}")
    _print_result(result)
    return 0 if copy_succeeded(result) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except zotero_auth.AuthorizationError as exc:
        # Zotero answered the authorisation request with a denial or a rate
        # limit. Retrying only re-prompts, so report it and stop.
        sys.exit(str(exc))

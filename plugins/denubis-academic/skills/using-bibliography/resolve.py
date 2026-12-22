#!/usr/bin/env python3
"""Ask a paper to be found. Resolve a Zotero item by ANY key — author, year,
title, date, citekey, or DOI — report the truth about where it lives and its
state, and (by default) render it so it can be asked questions.

This is the front door for "ask a paper a question": it makes *a paper*
available. It is citekey-capable and fully live: resolution queries the
*running* Zotero database through its stock local API, never the cached `.bib`
export. That removes both failure modes of the old DOI-only path, the Crossref
dependency (empty-author DOIs, whole journal-DOI classes) and stale-file ghosts
(a paper present in Zotero reported as missing because the on-disk `.bib`
lagged).

Search is Zotero's own quicksearch (`qmode=titleCreatorYear`: title, creators,
year and citekey, word-ANDed) swept across every library; `--doi` searches the
DOI *field* (`qmode=fields`). Better BibTeX is consulted only after a match, for
collections, attachments and exports: its JSON-RPC `item.search` errors on every
query under Zotero 10 (BBT issue #3587) and indexed only the first author
anyway. Verified against Zotero 9.0.6 and 10.0.1 `search.js`; earlier versions
are unverified.

For each match it reports the libraries AND collections the paper is in, whether
a PDF is attached and on disk, and whether it has been rendered — and renders it
when it hasn't. An optional library constraint narrows the search.

Exit codes: 0 the paper resolved (rendered or ready); 1 genuinely absent, in
Zotero's trash (`state: in trash`, found by exact citekey only), or an error; 2
no exact citekey match but NEAR matches were surfaced — re-run with the real key
shown (a near match is never rendered).

Endpoint contracts verified live against Zotero 9.0.4 + BBT, not transcribed.
"""

# /// script
# requires-python = ">=3.14"  # uses PEP 758 parenthesis-less `except` (3.14+)
# dependencies = ["httpx", "bibtexparser>=2.0.0b9"]  # v2 (beta) for failed_blocks
# [tool.ty.environment]
# python-version = "3.14"
# root = ["."]  # resolve the sibling modules, as uv run does
# ///

from __future__ import annotations

import argparse
import difflib
import json
import logging
import re
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import bibtexparser
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Zotero 10 authenticates every local-API write in the base class each endpoint
# inherits, so run-autoexport goes out through zotero_auth.post, which attaches
# the credentials. Better BibTeX's own JSON-RPC endpoint is served outside that
# base class and stays a bare POST. Zotero 7-9 are unaffected either way.
import zotero_auth
from renderer import extraction_label, render_metadata_is_current, suggests_forced_ocr
from zotero_connection import PLUS_API, call_bbt, load_config, require_zotero
from zotero_local_api import (
    LibrarySearch,
    item_in_trash,
    search_doi_items,
    search_items,
)

# zotero-api-plus >= 0.4.0 forces a registered BBT auto-export to run on demand.
RUN_AUTOEXPORT_ENDPOINT = f"{PLUS_API}/run-autoexport"
RENDER_SCRIPT = Path(__file__).resolve().parent / "render.py"

# bibtexparser logs each malformed/truncated block to its own logger. During
# polling we deliberately read mid-write (briefly truncated) files, so silence
# that expected noise process-wide, once.
logging.getLogger("bibtexparser").setLevel(logging.CRITICAL)

# Regex for auto-classifying a bare positional QUERY argument.
_CITEKEY_RE = re.compile(r"^[a-z]+[A-Z]\w+\d{4}")
_DOI_RE = re.compile(r"^10\.\d+/")


# --- Functional core (pure, unit-tested) ------------------------------------


def _ascii_fold(s: str) -> str:
    """Strip diacritics via NFKD, dropping combining marks. Case preserved.

    A record may be filed as "Frühwirth" or as the folded "Fruhwirth", and
    Zotero's `contains` search is not known to fold accents, so the token is
    searched in both forms and matches_query compares folded surnames. NFKD
    handles the Latin diacritics this corpus carries (ü, é, ñ, ä); the rarer
    non-composing letters (ø, ß) pass through unchanged, which is acceptable.
    """
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


def select_citekey_matches(papers: list[Paper], citekey: str) -> list[Paper]:
    """From search results, return only the papers whose citekey matches exactly.

    A citekey token is word-matched against title, creators, year and citekey,
    so it returns near-misses; the citekey is the one exact key. A citekey can
    legitimately match in more than one library (My Library + a group), so this
    returns every exact-match copy, not just one.
    """
    return [p for p in papers if p.citekey == citekey]


# Trailing disambiguator: BBT breaks a citekey collision by appending a/b/...
# after the 4-digit year (chengGenerativeAIRequirements2026a).
_DISAMBIGUATOR_RE = re.compile(r"([0-9]{4})[a-z]+$")
# Leading author component: lowercase surname, possibly hyphenated, before the
# first capitalised title word (malsiner-walliModel... -> "malsiner-walli").
_CITEKEY_AUTHOR_RE = re.compile(r"^[a-z]+(?:-[a-z]+)*")
_CITEKEY_KIND_RANK = {"exact": 0, "variant": 1, "prefix": 2, "fuzzy": 3}


def citekey_base(ck: str) -> str:
    """The citekey without BBT's trailing disambiguation suffix.

    BBT appends a/b/... after the year to break a citekey collision, so
    'chengGenerativeAIRequirements2026' (what a human types) and '...2026a' (what
    BBT stored) share a base. A key with no 4-digit year is returned unchanged.
    """
    return _DISAMBIGUATOR_RE.sub(r"\1", ck)


def citekey_author(ck: str) -> str:
    """The leading author component of a BBT citekey (lowercase, may be hyphenated).

    Used to widen search recall: a mid-string typo in the title portion of a
    citekey still surfaces the neighbourhood when we also search the surname.
    """
    m = _CITEKEY_AUTHOR_RE.match(ck)
    return m.group(0) if m else ""


def classify_citekey(
    query: str, candidate: str, *, fuzzy_threshold: float = 0.85
) -> tuple[str, float]:
    """Classify a candidate citekey against the query. Returns (kind, score).

    kind, in decreasing confidence:
      exact   - byte-identical (1.0); the ONLY render-eligible kind.
      variant - same base, differing only by disambiguation suffix (…2026 vs
                …2026a, or sibling …a vs …b): the missing-suffix bug and the
                duplicate signal.
      prefix  - one key is a prefix of the other (a query truncated before year).
      fuzzy   - difflib similarity of the bases ≥ fuzzy_threshold (a typo).
      none    - below threshold; not a candidate.
    """
    if query == candidate:
        return ("exact", 1.0)
    qb, cb = citekey_base(query), citekey_base(candidate)
    if qb == cb:
        return ("variant", 0.98)
    if candidate.startswith(query) or query.startswith(candidate):
        return ("prefix", 0.95)
    ratio = difflib.SequenceMatcher(None, qb, cb).ratio()
    if ratio >= fuzzy_threshold:
        return ("fuzzy", ratio)
    return ("none", ratio)


@dataclass(frozen=True)
class ScoredHit:
    """A found paper tagged with how its citekey matched the query."""

    paper: Paper
    kind: str
    score: float


def _candidate_sort_key(s: ScoredHit) -> tuple[int, float, str]:
    """Kind confidence, then score descending, then citekey for stable output."""
    return (_CITEKEY_KIND_RANK[s.kind], -s.score, s.paper.citekey)


def rank_citekey_candidates(
    papers: list[Paper], query: str, *, fuzzy_threshold: float = 0.85
) -> list[ScoredHit]:
    """Classify every paper's citekey against query, drop non-candidates, rank.

    Ordered by kind confidence (exact, variant, prefix, fuzzy), then score
    descending, then citekey for stable output. This is the near-match layer the
    shell RETURNS without rendering; only kind == 'exact' is render-eligible, so a
    near match hands back the real citekey for the caller to re-run against.
    """
    scored: list[ScoredHit] = []
    for paper in papers:
        kind, score = classify_citekey(
            query, paper.citekey, fuzzy_threshold=fuzzy_threshold
        )
        if kind != "none":
            scored.append(ScoredHit(paper=paper, kind=kind, score=score))
    scored.sort(key=_candidate_sort_key)
    return scored


def search_tokens(
    *,
    citekey: str | None = None,
    author: str | None = None,
    freeterm: str | None = None,
    title: str | None = None,
) -> list[str]:
    """Every token worth driving a search on, in priority order, deduped.

    Choosing ONE key to search (the old elif chain) silently returned zero
    whenever that key was a co-author or a title that had drifted — reporting
    present papers as absent. We instead search EVERY supplied key and union the
    hits in the shell; matches_query then applies the strict AND filter. Recall
    comes from the union, precision from the filter. Zotero's quicksearch
    matches any creator, but the union is kept at one sweep per token: a
    drifted title still needs the author token to surface the paper. A
    multi-word title is searched as the whole string: Zotero ANDs its words over
    the searched fields, and any title that survives matches_query's substring
    check is, by construction, found by that search — so no per-word fallback
    is needed.
    """
    tokens: list[str] = []

    def add(raw: str | None) -> None:
        tok = (raw or "").strip()
        if not tok:
            return
        if tok not in tokens:
            tokens.append(tok)
        # A record may be filed with or without its diacritics, so search the
        # folded form too — otherwise "Frühwirth" never surfaces "Fruhwirth".
        folded = _ascii_fold(tok)
        if folded != tok and folded not in tokens:
            tokens.append(folded)

    for raw in (citekey, author, freeterm, title):
        add(raw)
    return tokens


@dataclass(frozen=True)
class Paper:
    """A Zotero item normalised from whichever live API returned it."""

    citekey: str
    doi: str
    title: str
    authors: tuple[str, ...]  # surnames, in document order
    year: int | None
    library: str  # human library name
    library_id: int | None  # the id from the API that produced this record
    collection_keys: tuple[str, ...]
    in_trash: bool = False  # `data.deleted` on the stock envelope


def _year_from_date(date: str | None) -> int | None:
    """Pull a 4-digit year off a Zotero date string ('2017-09', '2017', ...)."""
    if not date:
        return None
    for i in range(len(date) - 3):
        chunk = date[i : i + 4]
        if chunk.isdigit():
            return int(chunk)
    return None


def _author_matches(paper: Paper, author: str) -> bool:
    """True iff `author` is a creator's surname, or one hyphenated part of it.

    Diacritics are folded on both sides so "Frühwirth" and "Fruhwirth" both match.
    A hyphen-component also matches, so "Malsiner" finds "Malsiner-Walli" and
    "Frühwirth" finds "Frühwirth-Schnatter". Hyphen only: space-splitting would
    make "van" match every "van X", and an arbitrary substring never matches, so
    "Veh" does not find "Vehtari".
    """
    wanted = _ascii_fold(author).lower()
    surnames = {_ascii_fold(a).lower() for a in paper.authors}
    components = {part for s in surnames for part in s.split("-")}
    return wanted in surnames or wanted in components


def matches_query(
    paper: Paper,
    *,
    citekey: str | None = None,
    author: str | None = None,
    year: int | str | None = None,
    title: str | None = None,
    doi: str | None = None,
) -> bool:
    """True iff the paper satisfies EVERY supplied constraint (AND).

    Unsupplied keys are ignored. citekey and DOI are exact (DOI case-insensitive),
    author is a surname (_author_matches), title is a case-insensitive substring,
    year is exact.
    """
    if citekey is not None and paper.citekey != citekey:
        return False
    if doi is not None and paper.doi.lower() != doi.lower():
        return False
    if author is not None and not _author_matches(paper, author):
        return False
    if year is not None and paper.year != int(year):
        return False
    if title is None:
        return True
    return _ascii_fold(title).lower() in _ascii_fold(paper.title).lower()


def classify_state(
    *, found: bool, has_pdf: bool, pdf_exists: bool, rendered: bool
) -> str:
    """The paper's place in the pipeline.

    One of: not-in-zotero | no-pdf | ready-to-render | rendered.
    """
    if not found:
        return "not-in-zotero"
    if not (has_pdf and pdf_exists):
        return "no-pdf"
    if not rendered:
        return "ready-to-render"
    return "rendered"


# --- make-citeable consumer: pure core ---------------------------------------


@dataclass(frozen=True)
class BibCheck:
    """Whether one citekey is safely citeable in a bib's text.

    well_formed: the whole file parsed with ZERO failed blocks. bibtexparser v2
      collects malformed/truncated/duplicate blocks in `failed_blocks` rather than
      raising, so a partial write that truncates an entry surfaces here.
    citekey_present: an entry whose key is EXACTLY citekey exists. Keyed on the
      parsed entry key, so the citekey appearing inside a field value (a grep
      false-positive) does not count.
    citeable: both hold — the only state in which the paper is safely citeable.
    """

    well_formed: bool
    citekey_present: bool
    failed_count: int
    entry_count: int

    @property
    def citeable(self) -> bool:
        return self.well_formed and self.citekey_present


def check_bib(bib_text: str, citekey: str) -> BibCheck:
    """Parse a bib's text and report whether `citekey` is citeable in it.

    A grep is necessary but not sufficient: a truncated write can contain the
    citekey string yet be broken BibLaTeX. So we require the file to parse with no
    failed blocks AND the citekey to resolve to a real entry. The parser's
    per-failed-block logging is silenced at module load (a briefly truncated
    mid-write file during polling is expected, not news).
    """
    library = bibtexparser.parse_string(bib_text)
    entry_keys = {e.key for e in library.entries}
    return BibCheck(
        well_formed=not library.failed_blocks,
        citekey_present=citekey in entry_keys,
        failed_count=len(library.failed_blocks),
        entry_count=len(library.entries),
    )


@dataclass(frozen=True)
class AutoexportOutcome:
    """Semantic reading of a /api/plus/run-autoexport HTTP response.

    kind is one of: triggered | no-autoexport | bbt-unavailable | bbt-starting |
    endpoint-absent | error.
    """

    kind: str
    registered_paths: tuple[str, ...] = ()
    detail: str = ""


def classify_autoexport_response(status_code: int, body_text: str) -> AutoexportOutcome:
    """Map the endpoint's (status, body) to a semantic outcome.

    The two 404s never collide: a path-bearing request that finds no registered
    export returns JSON `{"status": "no-autoexport", ...}`, while an unregistered
    route returns Zotero's generic plain-text 'No endpoint found'. We tell them
    apart by parsing the body as a JSON object carrying a `status`.
    """
    body = (body_text or "").strip()
    try:
        obj = json.loads(body)
    except ValueError:
        obj = None
    parsed = obj if isinstance(obj, dict) else None
    status = parsed.get("status") if parsed else None

    if status_code == 200 and status == "triggered":
        return AutoexportOutcome(kind="triggered", detail=body)
    if status == "no-autoexport":
        paths = parsed.get("registeredPaths") or [] if parsed else []
        return AutoexportOutcome(
            kind="no-autoexport",
            registered_paths=tuple(str(p) for p in paths),
            detail=body,
        )
    if status == "bbt-unavailable":
        return AutoexportOutcome(kind="bbt-unavailable", detail=body)
    if status == "bbt-starting":
        return AutoexportOutcome(kind="bbt-starting", detail=body)
    if status_code == 404:
        # A 404 without our JSON status means the route is not registered.
        return AutoexportOutcome(kind="endpoint-absent", detail=body)
    return AutoexportOutcome(kind="error", detail=body)


def bib_arg_error(bib: str | None, citekey: str | None) -> str | None:
    """Validate the --bib/--citekey pair for make-citeable mode (None = ok).

    The bib path must be ABSOLUTE — the caller supplies the exact path from the
    project's `bibliography:` declaration, never a guessed or relative name. A
    citekey is required: make-citeable verifies one specific key, never inferred.
    """
    if not bib or not bib.strip():
        return "Error: --bib requires an absolute path to the project bib file."
    if not Path(bib).is_absolute():
        return f"Error: --bib must be an absolute path, got {bib!r}."
    if not citekey or not citekey.strip():
        return "Error: --bib requires --citekey (the exact key to make citeable)."
    return None


def explain_autoexport_failure(outcome: AutoexportOutcome, bib_path: Path) -> str:
    """The human-facing message for a non-`triggered` run-autoexport outcome.

    endpoint-absent directs the user to install/upgrade the plugin — there is no
    faithful collection-scoped force-refresh without it, and a library pull-export
    would clobber the project bib with whole-library content. no-autoexport
    surfaces the setup gap and lists the paths BBT actually holds.
    """
    if outcome.kind == "endpoint-absent":
        return (
            "  the run-autoexport endpoint is not installed (HTTP 404, no route).\n"
            "  Install/upgrade zotero-api-plus to >= 0.4.0 (it adds\n"
            "  POST /api/plus/run-autoexport), then retry. There is no faithful\n"
            "  collection-scoped force-refresh without it — a library pull-export\n"
            "  would clobber this project bib with whole-library content."
        )
    if outcome.kind == "no-autoexport":
        lines = [
            "  no registered 'Keep updated' auto-export targets this bib path.",
            "  Set one up in Zotero (Export Collection -> Keep updated) pointing at",
            f"  {bib_path}. Polling will never succeed until it exists.",
        ]
        lines += [f"    registered: {p}" for p in outcome.registered_paths]
        return "\n".join(lines)
    if outcome.kind == "bbt-unavailable":
        return "  Better BibTeX is not installed in this Zotero."
    if outcome.kind == "bbt-starting":
        return "  Better BibTeX is still starting; retry shortly."
    return f"  unexpected run-autoexport response: {outcome.detail[:200]}"


def _timeout_message(
    last: BibCheck | None, bib_path: Path, citekey: str, poll_timeout: float
) -> str:
    """Explain a verification timeout from the last bib check seen.

    poll_timeout is quoted only in the citekey-absent branch: there the elapsed
    wait is the salient fact ("it didn't show up in time"). For "never appeared"
    and "malformed" the file/parse problem is what matters, not the duration, so
    it is deliberately omitted.
    """
    if last is None:
        return f"  timed out: bib never appeared at {bib_path}."
    if not last.well_formed:
        return (
            f"  timed out: bib still has {last.failed_count} malformed block(s) — "
            "the write may be mid-flight or the export failed."
        )
    return (
        f"  timed out: {citekey} did not appear after {poll_timeout:.0f}s. "
        "Either the export is still running, or the paper sits in a different "
        "collection than this bib exports."
    )


# --- Imperative shell (HTTP + filesystem) ------------------------------------


def _classify_query(query: str) -> tuple[str, str]:
    """Return (field, value) for a bare positional query.

    DOI shape (10.NNNN/...) -> ('doi', query)
    Citekey shape (authorWordYear) -> ('citekey', query)
    Anything else -> ('freeterm', query)  [used as BBT search token only]
    """
    if _DOI_RE.match(query):
        return ("doi", query)
    if _CITEKEY_RE.match(query):
        return ("citekey", query)
    return ("freeterm", query)


def render_is_present(out_dir: Path) -> bool:
    """True iff papers/<citekey>/ holds a valid render (full.md + parseable meta.json).

    A render is keyed on the PAPER (citekey), not on any one copy's PDF bytes:
    copies of the same citekey across libraries share this one dir, so the paper
    renders once and is never re-rendered or clobbered by another copy. Legacy
    renders with unreliable OCR/page provenance are invalidated. Otherwise use
    --force to re-render (e.g. after a PDF genuinely changes).
    """
    meta = out_dir / "meta.json"
    if not (out_dir / "full.md").exists() or not meta.exists():
        return False
    try:
        metadata = json.loads(meta.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(metadata, dict) and render_metadata_is_current(metadata)


def rpc(method: str, params: list, timeout: float = 30.0):
    return call_bbt(httpx.post, method, params, timeout=timeout)


def probe_zotero() -> None:
    require_zotero(httpx.get)


def paper_from_local_item(item: dict) -> Paper:
    """Normalise a stock local API item envelope into a Paper.

    The stock envelope names things differently from a BBT item.search hit:
    fields sit under `data`, the citekey is `citationKey` (not `citation-key`),
    creators carry `lastName` (not CSL `family`), the date is a string (not a CSL
    `issued` object), and the library is an object whose `name` is the same human
    library name BBT reports — verified live on 2026-08-31 for the group copy
    C7SKNPAE, whose envelope named "2026-ailoc-stage1" exactly as BBT did.

    library_id stays None, as in normalize_bbt_hit. The id in this envelope is
    the Zotero user/group id (My Library is 305867 on this machine), NOT the BBT
    library id (My Library is 1) that enrich_paper's attachment lookup needs.
    Reporting the wrong id space would be worse than reporting none; the library
    NAME is what enrich_paper resolves against, and it is shared by both APIs.
    """
    data = item.get("data") or {}
    authors: list[str] = []
    for creator in data.get("creators") or []:
        # Two-field creators carry lastName; single-field (institutional) ones
        # carry `name`. normalize_bbt_hit drops the CSL `literal` equivalent of
        # the latter, but keeping it here can only ADD matches — matches_query
        # compares surnames for equality — and silently dropping an author is
        # the class of failure this module exists to remove.
        surname = (creator.get("lastName") or creator.get("name") or "").strip()
        if surname:
            authors.append(surname)
    return Paper(
        citekey=(data.get("citationKey") or "").strip(),
        doi=(data.get("DOI") or "").strip(),
        title=data.get("title") or "",
        authors=tuple(authors),
        year=_year_from_date(data.get("date")),
        library=(item.get("library") or {}).get("name") or "",
        library_id=None,
        collection_keys=tuple(data.get("collections") or ()),
        in_trash=item_in_trash(item),
    )


def search_by_doi(doi: str) -> tuple[list[Paper], list[str]]:
    """Locate Zotero items by exact DOI field, server-side, without Crossref.

    The stock local API DOI-field search returns the full envelope for every
    library copy, and paper_from_local_item turns each into a Paper directly.
    Returns (papers, errors): every copy whose DOI matches exactly
    (case-insensitive), and every library the search could not reach.

    The errors are the point: until 2026-08-31 a failed lookup vanished here,
    leaving the DOI branch of print_no_match asserting that no item carries the
    DOI — a present paper reported as a confirmed absence, the exact overclaim
    this resolver exists to prevent. Better BibTeX is no longer consulted at
    all: its item.search errors on every query under Zotero 10 (issue #3587),
    and the envelope already carries everything a Paper needs.
    """
    found: LibrarySearch = search_doi_items(doi)
    errors = [f"DOI-field search {failure}" for failure in found.failed_libraries]

    seen: set[tuple[str, str]] = set()
    papers: list[Paper] = []
    for item in found.items:
        paper = paper_from_local_item(item)
        dedup = (paper.citekey or item.get("key") or "", paper.library)
        if dedup in seen:
            continue
        seen.add(dedup)
        if paper.doi.lower() == doi.lower():
            papers.append(paper)
    return papers, errors


def search_papers(
    tokens: list[str], *, include_trashed_for: set[str] | frozenset[str] = frozenset()
) -> tuple[list[Paper], list[str]]:
    """Search every token across every library and union the results.

    Each token is one stock quicksearch sweep (search_items). Copies are
    deduplicated on (Zotero item key, library name): the same paper found by
    two tokens is one Paper, while the same citekey in two libraries stays two,
    because only some copies carry the PDF. Returns (papers, errors), where
    errors names each library a token's sweep could not reach — one token's
    failure must not sink the whole resolve, and the no-match message needs the
    failure to qualify an empty result as inconclusive rather than absent.

    Tokens in `include_trashed_for` (the exact citekey) also search the trash,
    so a trashed paper is reported as `in trash` rather than as absent; the
    widening tokens keep Zotero's exclusion.

    A failure to list the groups still raises, per library_item_urls: searching
    an unknown subset of the corpus and calling that an answer is the failure
    this path exists to remove.
    """
    seen: set[tuple[str, str]] = set()
    papers: list[Paper] = []
    errors: list[str] = []
    for tok in tokens:
        found = search_items(tok, include_trashed=tok in include_trashed_for)
        errors.extend(f"{tok!r} {failure}" for failure in found.failed_libraries)
        for item in found.items:
            library = (item.get("library") or {}).get("name") or ""
            dedup = (item.get("key") or "", library)
            if dedup in seen:
                continue
            seen.add(dedup)
            papers.append(paper_from_local_item(item))
    return papers, errors


def build_library_map() -> dict[str, int]:
    """Call user.groups and return {library_name: bbt_library_id}."""
    groups = rpc("user.groups", []) or []
    return {g["name"]: g["id"] for g in groups}


def _collections_of(citekey: str) -> list[str]:
    """Names of the collections holding this citekey, in any library.

    item.collections([[citekey]]) answers {citekey: [{"name": str, ...}]}.
    """
    try:
        found = rpc("item.collections", [[citekey]]) or {}
        return [c["name"] for c in found.get(citekey) or [] if c.get("name")]
    except Exception:
        return []


def _attachment_order(path: Path) -> tuple[bool, bool]:
    """A PDF first, then an HTML snapshot, then anything else."""
    suffix = path.suffix.lower()
    return (suffix != ".pdf", suffix not in {".html", ".htm"})


def _attachment_of(citekey: str, library_id: int | None) -> tuple[str, Path | None]:
    """(pdf_status, path) of the best attachment on one library's copy."""
    if library_id is None:
        return "unknown", None
    try:
        attachments = rpc("item.attachments", [citekey, library_id]) or []
        paths = [Path(a["path"]) for a in attachments if a.get("path")]
    except Exception:
        return "unknown", None
    if not paths:
        return "none", None
    return "present", min(paths, key=_attachment_order)


def enrich_paper(paper: Paper, library_map: dict[str, int]) -> dict:
    """Fetch collections + attachments for one paper; return an enriched info dict.

    collections come from item.collections([[citekey]]), which BBT aggregates by
    citekey (NOT per library copy). pdf_status is one of:
      'present' - a PDF attachment was found on this copy,
      'none'    - the attachment query ran and returned no PDF,
      'unknown' - we could not check (library name didn't resolve to a BBT id, or
                  the RPC failed) -> reported honestly, never collapsed to a
                  confident 'no PDF'.
    """
    collections = _collections_of(paper.citekey)
    pdf_status, pdf_path = _attachment_of(paper.citekey, library_map.get(paper.library))
    return {
        "paper": paper,
        "collections": collections,
        "pdf_path": pdf_path,
        "pdf_exists": pdf_path is not None and pdf_path.is_file(),
        "pdf_status": pdf_status,
        "rendered": False,  # filled in by check_rendered once we know out_dir
        "out_dir": None,
    }


def trashed_info(paper: Paper) -> dict:
    """The info dict for a copy that is in the trash: nothing is looked up.

    enrich_paper's BBT calls aggregate by citekey, not by copy, so a trashed
    copy would be shown with a live sibling's collections and attachment.
    `pdf_status` and `collections` say `not checked` instead.
    """
    return {
        "paper": paper,
        "collections": None,
        "pdf_path": None,
        "pdf_exists": False,
        "pdf_status": "not-checked",
        "rendered": False,
        "out_dir": None,
    }


def check_rendered(info: dict, papers_dir: Path, *, force: bool = False) -> dict:
    """Fill in rendered + out_dir. 'rendered' is per-citekey: True iff the render
    dir is present and valid (full.md + meta.json), independent of which copy's
    PDF this is. --force treats it as not-rendered so it re-renders."""
    paper = info["paper"]
    out_dir = papers_dir / paper.citekey
    rendered = (not force) and render_is_present(out_dir)
    return {**info, "rendered": rendered, "out_dir": out_dir}


def _render_cmd(
    pdf: Path, out_dir: Path, *, allow_mocr: bool = False, force_ocr: bool = False
) -> list[str]:
    """Build the uv command that renders via render.py.

    render.py declares its render dependencies in its own PEP 723 header, so
    `uv run render.py` builds that environment whatever the caller's directory.
    """
    cmd = ["uv", "run", str(RENDER_SCRIPT), str(pdf), str(out_dir)]
    if allow_mocr:
        cmd.append("--allow-mocr")
    if force_ocr:
        cmd.append("--force-ocr")
    return cmd


def render_via_subprocess(
    pdf: Path, out_dir: Path, *, allow_mocr: bool = False, force_ocr: bool = False
) -> str:
    """Render a PDF by delegating to render.py as a subprocess.

    Keeps resolve.py's PEP 723 header httpx-only — heavy render deps (pymupdf4llm,
    docling, easyocr) load only in render.py's own uv environment.

    Returns one of: 'rendered' | 'needs-mocr' | 'failed'.
    Exit codes from render.py: 0 = success, 3 = NeedsMocr, 1 = hard failure.
    """
    cmd = _render_cmd(pdf, out_dir, allow_mocr=allow_mocr, force_ocr=force_ocr)
    proc = subprocess.run(cmd, check=False)  # returncode inspected below
    if proc.returncode == 0:
        return "rendered"
    if proc.returncode == 3:
        return "needs-mocr"
    return "failed"


def post_run_autoexport(bib_path: str, timeout: float = 30.0) -> tuple[int, str] | None:
    """POST the bib path to the run-autoexport endpoint; return (status, body).

    Returns None when the endpoint is unreachable (an httpx transport error —
    connect failure or timeout); any OTHER error propagates rather than being
    mislabelled as unreachable, so a real bug surfaces. The endpoint forces BBT's
    own registered auto-export for this path to run. Trigger-only: a 200 means it
    fired, NOT that the export succeeded — the caller proves success against the
    written file (check_bib).
    """
    try:
        r = zotero_auth.post(
            RUN_AUTOEXPORT_ENDPOINT, json={"path": bib_path}, timeout=timeout
        )
    except httpx.TransportError:
        return None
    return r.status_code, r.text


def _read_bib_text(bib_path: Path) -> str | None:
    """Read the bib file's text; None if it does not exist yet."""
    try:
        return bib_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def _trigger_autoexport(
    bib_path: Path, *, starting_retries: int = 3, retry_delay: float = 2.0
) -> AutoexportOutcome | None:
    """POST the trigger, retrying briefly while BBT reports it is still starting.

    Returns the classified outcome, or None when the endpoint is unreachable
    (post_run_autoexport returns None on an httpx transport error). `bbt-starting`
    is the one outcome BBT expects the caller to retry (the spec), so we re-POST a
    few times — handles the common cold-start-after-launch case.
    """
    attempt = 0
    while True:
        result = post_run_autoexport(str(bib_path))
        if result is None:
            return None
        outcome = classify_autoexport_response(*result)
        if outcome.kind != "bbt-starting" or attempt >= starting_retries:
            return outcome
        attempt += 1
        print(
            f"  Better BibTeX is still starting; retry {attempt}/{starting_retries} "
            f"in {retry_delay:.0f}s ...",
            flush=True,
        )
        time.sleep(retry_delay)


def _poll_until_citeable(
    bib_path: Path, citekey: str, poll_timeout: float, poll_interval: float
) -> BibCheck | None:
    """Poll the bib until `citekey` is citeable or the timeout elapses.

    Returns the last BibCheck seen (None if the bib never appeared). The wait
    lives here, caller-side: the endpoint only triggers, the written file is the
    truth.
    """
    deadline = time.monotonic() + poll_timeout
    last: BibCheck | None = None
    while True:
        text = _read_bib_text(bib_path)
        if text is not None:
            last = check_bib(text, citekey)
            if last.citeable:
                return last
        if time.monotonic() >= deadline:
            return last
        time.sleep(poll_interval)


def ensure_citeable(
    bib_path: Path,
    citekey: str,
    *,
    poll_timeout: float = 30.0,
    poll_interval: float = 1.0,
) -> int:
    """Force `citekey` to be citeable in `bib_path`, then verify it landed.

    Trigger-then-verify: the endpoint only fires BBT's registered auto-export, so
    the truth is the written file, checked with the parser (check_bib), never the
    endpoint's response. Returns 0 iff the citekey ends up present in a well-formed
    bib, non-zero otherwise. The branchy parts (failure messaging, the poll loop)
    live in pure/extracted helpers so this stays a thin orchestrator.
    """
    print(f"\n=== make citeable: {citekey} ===", flush=True)
    print(f"  bib: {bib_path}", flush=True)

    # Pre-check: the configured auto-export may already have written it on its own
    # debounce, in which case no trigger is needed.
    pre_text = _read_bib_text(bib_path)
    if pre_text is None:
        print("  bib not on disk yet.", flush=True)
    else:
        pre = check_bib(pre_text, citekey)
        if pre.citeable:
            print("  already citeable: present in a well-formed bib.", flush=True)
            return 0
        if not pre.well_formed:
            print(
                f"  bib currently has {pre.failed_count} malformed block(s); "
                "a fresh export should replace it.",
                flush=True,
            )

    # Trigger the registered auto-export (retrying briefly while BBT is starting).
    outcome = _trigger_autoexport(bib_path)
    if outcome is None:
        print(
            "  could not reach the run-autoexport endpoint (connection failed).\n"
            "  Is Zotero running with zotero-api-plus >= 0.4.0?",
            flush=True,
        )
        return 1
    if outcome.kind != "triggered":
        print(explain_autoexport_failure(outcome, bib_path), flush=True)
        return 1

    # Triggered: poll the written file for the citekey in a well-formed bib.
    print("  triggered; verifying the written bib ...", flush=True)
    last = _poll_until_citeable(bib_path, citekey, poll_timeout, poll_interval)
    if last is not None and last.citeable:
        print(
            f"  citeable: {citekey} is present in a well-formed bib "
            f"({last.entry_count} entries).",
            flush=True,
        )
        return 0
    print(_timeout_message(last, bib_path, citekey, poll_timeout), flush=True)
    return 1


def print_no_match(
    tokens: list[str],
    *,
    doi: str | None,
    search_errors: list[str],
    trash_excluded: bool = False,
) -> None:
    """Report a no-match honestly: a no-match here is NOT proof of absence.

    Zotero's quicksearch ANDs every word of a token over title, creators, year
    and citekey, so a title typed differently from how it is filed, or a name
    spelled differently, returns zero while the paper is present. State that,
    show what was searched, and point at the move that works — rather than
    asserting the paper is absent, which is the overclaim this resolver exists
    to avoid. `trash_excluded` says the searches kept Zotero's trash exclusion
    (author, title, DOI); the exact-citekey sweep does not, so it stays silent.
    """
    print("No matches surfaced in Zotero for this query.", flush=True)
    searched = ", ".join(repr(t) for t in tokens) or "(nothing searchable)"
    print(f"  searched: {searched}", flush=True)
    if trash_excluded:
        print(
            "  trashed items are excluded from this search; resolve by the exact "
            "citekey to see a trashed item.",
            flush=True,
        )
    if search_errors:
        print(
            f"  WARNING: {len(search_errors)} search call(s) errored "
            f"({'; '.join(search_errors)}).",
            flush=True,
        )
        print(
            "  Part of Zotero could not be searched, so this result is inconclusive, "
            "not a confirmed absence.",
            flush=True,
        )
    if doi and search_errors:
        # The DOI path's confident form is earned by having searched the DOI
        # field of every library successfully. Once any call above failed, that
        # premise is gone and the confident sentence would be a false absence.
        print(
            "  DOI path: this searches the DOI field itself across every library,\n"
            "  but the call(s) above failed, so it did NOT see the whole corpus.\n"
            "  This no-match is inconclusive — it does not establish that no item\n"
            "  carries this DOI. Re-run once every Zotero library is reachable,\n"
            "  or retry with --citekey, --author, or a distinctive --title word,\n"
            "  before concluding it is absent.",
            flush=True,
        )
    elif doi:
        print(
            "  DOI path: this searched the DOI field itself across every library,\n"
            "  so a no-match means no item carries this DOI. The item may still be\n"
            "  present under a DIFFERENT DOI (publisher drift between the .bib and\n"
            "  the item's field) — retry with --citekey, --author, or a distinctive\n"
            "  --title word before concluding it is absent.",
            flush=True,
        )
    else:
        print(
            "  A no-match is NOT proof of absence: every word of a token must\n"
            "  match, so a title filed differently than typed, or a name spelled\n"
            "  differently, returns zero while the paper is present. Retry with a\n"
            "  distinctive single word from the title (e.g. --title BayesLCA), an\n"
            "  author surname, or the exact citekey from the .bib.",
            flush=True,
        )


def read_render_record(out_dir: Path | None) -> dict | None:
    """The render's meta.json as a dict, or None when absent or unreadable."""
    if out_dir is None:
        return None
    try:
        record = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return record if isinstance(record, dict) else None


def render_state_detail(meta: dict | None) -> str:
    """The parenthesised extraction summary after `rendered`: the extraction
    label and the first limitation, from the record on disk."""
    if not meta or not meta.get("extraction"):
        return ""
    detail = extraction_label(meta)
    limitations = meta.get("limitations") or []
    if limitations:
        detail += f"; {limitations[0]}"
    return f" ({detail})"


def print_match(info: dict, state: str) -> None:
    """Print a truthful per-match block to stdout."""
    p = info["paper"]
    print(f"\n=== {p.citekey} ===", flush=True)
    print(f"  title:      {p.title or '(no title)'}", flush=True)
    print(f"  authors:    {', '.join(p.authors) or '(none)'}", flush=True)
    print(f"  year:       {p.year or '(unknown)'}", flush=True)
    print(f"  doi:        {p.doi or '(none)'}", flush=True)
    print(f"  library:    {p.library}", flush=True)
    cols = info["collections"]
    if cols is None:
        print("  collections: (not checked: item is in the trash)", flush=True)
    else:
        print(f"  collections: {', '.join(cols) if cols else '(none)'}", flush=True)
    pdf = info["pdf_path"]
    status = info.get("pdf_status", "none")
    if status == "not-checked":
        print("  attachment: (not checked: item is in the trash)", flush=True)
    elif status == "unknown":
        print(
            "  attachment: (could not check — library name unresolved "
            "or attachment lookup failed)",
            flush=True,
        )
    elif pdf is not None:
        exists = info["pdf_exists"]
        print(
            f"  attachment: {pdf}  [{'EXISTS' if exists else 'MISSING ON DISK'}]",
            flush=True,
        )
    else:
        print("  attachment: (no PDF or HTML snapshot)", flush=True)
    meta = read_render_record(info.get("out_dir")) if state == "rendered" else None
    print(f"  state:      {state}{render_state_detail(meta)}", flush=True)
    # Only advertise a render dir when a render actually exists there.
    if state == "rendered" and info.get("out_dir"):
        print(f"  render dir: {info['out_dir']}", flush=True)
    if meta and suggests_forced_ocr(meta):
        # Advice, not a verdict: the reader checks the source page either way.
        print(
            "  advice:     the text layer looks like third-party OCR; "
            "re-run with --force-ocr to read the page images instead "
            "(exact quotations need a source-page check in either case).",
            flush=True,
        )


def state_of(info: dict) -> str:
    """The pipeline state of a paper that enrich_paper and check_rendered saw.

    An unknown PDF status (unresolved library / failed lookup) must not
    masquerade as a confident 'no-pdf'.
    """
    if info["pdf_status"] == "unknown":
        return "pdf-unknown"
    return classify_state(
        found=True,
        has_pdf=info["pdf_status"] == "present",
        pdf_exists=info["pdf_exists"],
        rendered=info["rendered"],
    )


def report_near_matches(
    near: list[ScoredHit],
    library_map: dict[str, int],
    papers_dir: Path,
    *,
    requested: str,
) -> None:
    """Report near citekey matches for a query that had NO exact hit.

    These are returned, never rendered: Zotero holds the paper under a slightly
    different key (a missing disambiguation suffix, a truncation, a typo), so we
    surface the real key, its library, and its PDF/render state, and let the
    caller re-run resolve with the exact key. Each candidate is enriched for its
    live PDF status, then printed with the same block as an exact match.
    """
    print(
        f"\nNo exact citekey match for {requested!r}. "
        "Nearest paper(s) in Zotero — NOT rendered:",
        flush=True,
    )
    for cand in near:
        paper = cand.paper
        info = enrich_paper(paper, library_map)
        info = check_rendered(info, papers_dir)
        print(f"\n  near match: {cand.kind} (score {cand.score:.2f})", flush=True)
        print_match(info, state_of(info))
    print(
        "\n  Re-run resolve with the exact citekey shown above to render it "
        "(near matches are never auto-rendered).",
        flush=True,
    )


def print_duplicate_note(near: list[ScoredHit]) -> None:
    """List base-variant siblings of an exact match as possible duplicates.

    A citekey that resolved exactly can still have disambiguation siblings (…a,
    …b) sitting in Zotero — the trace of a duplicate. Surface where they live so
    the human can merge them; we never touch Zotero. Only the `variant` kind
    counts: a fuzzy or prefix near-match is not a duplicate of this paper.
    """
    variants = [c for c in near if c.kind == "variant"]
    if not variants:
        return
    print("\n  possible duplicate(s) of this citekey in Zotero:", flush=True)
    for c in variants:
        lib = c.paper.library or "(unknown library)"
        print(f"    {c.paper.citekey}  in {lib}", flush=True)
    print("    merge these in Zotero if they are the same paper.", flush=True)


@dataclass(frozen=True)
class Query:
    """What the caller asked for.

    Every field is a strict filter except `freeterm`, which only drives the search.
    """

    citekey: str | None
    author: str | None
    year: int | None
    title: str | None
    doi: str | None
    freeterm: str | None


@dataclass(frozen=True)
class Found:
    """What a search returned, before the strict filters."""

    papers: list[Paper]
    near: list[ScoredHit]  # papers whose citekey is close to the one asked for
    tokens: list[str]
    errors: list[str]  # the searches that failed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "query",
        nargs="?",
        help=(
            "Optional bare query, auto-classified: DOI shape (10.NNNN/...) -> --doi; "
            "citekey shape (authorWordYear) -> --citekey; anything else -> free search "
            "term (used as the BBT search token only, not a strict filter)."
        ),
    )
    parser.add_argument("--citekey", help="Exact citekey to resolve.")
    parser.add_argument(
        "--author",
        help="Author surname: case-insensitive, matches a hyphen-component "
        "(Malsiner finds Malsiner-Walli) and folds diacritics (Frühwirth = Fruhwirth).",
    )
    parser.add_argument("--year", type=int, help="Publication year (exact).")
    parser.add_argument(
        "--date",
        help="Date string to extract a year from (e.g. '2017-09'). "
        "--year wins if both given.",
    )
    parser.add_argument(
        "--title",
        help="Title substring (case-insensitive, diacritic-insensitive).",
    )
    parser.add_argument("--doi", help="DOI (exact, case-insensitive).")
    parser.add_argument(
        "--library",
        help="Restrict matches to this library name (case-insensitive exact match).",
    )
    parser.add_argument(
        "--no-render",
        action="store_true",
        help="Report state but do not render ready-to-render papers.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-render even if a render already exists for this citekey.",
    )
    parser.add_argument(
        "--allow-mocr",
        action="store_true",
        help=(
            "Escalate to dots.mocr (GPU) if the render cascade cannot produce a "
            "usable render. Passed through to render.py. Requires [mocr] in "
            "config.toml."
        ),
    )
    parser.add_argument(
        "--force-ocr",
        action="store_true",
        help=(
            "Re-render through OCR even when the embedded text layer passes the "
            "quality gate: skips the text-layer tiers (with --allow-mocr, goes "
            "straight to dots.mocr). Implies --force. For a scan whose text "
            "layer is itself third-party OCR."
        ),
    )
    parser.add_argument(
        "--bib",
        help=(
            "Make --citekey citeable in this project bib: force its registered BBT "
            "auto-export to run (POST /api/plus/run-autoexport, zotero-api-plus "
            ">= 0.4.0), then verify the citekey lands in a well-formed bib. Pass "
            "the ABSOLUTE path you read from the project's bibliography: "
            "declaration, never a guessed filename. Requires --citekey."
        ),
    )
    return parser


def read_query(args: argparse.Namespace) -> Query:
    """The query from the options, with the bare positional one classified."""
    citekey, doi, freeterm = args.citekey, args.doi, None
    if args.query:
        field, value = _classify_query(args.query)
        if field == "doi" and not doi:
            doi = value
        elif field == "citekey" and not citekey:
            citekey = value
        else:
            freeterm = value
    year = args.year
    if year is None and args.date:
        year = _year_from_date(args.date)
    return Query(citekey, args.author, year, args.title, doi, freeterm)


def check_options(
    parser: argparse.ArgumentParser, query: Query, bib: str | None
) -> None:
    """Exit with a usage error unless the query can be searched and --bib used."""
    # year/date alone can't drive a Zotero search.
    if not (
        query.citekey or query.author or query.title or query.doi or query.freeterm
    ):
        parser.error(
            "At least one searchable key is required: "
            "--citekey, --author, --title, --doi, or a bare QUERY. "
            "(--year/--date alone cannot drive a Zotero search.)"
        )
    if bib is not None:
        bib_err = bib_arg_error(bib, query.citekey)
        if bib_err:
            parser.error(bib_err)


def _recall_tokens(query: Query) -> list[str]:
    """Every token to search. Recall comes from their union; filter_papers and
    rank_citekey_candidates bring precision back.

    A citekey adds its base (without the disambiguation suffix), which surfaces
    siblings, and its author surname, which reaches a typo'd key's neighbourhood.
    """
    tokens = search_tokens(
        citekey=query.citekey,
        author=query.author,
        freeterm=query.freeterm,
        title=query.title,
    )
    if query.citekey:
        for extra in (citekey_base(query.citekey), citekey_author(query.citekey)):
            if extra and extra not in tokens:
                tokens.append(extra)
    return tokens


def search(query: Query) -> Found:
    """Search Zotero for the query: by the DOI field if it has one, else by token.

    Only the exact citekey sweep looks in the trash: a trashed paper resolved by
    its key is reported `in trash`, never as absent and never as live.
    """
    if query.doi:
        papers, errors = search_by_doi(query.doi)
        return Found(papers, [], [query.doi], errors)
    tokens = _recall_tokens(query)
    if not query.citekey:
        papers, errors = search_papers(tokens)
        return Found(papers, [], tokens, errors)
    papers, errors = search_papers(tokens, include_trashed_for={query.citekey})
    ranked = rank_citekey_candidates(papers, query.citekey)
    near = [candidate for candidate in ranked if candidate.kind != "exact"]
    return Found(select_citekey_matches(papers, query.citekey), near, tokens, errors)


def filter_papers(
    papers: list[Paper], query: Query, library: str | None
) -> list[Paper]:
    """The papers that satisfy every strict key, in `library` when one is named."""
    return [
        p
        for p in papers
        if matches_query(
            p,
            citekey=query.citekey,
            author=query.author,
            year=query.year,
            title=query.title,
            doi=query.doi,
        )
        and (not library or p.library.lower() == library.lower())
    ]


def report_unresolved(
    found: Found,
    query: Query,
    library_map: dict[str, int],
    papers_dir: Path,
    *,
    making_citeable: bool,
) -> int:
    """Report a query that no paper satisfies; return the exit code.

    2 is distinct from a no-match (1): the paper IS here under a near key, so a
    caller can branch on it to re-run with the real key printed here.
    """
    if query.citekey and found.near:
        report_near_matches(
            found.near, library_map, papers_dir, requested=query.citekey
        )
        if making_citeable:
            print(
                "\n  cannot make citeable: no EXACT citekey match, so the "
                "registered export cannot target it.\n"
                "  Re-run --bib with the exact citekey shown above.",
                flush=True,
            )
        return 2
    print_no_match(
        found.tokens,
        doi=query.doi,
        search_errors=found.errors,
        trash_excluded=not query.citekey,
    )
    if making_citeable:
        print(
            "\n  cannot make citeable: the paper did not resolve in Zotero, so a\n"
            "  registered export will not include it. Get it into the exported\n"
            "  collection first, then retry --bib.",
            flush=True,
        )
    return 1


def _render(info: dict, *, allow_mocr: bool, force_ocr: bool) -> tuple[dict, str]:
    """Render a paper that is ready; return (info, state) as they are afterwards."""
    print(f"\n  [rendering {info['paper'].citekey} via render.py ...]", flush=True)
    result = render_via_subprocess(
        info["pdf_path"], info["out_dir"], allow_mocr=allow_mocr, force_ocr=force_ocr
    )
    if result == "rendered":
        return {**info, "rendered": True}, "rendered"
    if result == "needs-mocr":
        print(
            "  NEEDS MOCR: render cascade exhausted. "
            "Re-run with --allow-mocr to escalate to GPU OCR.",
            flush=True,
        )
        return info, "needs-ocr-escalation"
    print("  render FAILED — see render.py output above.", flush=True)
    return info, "ready-to-render"


def report_paper(
    paper: Paper,
    library_map: dict[str, int],
    papers_dir: Path,
    args: argparse.Namespace,
) -> bool:
    """Report one resolved copy, rendering it when ready; False if a render failed.

    A copy in Zotero's trash is reported as that and nothing else, and is never
    rendered. BBT aggregates collections and attachments by citekey, so enriching
    it would borrow a live copy's facts.
    """
    if paper.in_trash:
        print_match(trashed_info(paper), "in trash")
        return True
    # --force-ocr bypasses the cache too: a scan whose embedded layer passed the
    # gate has a CURRENT render and would never be re-rendered.
    info = check_rendered(
        enrich_paper(paper, library_map),
        papers_dir,
        force=args.force or args.force_ocr,
    )
    state = state_of(info)
    attempted = state == "ready-to-render" and not args.no_render
    if attempted:
        info, state = _render(
            info, allow_mocr=args.allow_mocr, force_ocr=args.force_ocr
        )
    print_match(info, state)
    return state == "rendered" or not attempted


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    query = read_query(args)
    check_options(parser, query, args.bib)

    papers_dir = load_config()["zettelkasten_root"] / "papers"
    probe_zotero()
    library_map = build_library_map()

    found = search(query)
    papers = filter_papers(found.papers, query, args.library)
    if not papers:
        return report_unresolved(
            found, query, library_map, papers_dir, making_citeable=bool(args.bib)
        )
    reported = [report_paper(paper, library_map, papers_dir, args) for paper in papers]

    # An exact match can still have disambiguation siblings: surface them so the
    # human can merge the duplicate in Zotero (we never touch Zotero).
    print_duplicate_note(found.near)

    # A registered export writes what BBT holds, so this waits until the paper has
    # resolved. check_options made sure that --bib comes with a citekey.
    citeable = True
    if args.bib and query.citekey:
        citeable = ensure_citeable(Path(args.bib), query.citekey) == 0

    # A citekey whose only copies are in the trash did not resolve to a usable
    # paper; one live copy beside trashed ones did.
    any_live = not all(paper.in_trash for paper in papers)
    return 0 if all(reported) and citeable and any_live else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except zotero_auth.AuthorizationError as exc:
        # Zotero answered the authorisation request with a denial or a rate
        # limit. Retrying only re-prompts, so report it and stop.
        sys.exit(str(exc))

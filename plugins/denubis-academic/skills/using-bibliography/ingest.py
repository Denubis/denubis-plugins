#!/usr/bin/env python3
"""Ingest a set of DOIs from Zotero: locate each by DOI field through the stock
local API, export the attachment path through Better BibTeX, and render the
attached PDFs to per-page markdown under <zettelkasten_root>/papers/<citekey>/.

Usage:
    uv run ingest.py 10.1111/jels.12413 10.1145/1273445.1273458 ...
    cat dois.txt | uv run ingest.py -

Reads config from ~/.config/denubis-academic-research/config.toml. Halts with a
clear error if the config is missing or Zotero is not reachable.

Per the using-bibliography SKILL.md and ~/zettelkasten/AGENTS.md:
  - Reads only from Zotero. Never fetches papers from the internet.
  - Skips items missing a PDF attachment with a warning, not a fabrication.
  - Renders deterministically — re-running on the same PDF produces the same
    output. Use --force to re-render even if the cached render is current;
    --force-ocr also re-renders, starting the cascade at the OCR tier.
"""

# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf4llm", "httpx", "docling", "easyocr"]
# [tool.ty.environment]
# python-version = "3.11"
# root = ["."]  # resolve the sibling modules, as uv run does
# ///

import argparse
import hashlib
import json
import sys
from collections import Counter
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Literal

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bbt import parse_attachment_paths
from renderer import (
    NeedsMocr,
    extraction_label,
    mocr_server,
    render_attachment,
    render_metadata_is_current,
)
from zotero_connection import CONFIG_PATH, call_bbt, require_zotero
from zotero_connection import load_config as load_settings
from zotero_local_api import (
    LibrarySearch,
    item_citekey,
    item_library,
    search_doi_items,
    warn_unsearched_libraries,
)

# What became of one DOI.
Outcome = Literal["rendered", "cached", "failed"]


def load_config() -> dict:
    """The zettelkasten root, and the [mocr] settings when they are given."""
    settings = load_settings(CONFIG_PATH)
    result: dict = {"zettelkasten_root": settings["zettelkasten_root"]}
    mocr = settings.get("mocr")
    if isinstance(mocr, dict) and mocr.get("repo"):
        result["mocr"] = {
            "repo": Path(mocr["repo"]).expanduser(),
            "port": int(mocr["port"]) if "port" in mocr else None,
            "startup_timeout": float(mocr.get("startup_timeout", 300)),
        }
    return result


def rpc(method: str, params: list, timeout: float = 30.0):
    return call_bbt(httpx.post, method, params, timeout=timeout)


def probe_zotero() -> None:
    require_zotero(httpx.get)


def find_by_doi(doi: str) -> dict | None:
    """Locate an item in Zotero by exact DOI field; return its stock envelope.

    The stock local API is the only search that reaches the DOI field
    (`qmode=fields`, see zotero_local_api), and its envelope already carries
    the citekey and library name the rest of this script needs, so the first
    exact match is returned as-is. Better BibTeX is reached only later, for
    the export that carries the attachment path: its `item.search` errors on
    every query under Zotero 10 (BBT issue #3587) and never indexed DOI.

    No Crossref round trip. The old chain resolved the DOI to a first-author
    surname and searched that, which returned nothing whenever Crossref carried
    no author (Wiley chapter DOIs such as 10.1002/<book>.chN) and reported
    papers that ARE in Zotero as absent.

    A library that could not be searched is reported on stderr: an empty
    result over a partly unsearched corpus is inconclusive, not the
    "NOT FOUND" the caller prints.
    """
    found: LibrarySearch = search_doi_items(doi)
    warn_unsearched_libraries(found)
    want = doi.strip().lower()
    for item in found.items:
        data = item.get("data") or {}
        if (data.get("DOI") or "").strip().lower() == want:
            return item
    return None


def resolve_pdf(item: dict, library_map: dict[str, int]) -> Path | None:
    citekey = item_citekey(item)
    library_name = item_library(item)
    library_id = library_map.get(library_name)
    if library_id is None:
        raise RuntimeError(
            f"Library {library_name!r} not in user.groups response. "
            f"Known: {list(library_map)}"
        )
    bibs = rpc("item.export", [[citekey], "Better BibLaTeX", library_id])
    bib = bibs[0] if isinstance(bibs, list) else bibs
    paths = parse_attachment_paths(bib)
    return paths[0] if paths else None


def current_render_matches(out_dir: Path, pdf: Path) -> bool:
    meta = out_dir / "meta.json"
    if not (out_dir / "full.md").exists() or not meta.exists():
        return False
    try:
        m = json.loads(meta.read_text(encoding="utf-8"))
    except Exception:
        return False
    expected = hashlib.sha256(pdf.read_bytes()).hexdigest()[:16]
    return (
        isinstance(m, dict)
        and render_metadata_is_current(m)
        and m.get("sha256_prefix") == expected
    )


def render_pdf(
    pdf: Path,
    out_dir: Path,
    *,
    allow_mocr: bool = False,
    mocr_session=None,
    force_ocr: bool = False,
) -> dict:
    """Render an attachment; PDFs escalate through OCR, snapshots use HTML text.

    Returns the meta dict written to meta.json. Raises NeedsMocr if the cascade
    is exhausted and mocr is not enabled; RuntimeError if a render genuinely
    fails (including mocr).
    """
    return render_attachment(
        pdf,
        out_dir,
        allow_mocr=allow_mocr,
        mocr_session=mocr_session,
        force_ocr=force_ocr,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dois", nargs="*", help="DOIs to ingest. Use '-' to read from stdin."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-render even if cached output is current.",
    )
    parser.add_argument(
        "--allow-mocr",
        action="store_true",
        help="Permit GPU escalation to dots.mocr when the cascade cannot produce "
        "a usable render. Starts the vLLM server once and stops it after. "
        "Requires a [mocr] section in config.toml.",
    )
    parser.add_argument(
        "--force-ocr",
        action="store_true",
        help="Re-render through OCR even if the embedded text layer passes the "
        "quality gate: skips the text-layer tiers (with --allow-mocr, goes "
        "straight to dots.mocr). Implies --force.",
    )
    return parser


def _library_ids() -> dict[str, int]:
    """Better BibTeX's library id for each library name."""
    try:
        groups = rpc("user.groups", [])
    except Exception as e:
        sys.exit(f"user.groups failed: {e}")
    return {g["name"]: g["id"] for g in groups}


def _mocr_context(allow_mocr: bool, settings: dict | None) -> AbstractContextManager:
    """The dots.mocr server for the whole run, or nothing when it is not in use."""
    if not allow_mocr:
        return nullcontext(None)
    if not settings:
        print(
            "  --allow-mocr given but [mocr] is not configured in config.toml; "
            "escalation unavailable.",
            flush=True,
        )
        return nullcontext(None)
    return mocr_server(
        settings["repo"],
        port=settings["port"],
        startup_timeout=settings["startup_timeout"],
    )


def _find_attachment(doi: str, library_ids: dict[str, int]) -> tuple[str, Path] | None:
    """The citekey and attachment to render for `doi`; None, once reported, if none."""
    item = find_by_doi(doi)
    if item is None:
        print("  NOT FOUND in Zotero", flush=True)
        return None
    citekey = item_citekey(item)
    print(f"  cite key: {citekey}", flush=True)
    print(f"  library:  {item_library(item)}", flush=True)
    pdf = resolve_pdf(item, library_ids)
    if pdf is None:
        print("  no PDF or HTML snapshot attachment in this item", flush=True)
        return None
    if not pdf.is_file():
        print(f"  PDF path on disk missing: {pdf}", flush=True)
        return None
    return citekey, pdf


def _print_render(meta: dict, out: Path) -> None:
    label = meta["renderer"] + (" +OCR" if meta.get("ocr") else "")
    print(
        f"  rendered {meta['page_count']} pages via {label} "
        f"({extraction_label(meta)}) → {out}",
        flush=True,
    )
    for limitation in meta.get("limitations") or []:
        print(f"  limitation: {limitation}", flush=True)


def _ingest_one(
    doi: str,
    papers_dir: Path,
    library_ids: dict[str, int],
    *,
    args: argparse.Namespace,
    mocr_session,
) -> Outcome:
    """Find one paper and render it unless its render is current."""
    found = _find_attachment(doi, library_ids)
    if found is None:
        return "failed"
    citekey, pdf = found
    out = papers_dir / citekey
    # --force-ocr bypasses the cache too: a scan whose text layer passed the gate
    # has a CURRENT render and would never reach the OCR tier otherwise.
    force = args.force or args.force_ocr
    if not force and current_render_matches(out, pdf):
        print("  cache current — skipped (use --force to re-render)", flush=True)
        return "cached"
    meta = render_pdf(
        pdf,
        out,
        allow_mocr=args.allow_mocr,
        mocr_session=mocr_session,
        force_ocr=args.force_ocr,
    )
    _print_render(meta, out)
    return "rendered"


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    dois = args.dois
    if dois == ["-"]:
        dois = [line.strip() for line in sys.stdin if line.strip()]
    if not dois:
        parser.print_help()
        return 2

    cfg = load_config()
    papers_dir = cfg["zettelkasten_root"] / "papers"
    probe_zotero()
    library_ids = _library_ids()

    outcomes: Counter[Outcome] = Counter()
    with _mocr_context(args.allow_mocr, cfg.get("mocr")) as mocr_session:
        for doi in dois:
            print(f"\n=== {doi} ===", flush=True)
            try:
                outcome = _ingest_one(
                    doi, papers_dir, library_ids, args=args, mocr_session=mocr_session
                )
            except NeedsMocr as e:
                print(f"  NEEDS MOCR: {e}", flush=True)
                outcome = "failed"
            except Exception as e:
                print(f"  ERROR: {e}", flush=True)
                outcome = "failed"
            outcomes[outcome] += 1

    print(
        f"\n=== summary: {outcomes['rendered']} rendered, "
        f"{outcomes['cached']} cached, {outcomes['failed']} failed ==="
    )
    return 1 if outcomes["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

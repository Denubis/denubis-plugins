"""PDF -> per-page markdown with auto-escalation between renderers.

The cascade tries renderers in increasing cost/capability order and uses the
first one whose output passes a basic quality check:

  1. pymupdf4llm (AGPL-3, fast) - handles most papers with embedded text
  2. docling, no OCR (Apache-2.0, slower) - handles broken text layers
     and Unicode-replacement-character PDFs (e.g. Stephens 2000)
  3. docling + OCR (Apache-2.0, slowest, GPU-friendly) - handles scanned
     PDFs and old PDFWriter output with no text layer (e.g. Schraw 1994)

The quality check fails a render if either:
  - more than 30% of pages have <50 chars of stripped content, OR
  - U+FFFD ('replacement character') is more than 0.5% of all chars.

The 30% near-empty gate (was 50%) catches renders that silently drop a large
fraction of pages. Polanyi's Tacit Dimension came out of docling+OCR with 40 of
102 pages near-empty (39%) - ~46% of the book lost - yet passed the old 50%
gate; mocr read those same pages (3% near-empty). Clean renders sit at 0-3%.

If every renderer fails the quality check, render_pdf_with_fallback raises
RuntimeError - the caller decides whether to log-and-continue (ingest.py
treats it as a per-paper failure) or surface the error.

docling is lazy-imported: papers that pymupdf4llm handles cleanly never pay
docling's startup tax.
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

EMPTY_PAGE_CHAR_THRESHOLD = 50
# Tunable. 0.30 catches large-scale page loss (Polanyi docling+OCR at 39%) while
# clean renders (0-3% near-empty) pass comfortably. A render exceeding this is
# refused and escalated to mocr (see render_pdf_with_fallback / NeedsMocr).
EMPTY_PAGE_FRACTION_THRESHOLD = 0.30
REPLACEMENT_CHAR_RATIO_THRESHOLD = 0.005

# pymupdf4llm emits this placeholder for pages whose only content is an image
# (no text layer). Example: `**==> picture [480 x 720] intentionally omitted <==**`.
# The marker is ~50 chars - right at the EMPTY_PAGE_CHAR_THRESHOLD edge - so a
# page containing only one of these markers can sneak above the threshold and
# avoid escalation. Strip these before measuring "real" content length.
# Levenson 1973 (10.1037/h0035357) was the first paper that exposed this gap.
_PYMUPDF_PICTURE_MARKER_RE = re.compile(
    r"\*{0,2}\s*==>\s*picture\s*\[[^\]]*\]\s*intentionally\s*omitted\s*<==\s*\*{0,2}",
    re.IGNORECASE,
)

Progress = Callable[[str], None]
# 3 (0.19): meta.json gained the extraction record (`extraction`, `forced`,
# `limitations`). Every earlier record, whichever renderer wrote it, lacks it.
RENDER_VERSION = 3

# A page image covering at least this share of the page rectangle is counted
# as page-sized: the shape of a scan, where the text layer (if any) was laid
# over the picture by an OCR step rather than set by the document's author.
_PAGE_IMAGE_COVERAGE = 0.9
# Above this share of page-sized images the record says the text layer is
# likely third-party OCR; below it the count is reported without that reading.
_SCAN_MAJORITY = 0.5
_THIRD_PARTY_OCR = "the text layer is likely third-party OCR"


def render_metadata_is_current(meta: dict) -> bool:
    """A record is current only at the current render version, for every
    renderer. Pre-0.19 records carry no extraction record; older PDF renders
    may also hide OCR or merge text across physical pages."""
    return meta.get("render_version") == RENDER_VERSION


def describe_pdf(pdf: Path) -> dict:
    """What a reader should know about the source before trusting its text.

    Cheap observations only: the producer string, how many pages carry a
    page-sized image (the shape of a scan) and how many have no extractable
    text. These describe extraction; they never decide whether text may be
    quoted (design 2026-10-12, D3).
    """
    import pymupdf

    full_page_images = 0
    no_text = 0
    with pymupdf.open(pdf) as doc:
        producer = (doc.metadata or {}).get("producer") or ""
        page_count = len(doc)
        for page in doc:
            rect = page.rect
            page_area = rect.width * rect.height
            if page_area and any(
                _bbox_area(info.get("bbox")) >= _PAGE_IMAGE_COVERAGE * page_area
                for info in page.get_image_info()
            ):
                full_page_images += 1
            if not page.get_text("text").strip():
                no_text += 1
    return {
        "page_count": page_count,
        "producer": producer,
        "full_page_image_pages": full_page_images,
        "no_text_pages": no_text,
    }


def _bbox_area(bbox) -> float:
    if not bbox or len(bbox) != 4:
        return 0.0
    x0, y0, x1, y1 = bbox
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _describe_pdf_safely(pdf: Path) -> dict:
    """describe_pdf, with a failure recorded rather than raised: a render that
    succeeded is not thrown away because the description step could not run."""
    try:
        return describe_pdf(pdf)
    except Exception as error:
        # Any failure (pymupdf missing, unreadable file) becomes the record.
        return {"error": str(error) or type(error).__name__}


def _source_limitations(description: dict) -> list[str]:
    """What describe_pdf's output says against trusting the source's text."""
    if "error" in description:
        return [f"source could not be described: {description['error']}"]
    out: list[str] = []
    total = description.get("page_count") or 0
    imaged = description.get("full_page_image_pages") or 0
    if total and imaged:
        sentence = f"{imaged} of {total} pages carry a page-sized image"
        if imaged / total > _SCAN_MAJORITY:
            producer = description.get("producer") or "unknown"
            sentence += f"; {_THIRD_PARTY_OCR} (producer: {producer})"
        out.append(sentence)
    textless = description.get("no_text_pages") or 0
    if textless:
        noun = "page has" if textless == 1 else "pages have"
        out.append(f"{textless} {noun} no extractable text")
    return out


def limitations_for(description: dict | None, pages: list[str]) -> list[str]:
    """Advisory sentences for meta.json's `limitations`, from describe_pdf's
    output and the rendered pages. Pure; order is stable."""
    out = _source_limitations(description) if description else []
    fffd_pages = sum(1 for page in pages if "�" in page)
    if fffd_pages:
        noun = "page" if fffd_pages == 1 else "pages"
        out.append(f"replacement characters on {fffd_pages} {noun}")
    return out


def extraction_label(meta: dict) -> str:
    """`text-layer`, `ocr`, `ocr, forced` or `converted`, for status lines."""
    label = meta.get("extraction") or "unknown"
    if meta.get("forced"):
        label += ", forced"
    return label


def suggests_forced_ocr(meta: dict) -> bool:
    """True when the record reads an embedded text layer off what looks like a
    scan: the one case where `--force-ocr` may read the page better. Advice
    only; the reader's duty to check the source page is unchanged either way."""
    return meta.get("extraction") == "text-layer" and any(
        _THIRD_PARTY_OCR in limitation for limitation in meta.get("limitations") or []
    )


class _SnapshotText(HTMLParser):
    """Small HTML-to-text reader for Zotero snapshots; scripts stay out."""

    BLOCKS: ClassVar = {
        "article",
        "blockquote",
        "br",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "main",
        "p",
        "section",
        "tr",
    }

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        del attrs  # the parser always passes them; only the tag matters here
        if tag in {"script", "style", "svg", "template"}:
            self.hidden += 1
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "svg", "template"}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def render_snapshot(snapshot: Path, out_dir: Path) -> dict:
    """Render a Zotero HTML snapshot as one searchable markdown page."""
    parser = _SnapshotText()
    parser.feed(snapshot.read_text(encoding="utf-8", errors="replace"))
    text = "\n\n".join(
        line
        for line in (
            " ".join(part.split()) for part in "".join(parser.parts).splitlines()
        )
        if line
    )
    if not text:
        raise RuntimeError(f"snapshot contains no readable text: {snapshot}")
    return _write_outputs(
        [text],
        snapshot,
        out_dir,
        renderer="html.parser",
        ocr=False,
        attempts=[],
        extraction="converted",
        forced=False,
        limitations=[],
    )


def render_attachment(source: Path, out_dir: Path, **pdf_options) -> dict:
    """Render PDF/HTML natively; let Pandoc handle every other attachment."""
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return render_pdf_with_fallback(source, out_dir, **pdf_options)
    if suffix in {".html", ".htm"}:
        return render_snapshot(source, out_dir)
    try:
        result = subprocess.run(
            ["pandoc", str(source), "-t", "gfm", "--wrap=none"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise RuntimeError(
            f"pandoc could not render {source}: {detail.strip()}"
        ) from error
    if not result.stdout.strip():
        raise RuntimeError(f"pandoc produced no readable text for {source}")
    return _write_outputs(
        [result.stdout.strip()],
        source,
        out_dir,
        renderer="pandoc",
        ocr=False,
        attempts=[],
        extraction="converted",
        forced=False,
        limitations=[],
    )


def _strip_structural_markers(page_text: str) -> str:
    """Remove renderer-emitted placeholders so the quality heuristic counts
    real content, not bookkeeping. Currently only pymupdf4llm's
    `==> picture [WxH] intentionally omitted <==` marker."""
    return _PYMUPDF_PICTURE_MARKER_RE.sub("", page_text)


def _render_with_pymupdf4llm(pdf: Path) -> list[str]:
    import pymupdf
    import pymupdf4llm

    # Layout mode enables OCR by default. This tier must really be non-OCR;
    # scanned pages go through the explicitly labelled OCR tier below.
    with pymupdf.open(pdf) as doc:
        pages = pymupdf4llm.to_markdown(
            doc, page_chunks=True, use_ocr=False, header=True, footer=True
        )
        if len(pages) != len(doc) or any(
            page["metadata"]["page_number"] != number
            for number, page in enumerate(pages, start=1)
        ):
            raise RuntimeError(
                "PyMuPDF returned incomplete or misordered physical pages"
            )
    return [page["text"] for page in pages]


def _render_with_docling(
    pdf: Path, ocr: bool, *, full_page_ocr: bool = False
) -> list[str]:
    import pymupdf
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import EasyOcrOptions, PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.types.doc import ContentLayer, DocItemLabel

    # Pin EasyOCR explicitly: recent docling builds default to RapidOCR, which
    # downloads models from modelscope.cn at first use - unreliable from
    # outside China. EasyOCR ships its own English models via PyPI.
    ocr_kwargs: dict = {"lang": ["en"]}
    if full_page_ocr:
        # Docling's default OCR mode reads bitmap regions and KEEPS the PDF's
        # own text cells, so a scan's embedded OCR layer would be merged back
        # in. FULL_PAGE OCRs the page image and replaces that layer, which is
        # what --force-ocr is for. Verified on docling 2.130.0, 2026-10-12.
        from docling.datamodel.pipeline_options import OcrMode

        ocr_kwargs["mode"] = OcrMode.FULL_PAGE
    opts = PdfPipelineOptions(
        do_ocr=ocr,
        do_table_structure=True,
        ocr_options=EasyOcrOptions(**ocr_kwargs),
    )
    conv = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
    )
    # Whole-document conversion merges paragraphs across page boundaries;
    # page_no filters the merged item, not its text. Isolate pages before that
    # merge, and include furniture so printed page numbers remain available.
    with pymupdf.open(pdf) as source:
        page_count = len(source)
    pages = []
    for number in range(1, page_count + 1):
        doc = conv.convert(str(pdf), page_range=(number, number)).document
        if set(doc.pages) != {number}:
            raise RuntimeError(f"Docling did not return physical page {number}")
        pages.append(
            doc.export_to_markdown(
                labels=set(DocItemLabel),
                included_content_layers=set(ContentLayer),
                traverse_pictures=True,
            )
        )
    return pages


def quality_assessment(pages: list[str]) -> dict:
    if not pages:
        return {
            "verdict": "fail",
            "reasons": ["no pages produced"],
            "empty_pages": 0,
            "total_pages": 0,
            "fffd_count": 0,
            "total_chars": 0,
        }
    # Empty-page count uses content after stripping renderer markers, so a
    # marker-only page (image-only PDF page) correctly registers as empty.
    # FFFD count uses raw page text - the marker doesn't contain U+FFFD.
    empty_count = sum(
        1
        for p in pages
        if len(_strip_structural_markers(p).strip()) < EMPTY_PAGE_CHAR_THRESHOLD
    )
    empty_fraction = empty_count / len(pages)
    total_chars = sum(len(p) for p in pages)
    fffd_count = sum(p.count("�") for p in pages)
    fffd_ratio = fffd_count / total_chars if total_chars else 0.0

    reasons: list[str] = []
    if empty_fraction > EMPTY_PAGE_FRACTION_THRESHOLD:
        reasons.append(
            f"{empty_count}/{len(pages)} pages have <{EMPTY_PAGE_CHAR_THRESHOLD} chars"
        )
    if fffd_ratio > REPLACEMENT_CHAR_RATIO_THRESHOLD:
        reasons.append(f"{fffd_count} U+FFFD chars ({fffd_ratio:.2%} of {total_chars})")

    return {
        "verdict": "fail" if reasons else "pass",
        "reasons": reasons,
        "empty_pages": empty_count,
        "total_pages": len(pages),
        "fffd_count": fffd_count,
        "total_chars": total_chars,
    }


# dots.mocr's combined `_nohf.md` marks page boundaries with
# `<!-- ===== page N ===== -->`. We split on these to recover per-page text.
_MOCR_PAGE_MARKER_RE = re.compile(r"<!--\s*=+\s*page\s+\d+\s*=+\s*-->", re.IGNORECASE)
# dots.mocr embeds a full-page PNG atop each page as a markdown data-image
# (~86% of the file's bytes on COSMIN). Strip these so papers/ keeps only the
# OCR text — base64 bloat swamps the files and wrecks blockquote matching.
_MOCR_DATA_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*data:image/[^)]+\)")


def _strip_data_images(page: str) -> str:
    return _MOCR_DATA_IMAGE_RE.sub("", page)


def fold_mocr_markdown(nohf_text: str) -> list[str]:
    """Split a dots.mocr combined `_nohf.md` into per-page markdown, dropping
    embedded base64 page images.

    Content before the first page marker is document preamble and is dropped.
    Marker-less input is returned as a single page (defensive); empty input
    yields no pages. Replaces the throwaway converter hand-written for the
    Polanyi mocr render.
    """
    if not nohf_text.strip():
        return []
    parts = _MOCR_PAGE_MARKER_RE.split(nohf_text)
    # split() yields [preamble, page1, page2, ...]; with no marker it yields
    # the whole text as a single element.
    if len(parts) == 1:
        return [_strip_data_images(nohf_text).strip()]
    return [_strip_data_images(p).strip() for p in parts[1:]]


def _write_outputs(
    pages: list[str],
    source: Path,
    out_dir: Path,
    *,
    renderer: str,
    ocr: bool,
    attempts: list[dict],
    extraction: str,
    forced: bool,
    limitations: list[str],
    extra_meta: dict | None = None,
) -> dict:
    """Write pages/, full.md and meta.json.

    `extraction` is "text-layer", "ocr" or "converted"; `forced` says whether
    --force-ocr chose the tier; `limitations` is limitations_for's output.
    `renderer` and `ocr` stay as they were for existing readers.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(exist_ok=True)

    full_parts: list[str] = []
    for i, text in enumerate(pages, start=1):
        full_parts.append(f"\n\n<!-- page:{i} -->\n\n{text}")
        (pages_dir / f"{i:03d}.md").write_text(text, encoding="utf-8")
    (out_dir / "full.md").write_text("".join(full_parts), encoding="utf-8")

    meta: dict = {
        "render_version": RENDER_VERSION,
        "page_count": len(pages),
        "sha256_prefix": hashlib.sha256(source.read_bytes()).hexdigest()[:16],
        "renderer": renderer,
        "ocr": ocr,
        "extraction": extraction,
        "forced": forced,
        "limitations": list(limitations),
    }
    if source.suffix.lower() == ".pdf":
        meta["source_pdf"] = str(source)  # compatibility with existing renders
    else:
        meta["source_attachment"] = str(source)
    if len(attempts) > 1:
        chain = " -> ".join(
            f"{a['renderer']}{'+ocr' if a['ocr'] else ''}({a['verdict']})"
            for a in attempts
        )
        meta["renderer_note"] = f"escalated: {chain}"
    if extra_meta:
        meta.update(extra_meta)

    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


class NeedsMocr(Exception):
    """The cascade (pymupdf4llm -> docling -> docling+OCR) could not produce a
    usable render and mocr escalation was not enabled. Callers surface this as
    're-run with --allow-mocr'. Distinct from RuntimeError (a genuinely failed
    render, including mocr) so callers can message the two differently."""

    def __init__(self, pdf: Path, attempts: list[dict]):
        self.pdf = pdf
        self.attempts = attempts
        fracs = [
            a["empty_pages"] / a["total_pages"]
            for a in attempts
            if a.get("total_pages")
        ]
        frac = min(fracs) if fracs else None
        detail = (
            f" ({frac:.0%} of pages near-empty on the best attempt)"
            if frac is not None
            else ""
        )
        super().__init__(
            f"{pdf.name}: cascade could not produce a usable render{detail}. "
            "Re-run with --allow-mocr to escalate to dots.mocr (GPU OCR)."
        )


# --- mocr escalation tier (external GPU vLLM server) ----------------------
# The dots.mocr deploy is a stateful vLLM server (GPU + multi-GB model), driven
# by the deploy's own fish wrappers. We call those wrappers by path rather than
# reimplementing the vLLM command, so the deploy keeps owning its model path and
# flags. Heavy/slow/expensive, so this tier is confirm-gated (allow_mocr) and the
# server is started once per run and stopped on exit. Both wrappers take the
# server's port as `--port N`: a pinned [mocr].port, or else a free local port
# the operating system picks for this run. A run stops only what it started: the
# wrapper runs in its own process group, which holds fish, uv, vLLM and vLLM's
# engine workers, and the run signals that group and waits until it is empty.

# Seconds a started server gets to exit after SIGTERM, then after SIGKILL.
_STOP_GRACE_S = 30.0
_KILL_GRACE_S = 10.0


def _free_local_port() -> int:
    """A TCP port nothing is listening on at 127.0.0.1, chosen by the OS."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _free_gpu(_progress: Progress) -> None:
    """Release VRAM held by easyocr/docling before vLLM claims the GPU."""
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: S110 (best-effort VRAM release before vLLM)
        pass


class _MocrSession:
    """A live (or lazily-started) dots.mocr server. `.render(pdf)` returns
    (pages, source_md_path). Starts vLLM on first use: on the pinned `port`,
    reusing a server already running there, or with no pin on a free local
    port picked at start-up. The owning context manager stops it on exit only
    if this session started it, and then stops its whole process group."""

    def __init__(
        self,
        repo: Path,
        port: int | None,
        startup_timeout: float,
        progress: Progress,
    ):
        self.repo = Path(repo).expanduser()
        self.port = port
        self.startup_timeout = startup_timeout
        self.progress = progress
        # the wrapper this session started, if any
        self._proc: subprocess.Popen[bytes] | None = None

    def _server_up(self) -> bool:
        return (
            subprocess.run(
                ["curl", "-sf", f"http://localhost:{self.port}/v1/models"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        )

    def _ensure_server(self) -> None:
        if self.port is None:
            self.port = _free_local_port()
        elif self._server_up():
            self.progress(f"  reusing vLLM already running on :{self.port}")
            return
        serve = self.repo / "dots-serve.fish"
        if not serve.is_file():
            raise RuntimeError(
                f"mocr: {serve} not found — check [mocr].repo in config.toml"
            )
        # A server this session started that no longer answers is stopped
        # before another takes its place, so no started group goes untracked.
        self.stop()
        _free_gpu(self.progress)
        self.progress(
            f"  starting vLLM (dots.mocr) on :{self.port}; model load takes minutes..."
        )
        self._proc = subprocess.Popen(
            ["fish", str(serve), "--port", str(self.port)],
            cwd=str(self.repo),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        start = time.monotonic()
        try:
            while not self._server_up():
                if self._proc.poll() is not None:
                    raise RuntimeError(
                        "mocr: vLLM server exited during startup (check GPU/VRAM)"
                    )
                if time.monotonic() - start > self.startup_timeout:
                    raise RuntimeError(
                        f"mocr: server not ready within {self.startup_timeout:.0f}s"
                    )
                time.sleep(3)
        except BaseException:
            # A failed or interrupted start stops what it started before
            # raising: the caller may go on to another document and start again.
            self.stop()
            raise
        self.progress(f"  vLLM ready on :{self.port}")

    def render(self, pdf: Path) -> tuple[list[str], str | None]:
        self._ensure_server()
        outdir = Path(tempfile.mkdtemp(prefix="mocr-"))
        self.progress(f"  OCR via dots.mocr: {pdf.name}")
        subprocess.run(
            [
                "fish",
                str(self.repo / "dots-ocr.fish"),
                str(pdf),
                str(outdir),
                "--port",
                str(self.port),
            ],
            cwd=str(self.repo),
            check=True,
        )
        jsonls = list(outdir.glob("*.jsonl"))
        if not jsonls:
            raise RuntimeError(f"mocr: dots-ocr produced no .jsonl in {outdir}")
        subprocess.run(
            [
                "python3",
                str(self.repo / "tools" / "combine_markdown.py"),
                str(jsonls[0]),
            ],
            cwd=str(self.repo),
            check=True,
        )
        # combine writes <stem>_nohf.md at the outdir root; per-page _nohf files
        # live under the <stem>/ subdir, so a non-recursive glob picks the combined one.
        combined = list(outdir.glob("*_nohf.md"))
        if not combined:
            raise RuntimeError(f"mocr: no combined _nohf.md in {outdir}")
        text = combined[0].read_text(encoding="utf-8", errors="replace")
        return fold_mocr_markdown(text), str(combined[0])

    @staticmethod
    def _group_gone(wrapper: subprocess.Popen[bytes], within_s: float) -> bool:
        end = time.monotonic() + within_s
        while True:
            wrapper.poll()  # reap it: a zombie still counts as a member
            try:
                os.killpg(wrapper.pid, 0)
            except ProcessLookupError:
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)

    def stop(self) -> None:
        """Stop the server this session started, and nothing else: signal its
        process group and return once the group is empty."""
        if self._proc is None:
            return
        self.progress("  stopping vLLM (freeing VRAM)...")
        wrapper = self._proc
        group = wrapper.pid  # start_new_session made the wrapper its leader
        for sig, within_s in (
            (signal.SIGTERM, _STOP_GRACE_S),
            (signal.SIGKILL, _KILL_GRACE_S),
        ):
            try:
                os.killpg(group, sig)
            except ProcessLookupError:
                gone = True  # the group had already gone: nothing is left to stop
            else:
                gone = self._group_gone(wrapper, within_s)
            if gone:
                self._proc = None
                return
        raise RuntimeError(f"mocr: vLLM process group {group} survived SIGKILL")


@contextmanager
def mocr_server(
    repo: str | Path,
    *,
    port: int | None = None,
    startup_timeout: float = 300,
    progress: Progress = print,
):
    """Yield a lazily-started dots.mocr session. vLLM boots on first `.render()`
    on a free local port, or on a pinned `port` (reusing a server already
    there), and is stopped on exit only if this context started it — so an
    error or Ctrl-C still frees VRAM."""
    session = _MocrSession(Path(repo), port, startup_timeout, progress)
    try:
        yield session
    finally:
        session.stop()


@dataclass(frozen=True)
class _Tier:
    renderer: str
    ocr: bool
    run: Callable[[], list[str]]

    @property
    def label(self) -> str:
        return f"{self.renderer}{' +OCR' if self.ocr else ''}"


def _cascade(pdf: Path, *, force_ocr: bool) -> list[_Tier]:
    """The renderers to try, cheapest first."""
    if force_ocr:
        return [
            _Tier(
                "docling",
                True,
                lambda: _render_with_docling(pdf, ocr=True, full_page_ocr=True),
            )
        ]
    return [
        _Tier("pymupdf4llm", False, lambda: _render_with_pymupdf4llm(pdf)),
        _Tier("docling", False, lambda: _render_with_docling(pdf, ocr=False)),
        _Tier("docling", True, lambda: _render_with_docling(pdf, ocr=True)),
    ]


def _usable_pages(
    tier: _Tier, attempts: list[dict], progress: Progress
) -> list[str] | None:
    """The tier's pages, or None if it failed; what happened joins `attempts`."""
    attempt: dict = {"renderer": tier.renderer, "ocr": tier.ocr}
    attempts.append(attempt)
    progress(f"  trying {tier.label}...")
    try:
        pages = tier.run()
    except ImportError as e:
        progress(f"    {tier.label} not installed: {e}")
        attempt.update(verdict="import-error", error=str(e))
        return None
    except Exception as e:
        progress(f"    {tier.label} crashed: {e}")
        attempt.update(verdict="crashed", error=str(e))
        return None

    qa = quality_assessment(pages)
    attempt.update(qa)
    if qa["verdict"] != "pass":
        reasons = "; ".join(qa["reasons"])
        progress(f"    {tier.label} quality failed: {reasons}; escalating")
        return None
    progress(
        f"    {tier.label} OK: {qa['total_pages']} pages, "
        f"{qa['empty_pages']} near-empty, {qa['fffd_count']} U+FFFD"
    )
    return pages


def render_pdf_with_fallback(
    pdf: Path,
    out_dir: Path,
    progress: Progress = print,
    *,
    allow_mocr: bool = False,
    mocr_session=None,
    force_ocr: bool = False,
) -> dict:
    """Render a PDF to per-page markdown, escalating renderers on failure.

    Writes pages/NNN.md, full.md, and meta.json under out_dir. Returns the
    meta dict.

    force_ocr starts the cascade at the OCR tier, so an embedded text layer is
    never read even when it would pass the quality gate (a scan whose OCR layer
    is the one being doubted). With allow_mocr and a live session it goes
    straight to dots.mocr.

    On total cascade failure: if allow_mocr and a live mocr_session is supplied,
    escalate to dots.mocr (whose output is itself quality-checked); otherwise
    raise NeedsMocr. Raises RuntimeError if mocr is attempted and also fails.
    """
    description = _describe_pdf_safely(pdf)
    mocr_ready = allow_mocr and mocr_session is not None
    cascade = _cascade(pdf, force_ocr=force_ocr)
    if force_ocr:
        progress("  forced OCR: skipping the text-layer tiers")
        if mocr_ready:
            cascade = []

    attempts: list[dict] = []
    for tier in cascade:
        pages = _usable_pages(tier, attempts, progress)
        if pages is not None:
            return _write_outputs(
                pages,
                pdf,
                out_dir,
                renderer=tier.renderer,
                ocr=tier.ocr,
                attempts=attempts,
                extraction="ocr" if tier.ocr else "text-layer",
                forced=force_ocr,
                limitations=limitations_for(description, pages),
            )

    if mocr_ready:
        progress("  escalating to mocr (dots.mocr GPU OCR)...")
        pages, source_md = mocr_session.render(pdf)
        qa = quality_assessment(pages)
        attempts.append({"renderer": "mocr", "ocr": True, **qa})
        if qa["verdict"] != "pass":
            raise RuntimeError(
                f"mocr also failed for {pdf.name}: {'; '.join(qa['reasons'])}"
            )
        progress(
            f"    mocr OK: {qa['total_pages']} pages, {qa['empty_pages']} near-empty"
        )
        return _write_outputs(
            pages,
            pdf,
            out_dir,
            renderer="mocr",
            ocr=True,
            attempts=attempts,
            extraction="ocr",
            forced=force_ocr,
            limitations=limitations_for(description, pages),
            extra_meta={"source_md": source_md} if source_md else None,
        )

    raise NeedsMocr(pdf, attempts)

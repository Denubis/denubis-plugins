"""Tests for using-bibliography/ingest.py DOI resolution.

`find_by_doi` used to run DOI -> Crossref first-author surname -> BBT
`item.search` -> exact-DOI filter. That chain reported papers that ARE in
Zotero as absent whenever Crossref carried no author (Wiley chapter DOIs) or
the DOI belonged to a class Crossref answers thinly. It then searched the DOI
field through the stock local API but re-hydrated each citekey through BBT
`item.search`, which errors on every query under Zotero 10 (BBT issue #3587).
It now uses the stock envelope directly; BBT is reached only for the export
that carries the attachment path.

The network boundary is mocked; the live path is verified by running ingest.py
against a real DOI. The last section runs main() against a stand-in Zotero with the
renderer replaced: output, exit code, what is sent.
"""

from __future__ import annotations

import importlib.util
import io
import sys
from contextlib import nullcontext
from pathlib import Path

import httpx
import pytest
from zotero_stand_in import BBT_PATH, SKILL_DIR, StandInZotero, run_main

_INGEST = SKILL_DIR / "ingest.py"


def _load_ingest():
    spec = importlib.util.spec_from_file_location("ingest_under_test", _INGEST)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ingest_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


ingest = _load_ingest()

_DOI = "10.1002/9780470567333.ch7"
_CITEKEY = "collinsLanza2010Ch07RMLCAandLTA"


def _envelope(key, citekey, library, *, doi=_DOI):
    """A stock local API envelope for a group copy of the chapter."""
    return {
        "key": key,
        "library": {"type": "group", "id": 6624981, "name": library},
        "data": {
            "key": key,
            "itemType": "bookSection",
            "citationKey": citekey,
            "DOI": doi,
            "title": "Repeated-measures latent class analysis",
        },
    }


def _stub_doi_items(monkeypatch, items, failed_libraries=()):
    seen = {}

    def fake(doi):
        seen["doi"] = doi
        return ingest.LibrarySearch(
            items=tuple(items), failed_libraries=tuple(failed_libraries)
        )

    monkeypatch.setattr(ingest, "search_doi_items", fake)
    return seen


def _forbid_bbt(monkeypatch):
    def explode(method, *_a, **_k):
        raise AssertionError(f"BBT JSON-RPC {method!r} must not run during search")

    monkeypatch.setattr(ingest, "rpc", explode)


def test_find_by_doi_resolves_through_the_doi_field(monkeypatch):
    seen = _stub_doi_items(
        monkeypatch, [_envelope("YLIDC5RW", _CITEKEY, "2026-ailoc-stage1")]
    )
    _forbid_bbt(monkeypatch)

    out = ingest.find_by_doi(_DOI)

    assert out is not None
    assert ingest.item_citekey(out) == _CITEKEY
    assert ingest.item_library(out) == "2026-ailoc-stage1"
    # The DOI reached the field search unmangled: no surname substitution, no
    # last-segment fallback token.
    assert seen["doi"] == _DOI


def test_find_by_doi_no_longer_calls_crossref():
    # Structural: the Crossref helper is gone from the module, so the
    # empty-author DOI classes cannot silently reappear as a failure path.
    assert not hasattr(ingest, "crossref_first_author_family")


def test_find_by_doi_returns_none_when_the_field_search_is_empty(monkeypatch):
    _stub_doi_items(monkeypatch, [])
    _forbid_bbt(monkeypatch)
    assert ingest.find_by_doi("10.9999/absent") is None


def test_find_by_doi_rejects_a_hit_whose_doi_differs(monkeypatch):
    # qmode=fields is `contains`; the exact-DOI gate must still hold on the
    # way out.
    _stub_doi_items(monkeypatch, [_envelope("X", "someKey2010", "L", doi="10.1/o")])
    _forbid_bbt(monkeypatch)
    assert ingest.find_by_doi(_DOI) is None


def test_find_by_doi_matches_doi_case_insensitively(monkeypatch):
    _stub_doi_items(monkeypatch, [_envelope("X", "k2010", "L", doi=_DOI.upper())])
    _forbid_bbt(monkeypatch)
    assert ingest.find_by_doi(_DOI) is not None


def test_find_by_doi_warns_when_a_library_was_unsearchable(monkeypatch, capsys):
    # An empty result over a partly unsearched corpus is inconclusive, and the
    # warning is the only signal the batch caller gets before "NOT FOUND".
    _stub_doi_items(
        monkeypatch,
        [],
        failed_libraries=("http://localhost:23119/api/groups/14/items: timeout",),
    )
    _forbid_bbt(monkeypatch)

    assert ingest.find_by_doi(_DOI) is None
    assert "inconclusive" in capsys.readouterr().err


# --- main(): --force-ocr bypasses a current cache ---------------------------


def _run_main(monkeypatch, tmp_path, argv):
    zk = tmp_path / "zk"
    out = zk / "papers" / _CITEKEY
    out.mkdir(parents=True)
    (out / "full.md").write_text("cached")
    (out / "meta.json").write_text("{}")
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF")
    monkeypatch.setattr(ingest, "load_config", lambda: {"zettelkasten_root": zk})
    monkeypatch.setattr(ingest, "probe_zotero", lambda: None)
    monkeypatch.setattr(ingest, "rpc", lambda method, params, *_a, **_k: [])
    monkeypatch.setattr(
        ingest,
        "find_by_doi",
        lambda _doi: _envelope("YLIDC5RW", _CITEKEY, "2026-ailoc-stage1"),
    )
    monkeypatch.setattr(ingest, "resolve_pdf", lambda _item, _map: pdf)
    monkeypatch.setattr(ingest, "current_render_matches", lambda _o, _p: True)
    renders: list[dict] = []

    def fake_render(
        pdf_path, out_dir, *, allow_mocr=False, mocr_session=None, force_ocr=False
    ):
        renders.append({"allow_mocr": allow_mocr, "force_ocr": force_ocr})
        return {
            "page_count": 1,
            "renderer": "docling",
            "ocr": True,
            "extraction": "ocr",
            "forced": force_ocr,
        }

    monkeypatch.setattr(ingest, "render_pdf", fake_render)
    monkeypatch.setattr(sys, "argv", ["ingest.py", *argv])
    return ingest.main(), renders


def test_force_ocr_re_renders_a_current_cache(monkeypatch, tmp_path, capsys):
    code, renders = _run_main(monkeypatch, tmp_path, [_DOI, "--force-ocr"])
    assert code == 0
    assert renders == [{"allow_mocr": False, "force_ocr": True}]
    assert "(ocr, forced)" in capsys.readouterr().out


def test_current_cache_is_skipped_without_a_force_flag(monkeypatch, tmp_path):
    """Positive control: the cache check still short-circuits."""
    code, renders = _run_main(monkeypatch, tmp_path, [_DOI])
    assert code == 0
    assert renders == []


def test_resolve_pdf_exports_the_envelope_copy_by_library_name(monkeypatch):
    # The export still goes through BBT (it carries the attachment path), keyed
    # by the citekey and the BBT library id that user.groups maps the
    # envelope's library NAME to.
    item = _envelope("YLIDC5RW", _CITEKEY, "2026-ailoc-stage1")
    calls = []

    def fake_rpc(method, params, *_a, **_k):
        calls.append((method, params))
        return [
            "@incollection{k,\n  file = {PDF:/papers/collins.pdf:application/pdf}\n}"
        ]

    monkeypatch.setattr(ingest, "rpc", fake_rpc)

    pdf = ingest.resolve_pdf(item, {"2026-ailoc-stage1": 7})

    assert pdf == Path("/papers/collins.pdf")
    assert calls == [("item.export", [[_CITEKEY], "Better BibLaTeX", 7])]


# --- main() against a stand-in Zotero ---------------------------------------

LIBRARY = "2026-ailoc-stage1"
ITEMS = "/api/users/0/items"
FOUND = f"\n=== {_DOI} ===\n  cite key: {_CITEKEY}\n  library:  {LIBRARY}\n"


class _World:
    """A config file, a stand-in Zotero holding one paper, and a fake renderer."""

    def __init__(self, tmp_path, monkeypatch):
        self.pdf = tmp_path / "collins.pdf"
        self.pdf.write_bytes(b"%PDF")
        self.out = tmp_path / "papers" / _CITEKEY
        self.config = tmp_path / "config.toml"
        self.config.write_text(f'zettelkasten_root = "{tmp_path}"\n')
        monkeypatch.setattr(ingest, "CONFIG_PATH", self.config)
        self.zotero = StandInZotero.install(monkeypatch)
        self.zotero.answer("GET", "/api/users/0/groups", [])
        self.zotero.answer("GET", ITEMS, [_envelope("K", _CITEKEY, LIBRARY)])
        self.export(f"file = {{PDF:{self.pdf}:application/pdf}}")
        self.renders = []
        self.meta: dict | Exception = {
            "page_count": 12,
            "renderer": "docling",
            "ocr": True,
            "extraction": "ocr",
            "limitations": ["2 pages without text"],
        }
        monkeypatch.setattr(ingest, "render_attachment", self._render)

    def export(self, field):
        self.zotero.answer_rpc(
            {
                "user.groups": [{"id": 7, "name": LIBRARY}],
                "item.export": [f"@incollection{{k,\n  {field}\n}}"],
            }
        )

    def _render(self, pdf, out_dir, **options):
        self.renders.append((pdf, out_dir, options))
        if isinstance(self.meta, Exception):
            raise self.meta
        return self.meta


@pytest.fixture
def world(tmp_path, monkeypatch):
    return _World(tmp_path, monkeypatch)


def _summary(rendered, cached, failed):
    return f"\n=== summary: {rendered} rendered, {cached} cached, {failed} failed ===\n"


def test_main_renders_a_paper(world, monkeypatch, capsys):
    assert run_main(monkeypatch, ingest, _DOI) == 0
    assert capsys.readouterr() == (
        f"{FOUND}"
        f"  rendered 12 pages via docling +OCR (ocr) → {world.out}\n"
        "  limitation: 2 pages without text\n" + _summary(1, 0, 0),
        "",
    )
    options = {"allow_mocr": False, "mocr_session": None, "force_ocr": False}
    assert world.renders == [(world.pdf, world.out, options)]
    assert world.zotero.requests() == [
        ("GET", "/connector/ping", 3),
        ("POST", BBT_PATH, 30),
        ("GET", "/api/users/0/groups", 30),
        ("GET", ITEMS, 30),
        ("POST", BBT_PATH, 30),
    ]
    assert [body["method"] for body in world.zotero.bodies(BBT_PATH)] == [
        "user.groups",
        "item.export",
    ]


def test_main_reads_dois_from_stdin(world, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{_DOI}\n\n  10.9999/absent \n"))
    assert run_main(monkeypatch, ingest, "-") == 1
    out = capsys.readouterr().out
    assert "\n=== 10.9999/absent ===\n  NOT FOUND in Zotero\n" in out
    assert out.endswith(_summary(1, 0, 1))


def test_main_without_dois_prints_help(world, monkeypatch, capsys):
    assert run_main(monkeypatch, ingest) == 2
    assert capsys.readouterr().out.startswith("usage: ")
    assert world.zotero.sent == []


def test_main_item_without_an_attachment(world, monkeypatch, capsys):
    world.export("title = {t}")
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr().out == (
        f"{FOUND}  no PDF or HTML snapshot attachment in this item\n"
        + _summary(0, 0, 1)
    )


def test_main_attachment_missing_on_disk(world, monkeypatch, capsys):
    world.pdf.unlink()
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr().out == (
        f"{FOUND}  PDF path on disk missing: {world.pdf}\n" + _summary(0, 0, 1)
    )


@pytest.mark.parametrize(("argv", "renders"), [((), 0), (("--force",), 1)])
def test_main_current_render(world, monkeypatch, capsys, argv, renders):
    monkeypatch.setattr(ingest, "current_render_matches", lambda _out, _pdf: True)
    assert run_main(monkeypatch, ingest, _DOI, *argv) == 0
    assert len(world.renders) == renders
    out = capsys.readouterr().out
    assert ("  cache current — skipped (use --force to re-render)\n" in out) is (
        renders == 0
    )
    assert out.endswith(_summary(renders, 1 - renders, 0))


@pytest.mark.parametrize(
    ("error", "label"),
    [
        (ingest.NeedsMocr(Path("collins.pdf"), []), "NEEDS MOCR"),
        (RuntimeError("broken PDF"), "ERROR"),
    ],
)
def test_main_render_failure_does_not_stop_the_rest(
    world, monkeypatch, capsys, error, label
):
    world.meta = error
    assert run_main(monkeypatch, ingest, _DOI, "10.9999/absent") == 1
    assert capsys.readouterr().out == (
        f"{FOUND}  {label}: {error}\n"
        "\n=== 10.9999/absent ===\n  NOT FOUND in Zotero\n" + _summary(0, 0, 2)
    )


def test_main_library_unknown_to_better_bibtex(world, monkeypatch, capsys):
    world.zotero.answer_rpc({"user.groups": []})
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert (
        f"  ERROR: Library {LIBRARY!r} not in user.groups response. Known: []\n"
        in capsys.readouterr().out
    )


def test_main_better_bibtex_error_stops_the_run(world, monkeypatch, capsys):
    world.zotero.answer_rpc({"user.groups": RuntimeError("boom")})
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr() == ("", "user.groups failed: boom\n")


def test_main_mocr_session_reaches_the_renderer(world, monkeypatch, tmp_path):
    with world.config.open("a") as config:
        config.write(f'[mocr]\nrepo = "{tmp_path}"\nport = 8123\n')
    started = []

    def fake_server(repo, *, port, startup_timeout):
        started.append((repo, port, startup_timeout))
        return nullcontext("session")

    monkeypatch.setattr(ingest, "mocr_server", fake_server)
    assert run_main(monkeypatch, ingest, _DOI, "--allow-mocr") == 0
    assert started == [(tmp_path, 8123, 300.0)]
    options = {"allow_mocr": True, "mocr_session": "session", "force_ocr": False}
    assert world.renders == [(world.pdf, world.out, options)]


def test_main_mocr_asked_for_but_not_configured(world, monkeypatch, capsys):
    assert run_main(monkeypatch, ingest, _DOI, "--allow-mocr") == 0
    assert capsys.readouterr().out.startswith(
        "  --allow-mocr given but [mocr] is not configured in config.toml; "
        "escalation unavailable.\n"
    )


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            httpx.ConnectError("refused"),
            "Zotero local API not reachable on "
            "http://localhost:23119/connector/ping (refused).\n"
            "Start Zotero (e.g. `flatpak run org.zotero.Zotero`) and retry.\n",
        ),
        ("Something else", "Zotero ping returned unexpected body: Something else\n"),
    ],
)
def test_main_without_zotero(world, monkeypatch, capsys, answer, message):
    world.zotero.answer("GET", "/connector/ping", answer)
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr() == ("", message)


def test_main_without_a_config_file(world, monkeypatch, capsys):
    world.config.unlink()
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr().err == (
        f"Config missing: {world.config}\n"
        "Create it with at minimum:\n"
        '    zettelkasten_root = "~/zettelkasten"\n'
    )
    assert world.zotero.sent == []


def test_main_with_a_missing_zettelkasten(world, monkeypatch, capsys, tmp_path):
    world.config.write_text(f'zettelkasten_root = "{tmp_path / "gone"}"\n')
    assert run_main(monkeypatch, ingest, _DOI) == 1
    assert capsys.readouterr().err == (
        f"zettelkasten_root does not exist on disk: {tmp_path / 'gone'}\n"
        "Create the directory first; this script will not create it silently.\n"
    )

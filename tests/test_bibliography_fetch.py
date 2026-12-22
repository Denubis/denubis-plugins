"""Tests for plugins/denubis-academic/skills/using-bibliography/fetch.py.

Covers the functional core: resolve_target (human group + collection names ->
numeric groupID + collectionKey, the step that used to be improvised as a
fragile multi-line `python3 -c` block in bash) and parse_add_item_response
(the add-item-by-id contract: 200 success vs 400/404/500 plain-text errors). The
last section runs main() against a stand-in Zotero: output, exit code, what is sent.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys

import httpx
import pytest
from zotero_stand_in import LOOKUP_LIBRARIES, SKILL_DIR, StandInZotero, run_main

_FETCH = SKILL_DIR / "fetch.py"


def _load_fetch():
    spec = importlib.util.spec_from_file_location("fetch_under_test", _FETCH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fetch_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


fetch = _load_fetch()


# Shape mirrors GET /api/plus/libraries (addon.ts GetLibrariesEndpoint):
# My Library is type "user" with no groupID; groups carry a groupID.
LIBRARIES = [
    {
        "type": "user",
        "libraryID": 1,
        "name": "My Library",
        "collections": [
            {"key": "AAA", "name": "Bayesian", "parentKey": None},
        ],
    },
    {
        "type": "group",
        "libraryID": 99,
        "groupID": 6549571,
        "name": "2026-example-library-1",
        "collections": [
            {"key": "EXKEY", "name": "Bayesian / Methods", "parentKey": None},
            {"key": "OTHER", "name": "Drafts", "parentKey": None},
        ],
    },
    {
        "type": "group",
        "libraryID": 100,
        "groupID": 5224649,
        "name": "Dup",
        "collections": [
            {"key": "D1", "name": "Shared", "parentKey": None},
            {"key": "D2", "name": "Shared", "parentKey": "D1"},
        ],
    },
]


# --- resolve_target ---------------------------------------------------------


def test_resolves_group_by_name_and_collection_by_name():
    r = fetch.resolve_target(
        LIBRARIES,
        group="2026-example-library-1",
        collection="Bayesian / Methods",
    )
    assert r.group_id == 6549571
    assert r.collection_key == "EXKEY"
    assert r.collection_name == "Bayesian / Methods"
    assert r.library_name == "2026-example-library-1"


def test_resolves_my_library_when_group_none():
    r = fetch.resolve_target(LIBRARIES, group=None, collection="Bayesian")
    assert r.group_id is None
    assert r.library_name == "My Library"
    assert r.collection_key == "AAA"


def test_resolves_my_library_by_name_case_insensitive():
    r = fetch.resolve_target(LIBRARIES, group="my library", collection=None)
    assert r.group_id is None
    assert r.library_name == "My Library"


def test_resolves_group_by_numeric_id():
    r = fetch.resolve_target(LIBRARIES, group="6549571", collection="Drafts")
    assert r.group_id == 6549571
    assert r.collection_key == "OTHER"


def test_no_collection_requested_yields_no_key():
    r = fetch.resolve_target(LIBRARIES, group="6549571", collection=None)
    assert r.group_id == 6549571
    assert r.collection_key is None
    assert r.collection_name is None


def test_collection_match_is_case_insensitive():
    r = fetch.resolve_target(
        LIBRARIES, group="6549571", collection="bayesian / methods"
    )
    assert r.collection_key == "EXKEY"


def test_group_not_found_raises_and_lists_groups():
    with pytest.raises(fetch.ResolutionError) as ei:
        fetch.resolve_target(LIBRARIES, group="Nonexistent", collection=None)
    msg = str(ei.value)
    assert "Nonexistent" in msg
    # the available groups should be surfaced to the operator
    assert "2026-example-library-1" in msg


def test_collection_not_found_lists_available():
    with pytest.raises(fetch.ResolutionError) as ei:
        fetch.resolve_target(LIBRARIES, group="6549571", collection="Nope")
    msg = str(ei.value)
    assert "Nope" in msg
    assert "Drafts" in msg  # available collections listed


def test_ambiguous_collection_name_raises():
    with pytest.raises(fetch.ResolutionError) as ei:
        fetch.resolve_target(LIBRARIES, group="Dup", collection="Shared")
    assert "ambiguous" in str(ei.value).lower()


# --- parse_add_item_response ------------------------------------------------


def test_parse_success_returns_items():
    body = json.dumps(
        {
            "status": "success",
            "addedCount": 1,
            "titles": ["A Title"],
            "items": [{"title": "A Title", "key": "K1", "pdf": "present"}],
        }
    )
    r = fetch.parse_add_item_response(200, body, "application/json")
    assert r["addedCount"] == 1
    assert r["items"][0]["pdf"] == "present"


def test_parse_400_raises_with_server_message():
    with pytest.raises(fetch.FetchError) as ei:
        fetch.parse_add_item_response(
            400,
            "Error: No collection with key X in the target library",
            "text/plain",
        )
    assert "No collection with key" in str(ei.value)


def test_parse_404_raises_with_server_message():
    with pytest.raises(fetch.FetchError) as ei:
        fetch.parse_add_item_response(
            404, "Failed to find or save any items.", "text/plain"
        )
    assert "Failed to find or save" in str(ei.value)


def test_parse_non_json_200_raises():
    with pytest.raises(fetch.FetchError):
        fetch.parse_add_item_response(200, "not json at all", "text/plain")


# --- should_render -----------------------------------------------------------


def test_should_render_present():
    assert fetch.should_render("present") is True


def test_should_render_fetched():
    assert fetch.should_render("fetched") is True


def test_should_render_unavailable():
    # item added but no PDF on disk — nothing to render
    assert fetch.should_render("unavailable") is False


def test_should_render_error():
    assert fetch.should_render("error") is False


def test_should_render_unknown_status():
    assert fetch.should_render("") is False
    assert fetch.should_render("something-new") is False


def test_renderable_dois_filters_to_pdf_bearing_items():
    # Given add-item results keyed by DOI, only DOIs whose item has a
    # renderable PDF should be selected for the render pass.
    results = {
        "10.1/present": {"items": [{"key": "A", "pdf": "present"}]},
        "10.2/unavailable": {"items": [{"key": "B", "pdf": "unavailable"}]},
        "10.3/fetched": {"items": [{"key": "C", "pdf": "fetched"}]},
        "10.4/empty": {"items": []},
    }
    assert fetch.renderable_dois(results) == ["10.1/present", "10.3/fetched"]


# --- main() against a stand-in Zotero ---------------------------------------

GROUP_LISTING = (
    "'SARDI Lecture' (groupID 6627731), 'Number Clash' (groupID 33), "
    "'Twice' (groupID 700), 'twice' (groupID 701)"
)
ADD_PATH = "/api/plus/add-item-by-id"
DOI = "10.1000/one"
PREVIEW_NOTE = (
    "\n"
    "Preview only (no write). add-item-by-id does NOT dedup — confirm each\n"
    "identifier is absent from Zotero first, then re-run with --fetch to write.\n"
)


def _added(pdf):
    item = {"title": "A Title", "key": "NEW12345", "pdf": pdf}
    return {"status": "success", "addedCount": 1, "titles": [], "items": [item]}


@pytest.fixture
def zotero(monkeypatch):
    stand_in = StandInZotero.install(monkeypatch)
    stand_in.answer("GET", "/api/plus/libraries", {"libraries": LOOKUP_LIBRARIES})
    stand_in.answer("POST", ADD_PATH, _added("present"))
    return stand_in


@pytest.fixture
def renders(monkeypatch):
    """Record each render command; the exit codes to give are in `renders.codes`."""

    class Renders(list):
        codes: tuple[int, ...] = (0,)

    recorded = Renders()

    def fake_run(cmd, *, check):
        recorded.append(cmd)
        return subprocess.CompletedProcess(cmd, recorded.codes[len(recorded) - 1])

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    return recorded


@pytest.mark.parametrize(
    ("group", "sent_group"),
    [
        ((), {}),
        (("--group", "My Library"), {}),
        (("--group", "my library"), {}),
        (("--group", "sardi lecture"), {"groupID": 6627731}),
        (("--group", "6627731"), {"groupID": 6627731}),
        (("--group", "33"), {"groupID": 33}),
    ],
)
def test_main_group_lookup(zotero, renders, monkeypatch, group, sent_group):
    code = run_main(monkeypatch, fetch, *group, "--fetch", "--no-render", DOI)
    assert code == 0
    assert zotero.bodies(ADD_PATH) == [{"identifier": DOI, **sent_group}]


@pytest.mark.parametrize(
    ("group", "message"),
    [
        (
            "TWICE",
            "Group name 'TWICE' is ambiguous (2 matches, groupIDs [700, 701]). "
            "Pass the numeric groupID instead.",
        ),
        # The user library answers to "My Library" only, and 51 is a libraryID.
        ("Personal", f"No group named 'Personal'. Available groups: {GROUP_LISTING}"),
        ("51", f"No group with ID 51. Available: {GROUP_LISTING}"),
    ],
)
def test_main_group_that_cannot_be_resolved(
    zotero, monkeypatch, capsys, group, message
):
    assert run_main(monkeypatch, fetch, "--group", group, "--fetch", DOI) == 1
    assert capsys.readouterr() == ("", f"Target resolution failed: {message}\n")
    assert zotero.bodies(ADD_PATH) == []


@pytest.mark.parametrize(
    ("group", "message"),
    [
        ((), "No user library ('My Library') in the /libraries response."),
        (
            ("--group", "Nope"),
            "No group named 'Nope'. Available groups: (no group libraries)",
        ),
    ],
)
def test_main_with_no_libraries(zotero, monkeypatch, capsys, group, message):
    zotero.answer("GET", "/api/plus/libraries", {"libraries": []})
    assert run_main(monkeypatch, fetch, *group, DOI) == 1
    assert capsys.readouterr().err == f"Target resolution failed: {message}\n"


def test_main_preview_writes_nothing(zotero, monkeypatch, capsys):
    argv = ("--group", "SARDI Lecture", "--collection", "lecture", DOI)
    assert run_main(monkeypatch, fetch, *argv) == 0
    assert capsys.readouterr() == (
        "=== resolved target ===\n"
        "  library:    SARDI Lecture (groupID 6627731)\n"
        "  collection: Lecture (key BBB)\n"
        "  identifiers: ['10.1000/one']\n" + PREVIEW_NOTE,
        "",
    )
    assert zotero.requests() == [
        ("GET", "/api/plus", 3),
        ("GET", "/api/plus/libraries", 8),
    ]


def test_main_preview_of_the_library_root(zotero, monkeypatch, capsys):
    assert run_main(monkeypatch, fetch, DOI) == 0
    assert capsys.readouterr().out == (
        "=== resolved target ===\n"
        "  library:    Personal (My Library)\n"
        "  collection: (library root — no collection)\n"
        "  identifiers: ['10.1000/one']\n" + PREVIEW_NOTE
    )


def test_main_fetches_then_renders(zotero, renders, monkeypatch, capsys):
    argv = ("--collection-key", "AAA", "--allow-mocr", "--fetch", DOI)
    assert run_main(monkeypatch, fetch, *argv) == 0
    assert capsys.readouterr().out == (
        "=== resolved target ===\n"
        "  library:    Personal (My Library)\n"
        "  collection: (explicit key) (key AAA)\n"
        "  identifiers: ['10.1000/one']\n"
        "\n"
        "=== fetch 10.1000/one ===\n"
        "  added: 'A Title' (key NEW12345) pdf=present\n"
        "\n"
        "=== render ['10.1000/one'] (via ingest.py) ===\n"
        "\n"
        "=== summary: 1 fetched, 0 failed, render ok ===\n"
    )
    assert zotero.requests()[-1] == ("POST", ADD_PATH, 60)
    assert zotero.bodies(ADD_PATH) == [{"identifier": DOI, "collectionKey": "AAA"}]
    assert renders == [["uv", "run", str(SKILL_DIR / "ingest.py"), "--allow-mocr", DOI]]


def test_main_exits_1_when_the_render_fails_twice(zotero, renders, monkeypatch, capsys):
    renders.codes = (1, 1)
    assert run_main(monkeypatch, fetch, "--fetch", DOI) == 1
    assert len(renders) == 2
    assert capsys.readouterr().out.endswith(
        "\n=== summary: 1 fetched, 0 failed, render FAILED ===\n"
    )


def test_main_render_that_succeeds_on_the_second_try(zotero, renders, monkeypatch):
    renders.codes = (1, 0)
    assert run_main(monkeypatch, fetch, "--fetch", DOI) == 0
    assert len(renders) == 2


def test_main_no_render_says_what_it_skipped(zotero, renders, monkeypatch, capsys):
    assert run_main(monkeypatch, fetch, "--fetch", "--no-render", DOI) == 0
    assert capsys.readouterr().out.endswith(
        "\n--no-render: skipping render of ['10.1000/one']\n"
        "\n=== summary: 1 fetched, 0 failed ===\n"
    )
    assert renders == []


def test_main_item_without_a_pdf_is_not_rendered(zotero, renders, monkeypatch, capsys):
    zotero.answer("POST", ADD_PATH, _added("unavailable"))
    assert run_main(monkeypatch, fetch, "--fetch", DOI) == 0
    assert capsys.readouterr().out.endswith(
        "  added: 'A Title' (key NEW12345) pdf=unavailable\n"
        "    -> no PDF on disk; attach via the Zotero connector, then render.\n"
        "\nNothing to render — no PDF landed on disk for the fetched items.\n"
        "\n=== summary: 1 fetched, 0 failed ===\n"
    )
    assert renders == []


def test_main_one_failure_does_not_stop_the_rest(zotero, renders, monkeypatch, capsys):
    replies = {
        "10.1000/empty": {"status": "success", "items": []},
        DOI: _added("present"),
    }
    zotero.answer("POST", ADD_PATH, lambda sent: replies[sent.body["identifier"]])
    assert run_main(monkeypatch, fetch, "--fetch", "10.1000/empty", DOI) == 1
    out = capsys.readouterr().out
    assert "=== fetch 10.1000/empty ===\n  no items added\n" in out
    assert out.endswith("\n=== summary: 1 fetched, 1 failed, render ok ===\n")
    assert [cmd[-1] for cmd in renders] == [DOI]


def test_main_refused_fetch_exits_1(zotero, renders, monkeypatch, capsys):
    zotero.answer("POST", ADD_PATH, "Failed to find or save any items.", status=404)
    assert run_main(monkeypatch, fetch, "--fetch", DOI) == 1
    assert capsys.readouterr().out.endswith(
        "  ERROR: add-item-by-id failed (404): Failed to find or save any items.\n"
        "\n=== summary: 0 fetched, 1 failed ===\n"
    )
    assert renders == []


def test_main_refuses_both_collection_options(zotero, monkeypatch, capsys):
    argv = ("--collection", "Reading", "--collection-key", "AAA", DOI)
    assert run_main(monkeypatch, fetch, *argv) == 1
    assert capsys.readouterr().err == (
        "Pass either --collection (resolve by name) or --collection-key "
        "(explicit), not both.\n"
    )
    assert zotero.sent == []


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            httpx.ConnectError("refused"),
            "zotero-api-plus not reachable on http://localhost:23119/api/plus "
            "(refused).\n"
            "The fetch path requires Zotero running with the zotero-api-plus "
            "plugin (v0.3.0+). Without it, add papers via the Zotero connector.\n",
        ),
        (
            "No endpoint found",
            "zotero-api-plus capability probe returned unexpected body: "
            "'No endpoint found'\nExpected the plugin's running banner.\n",
        ),
    ],
)
def test_main_without_zotero_api_plus(zotero, monkeypatch, capsys, answer, message):
    zotero.answer("GET", "/api/plus", answer)
    assert run_main(monkeypatch, fetch, DOI) == 1
    assert capsys.readouterr() == ("", message)

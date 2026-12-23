"""Tests for plugins/denubis-academic/skills/using-bibliography/copy_item.py.

Covers the functional core: resolve_copy_target (a human library name -> the
numeric **libraryID** copy-item needs, which is a different number space from
the groupID that add-item-by-id takes), build_copy_payload, and
parse_copy_response (the copy-item contract: 200 success vs structured
{ok:false, code, message} failures vs plain-text resolution failures). The last
section runs main() against a stand-in Zotero: output, exit code, what is sent.

Every expected value below is written literally in the test. Nothing is
imported from copy.py to compare against, so a change to its constants makes
these fail rather than silently agreeing with itself.
"""

from __future__ import annotations

import json

import httpx
import pytest
from script_loader import load_script
from zotero_stand_in import LOOKUP_LIBRARIES, SKILL_DIR, StandInZotero, run_main

_COPY = SKILL_DIR / "copy_item.py"


copy_mod = load_script("copy_under_test", _COPY)


# Shape mirrors GET /api/plus/libraries (addon.ts GetLibrariesEndpoint).
# Note libraryID and groupID differ: the SARDI-style group below has
# libraryID 33 and groupID 6627731, which is exactly the confusion this
# module's resolution exists to prevent.
LIBRARIES = [
    {
        "type": "user",
        "libraryID": 1,
        "name": "My Library",
        "collections": [{"key": "AAA", "name": "Reading", "parentKey": None}],
    },
    {
        "type": "group",
        "libraryID": 33,
        "groupID": 6627731,
        "name": "2026-SARDI-LLM-Lecture",
        "collections": [
            {"key": "BBB", "name": "Lecture", "parentKey": None},
            {"key": "CCC", "name": "Dupe", "parentKey": None},
            {"key": "DDD", "name": "Dupe", "parentKey": "BBB"},
        ],
    },
]


class TestFindLibrary:
    def test_none_resolves_to_my_library(self):
        assert copy_mod.find_library(LIBRARIES, None)["libraryID"] == 1

    def test_my_library_by_name_case_insensitive(self):
        assert copy_mod.find_library(LIBRARIES, "my library")["libraryID"] == 1

    def test_group_by_exact_name(self):
        assert (
            copy_mod.find_library(LIBRARIES, "2026-SARDI-LLM-Lecture")["libraryID"]
            == 33
        )

    def test_digits_prefer_group_id_over_library_id(self):
        # 6627731 is the groupID of the library whose libraryID is 33.
        assert copy_mod.find_library(LIBRARIES, "6627731")["libraryID"] == 33

    def test_digits_fall_back_to_library_id(self):
        assert copy_mod.find_library(LIBRARIES, "33")["libraryID"] == 33

    def test_unknown_name_raises_and_lists_available(self):
        with pytest.raises(copy_mod.ResolutionError) as e:
            copy_mod.find_library(LIBRARIES, "nope")
        assert "nope" in str(e.value)
        assert "My Library" in str(e.value)

    def test_unknown_number_raises(self):
        with pytest.raises(copy_mod.ResolutionError):
            copy_mod.find_library(LIBRARIES, "424242")


class TestFindCollection:
    def test_none_returns_no_collection(self):
        assert copy_mod.find_collection(LIBRARIES[1], None) == (None, None)

    def test_exact_name(self):
        assert copy_mod.find_collection(LIBRARIES[1], "Lecture") == ("Lecture", "BBB")

    def test_unknown_name_raises(self):
        with pytest.raises(copy_mod.ResolutionError) as e:
            copy_mod.find_collection(LIBRARIES[1], "Missing")
        assert "Missing" in str(e.value)

    def test_ambiguous_name_raises_and_names_the_escape_hatch(self):
        with pytest.raises(copy_mod.ResolutionError) as e:
            copy_mod.find_collection(LIBRARIES[1], "Dupe")
        assert "--to-collection-key" in str(e.value)


class TestResolveCopyTarget:
    def test_resolves_group_to_library_id_not_group_id(self):
        t = copy_mod.resolve_copy_target(
            LIBRARIES, to="2026-SARDI-LLM-Lecture", collection=None
        )
        # The whole point: 33, never 6627731.
        assert t.library_id == 33
        assert t.collection_key is None

    def test_resolves_collection_within_target(self):
        t = copy_mod.resolve_copy_target(
            LIBRARIES, to="2026-SARDI-LLM-Lecture", collection="Lecture"
        )
        assert (t.library_id, t.collection_key) == (33, "BBB")

    def test_my_library_target(self):
        t = copy_mod.resolve_copy_target(LIBRARIES, to="My Library", collection=None)
        assert t.library_id == 1


class TestBuildCopyPayload:
    def _target(self, collection_key=None):
        return copy_mod.CopyTarget(
            library_name="My Library",
            library_id=1,
            collection_name=None,
            collection_key=collection_key,
        )

    def test_minimal_payload_omits_optional_fields(self):
        payload = copy_mod.build_copy_payload(
            key="ABCD1234", source_library_id=None, target=self._target()
        )
        assert payload == {"key": "ABCD1234", "targetLibraryID": 1}

    def test_includes_source_library_when_given(self):
        payload = copy_mod.build_copy_payload(
            key="ABCD1234", source_library_id=33, target=self._target()
        )
        assert payload == {
            "key": "ABCD1234",
            "targetLibraryID": 1,
            "libraryID": 33,
        }

    def test_includes_collection_when_given(self):
        payload = copy_mod.build_copy_payload(
            key="ABCD1234",
            source_library_id=None,
            target=self._target(collection_key="AAA"),
        )
        assert payload == {
            "key": "ABCD1234",
            "targetLibraryID": 1,
            "targetCollectionKey": "AAA",
        }


class TestParseCopyResponse:
    def test_200_returns_parsed_body(self):
        body = json.dumps(
            {"ok": True, "key": "NEW123", "created": True, "attachments": []}
        )
        assert copy_mod.parse_copy_response(200, body, "application/json") == {
            "ok": True,
            "key": "NEW123",
            "created": True,
            "attachments": [],
        }

    def test_200_with_non_json_body_raises(self):
        with pytest.raises(copy_mod.CopyError):
            copy_mod.parse_copy_response(200, "not json", "text/plain")

    def test_structured_error_surfaces_code_and_message(self):
        body = json.dumps(
            {
                "ok": False,
                "code": "unknown_target_collection",
                "message": "Target collection does not exist in the target library",
            }
        )
        with pytest.raises(copy_mod.CopyError) as e:
            copy_mod.parse_copy_response(400, body, "application/json")
        assert "unknown_target_collection" in str(e.value)
        assert "does not exist" in str(e.value)

    def test_plain_text_resolution_failure_surfaced_verbatim(self):
        # resolveItemByKey failures are text/plain with no code (addon.ts).
        with pytest.raises(copy_mod.CopyError) as e:
            copy_mod.parse_copy_response(
                404, "Error: No item with key ZZZ", "text/plain"
            )
        assert "No item with key ZZZ" in str(e.value)


class TestSummariseAttachments:
    def test_counts_by_status(self):
        resp = {
            "attachments": [
                {"key": "A", "status": "copied"},
                {"key": "B", "status": "copied"},
                {"key": "C", "status": "source-file-missing"},
            ]
        }
        assert copy_mod.summarise_attachments(resp) == {
            "copied": 2,
            "source-file-missing": 1,
        }

    def test_empty_and_missing_are_both_empty(self):
        assert copy_mod.summarise_attachments({"attachments": []}) == {}
        assert copy_mod.summarise_attachments({}) == {}


class TestCopySucceeded:
    def test_clean_copy_succeeds(self):
        assert copy_mod.copy_succeeded(
            {"ok": True, "key": "K", "attachments": [{"key": "A", "status": "copied"}]}
        )

    def test_imported_linked_file_counts_as_success(self):
        assert copy_mod.copy_succeeded(
            {
                "ok": True,
                "key": "K",
                "attachments": [{"key": "A", "status": "imported"}],
            }
        )

    def test_already_present_is_a_successful_top_up(self):
        assert copy_mod.copy_succeeded(
            {
                "ok": True,
                "key": "K",
                "attachments": [{"key": "A", "status": "already-present"}],
            }
        )

    def test_missing_source_file_is_a_partial_not_a_success(self):
        assert not copy_mod.copy_succeeded(
            {
                "ok": True,
                "key": "K",
                "attachments": [{"key": "A", "status": "source-file-missing"}],
            }
        )

    def test_copy_failed_is_a_partial(self):
        assert not copy_mod.copy_succeeded(
            {
                "ok": True,
                "key": "K",
                "attachments": [
                    {"key": "A", "status": "copied"},
                    {"key": "B", "status": "copy-failed", "message": "boom"},
                ],
            }
        )

    def test_null_key_means_nothing_landed(self):
        assert not copy_mod.copy_succeeded({"ok": True, "key": None, "attachments": []})


# --- main() against a stand-in Zotero ---------------------------------------

LISTING = (
    "'Personal' (libraryID 1), 'SARDI Lecture' (libraryID 33, groupID 6627731), "
    "'Number Clash' (libraryID 40, groupID 33), 'Twice' (libraryID 50, groupID 700), "
    "'twice' (libraryID 51, groupID 701)"
)
COPY_PATH = "/api/plus/copy-item"
COPIED = {
    "ok": True,
    "key": "NEW12345",
    "created": True,
    "attachments": [{"key": "ATT1", "status": "copied"}],
}


@pytest.fixture
def zotero(monkeypatch):
    stand_in = StandInZotero.install(monkeypatch)
    stand_in.answer("GET", "/api/plus/libraries", {"libraries": LOOKUP_LIBRARIES})
    # An empty body is the capability probe, which the endpoint answers with 400.
    stand_in.answer("POST", COPY_PATH, "Error: No item key", status=400)
    return stand_in


class TestMainCopy:
    @pytest.mark.parametrize(
        ("to", "library_id"),
        [
            ("My Library", 1),
            ("my library", 1),
            ("Personal", 1),
            ("sardi lecture", 33),
            ("6627731", 33),
            ("33", 40),
            ("51", 51),
        ],
    )
    def test_target_library_lookup(self, zotero, monkeypatch, to, library_id):
        zotero.answer("POST", COPY_PATH, COPIED)
        code = run_main(monkeypatch, copy_mod, "--key", "K", "--to", to, "--copy")
        assert code == 0
        assert zotero.bodies(COPY_PATH) == [
            {},
            {"key": "K", "targetLibraryID": library_id},
        ]

    @pytest.mark.parametrize(
        ("to", "message"),
        [
            (
                "TWICE",
                "Library name 'TWICE' is ambiguous (2 matches, libraryIDs [50, 51]). "
                "Pass the numeric id instead.",
            ),
            ("Nope", f"No library named 'Nope'. Available: {LISTING}"),
            (
                "999",
                f"No library with groupID or libraryID 999. Available: {LISTING}",
            ),
        ],
    )
    def test_target_library_that_cannot_be_resolved(
        self, zotero, monkeypatch, capsys, to, message
    ):
        assert run_main(monkeypatch, copy_mod, "--key", "K", "--to", to, "--copy") == 1
        assert capsys.readouterr() == ("", f"Resolution failed: {message}\n")
        assert zotero.bodies(COPY_PATH) == [{}]

    def test_no_user_library(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/plus/libraries", {"libraries": []})
        assert run_main(monkeypatch, copy_mod, "--key", "K", "--to", "My Library") == 1
        assert capsys.readouterr().err == (
            "Resolution failed: No user library ('My Library') in /libraries.\n"
        )

    def test_a_source_library_without_an_id_is_an_error_not_a_sweep(
        self, zotero, monkeypatch, capsys
    ):
        nameless = {"type": "group", "groupID": 7, "name": "Nameless"}
        zotero.answer(
            "GET",
            "/api/plus/libraries",
            {"libraries": [*LOOKUP_LIBRARIES, nameless]},
        )
        argv = ["--key", "K", "--from", "Nameless", "--to", "My Library"]
        assert run_main(monkeypatch, copy_mod, *argv) == 1
        assert capsys.readouterr() == (
            "",
            "Resolution failed: Library 'Nameless' has no usable libraryID: None\n",
        )

    def test_preview_sends_no_copy(self, zotero, monkeypatch, capsys):
        code = run_main(
            monkeypatch,
            copy_mod,
            *("--key", "K", "--from", "SARDI Lecture"),
            *("--to", "My Library", "--to-collection", "reading"),
        )
        assert code == 0
        assert capsys.readouterr() == (
            "=== copy plan ===\n"
            "  source item: K (from SARDI Lecture (libraryID 33))\n"
            "  target:      Personal (libraryID 1)\n"
            "  collection:  Reading (key AAA)\n"
            "\n"
            "Preview only (no write). Re-run with --copy to perform it.\n"
            "The copy is idempotent: an existing linked counterpart is returned\n"
            "and any missing attachment topped up, never duplicated.\n",
            "",
        )
        assert zotero.requests() == [
            ("GET", "/api/plus", 3),
            ("GET", "/api/", 5),
            ("POST", COPY_PATH, 5),
            ("GET", "/api/plus/libraries", 15),
        ]
        assert zotero.bodies(COPY_PATH) == [{}]

    def test_copy_reports_the_result(self, zotero, monkeypatch, capsys):
        zotero.answer("POST", COPY_PATH, COPIED)
        code = run_main(
            monkeypatch,
            copy_mod,
            *("--key", "K", "--from", "6627731", "--to", "My Library"),
            *("--to-collection-key", "AAA", "--copy"),
        )
        assert code == 0
        assert capsys.readouterr() == (
            "=== copy plan ===\n"
            "  source item: K (from SARDI Lecture (libraryID 33))\n"
            "  target:      Personal (libraryID 1)\n"
            "  collection:  (explicit key) (key AAA)\n"
            "\n"
            "=== result ===\n"
            "  target item: NEW12345 (created)\n"
            "  attachment ATT1: copied\n"
            "\n"
            "  summary: {'copied': 1}\n",
            "",
        )
        assert zotero.requests()[-1] == ("POST", COPY_PATH, 120)
        assert zotero.bodies(COPY_PATH)[-1] == {
            "key": "K",
            "targetLibraryID": 1,
            "libraryID": 33,
            "targetCollectionKey": "AAA",
        }

    def test_partial_copy_exits_1(self, zotero, monkeypatch, capsys):
        failed = {"key": "ATT1", "status": "copy-failed", "message": "boom"}
        zotero.answer(
            "POST", COPY_PATH, {**COPIED, "created": False, "attachments": [failed]}
        )
        argv = ("--key", "K", "--to", "My Library", "--copy")
        assert run_main(monkeypatch, copy_mod, *argv) == 1
        assert capsys.readouterr().out == (
            "=== copy plan ===\n"
            "  source item: K (from any library (sweep))\n"
            "  target:      Personal (libraryID 1)\n"
            "  collection:  (library root)\n"
            "\n"
            "=== result ===\n"
            "  target item: NEW12345 (reused existing counterpart)\n"
            "  attachment ATT1: copy-failed — boom\n"
            "\n"
            "  summary: {'copy-failed': 1}\n"
            "\n"
            "  PARTIAL: at least one attachment did not land. Re-running tops up\n"
            "  what failed without duplicating what succeeded.\n"
        )

    def test_item_without_attachments(self, zotero, monkeypatch, capsys):
        zotero.answer("POST", COPY_PATH, {**COPIED, "attachments": []})
        argv = ("--key", "K", "--to", "My Library", "--copy")
        assert run_main(monkeypatch, copy_mod, *argv) == 0
        assert capsys.readouterr().out.endswith(
            "  target item: NEW12345 (created)\n  attachments: (none on the source)\n"
        )

    def test_refused_copy_exits_1(self, zotero, monkeypatch, capsys):
        argv = ("--key", "K", "--to", "My Library", "--copy")
        assert run_main(monkeypatch, copy_mod, *argv) == 1
        assert capsys.readouterr().err == (
            "\ncopy-item failed (400): Error: No item key\n"
        )

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            (
                ("--key", "K"),
                "Both --key and --to are required (or use --find to locate a key).",
            ),
            (
                (
                    *("--key", "K", "--to", "My Library"),
                    *("--to-collection", "Reading", "--to-collection-key", "AAA"),
                ),
                "Pass either --to-collection or --to-collection-key, not both.",
            ),
        ],
    )
    def test_unusable_options_send_nothing(
        self, zotero, monkeypatch, capsys, argv, message
    ):
        assert run_main(monkeypatch, copy_mod, *argv) == 1
        assert capsys.readouterr() == ("", f"{message}\n")
        assert zotero.sent == []

    def test_zotero_api_plus_absent(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/plus", "No endpoint found", status=404)
        assert run_main(monkeypatch, copy_mod, "--key", "K", "--to", "My Library") == 1
        err = capsys.readouterr().err
        assert err.startswith(
            "zotero-api-plus not reachable on http://localhost:23119/api/plus (Client"
        )
        assert err.endswith(
            ").\nStart Zotero with the zotero-api-plus plugin installed.\n"
        )

    def test_copy_item_endpoint_absent(self, zotero, monkeypatch, capsys):
        zotero.answer("POST", COPY_PATH, "No endpoint found", status=404)
        assert run_main(monkeypatch, copy_mod, "--key", "K", "--to", "My Library") == 1
        assert capsys.readouterr().err == (
            "copy-item is not in the installed zotero-api-plus build (404).\n"
            "Build and install a version that registers /api/plus/copy-item.\n"
        )


FIND_LIBRARIES = LOOKUP_LIBRARIES[:2]
GROUP_ITEMS = "/api/groups/6627731/items"
HIT = {
    "data": {
        "key": "HIT12345",
        "itemType": "journalArticle",
        "creators": [{"creatorType": "author", "lastName": "Ghahramani"}],
        "date": "2015-05-27",
        "title": "Probabilistic machine learning",
    }
}
ATTACHMENT = {"data": {"key": "PDF12345", "itemType": "attachment", "title": "PDF"}}
HIT_COLUMNS = (
    "| Ghahramani       2015  | Probabilistic machine learning\n"  # name, date, title
)


class TestMainFind:
    @pytest.fixture(autouse=True)
    def two_libraries(self, zotero):
        zotero.answer("GET", "/api/plus/libraries", {"libraries": FIND_LIBRARIES})
        zotero.answer("GET", "/api/users/0/items", [HIT, ATTACHMENT])
        zotero.answer("GET", GROUP_ITEMS, [HIT])

    def test_prints_the_parent_items_of_every_library(
        self, zotero, monkeypatch, capsys
    ):
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 0
        assert capsys.readouterr() == (
            f"  key=HIT12345 | libraryID=1    | {'Personal':32} {HIT_COLUMNS}"
            f"  key=HIT12345 | libraryID=33   | {'SARDI Lecture':32} {HIT_COLUMNS}",
            "",
        )

    def test_names_an_institutional_first_author(self, zotero, monkeypatch, capsys):
        report = {
            "key": "WHO12345",
            "itemType": "report",
            "creators": [{"creatorType": "author", "name": "Bureau of Statistics"}],
            "date": "2021",
            "title": "Census",
        }
        zotero.answer("GET", "/api/users/0/items", [{"data": report}])
        zotero.answer("GET", GROUP_ITEMS, [])
        assert run_main(monkeypatch, copy_mod, "--find", "census") == 0
        assert capsys.readouterr() == (
            f"  key=WHO12345 | libraryID=1    | {'Personal':32} "
            "| Bureau of Statis 2021  | Census\n",
            "",
        )

    def test_searches_every_field_of_each_library(self, zotero, monkeypatch):
        run_main(monkeypatch, copy_mod, "--find", "machine learning")
        assert zotero.requests() == [
            ("GET", "/api/plus/libraries", 15),
            ("GET", "/api/users/0/items", 20),
            ("GET", GROUP_ITEMS, 20),
        ]
        assert [sent.params for sent in zotero.sent[1:]] == [
            {
                "q": "machine learning",
                "qmode": "fields",
                "format": "json",
                "limit": "25",
            }
        ] * 2

    def test_nothing_matches(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/users/0/items", [])
        zotero.answer("GET", GROUP_ITEMS, [])
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 0
        assert capsys.readouterr() == ("", "")

    def test_one_library_fails(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", GROUP_ITEMS, "Internal error", status=500)
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 0
        assert capsys.readouterr() == (
            f"  key=HIT12345 | libraryID=1    | {'Personal':32} {HIT_COLUMNS}",
            "warning: could not search 'SARDI Lecture'. A paper missing from this "
            "result may be there, so its absence is not confirmed.\n",
        )

    def test_one_library_answers_with_an_empty_body(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/users/0/items", "")
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 0
        assert capsys.readouterr() == (
            f"  key=HIT12345 | libraryID=33   | {'SARDI Lecture':32} {HIT_COLUMNS}",
            "warning: could not search 'Personal'. A paper missing from this "
            "result may be there, so its absence is not confirmed.\n",
        )

    def test_every_library_fails(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/users/0/items", "Internal error", status=500)
        zotero.answer("GET", GROUP_ITEMS, httpx.ReadTimeout("timed out"))
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 1
        assert capsys.readouterr() == (
            "",
            "No library could be searched ('Personal', 'SARDI Lecture'), so this "
            "result is inconclusive, not a confirmed absence.\n",
        )

    def test_zotero_without_libraries_is_not_a_failure(
        self, zotero, monkeypatch, capsys
    ):
        zotero.answer("GET", "/api/plus/libraries", {"libraries": []})
        assert run_main(monkeypatch, copy_mod, "--find", "machine learning") == 0
        assert capsys.readouterr() == ("", "")

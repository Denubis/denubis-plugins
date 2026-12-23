"""Tests for plugins/denubis-academic/skills/using-bibliography/update_item.py.

Covers the functional core: CLI change specs -> payload channels, response
parsing (200 vs structured {ok:false,code,message} vs plain-text resolution
failures), and the diff rendering that the --apply gate exists to protect.

Every expected value below is written literally. Nothing is imported from
update_item.py to compare against, so a change to its constants or formatting
makes these fail rather than silently agreeing with itself.

The TestMain classes run the whole script against a stand-in Zotero.
"""

from __future__ import annotations

import json
import sys

import pytest
from script_loader import load_script
from zotero_stand_in import LOOKUP_LIBRARIES, SKILL_DIR, StandInZotero, run_main

update_mod = load_script("update_under_test", SKILL_DIR / "update_item.py")


class TestParseFieldAssignment:
    def test_splits_on_first_equals(self):
        assert update_mod.parse_field_assignment("pages=53-82") == ("pages", "53-82")

    def test_value_may_contain_equals(self):
        # DOIs and URLs carry '=', so only the first one may split.
        assert update_mod.parse_field_assignment("url=https://x.test/a?b=c&d=e") == (
            "url",
            "https://x.test/a?b=c&d=e",
        )

    def test_empty_value_is_legal_and_clears(self):
        assert update_mod.parse_field_assignment("shortTitle=") == ("shortTitle", "")

    def test_missing_equals_raises(self):
        with pytest.raises(ValueError):
            update_mod.parse_field_assignment("pages")

    def test_empty_field_name_raises(self):
        with pytest.raises(ValueError):
            update_mod.parse_field_assignment("=53-82")


class TestParseCreatorName:
    def test_two_field_name(self):
        assert update_mod.parse_creator_name("Boellstorff, Tom") == {
            "firstName": "Tom",
            "lastName": "Boellstorff",
        }

    def test_no_comma_is_a_single_field_name(self):
        assert update_mod.parse_creator_name("World Health Organization") == {
            "name": "World Health Organization"
        }

    def test_surname_only_with_trailing_comma(self):
        assert update_mod.parse_creator_name("Boellstorff,") == {
            "firstName": "",
            "lastName": "Boellstorff",
        }

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            update_mod.parse_creator_name("   ")

    def test_missing_surname_raises(self):
        with pytest.raises(ValueError):
            update_mod.parse_creator_name(", Tom")


class TestParseCreatorSpec:
    def test_type_and_name(self):
        assert update_mod.parse_creator_spec("editor=Nardi, Bonnie") == {
            "creatorType": "editor",
            "firstName": "Bonnie",
            "lastName": "Nardi",
        }

    def test_missing_equals_raises(self):
        with pytest.raises(ValueError):
            update_mod.parse_creator_spec("editor")


class TestBuildUpdatePayload:
    def test_minimal_payload_omits_untouched_channels(self):
        # An absent "creators" key leaves creators alone; an empty list would
        # clear them. The distinction is the whole reason for omission.
        assert update_mod.build_update_payload(
            key="ABCD1234",
            library_id=None,
            item_type=None,
            fields={"pages": "53-82"},
            creators=None,
            apply=False,
        ) == {"key": "ABCD1234", "fields": {"pages": "53-82"}, "apply": False}

    def test_full_payload(self):
        assert update_mod.build_update_payload(
            key="ABCD1234",
            library_id=17,
            item_type="bookSection",
            fields={"pages": "53-82"},
            creators=[{"creatorType": "author", "name": "WHO"}],
            apply=True,
        ) == {
            "key": "ABCD1234",
            "libraryID": 17,
            "itemType": "bookSection",
            "fields": {"pages": "53-82"},
            "creators": [{"creatorType": "author", "name": "WHO"}],
            "apply": True,
        }

    def test_empty_creator_list_is_sent_and_means_remove_all(self):
        payload = update_mod.build_update_payload(
            key="ABCD1234",
            library_id=None,
            item_type=None,
            fields={},
            creators=[],
            apply=False,
        )
        assert payload["creators"] == []

    def test_apply_is_a_real_boolean_not_a_string(self):
        payload = update_mod.build_update_payload(
            key="ABCD1234",
            library_id=None,
            item_type=None,
            fields={"pages": "1"},
            creators=None,
            apply=False,
        )
        assert payload["apply"] is False


class TestParseUpdateResponse:
    def test_200_returns_parsed_body(self):
        body = json.dumps({"ok": True, "key": "ABCD1234", "applied": False})
        assert update_mod.parse_update_response(200, body, "application/json") == {
            "ok": True,
            "key": "ABCD1234",
            "applied": False,
        }

    def test_200_with_non_json_body_raises(self):
        with pytest.raises(update_mod.UpdateError):
            update_mod.parse_update_response(200, "not json", "text/plain")

    def test_structured_error_surfaces_code_and_message(self):
        body = json.dumps(
            {
                "ok": False,
                "code": "invalid_field",
                "message": "'pages' is not a valid field for type 'book'",
            }
        )
        with pytest.raises(update_mod.UpdateError) as e:
            update_mod.parse_update_response(400, body, "application/json")
        assert "invalid_field" in str(e.value)
        assert "not a valid field" in str(e.value)

    def test_plain_text_resolution_failure_surfaced_verbatim(self):
        with pytest.raises(update_mod.UpdateError) as e:
            update_mod.parse_update_response(
                404, "Error: No item with key ZZZ", "text/plain"
            )
        assert "No item with key ZZZ" in str(e.value)


class TestRenderDiff:
    def test_no_changes_says_so(self):
        rendered = update_mod.render_diff(
            {"key": "ABCD1234", "libraryID": 1, "hasChanges": False}
        )
        assert "No change" in rendered

    def test_requested_field_shows_both_sides(self):
        rendered = update_mod.render_diff(
            {
                "key": "ABCD1234",
                "libraryID": 1,
                "hasChanges": True,
                "typeChange": None,
                "collateral": [],
                "requested": [
                    {
                        "kind": "field",
                        "field": "publisher",
                        "from": "Princeton University Press",
                        "to": "MIT Press",
                    }
                ],
            }
        )
        assert "Princeton University Press" in rendered
        assert "MIT Press" in rendered
        assert "->" in rendered

    def test_empty_value_is_labelled_not_blank(self):
        # A blank on either side would read as "unchanged" at a glance.
        rendered = update_mod.render_diff(
            {
                "key": "ABCD1234",
                "libraryID": 1,
                "hasChanges": True,
                "typeChange": None,
                "collateral": [],
                "requested": [
                    {"kind": "field", "field": "pages", "from": "", "to": "53-82"}
                ],
            }
        )
        assert "(empty)" in rendered

    def test_collateral_is_labelled_as_zoteros_doing(self):
        rendered = update_mod.render_diff(
            {
                "key": "ABCD1234",
                "libraryID": 1,
                "hasChanges": True,
                "typeChange": {"kind": "itemType", "from": "book", "to": "bookSection"},
                "collateral": [
                    {
                        "kind": "field",
                        "field": "numPages",
                        "from": "248",
                        "to": "",
                    }
                ],
                "requested": [],
            }
        )
        assert "book" in rendered and "bookSection" in rendered
        assert "Consequences" in rendered
        assert "numPages" in rendered

    def test_creator_change_lists_both_sides_with_signs(self):
        rendered = update_mod.render_diff(
            {
                "key": "ABCD1234",
                "libraryID": 1,
                "hasChanges": True,
                "typeChange": None,
                "collateral": [],
                "requested": [
                    {
                        "kind": "creators",
                        "from": [
                            {
                                "creatorType": "author",
                                "firstName": "Tom",
                                "lastName": "Boellstorff",
                            }
                        ],
                        "to": [
                            {
                                "creatorType": "author",
                                "firstName": "Tom",
                                "lastName": "Boellstorff",
                            },
                            {
                                "creatorType": "author",
                                "firstName": "Bonnie",
                                "lastName": "Nardi",
                            },
                        ],
                    }
                ],
            }
        )
        assert "- Boellstorff, Tom (author)" in rendered
        assert "+ Nardi, Bonnie (author)" in rendered

    def test_single_field_creator_renders_without_a_comma(self):
        rendered = update_mod.render_diff(
            {
                "key": "ABCD1234",
                "libraryID": 1,
                "hasChanges": True,
                "typeChange": None,
                "collateral": [],
                "requested": [
                    {
                        "kind": "creators",
                        "from": [],
                        "to": [
                            {
                                "creatorType": "author",
                                "name": "World Health Organization",
                            }
                        ],
                    }
                ],
            }
        )
        assert "+ World Health Organization (author)" in rendered


class TestListThroughTheSharedListing:
    """`--list` consumes zotero_local_api.get_collection_items (0.19), asks for
    the trash, and marks trashed rows."""

    def test_list_marks_trashed_rows(self, monkeypatch, capsys):
        library = {
            "type": "user",
            "libraryID": 1,
            "name": "My Library",
            "collections": [{"name": "Sage SRM Guide", "key": "COLL0001"}],
        }
        monkeypatch.setattr(update_mod, "get_libraries", lambda: [library])
        seen = {}

        def fake_listing(lib, key, *, include_trashed=True):
            seen["args"] = (lib, key, include_trashed)
            return [
                {
                    "key": "LIVE0001",
                    "data": {
                        "key": "LIVE0001",
                        "itemType": "book",
                        "title": "Live book",
                        "creators": [{"lastName": "A"}],
                    },
                },
                {
                    "key": "GONE0001",
                    "data": {
                        "key": "GONE0001",
                        "itemType": "book",
                        "title": "Trashed book",
                        "creators": [],
                        "deleted": True,
                    },
                },
                {
                    "key": "CHILD001",
                    "data": {
                        "key": "CHILD001",
                        "itemType": "attachment",
                        "parentItem": "LIVE0001",
                    },
                },
            ]

        monkeypatch.setattr(update_mod, "get_collection_items", fake_listing)
        monkeypatch.setattr(sys, "argv", ["update_item.py", "--list", "Sage SRM Guide"])
        assert update_mod.main() == 0
        out = capsys.readouterr().out
        assert seen["args"] == (library, "COLL0001", True)
        assert "2 top-level items" in out
        assert "LIVE0001" in out and "GONE0001" in out
        assert "CHILD001" not in out
        trashed_line = next(line for line in out.splitlines() if "GONE0001" in line)
        assert "IN TRASH" in trashed_line
        live_line = next(line for line in out.splitlines() if "LIVE0001" in line)
        assert "IN TRASH" not in live_line


class TestClearedFields:
    def test_collects_clears_from_both_sections(self):
        assert update_mod.cleared_fields(
            {
                "collateral": [
                    {"kind": "field", "field": "numPages", "from": "248", "to": ""}
                ],
                "requested": [
                    {"kind": "field", "field": "shortTitle", "from": "EVW", "to": ""}
                ],
            }
        ) == ["numPages", "shortTitle"]

    def test_a_field_being_filled_is_not_a_clear(self):
        assert (
            update_mod.cleared_fields(
                {
                    "collateral": [],
                    "requested": [
                        {"kind": "field", "field": "pages", "from": "", "to": "53-82"}
                    ],
                }
            )
            == []
        )

    def test_a_creator_change_is_not_a_field_clear(self):
        assert (
            update_mod.cleared_fields(
                {
                    "collateral": [],
                    "requested": [{"kind": "creators", "from": [], "to": []}],
                }
            )
            == []
        )

    def test_missing_sections_are_empty(self):
        assert update_mod.cleared_fields({}) == []


class TestMainFind:
    """`--find` is copy_item.py's search, printed in this script's own format."""

    GROUP_ITEMS = "/api/groups/6627731/items"

    @pytest.fixture
    def zotero(self, monkeypatch):
        zotero = StandInZotero.install(monkeypatch)
        zotero.answer("GET", "/api/plus/libraries", {"libraries": LOOKUP_LIBRARIES[:2]})
        hit = {"data": {"key": "HIT12345", "itemType": "book", "title": "A Title"}}
        zotero.answer("GET", "/api/users/0/items", [hit])
        zotero.answer("GET", self.GROUP_ITEMS, [hit])
        return zotero

    def test_every_library_answers(self, zotero, monkeypatch, capsys):
        assert run_main(monkeypatch, update_mod, "--find", "title") == 0
        assert capsys.readouterr() == (
            "HIT12345  Personal  A Title\nHIT12345  SARDI Lecture  A Title\n",
            "",
        )

    def test_one_library_fails(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", self.GROUP_ITEMS, "Internal error", status=500)
        assert run_main(monkeypatch, update_mod, "--find", "title") == 0
        assert capsys.readouterr() == (
            "HIT12345  Personal  A Title\n",
            "warning: could not search 'SARDI Lecture'. A paper missing from this "
            "result may be there, so its absence is not confirmed.\n",
        )

    def test_one_library_answers_with_an_empty_body(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/users/0/items", "")
        assert run_main(monkeypatch, update_mod, "--find", "title") == 0
        assert capsys.readouterr() == (
            "HIT12345  SARDI Lecture  A Title\n",
            "warning: could not search 'Personal'. A paper missing from this "
            "result may be there, so its absence is not confirmed.\n",
        )

    def test_every_library_fails(self, zotero, monkeypatch, capsys):
        zotero.answer("GET", "/api/users/0/items", "Internal error", status=500)
        zotero.answer("GET", self.GROUP_ITEMS, "Internal error", status=500)
        assert run_main(monkeypatch, update_mod, "--find", "title") == 0
        assert capsys.readouterr() == (
            "",
            "No library could be searched ('Personal', 'SARDI Lecture'), so this "
            "result is inconclusive, not a confirmed absence.\n",
        )


class TestMainList:
    """`--list` failures, which the triage must not mistake for an empty collection."""

    @pytest.fixture
    def zotero(self, monkeypatch):
        zotero = StandInZotero.install(monkeypatch)
        zotero.answer("GET", "/api/plus/libraries", {"libraries": LOOKUP_LIBRARIES[:2]})
        return zotero

    def test_an_unknown_collection_is_a_usage_error(self, zotero, monkeypatch, capsys):
        assert run_main(monkeypatch, update_mod, "--list", "Nowhere") == 2
        assert capsys.readouterr() == (
            "",
            "Error: No collection named 'Nowhere' in 'Personal'. "
            "Available: ['Reading']\n",
        )

    def test_a_failed_listing_is_an_error(self, zotero, monkeypatch, capsys):
        zotero.answer(
            "GET", "/api/users/0/collections/AAA/items", "Internal error", status=500
        )
        assert run_main(monkeypatch, update_mod, "--list", "Reading") == 1
        out, err = capsys.readouterr()
        assert out == ""
        assert err.startswith("Error: cannot list collection items: ")


CHANGED = {
    "key": "ABCD1234",
    "libraryID": 33,
    "hasChanges": True,
    "requested": [{"kind": "field", "field": "shortTitle", "from": "EVW", "to": ""}],
}


class TestMainUpdate:
    """The preview and the write, from the command line to the exit code."""

    UPDATE = "/api/plus/update-item"

    @pytest.fixture
    def zotero(self, monkeypatch):
        zotero = StandInZotero.install(monkeypatch)
        zotero.answer("GET", "/api/plus/libraries", {"libraries": LOOKUP_LIBRARIES[:2]})
        zotero.answer("POST", self.UPDATE, CHANGED)
        return zotero

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            ([], "--key is required (or use --find)."),
            (
                ["--key", "ABCD1234"],
                "nothing to change. Pass --type, --set, --clear, --author or "
                "--creator.",
            ),
            (
                ["--key", "ABCD1234", "--set", "pages"],
                "--set expects FIELD=VALUE, got 'pages'",
            ),
            (
                ["--key", "ABCD1234", "--clear", " "],
                "--clear expects a field name",
            ),
            (
                ["--key", "ABCD1234", "--set", "a=b", "--library", "Nowhere"],
                "No library named 'Nowhere'. Available: 'Personal' (libraryID 1), "
                "'SARDI Lecture' (libraryID 33, groupID 6627731)",
            ),
        ],
    )
    def test_a_bad_request_writes_nothing(
        self, zotero, monkeypatch, capsys, argv, message
    ):
        assert run_main(monkeypatch, update_mod, *argv) == 2
        assert capsys.readouterr() == ("", f"Error: {message}\n")
        assert zotero.bodies(self.UPDATE) == []

    def test_a_library_without_an_id_is_an_error_that_names_the_field(
        self, zotero, monkeypatch, capsys
    ):
        zotero.answer(
            "GET", "/api/plus/libraries", {"libraries": [{"type": "user", "name": "P"}]}
        )
        argv = ["--key", "ABCD1234", "--set", "a=b", "--library", "P"]
        assert run_main(monkeypatch, update_mod, *argv) == 2
        assert zotero.bodies(self.UPDATE) == []
        assert capsys.readouterr() == (
            "",
            "Error: Library 'P' has no usable libraryID: None\n",
        )

    def test_the_preview_shows_the_diff_and_what_it_clears(
        self, zotero, monkeypatch, capsys
    ):
        argv = ["--key", "ABCD1234", "--library", "SARDI Lecture"]
        assert run_main(monkeypatch, update_mod, *argv, "--clear", " shortTitle ") == 0
        assert zotero.bodies(self.UPDATE) == [
            {
                "key": "ABCD1234",
                "libraryID": 33,
                "fields": {"shortTitle": ""},
                "apply": False,
            }
        ]
        assert capsys.readouterr() == (
            "Item ABCD1234 (libraryID 33)\n"
            "\n"
            "  Requested:\n"
            "  shortTitle  EVW  ->  (empty)\n"
            "\n"
            "  Cleared by this change: shortTitle\n"
            "\n"
            "  Nothing has been written. Re-run with --apply to write it.\n",
            "",
        )

    def test_apply_reports_the_write(self, zotero, monkeypatch, capsys):
        zotero.answer("POST", self.UPDATE, {**CHANGED, "applied": True})
        argv = ["--key", "ABCD1234", "--type", "book", "--author", "Nardi, Bonnie"]
        assert run_main(monkeypatch, update_mod, *argv, "--apply") == 0
        assert zotero.bodies(self.UPDATE) == [
            {
                "key": "ABCD1234",
                "itemType": "book",
                "creators": [
                    {
                        "creatorType": "author",
                        "firstName": "Bonnie",
                        "lastName": "Nardi",
                    }
                ],
                "apply": True,
            }
        ]
        assert capsys.readouterr().out.endswith(
            "\n  APPLIED. The item has been written.\n"
        )

    def test_no_change_says_so_and_nothing_more(self, zotero, monkeypatch, capsys):
        zotero.answer(
            "POST",
            self.UPDATE,
            {"key": "ABCD1234", "libraryID": 1, "hasChanges": False},
        )
        argv = ["--key", "ABCD1234", "--set", "pages=1"]
        assert run_main(monkeypatch, update_mod, *argv) == 0
        assert capsys.readouterr().out == (
            "Item ABCD1234 (libraryID 1)\n"
            "\n"
            "  No change: the item already holds these values.\n"
            "\n"
        )

    def test_json_prints_the_response_alone(self, zotero, monkeypatch, capsys):
        argv = ["--key", "ABCD1234", "--set", "pages=1", "--json"]
        assert run_main(monkeypatch, update_mod, *argv) == 0
        assert json.loads(capsys.readouterr().out) == CHANGED

    def test_a_refusal_from_zotero_is_an_error(self, zotero, monkeypatch, capsys):
        zotero.answer(
            "POST", self.UPDATE, {"code": "bad-field", "message": "no"}, status=400
        )
        argv = ["--key", "ABCD1234", "--set", "nope=1"]
        assert run_main(monkeypatch, update_mod, *argv) == 1
        assert capsys.readouterr() == ("", "Error: HTTP 400 [bad-field]: no\n")

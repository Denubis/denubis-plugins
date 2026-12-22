"""A stand-in for the local Zotero, for tests that run a bibliography script's main().

It answers at the HTTP boundary, so a test sees the requests a script sends, the
wait it gives each one, its output and its exit code, and none of its internals.
It behaves as Zotero 7-9: no server ID header, so writes need no credentials.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

SKILL_DIR = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "denubis-academic"
    / "skills"
    / "using-bibliography"
)
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

BBT_PATH = "/better-bibtex/json-rpc"

# Every lookup rule needs a library that only it can find. The user library has a
# name of its own, as it does in a translated Zotero; one group's groupID is
# another's libraryID; and two groups share a name.
LOOKUP_LIBRARIES: list[dict[str, Any]] = [
    {
        "type": "user",
        "libraryID": 1,
        "name": "Personal",
        "collections": [{"key": "AAA", "name": "Reading", "parentKey": None}],
    },
    {
        "type": "group",
        "libraryID": 33,
        "groupID": 6627731,
        "name": "SARDI Lecture",
        "collections": [{"key": "BBB", "name": "Lecture", "parentKey": None}],
    },
    {"type": "group", "libraryID": 40, "groupID": 33, "name": "Number Clash"},
    {"type": "group", "libraryID": 50, "groupID": 700, "name": "Twice"},
    {"type": "group", "libraryID": 51, "groupID": 701, "name": "twice"},
]


@dataclass(frozen=True)
class Sent:
    """One request a script made."""

    method: str
    path: str
    params: dict[str, str]
    body: Any
    wait: float


@dataclass(frozen=True)
class Answer:
    status: int
    body: Any  # text, a JSON value, an exception to raise, or a function of Sent


class StandInZotero:
    """Answers registered paths; anything else is Zotero's own 404."""

    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self._answers: dict[tuple[str, str], Answer] = {}
        self.answer("GET", "/api/", "")
        self.answer("GET", "/connector/ping", "Zotero is running")
        self.answer("GET", "/api/plus", "Zotero Local API Plus is running.")

    @classmethod
    def install(cls, monkeypatch: pytest.MonkeyPatch) -> StandInZotero:
        """Answer every httpx call in this test, with no cached server ID."""
        import zotero_auth

        stand_in = cls()
        client = httpx.Client(transport=httpx.MockTransport(stand_in._handle))
        for verb in ("get", "post", "request"):
            monkeypatch.setattr(httpx, verb, getattr(client, verb))
        monkeypatch.setattr(zotero_auth, "_CACHE", zotero_auth._Cache())
        monkeypatch.setattr(zotero_auth, "_MEMORY_KEYS", {})
        return stand_in

    def answer(self, method: str, path: str, body: Any, *, status: int = 200) -> None:
        self._answers[method, path] = Answer(status, body)

    def answer_rpc(self, results: dict[str, Any]) -> None:
        """Answer Better BibTeX methods.

        A function result is given the params; an exception is an error reply.
        """

        def reply(sent: Sent) -> dict:
            result = results[sent.body["method"]]
            if isinstance(result, Callable):
                result = result(sent.body["params"])
            if isinstance(result, Exception):
                return {"jsonrpc": "2.0", "id": 1, "error": str(result)}
            return {"jsonrpc": "2.0", "id": 1, "result": result}

        self.answer("POST", BBT_PATH, reply)

    def requests(self) -> list[tuple[str, str, float]]:
        """What was sent, as (method, path, wait in seconds)."""
        return [(sent.method, sent.path, sent.wait) for sent in self.sent]

    def bodies(self, path: str) -> list[Any]:
        """The JSON bodies posted to `path`, in order."""
        return [
            sent.body
            for sent in self.sent
            if sent.method == "POST" and sent.path == path
        ]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.netloc == b"localhost:23119", f"not Zotero: {request.url}"
        sent = Sent(
            method=request.method,
            path=request.url.path,
            params=dict(request.url.params),
            body=json.loads(request.content) if request.content else None,
            wait=request.extensions["timeout"]["read"],
        )
        self.sent.append(sent)
        answer = self._answers.get(
            (sent.method, sent.path), Answer(404, "No endpoint found")
        )
        body = answer.body(sent) if isinstance(answer.body, Callable) else answer.body
        if isinstance(body, Exception):
            raise body
        if isinstance(body, str):
            return httpx.Response(answer.status, text=body)
        return httpx.Response(answer.status, json=body)


def run_main(monkeypatch: pytest.MonkeyPatch, module: ModuleType, *argv: str) -> int:
    """Run a script's main() and return the exit code its caller would see."""
    monkeypatch.setattr(sys, "argv", [str(module.__file__), *argv])
    try:
        return module.main()
    except SystemExit as stop:
        if isinstance(stop.code, str):
            print(stop.code, file=sys.stderr)
            return 1
        return stop.code or 0

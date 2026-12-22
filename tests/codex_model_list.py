"""Codex's answer to `model/list`, for the hooks that choose a model from it.

The shape and the order are those of a reply from a running codex-cli 0.179.0 daemon on
2026-12-22, cut to the fields that identify a model.
"""

from typing import Any

OBSERVED = (
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6-astra",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-luna",
)
NO_TERRA = tuple(name for name in OBSERVED if "terra" not in name)

type Pages = tuple[tuple[str, ...], ...]

# Each case: the pages Codex returns, and the Terra that should run. A name in
# brackets is marked hidden.
CHOICES: dict[str, tuple[Pages, str]] = {
    "observed reply": ((OBSERVED,), "gpt-6.1-terra"),
    "newer Terra": (
        (("gpt-7-astra", "gpt-6.4-terra", "gpt-6.1-terra"),),
        "gpt-6.4-terra",
    ),
    "hidden Terra": ((("[gpt-7-terra]", *OBSERVED),), "gpt-6.1-terra"),
    "second page": ((NO_TERRA, ("gpt-6.1-terra",)), "gpt-6.1-terra"),
}


def _entry(name: str) -> dict[str, Any]:
    slug = name.strip("[]")
    return {
        "id": slug,
        "model": slug,
        "displayName": slug,
        "hidden": name != slug,
        "isDefault": slug == OBSERVED[0],
    }


def answer(pages: Pages, params: dict[str, Any]) -> dict[str, Any]:
    """The page that `params` asks for; its cursor is the next page's number."""
    page = int(params.get("cursor") or 0)
    following = page + 1
    return {
        "data": [_entry(name) for name in pages[page]],
        "nextCursor": str(following) if following < len(pages) else None,
    }

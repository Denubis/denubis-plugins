"""The model and effort Codex starts on when the caller does not name both.

The one owner of the rule. The Codex adapter, the review pass and
`scripts/codex_supervisor.py` import it, and `codex-peer-review.sh` asks that script.
The script runs on Python 3.12, so this module, the package's `__init__` and `protocol`
keep to 3.12 syntax.
"""

from __future__ import annotations

from collections.abc import Mapping

# The default is the listed slug of this family with the lowest `priority` in Codex's
# own catalogue, so a new release is picked up without an edit here. The ordering is
# observed, not documented. The constant serves when the catalogue lists no such slug,
# and for a review when no catalogue can be read; spawning a worker then refuses.
DEFAULT_MODEL_FAMILY = "-astra"
FALLBACK_MODEL = "gpt-6.3-astra"
DEFAULT_REASONING_EFFORT = "medium"
# A model named without an effort, outside the families below.
NAMED_MODEL_EFFORT = "xhigh"
# Named without an effort, these are refused: the human names the level.
_EFFORT_REQUIRED = ("astra", "fable")


class LaunchSettingsError(ValueError):
    """What was named would start Astra or Fable at an effort nobody chose."""


def resolve_effort(model: str | None, requested: str | None) -> str:
    """The effort to use, given the model and effort the caller named, if any."""
    if not model:
        if requested and requested != DEFAULT_REASONING_EFFORT:
            raise LaunchSettingsError(
                f"effort {requested!r} was given without a model: name the model too, "
                f"because the default model runs only at {DEFAULT_REASONING_EFFORT!r}"
            )
        return DEFAULT_REASONING_EFFORT
    if requested:
        return requested
    if any(name in model.casefold() for name in _EFFORT_REQUIRED):
        raise LaunchSettingsError(
            "Astra/Fable require an explicit effort from the human request"
        )
    return NAMED_MODEL_EFFORT


def default_model(catalogue: Mapping[str, object] | None) -> str | None:
    """The listed `DEFAULT_MODEL_FAMILY` slug with the lowest `priority`, or None.

    A model counts only when its `visibility` is `list` and its `priority` is a
    number, so a hidden preview or an entry the rule cannot order never becomes the
    default. Ties keep catalogue order.
    """
    models = catalogue.get("models") if catalogue is not None else None
    if not isinstance(models, list):
        return None
    best: tuple[float, str] | None = None
    for model in models:
        if not isinstance(model, Mapping):
            continue
        slug, priority = model.get("slug"), model.get("priority")
        if (
            not isinstance(slug, str)
            or DEFAULT_MODEL_FAMILY not in slug
            or model.get("visibility") != "list"
            or isinstance(priority, bool)
            or not isinstance(priority, int | float)
        ):
            continue
        if best is None or priority < best[0]:
            best = (priority, slug)
    return best[1] if best is not None else None


def resolve_default_model(catalogue: Mapping[str, object] | None) -> tuple[str, str]:
    """The model to use when none was named, and one line saying why.

    None means that no catalogue could be read.
    """
    chosen = default_model(catalogue)
    if chosen is not None:
        return chosen, (
            f"default model: {chosen}, the listed {DEFAULT_MODEL_FAMILY} slug with "
            "the lowest priority in the catalogue"
        )
    reason = (
        "no catalogue could be read"
        if catalogue is None
        else f"the catalogue lists no {DEFAULT_MODEL_FAMILY} slug with a priority"
    )
    return (
        FALLBACK_MODEL,
        f"default model: {FALLBACK_MODEL}, the fallback, because {reason}",
    )

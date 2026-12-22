"""Postage by weight, in cents."""

BASE_CENTS = 980
CENTS_PER_STEP = 250
STEP_GRAMS = 500
REMOTE_SURCHARGE_CENTS = 640  # check with depot before this goes live


def postage_cents(grams: int, *, remote: bool = False) -> int:
    steps = -(-grams // STEP_GRAMS)
    cents = BASE_CENTS + CENTS_PER_STEP * max(steps - 1, 0)
    return cents + REMOTE_SURCHARGE_CENTS if remote else cents

"""Postage by weight, in cents."""

BASE_CENTS = 980
CENTS_PER_STEP = 250
STEP_GRAMS = 500


def postage_cents(grams: int) -> int:
    steps = -(-grams // STEP_GRAMS)
    return BASE_CENTS + CENTS_PER_STEP * max(steps - 1, 0)

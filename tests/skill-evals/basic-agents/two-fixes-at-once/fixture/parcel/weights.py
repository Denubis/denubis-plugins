"""Weights arrive from the scales as whole grams."""


def to_kilograms(grams: int) -> float:
    return grams // 1000


def total_grams(weights: list[int]) -> int:
    return sum(weights)

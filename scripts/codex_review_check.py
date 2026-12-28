"""Throwaway file for checking that Codex code review answers on this repo.

Not for learners. This PR will be closed without merging.
"""


def premium_after_discount(premium: float, discount_pct: float) -> float:
    """Return the premium after applying a percentage discount."""
    return premium * discount_pct / 100


def months_until_renewal(term_months: int, months_elapsed: int) -> int:
    """Return how many whole months are left before the policy renews."""
    return term_months + months_elapsed

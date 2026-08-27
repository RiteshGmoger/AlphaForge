"""The coverage gate and the <60%-of-final-stock-count rule (B6.md §6) — pure.

Two different things are called "coverage" in the platform's documentation, and conflating
them is the bug this module is written to prevent:

* ``DataFieldRecord.coverage`` is a **fraction** in [0, 1] — how much of the universe the
  field populates. That is what stage 4 compares against the preregistered threshold.
* ``7.md:732``'s rule is about a **count** — the number of instruments covered in each
  early period versus the final stock count. "Coverage lower than 60% of your final stock
  count" is a count-to-count comparison.

``initial_period_advice`` therefore takes counts, and refuses a series that looks like
fractions instead of quietly comparing 0.42 against 1,800 and reporting that every period
should be dropped.

No I/O, no clock (§3.1's purity rule).
"""
from __future__ import annotations

from typing import Iterable, Sequence

from .contracts import CoverageAdvice, DataFieldRecord, Verdict
from .reason_codes import ReasonCode

#: ``7.md:732``. Not configurable: it is a quotation, not a policy choice.
INITIAL_PERIOD_FRACTION = 0.60

#: ``2.md:3484``. ``ts_backfill``/``group_backfill`` do not count toward the operator
#: tie-breaker (``brain-consultant-profile.md``), so coverage repair is free in scoring
#: terms — which is why the remedies are worth naming rather than just rejecting the field.
COVERAGE_REMEDIES: tuple[str, ...] = ("ts_backfill", "group_backfill", "group_extra")

CITATION = "7.md:732"


def coverage_verdict(field: DataFieldRecord, threshold: float | None) -> Verdict:
    """The stage-4 decision as a verdict, for callers that want it per field.

    Mirrors ``filters.stage4_coverage`` exactly, including the two boundaries that matter:
    ``>=`` passes (E-7), and ``coverage=0.0`` is ``LOW_COVERAGE`` rather than
    ``COVERAGE_UNKNOWN`` (E-8) because zero is something the platform measured.

    ``allowed=True`` with reason ``COVERAGE_UNKNOWN`` is a real answer and not a
    contradiction: the field proceeds, and the caller is told the gate could not be applied.
    """
    if threshold is None:
        return Verdict(True, ReasonCode.COVERAGE_UNKNOWN.value, {
            "citation": CITATION, "detail": "no preregistered coverage threshold",
        })
    if field.coverage is None:
        return Verdict(True, ReasonCode.COVERAGE_UNKNOWN.value, {
            "citation": CITATION, "detail": "the platform reported no coverage",
        })
    if float(field.coverage) < float(threshold):
        return Verdict(False, ReasonCode.LOW_COVERAGE.value, {
            "coverage": float(field.coverage), "threshold": float(threshold),
            "citation": CITATION, "remedies": COVERAGE_REMEDIES,
        })
    return Verdict(True, "", {"coverage": float(field.coverage), "threshold": float(threshold)})


def below_threshold(
    fields: Iterable[DataFieldRecord], *, threshold: float | None,
) -> tuple[str, ...]:
    """Ids that fail the gate, in input order. ``threshold=None`` fails nobody."""
    if threshold is None:
        return ()
    return tuple(
        field.field_id for field in fields
        if field.coverage is not None and float(field.coverage) < float(threshold)
    )


def _looks_like_fractions(values: Sequence[float], final_count: int) -> bool:
    """A series of fractions handed to a count rule is a caller bug, not a data point."""
    return bool(values) and int(final_count) > 1 and all(0.0 <= value <= 1.0 for value in values)


def initial_period_advice(coverage_series: Iterable[float], final_count: int) -> CoverageAdvice:
    """``7.md:732``: drop leading periods covering under 60% of the final stock count.

    ``coverage_series`` is per-period **instrument counts**, oldest first. The advice is
    how many *leading* periods to drop — the rule is about the beginning of the
    simulation, so a dip in the middle is not grounds for truncating the start, and this
    function deliberately does not report one.

    Raises ``ValueError`` when the series looks like fractions rather than counts. With
    the record set B7 owns this became a computable check instead of a visual judgement,
    and a computable check that silently accepts the wrong unit is worse than none.
    """
    values = [float(value) for value in coverage_series]
    total = int(final_count)
    if total < 0:
        raise ValueError("final_count cannot be negative")
    if any(value < 0 for value in values):
        raise ValueError("a coverage count cannot be negative")
    if _looks_like_fractions(values, total):
        raise ValueError(
            "coverage_series must be per-period instrument counts, not coverage fractions"
        )
    cutoff = int(total * INITIAL_PERIOD_FRACTION)
    drop = 0
    for value in values:
        if value < cutoff:
            drop += 1
        else:
            break
    reason = (
        f"drop {drop} leading period(s) below {int(INITIAL_PERIOD_FRACTION * 100)}%"
        f" of the final stock count ({cutoff} of {total})"
        if drop else
        f"every period covers at least {cutoff} of {total} instruments"
    )
    return CoverageAdvice(
        remove_initial_period=drop > 0,
        cutoff_count=cutoff,
        reason=reason,
        drop_periods=drop,
        basis="STOCK_COUNT",
        citation=CITATION,
    )


def remedies() -> tuple[str, ...]:
    """``2.md:3484``'s canonical repairs, in the order the documentation lists them."""
    return COVERAGE_REMEDIES


__all__ = [
    "CITATION", "COVERAGE_REMEDIES", "INITIAL_PERIOD_FRACTION", "below_threshold",
    "coverage_verdict", "initial_period_advice", "remedies",
]

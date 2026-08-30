"""The <60% coverage rule as a computation, not a judgement (§9.9, `7.md:732`).

Pure. `7.md:732` reads: *"it could be better to remove the beginning period with coverage
lower than 60% of your final stock count"*. That is advice a researcher normally applies by
looking at a chart, and a rule applied by eye is a rule that gets applied differently on a
Friday. So this module turns it into three numbers — a ratio, a threshold, and a count — and
a verdict a test can assert.

**`UNKNOWN` is never `PASS`.** F-22 and §24's table both say so, and the reason is the one
that runs through all of B7: "we could not measure the coverage" and "we measured it and it
is fine" are different facts, and only the second one supports a promotion. So an
unavailable `coverage` record set, a set nobody fetched, a set with no measured rows, and a
zero final count all return `UNKNOWN` with a reason code that says which.

**`FAIL` is not a verdict on the alpha.** It says the series as submitted does not satisfy
the rule, and the reason code says what the remedy is: `LEADING_PERIOD_THIN` means the
beginning period is thin and trimming it (`trim_index`) fixes it, which is literally what
`7.md` advises. `INTERIOR_COVERAGE_DIP` means a thin stretch survives that trim, which the
platform's advice does not cover and a human therefore has to look at.

The division guard is E-22: a `final_count` of zero returns `UNKNOWN`, not a `ZeroDivisionError`
and not a `PASS`. A coverage ratio with no denominator is not a small number, it is no number.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..contracts.dtos import RecordSetAvailability, RecordSetRef
from ..simulation.contracts import CoverageVerdict
from ..worldquant.capability_profile import (
    COVERAGE_MIN_RATIO_OF_FINAL,
    COVERAGE_MIN_SIDE_COUNT,
    COVERAGE_MIN_TOTAL_COUNT,
)
from .packet_schema import RecordSetTable, date_column, numeric_column

#: The record set the rule is computed from, and the column names it may arrive under.
#: `2.md:5090` documents `coverage: ... date , instruments , ...`; the alternatives are
#: accepted because a by-name lookup that fails on a spelling variant sends the caller back
#: to reading columns by position, which is the failure the by-name lookup exists to prevent.
COVERAGE_SET_NAME = "coverage"
COVERAGE_COLUMNS: tuple[str, ...] = ("instruments", "instrument", "count", "coverage")
DATE_COLUMNS: tuple[str, ...] = ("date", "series", "datetime")

#: Why a verdict is what it is. Every `UNKNOWN` gets a distinct code, because "unmeasured"
#: covers four different situations and an operator triaging one needs to know which:
#: nobody fetched it, the platform says it does not exist, the fetch failed (F-21), or it
#: arrived with nothing measurable in it.
REASON_OK = "COVERAGE_OK"
REASON_LEADING_THIN = "LEADING_PERIOD_THIN"
REASON_ALL_THIN = "EVERY_PERIOD_THIN"
REASON_INTERIOR_DIP = "INTERIOR_COVERAGE_DIP"
REASON_SET_NOT_FETCHED = "SET_NOT_FETCHED"
REASON_SET_MISSING = "SET_MISSING"
REASON_SET_UNKNOWN = "SET_UNKNOWN"
REASON_TABLE_ABSENT = "COVERAGE_TABLE_NOT_SUPPLIED"
REASON_NO_ROWS = "COVERAGE_SET_EMPTY"
REASON_NO_MEASURED_ROWS = "COVERAGE_ALL_NULL"
REASON_FINAL_COUNT_ZERO = "FINAL_COUNT_ZERO"

#: An availability that is not `AVAILABLE` maps straight to an `UNKNOWN` reason. Written as
#: a table rather than a chain of `if`s so a fifth availability state added to B2 shows up
#: here as a `KeyError` in a test rather than as a silent fall-through to `PASS`.
_UNAVAILABLE_REASONS: dict[RecordSetAvailability, str] = {
    RecordSetAvailability.NOT_FETCHED: REASON_SET_NOT_FETCHED,
    RecordSetAvailability.MISSING: REASON_SET_MISSING,
    RecordSetAvailability.UNKNOWN: REASON_SET_UNKNOWN,
}


def _unknown(reason: str, *, final_count: int | None = None) -> CoverageVerdict:
    """An `UNKNOWN` verdict with no ratio.

    `CoverageVerdict.__post_init__` refuses a `PASS` or `FAIL` without a ratio, which is what
    makes this helper the only shape an unmeasured coverage can take: there is no way to
    return "fine, but we did not measure it".
    """
    return CoverageVerdict(
        state="UNKNOWN",
        observed_ratio=None,
        threshold=COVERAGE_MIN_RATIO_OF_FINAL,
        final_count=final_count,
        reason_code=reason,
    )


def evaluate(
    *,
    coverage_set: RecordSetRef,
    final_count: int,
    table: RecordSetTable | None = None,
) -> CoverageVerdict:
    """§9.9's check. `UNKNOWN` whenever the coverage could not be measured.

    ``table`` is additive to §9.9's signature and it has to be: a `RecordSetRef` carries a
    name and an availability and no data at all, so the ratio cannot be computed from the
    signature as written. Passing the decoded table keeps the availability decision and the
    arithmetic in one function, which is what makes "unavailable never reaches the
    arithmetic" checkable rather than a convention. Recorded in `B7_RESULTS.md`.

    Order matters. Availability is checked before the data, so a caller that hands over a
    stale table for a set the platform has since reported `MISSING` still gets `UNKNOWN` —
    the availability is the fact about whether we are entitled to a number.
    """
    availability = coverage_set.availability
    if availability is not RecordSetAvailability.AVAILABLE:
        return _unknown(
            _UNAVAILABLE_REASONS.get(availability, REASON_SET_UNKNOWN), final_count=final_count
        )
    if table is None:
        return _unknown(REASON_TABLE_ABSENT, final_count=final_count)

    counts, _ = numeric_column(table, *COVERAGE_COLUMNS)
    if not counts:
        return _unknown(REASON_NO_ROWS, final_count=final_count)
    measured = [value for value in counts if value is not None]
    if not measured:
        # Every cell was null or unparsable. The set exists, the fetch worked, and there is
        # still nothing to divide — which is `UNKNOWN`, not a coverage of zero.
        return _unknown(REASON_NO_MEASURED_ROWS, final_count=final_count)

    denominator = int(final_count)
    if denominator <= 0:
        # E-22. A ratio needs a denominator; a zero final count means the "final stock count"
        # was never established, so no ratio exists to compare against the threshold.
        return _unknown(REASON_FINAL_COUNT_ZERO, final_count=denominator)

    threshold = float(COVERAGE_MIN_RATIO_OF_FINAL)
    floor = threshold * denominator
    ratios = [None if value is None else value / denominator for value in counts]
    observed = min(value for value in ratios if value is not None)
    trim = trim_index(counts, floor=floor)
    interior = any(value is not None and value < floor for value in counts[trim:])

    if trim >= len(counts):
        state, reason = "FAIL", REASON_ALL_THIN
    elif interior:
        # A thin stretch that survives the trim. `7.md`'s advice does not cover this shape,
        # so the module does not invent a remedy for it — it names it and stops.
        state, reason = "FAIL", REASON_INTERIOR_DIP
    elif trim:
        state, reason = "FAIL", REASON_LEADING_THIN
    else:
        state, reason = "PASS", REASON_OK

    return CoverageVerdict(
        state=state,
        observed_ratio=observed,
        threshold=threshold,
        final_count=denominator,
        reason_code=reason,
    )


def trim_index(counts: Sequence[float | None], *, floor: float) -> int:
    """How many leading rows `7.md:732` would remove: the leading run below ``floor``.

    A leading run rather than "everything up to the last violation". The two agree on the
    shape the advice describes — a thin start that thickens as the universe fills in — and
    differ on a series with a dip in the middle, where "up to the last violation" would trim
    away years of perfectly good history to hide one bad stretch. Reporting the dip is the
    honest option, and :func:`evaluate` reports it as `INTERIOR_COVERAGE_DIP`.

    An unmeasured leading row counts as thin. A series that starts with nulls has no
    measured coverage there, and keeping it would put rows in the window that the coverage
    rule was never able to check.
    """
    limit = float(floor)
    index = 0
    for value in counts:
        if value is not None and value >= limit:
            break
        index += 1
    return index


def final_count_from(table: RecordSetTable) -> int | None:
    """The "final stock count" `7.md:732` divides by: the last measured row.

    Offered rather than left to the caller because "final" has two plausible readings — the
    last row, or the largest — and a check whose denominator depends on who called it is not
    a check. The last measured row is the reading the advice describes: the universe you
    ended up with, which the thin beginning is being compared against.

    `None` when nothing was measured, so the caller passes it straight to :func:`evaluate`
    and gets `UNKNOWN` rather than substituting a zero.
    """
    counts, _ = numeric_column(table, *COVERAGE_COLUMNS)
    for value in reversed(counts):
        if value is not None:
            return int(value)
    return None


def trim_date(table: RecordSetTable, *, final_count: int) -> str | None:
    """The first date the trimmed window would start on, or `None` if no trim is needed.

    The date rather than the index, because the index is only meaningful next to the table it
    came from while the date is what a human writes in the preregistration when they narrow
    an IS window. Note that narrowing here is a *coverage* decision recorded before the fact;
    shortening an IS period to improve a metric is forbidden (`2.md:3494`) and is a different
    act entirely.
    """
    if int(final_count) <= 0:
        return None
    counts, _ = numeric_column(table, *COVERAGE_COLUMNS)
    index = trim_index(counts, floor=float(COVERAGE_MIN_RATIO_OF_FINAL) * int(final_count))
    if index == 0 or index >= len(counts):
        return None
    dates, _ = date_column(table, *DATE_COLUMNS)
    return dates[index] if index < len(dates) else None


def instrument_count_shape(
    *,
    long_counts: Sequence[float | None],
    short_counts: Sequence[float | None],
) -> dict[str, Any]:
    """`7.md:732`'s second sentence: the weight test's two count floors.

    The same paragraph that gives the 60% rule names the shape that fails the weight test —
    *"long or short size at any point ... less than 10, or the total of the stocks is less
    than 20"*. Returned as a report rather than a verdict: it is an input to the weight
    check B5 already owns (`dtos.weight_verdict` decides the 10%-concentration question),
    and two modules returning verdicts about the same test would eventually disagree.

    A day with an unmeasured side is reported in ``unmeasured_days`` and is **not** counted
    as a violation. An unmeasured side is not a small side.
    """
    longs = list(long_counts)
    shorts = list(short_counts)
    if len(longs) != len(shorts):
        from ..simulation.errors import MalformedResponse

        raise MalformedResponse(
            "long and short instrument counts disagree in length",
            longs=len(longs),
            shorts=len(shorts),
        )
    thin_side: list[int] = []
    thin_total: list[int] = []
    unmeasured: list[int] = []
    for index, (long_side, short_side) in enumerate(zip(longs, shorts)):
        if long_side is None or short_side is None:
            unmeasured.append(index)
            continue
        if long_side < COVERAGE_MIN_SIDE_COUNT or short_side < COVERAGE_MIN_SIDE_COUNT:
            thin_side.append(index)
        if long_side + short_side < COVERAGE_MIN_TOTAL_COUNT:
            thin_total.append(index)
    return {
        "days": len(longs),
        "side_floor": COVERAGE_MIN_SIDE_COUNT,
        "total_floor": COVERAGE_MIN_TOTAL_COUNT,
        "thin_side_days": len(thin_side),
        "thin_total_days": len(thin_total),
        "unmeasured_days": len(unmeasured),
        "first_thin_side_index": thin_side[0] if thin_side else None,
        "first_thin_total_index": thin_total[0] if thin_total else None,
        "measurable": len(unmeasured) < len(longs),
    }


def describe(*, alpha_id: str | None, verdict: CoverageVerdict) -> dict[str, Any]:
    """The `COVERAGE_VERDICT` event payload (§10): `alpha_id`, `verdict`, `coverage`,
    `final_count`.

    `coverage` is the observed ratio rounded to four places — enough to tell 0.59 from 0.61,
    which is the only comparison the rule makes, and short enough that a log line stays
    readable. The unrounded value stays on the verdict for anything that needs to recompute.
    """
    return {
        "alpha_id": alpha_id,
        "verdict": verdict.state,
        "coverage": None if verdict.observed_ratio is None else round(verdict.observed_ratio, 4),
        "final_count": verdict.final_count,
        "threshold": verdict.threshold,
        "reason_code": verdict.reason_code,
    }


def verdict_for_missing_evidence(verdict: CoverageVerdict) -> tuple[str, ...]:
    """What a `PASS`-less coverage contributes to a packet's `missing_evidence` (§9.7).

    An `UNKNOWN` adds the record set's name, because the packet then carries an explicit
    statement that this piece of evidence is absent. A `FAIL` adds nothing: a failing
    coverage is evidence — it is measured, it is a finding, and calling it missing would let
    a bad coverage hide in the same bucket as an unfetched one.
    """
    return (COVERAGE_SET_NAME,) if verdict.state == "UNKNOWN" else ()


def evaluate_from_payload(
    *,
    coverage_set: RecordSetRef,
    payload: Mapping[str, Any] | None,
    final_count: int | None = None,
) -> CoverageVerdict:
    """:func:`evaluate` straight off an undecoded record-set body.

    Convenience for the packet builder, which holds the raw payload. ``final_count`` defaults
    to :func:`final_count_from`, and a `None` from either source becomes `UNKNOWN` via the
    zero guard rather than a substituted number.
    """
    if payload is None:
        return evaluate(coverage_set=coverage_set, final_count=int(final_count or 0), table=None)
    from .packet_schema import decode

    table = decode(payload, expected_name=COVERAGE_SET_NAME)
    resolved = final_count if final_count is not None else final_count_from(table)
    return evaluate(coverage_set=coverage_set, final_count=int(resolved or 0), table=table)






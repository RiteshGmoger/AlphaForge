"""§8.5's storage watch: growth, shrink, exhaustion, and the four things it refuses to do.

§3.1's row for this file is two columns. Must: "growth against a baseline, over a window."
Must not: "**delete anything**." §28 is where that second column comes from — "audit and event
log growth is watched, not capped", and "nothing in B8 deletes an audit row" — so this module
measures a number, compares it to a bound in `thresholds.py`, and files a finding. There is no
cleanup path, no rotation path, and no path that opens a file.

The refusal is expressed as code rather than as absence. `refuse_to_delete` and
`refuse_to_free_space` are functions whose entire bodies raise `SentinelWouldAct`, because §32
case 156 is about a reviewer six months from now reading a `STORAGE_GROWTH` finding, thinking
"the sweep already knows which table is growing, it may as well trim it", and needing to meet a
sentence explaining why not. An absent function says nothing to that reader.

What the watch actually decides, per target:

1. **Nothing measured** → `MEASUREMENT_FAILED`, `measured=None` with the bound still attached, so
   `SentinelFinding.measurement_failed` is `True`. F-26: a watch that could not measure is not a
   watch that found nothing, and §8.5 gives them separate branches for that reason.
2. **No baseline, or a baseline that measured nothing** → E-39's single `ROUTINE`. No alarm.
3. **A baseline of exactly zero** → also `ROUTINE`, with its own sentence: a ratio against zero is
   unbounded arithmetic and uninformative fact, which is `sn_baseline`'s "the database grew 400%"
   about an empty database. The *absolute* delta is still checked, because that one is meaningful
   from a zero base.
4. **A ratio at or above `growth_ratio_per_window`** → `STORAGE_GROWTH`, `[UNMEASURED]`.
5. **A ratio below `shrink_ratio_per_window`** → `STORAGE_SHRANK`, `POLICY`, `SEVERE`. E-40: the
   database getting smaller is a signal, not the absence of one.
6. **A row delta above `row_growth_per_window`** → `STORAGE_GROWTH` again, on the absolute number,
   because a ratio hides a million new rows on a base of forty million.
7. **Nothing wrong** → one `WATCH_CLEAR` carrying the ratio it compared. §6.5: a clean sweep says
   so, because an empty report is indistinguishable from a sweeper that never ran.

`storage_bytes_ceiling` carries no figure — B8 makes no environment reads, so nobody knows this
machine's free space. A watch that finds `None` there emits **no** `STORAGE_EXHAUSTED` finding and
puts the reason on the finding it does emit, rather than comparing against zero and reporting
every byte on disk as exhaustion.

Pure: no clock, no store, no filesystem. The `os` and `shutil` modules are not imported, and the
§40.2 check that greps this file for a deletion call finds none.
"""

from __future__ import annotations

from ..judges.severity import Severity
from .baseline import absent_finding, growth_delta, growth_ratio, latest_baseline, window_start_for
from .contracts import Baseline, FindingKind, SentinelFinding, StorageReading
from .errors import SentinelWouldAct
from .thresholds import Threshold, threshold_for

__all__ = [
    "GROWTH_RATIO",
    "GROWTH_ROWS",
    "SHRINK_RATIO",
    "STORAGE_CEILING",
    "ceiling_note",
    "refuse_to_delete",
    "refuse_to_free_space",
    "storage_note",
    "watch_storage",
]

#: The four bounds this watch reads, by name. Looked up rather than written down: §3.1 keeps
#: every threshold in one reviewable place and a literal here would be one nobody reviews.
GROWTH_RATIO = "growth_ratio_per_window"
SHRINK_RATIO = "shrink_ratio_per_window"
GROWTH_ROWS = "row_growth_per_window"
STORAGE_CEILING = "storage_bytes_ceiling"

_ROW_UNITS = frozenset({"rows", "row", "records"})

#: Passed as ``threshold`` when a finding is not the result of a comparison at all. Distinct from
#: `None`, which is what actually lands on the finding: `SentinelFinding.measurement_failed` is
#: `measured is None and threshold is not None`, so a bound attached to a finding that never
#: compared anything would report a watch failure that did not happen.
_NO_COMPARISON = object()


def ceiling_note() -> str:
    """Why no `STORAGE_EXHAUSTED` finding is ever emitted today, in one sentence.

    §3.1's `thresholds.py` row says every bound is marked; this one is marked as having no figure
    at all. The sentence exists so the absence appears in a finding's `reasons` instead of being
    an unexplained gap in the watch.
    """
    bound = threshold_for(STORAGE_CEILING)
    if bound.quantified:
        return f"exhaustion compared against {bound.value:g} {bound.unit} ({bound.source.value})"
    return (
        "no storage_bytes_ceiling figure exists, so exhaustion was not compared: B8 makes no "
        "environment reads (§40 check 4) and nobody has measured this machine's free space. "
        "Comparing against zero would report every byte on disk as exhaustion"
    )


def _finding(
    kind: FindingKind,
    reading: StorageReading,
    *,
    detail: str,
    bound: Threshold,
    measured: float | None,
    now: str,
    window_seconds: int,
    window_start: str,
    baseline: Baseline | None,
    reasons: tuple[str, ...],
    severity: Severity | None = None,
    threshold: object = _NO_COMPARISON,
) -> SentinelFinding:
    """One finding, with the bound's source and version travelling on it (§6.4)."""
    figure = bound.value if threshold is _NO_COMPARISON else threshold
    return SentinelFinding(
        kind=kind,
        target=reading.target,
        detail=detail,
        detected_at=now,
        threshold_source=bound.source,
        severity=severity,
        measured=measured,
        threshold=figure,  # type: ignore[arg-type]
        baseline_id=None if baseline is None else baseline.baseline_id,
        window_seconds=window_seconds,
        window_start=window_start,
        reasons=reasons + (bound.note,),
    )


def watch_storage(
    readings: tuple[StorageReading, ...],
    baselines: tuple[Baseline, ...] = (),
    *,
    now: str,
    window_seconds: int,
    window_start: str | None = None,
) -> tuple[SentinelFinding, ...]:
    """Every storage finding for one sweep, in the order the readings arrived.

    ``readings`` are values. Nothing here measures anything: the caller stats the database file
    and counts the rows, because §9.7 gives the sweep "no write capability to the queue, the slot
    manager, or any entity table" and the simplest way to hold no capability is to hold no object.

    A `UnitMismatch` from a reading whose baseline is in another unit propagates rather than being
    caught. That is a wiring bug in the caller and one sweep failing loudly is the correct
    outcome; swallowing it would produce a `MEASUREMENT_FAILED` finding that gets retried forever.
    """
    window = window_start or window_start_for(now, window_seconds)
    ratio_bound = threshold_for(GROWTH_RATIO)
    shrink_bound = threshold_for(SHRINK_RATIO)
    rows_bound = threshold_for(GROWTH_ROWS)
    ceiling = ceiling_note()
    found: list[SentinelFinding] = []

    for reading in readings:
        if not reading.measurable:
            found.append(
                _finding(
                    FindingKind.MEASUREMENT_FAILED,
                    reading,
                    detail=(
                        f"nothing was measured for {reading.target}"
                        + (f": {reading.detail}" if reading.detail else "")
                        + ". This is F-26's UNKNOWN finding, not a clean result"
                    ),
                    bound=ratio_bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    baseline=None,
                    reasons=(
                        "a watch that could not measure is not a watch that found nothing; §8.5 "
                        "puts MEASUREMENT_FAILED on its own branch for exactly this",
                        ceiling,
                    ),
                )
            )
            continue

        baseline = latest_baseline(reading.target, baselines)
        if baseline is None or baseline.absent:
            found.append(
                absent_finding(
                    reading.target,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                )
            )
            continue

        ratio = growth_ratio(baseline, reading)
        delta = growth_delta(baseline, reading)
        target_findings: list[SentinelFinding] = []

        if ratio is None:
            target_findings.append(
                _finding(
                    FindingKind.BASELINE_ABSENT,
                    reading,
                    detail=(
                        f"the baseline for {reading.target} is zero, so no growth ratio is "
                        "computed against it; the absolute change is still watched"
                    ),
                    bound=ratio_bound,
                    measured=None,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    baseline=baseline,
                    reasons=(
                        "growth from zero is unbounded in the arithmetic and uninformative in "
                        "fact: sn_baseline's own note calls this 'the database grew 400%' about "
                        "an empty database",
                    ),
                    severity=Severity.ROUTINE,
                    threshold=None,
                )
            )
        else:
            if shrink_bound.quantified and ratio < float(shrink_bound.value):
                target_findings.append(
                    _finding(
                        FindingKind.STORAGE_SHRANK,
                        reading,
                        detail=(
                            f"{reading.target} is smaller than its baseline: "
                            f"{reading.measured:g} {reading.unit} against "
                            f"{baseline.measured:g}, a ratio of {ratio:g}"
                        ),
                        bound=shrink_bound,
                        measured=ratio,
                        now=now,
                        window_seconds=window_seconds,
                        window_start=window,
                        baseline=baseline,
                        reasons=(
                            "E-40: the database shrinking is a real signal — a table was "
                            "emptied? a file was replaced? — and is reported rather than "
                            "ignored as 'growth is fine'",
                            "POLICY at exactly 1.0 because nothing in B8 legitimately deletes a "
                            "row, so any decrease at all is the signal",
                            ceiling,
                        ),
                    )
                )
            elif ratio_bound.quantified and ratio >= float(ratio_bound.value):
                target_findings.append(
                    _finding(
                        FindingKind.STORAGE_GROWTH,
                        reading,
                        detail=(
                            f"{reading.target} grew by a factor of {ratio:g} inside a "
                            f"{window_seconds}s window: {reading.measured:g} {reading.unit} "
                            f"against a baseline of {baseline.measured:g}"
                        ),
                        bound=ratio_bound,
                        measured=ratio,
                        now=now,
                        window_seconds=window_seconds,
                        window_start=window,
                        baseline=baseline,
                        reasons=(
                            "§28: audit and event log growth is watched, not capped, and nothing "
                            "in B8 deletes an audit row — so this is a report and never a cleanup",
                            ceiling,
                        ),
                    )
                )

        if (
            delta is not None
            and rows_bound.quantified
            and reading.unit.strip().lower() in _ROW_UNITS
            and delta > float(rows_bound.value)
        ):
            target_findings.append(
                _finding(
                    FindingKind.STORAGE_GROWTH,
                    reading,
                    detail=(
                        f"{reading.target} gained {delta:g} {reading.unit} inside a "
                        f"{window_seconds}s window"
                    ),
                    bound=rows_bound,
                    measured=delta,
                    now=now,
                    window_seconds=window_seconds,
                    window_start=window,
                    baseline=baseline,
                    reasons=(
                        "an absolute delta as well as a ratio, because a ratio hides growth from "
                        "a large base: forty million rows becoming forty-one million is a ratio "
                        "of 1.025 and a million rows",
                        ceiling,
                    ),
                )
            )

        if target_findings:
            found.extend(target_findings)
            continue

        found.append(
            _finding(
                FindingKind.WATCH_CLEAR,
                reading,
                detail=(
                    f"{reading.target} is at {reading.measured:g} {reading.unit}, a ratio of "
                    f"{ratio:g} against its baseline — inside every bound this watch carries"
                ),
                bound=ratio_bound,
                measured=ratio,
                now=now,
                window_seconds=window_seconds,
                window_start=window,
                baseline=baseline,
                reasons=(
                    "§6.5: a clean sweep emits CLEAR rather than nothing, because an empty "
                    "report is indistinguishable from a sweeper that never ran",
                    ceiling,
                ),
                severity=Severity.CLEAR,
            )
        )

    return tuple(found)


def storage_note(findings: tuple[SentinelFinding, ...]) -> str:
    """One paragraph for a board: what was watched, what was not, and why nothing was cleaned."""
    growing = [f for f in findings if f.kind == FindingKind.STORAGE_GROWTH.value]
    shrinking = [f for f in findings if f.kind == FindingKind.STORAGE_SHRANK.value]
    unknown = [f for f in findings if f.unknown]
    clear = [f for f in findings if f.clear]
    return (
        f"storage watch: {len(findings)} findings — {len(growing)} growth, {len(shrinking)} "
        f"shrink, {len(unknown)} could not measure, {len(clear)} clear. Nothing was deleted and "
        "nothing can be: §28 watches log growth rather than capping it, and §3.1's must-not row "
        f"for this watch is 'delete anything'. {ceiling_note()}"
    )


def refuse_to_delete(target: str, *, reason: str = "") -> None:
    """§3.1's must-not row for this file, as a function that exists only to say no.

    The tempting caller is a good one: the sweep has just filed a `STORAGE_GROWTH` finding, it
    knows exactly which table is growing, and trimming it is three lines away. §28 answers that
    directly — "audit and event log growth is **watched, not capped**", "nothing in B8 deletes an
    audit row" — and checklist item 49 answers it generally: "the Sentinel detects; it never acts
    directly." A monitor that can shrink the thing it measures can cause the reading it reports.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not delete {target}: §28 says audit and event log growth is watched, "
        "not capped, and that nothing in B8 deletes an audit row. Checklist item 49 is the "
        "general form — the Sentinel detects, it never acts directly. File the finding; a human "
        "or the control plane decides what happens to the data"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="delete",
        target=str(target),
    )


def refuse_to_free_space(target: str, *, reason: str = "") -> None:
    """The same refusal under the name a "cleanup" task would reach for.

    Named separately because `refuse_to_delete` is easy to route around by calling the operation
    something else — rotate, compact, vacuum, prune, trim. All of them change the measurement, and
    §3.1's must-not row is about the effect rather than the verb.
    """
    raise SentinelWouldAct(
        f"the Sentinel will not free space on {target}, under any verb: rotating, compacting or "
        "trimming all change the number this watch reports, and §3.1's must-not row for "
        "storage_watch.py is about that effect rather than about one particular call. The sweep "
        "measures and reports; §28's answer to growth is a finding"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="SENTINEL_WOULD_ACT",
        action="free_space",
        target=str(target),
    )

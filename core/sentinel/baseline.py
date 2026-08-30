"""§8.5's baseline, and the one thing §3.1 says about why it has to exist.

§3.1's row, verbatim: "the growth baseline. '**Unbounded growth**' is meaningless without a
stored baseline and a window." That is the whole argument. A growth watch with no baseline can
only compare against the previous sweep, which makes the alarm threshold depend on how often
the sweep happens to run — halve the interval and every alarm halves with it.

§8.5's state machine starts at `BASELINE_ABSENT`, and E-39 says what the first-ever run does:
"`BASELINE_ABSENT`, one `ROUTINE` finding, no alarms." So this module's most important function
is `absent_finding`, and its most important property is that it produces a `ROUTINE` — not a
`CLEAR` (nothing was compared) and not an `ELEVATED` (nothing is wrong).

Four decisions worth stating:

- **A `None` baseline is not a zero.** `sn_baseline.measured` is nullable and its own schema
  comment says why: "a watch with a baseline of zero reports growth from zero. Conflating them
  is how 'the database grew 400%' gets reported about an empty database." `growth_ratio` returns
  `None` for an absent baseline and for a zero one, and those are different `reasons`.
- **Units are compared, not displayed.** Bytes against rows divides cleanly and the ratio would
  be a plausible number with a threshold beside it. `UnitMismatch` rather than that.
- **Windows are floored, not measured from "now".** `window_start_for` floors a moment to a
  window boundary counted from the Unix epoch, so every sweep inside one window produces the
  same `window_start` — which is what lets `sn_finding`'s `UNIQUE(finding_hash, window_start)`
  collapse a repeated finding within a window and report it again in the next one (§6.4, E-41).
- **Nothing here writes.** `set_baseline` builds a `Baseline` value; `sentinel_ledger.py` is the
  module that puts one in `sn_baseline`. §9.7's signature is `set_baseline(target, window_seconds)
  -> Baseline`, and this is that function with the measurement passed in, because the thing that
  measures is the caller and this module has no filesystem.

Pure: no clock, no store, no provider, no randomness. `datetime` is imported for window
arithmetic, never for the current time.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..judges.severity import Severity, ThresholdSource
from .contracts import BASELINE_CITATION, Baseline, FindingKind, SentinelFinding, StorageReading
from .errors import BaselineAbsent, UnitMismatch

__all__ = [
    "BASELINE_CITATION",
    "absent_finding",
    "baseline_note",
    "growth_delta",
    "growth_ratio",
    "latest_baseline",
    "require_baseline",
    "set_baseline",
    "window_start_for",
]

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def window_start_for(now: str, window_seconds: int) -> str:
    """The start of the window containing ``now``, floored from the Unix epoch.

    Floored rather than counted backwards from ``now`` so that two sweeps four minutes apart
    inside a five-minute window agree on the window they are in. That agreement is what
    `sn_finding`'s `UNIQUE(finding_hash, window_start)` needs: without it every sweep would
    produce a new `window_start` and E-41's week of repeats would be a week of alerts.

    Returns an ISO-8601 UTC string with a trailing `Z`, matching what every other B8 writer
    stores. An unreadable ``now`` raises rather than defaulting: a window boundary guessed from a
    bad timestamp would silently group findings that do not belong together.
    """
    seconds = int(window_seconds)
    if seconds <= 0:
        raise UnitMismatch(
            f"a window of {seconds} seconds has no start; §28 gives the sweep interval a floor "
            "for the same reason — a window with no length is not a window",
            reason_code="UNIT_MISMATCH",
            window_seconds=str(seconds),
        )
    text = str(now or "").strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise UnitMismatch(
            f"{text!r} is not a timestamp a window boundary can be computed from; a boundary "
            "guessed from a bad timestamp would group findings from different windows into one "
            "and dedupe away a real repeat",
            reason_code="UNIT_MISMATCH",
            now=text,
        ) from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    elapsed = int((moment - _EPOCH).total_seconds())
    floored = elapsed - (elapsed % seconds)
    boundary = _EPOCH.timestamp() + floored
    return (
        datetime.fromtimestamp(boundary, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def set_baseline(
    target: str,
    window_seconds: int,
    *,
    measured: float | None,
    unit: str = "bytes",
    now: str,
) -> Baseline:
    """§9.7's `set_baseline`, as a value. The store write is `sentinel_ledger.record_baseline`.

    ``measured=None`` is allowed and is recorded as such: §8.5's `BASELINE_ABSENT` is a real
    state, and a baseline that could not be measured is honestly a baseline of nothing rather
    than a baseline of zero. The `Baseline` that comes back has `absent is True`, and every
    growth comparison against it returns no ratio.

    ``now`` is the moment the baseline was set; the window it belongs to is floored from it, so
    two callers setting a baseline for the same target inside one window produce the same
    `baseline_id` and `sn_baseline`'s `UNIQUE(target, window_start)` collapses the second.
    """
    window = window_start_for(now, window_seconds)
    reasons = [
        f"baseline for {target} over a {int(window_seconds)}s window starting {window}",
    ]
    if measured is None:
        reasons.append(
            "nothing was measured, so this baseline is BASELINE_ABSENT rather than zero: §8.5 "
            "makes the absence a state, and a baseline of zero would report growth from zero"
        )
    return Baseline(
        target=str(target),
        window_start=window,
        unit=str(unit),
        set_at=str(now),
        measured=measured,
        reasons=tuple(reasons),
    )


def latest_baseline(target: str, baselines: tuple[Baseline, ...]) -> Baseline | None:
    """The most recent baseline for one target by `window_start`, or `None`.

    `None` is E-39 and it is an answer. Chosen by window rather than by `set_at` because the
    window is what a growth comparison is *about*; a baseline re-recorded late for an earlier
    window is still that window's baseline.
    """
    name = str(target).strip()
    matching = [line for line in baselines if line.target == name]
    if not matching:
        return None
    return max(matching, key=lambda line: line.window_start)


def require_baseline(target: str, baselines: tuple[Baseline, ...]) -> Baseline:
    """`latest_baseline`, raising `BaselineAbsent` instead of returning `None`.

    For a caller whose next line genuinely needs the number. The ordinary sweep does not use
    this — E-39 requires the first run to report and not to fail — but a script asked to produce
    a growth figure should stop here rather than print a ratio computed from nothing.
    """
    found = latest_baseline(target, baselines)
    if found is not None and not found.absent:
        return found
    raise BaselineAbsent(
        f"no measured baseline for {target}: §3.1 calls unbounded growth meaningless without a "
        "stored baseline and a window, and §8.5 starts the watch at BASELINE_ABSENT. The sweep "
        "reports this as one ROUTINE finding and no alarm (E-39); call latest_baseline if a "
        "report of the gap is what you need",
        reason_code="BASELINE_ABSENT",
        target=str(target),
        baselines=str(len(baselines)),
    )


def growth_ratio(baseline: Baseline | None, reading: StorageReading) -> float | None:
    """``reading / baseline``, or `None` when the comparison has no meaning.

    `None` in four distinct cases, and `reasons` on the finding names which one: no baseline at
    all (E-39), a baseline that measured nothing, a reading that measured nothing (F-26), and a
    baseline of exactly zero — growth from an empty table is unbounded in the arithmetic and
    uninformative in fact, which is `sn_baseline`'s own "400% growth about an empty database".

    Raises `UnitMismatch` when the two are not measurements of the same thing. That is the one
    case where returning `None` would be worse: a unit mismatch is a wiring bug in the caller,
    and a silent `None` would look like a missing measurement and get retried forever.
    """
    if baseline is None or baseline.absent or reading.measured is None:
        return None
    if baseline.unit.strip().lower() != reading.unit.strip().lower():
        raise UnitMismatch(
            f"the baseline for {baseline.target} is in {baseline.unit} and the reading is in "
            f"{reading.unit}; the division would succeed and the ratio would mean nothing, which "
            "is worse than no ratio because it would arrive with a threshold beside it",
            reason_code="UNIT_MISMATCH",
            target=baseline.target,
            baseline_unit=baseline.unit,
            reading_unit=reading.unit,
        )
    base = float(baseline.measured)
    if base == 0.0:
        return None
    return float(reading.measured) / base


def growth_delta(baseline: Baseline | None, reading: StorageReading) -> float | None:
    """``reading - baseline`` in the shared unit, or `None`.

    Carried alongside the ratio because a ratio hides growth from a large base: a table going
    from 40 million rows to 41 million is a ratio of 1.025 and a million rows. §8's row-count
    watch is about the second number.
    """
    if baseline is None or baseline.absent or reading.measured is None:
        return None
    if baseline.unit.strip().lower() != reading.unit.strip().lower():
        raise UnitMismatch(
            f"cannot subtract {reading.unit} from {baseline.unit} for {baseline.target}",
            reason_code="UNIT_MISMATCH",
            target=baseline.target,
            baseline_unit=baseline.unit,
            reading_unit=reading.unit,
        )
    return float(reading.measured) - float(baseline.measured)


def absent_finding(
    target: str, *, now: str, window_seconds: int, window_start: str | None = None
) -> SentinelFinding:
    """E-39's one finding: `ROUTINE`, "not watching yet", and no alarm.

    `ROUTINE` and not `CLEAR`, because nothing was compared — a `CLEAR` would claim a watch
    looked and found nothing, and `SentinelFinding` refuses a `CLEAR` with no measurement anyway.
    `ROUTINE` and not `ELEVATED`, because on a first run there is nothing wrong: the system has
    been up for one sweep and the baseline is being set as designed.

    ``measured`` and ``threshold`` are both `None`, which makes `measurement_failed` `False` —
    this is not a watch that failed to measure, it is a watch that has nothing to measure
    against yet, and §8.5 gives those two different states.
    """
    return SentinelFinding(
        kind=FindingKind.BASELINE_ABSENT,
        target=str(target),
        detail=(
            f"no baseline for {target}, so growth is not being watched yet. §8.5 starts here and "
            "E-39 makes the first-ever run one ROUTINE finding and no alarms"
        ),
        detected_at=str(now),
        threshold_source=ThresholdSource.POLICY,
        severity=Severity.ROUTINE,
        window_seconds=int(window_seconds),
        window_start=window_start or window_start_for(now, window_seconds),
        reasons=(
            "unbounded growth is meaningless without a stored baseline and a window (§3.1)",
            "a first-run alarm on every target would be indistinguishable from a first run that "
            "found everything broken, and would train an operator to ignore the next one",
        ),
    )


def baseline_note(baseline: Baseline | None) -> str:
    """One sentence a UI can put beside a growth figure, including when there is no baseline."""
    if baseline is None:
        return (
            "no baseline: growth is not being watched for this target yet (§8.5's "
            "BASELINE_ABSENT, E-39). One ROUTINE finding, no alarm"
        )
    if baseline.absent:
        return (
            f"a baseline row exists for {baseline.target} in the window starting "
            f"{baseline.window_start} but it measured nothing, which is not a baseline of zero: "
            "no ratio is computed against it"
        )
    return (
        f"measured against {baseline.measured:g} {baseline.unit} recorded for "
        f"{baseline.target} at the start of the window {baseline.window_start} "
        f"(baseline {baseline.baseline_id[7:19]})"
    )

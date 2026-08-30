"""§7.1 rows 9-10: the only place in `core/strategy` that touches a store or a clock.

Everything else in this package is arithmetic over values. This module is the seam, and it is a
separate file for the same reason `sweep_ledger` and `council_ledger` are: a reviewer reading an
import line can tell whether a caller merely ranked buckets or wrote a row that can never be
deleted.

Three things it holds that the pure modules cannot:

- **`computed_at` and `recorded_at` arrive as arguments.** `BucketScore.as_row()` and
  `SubmissionDay.as_row()` both stop short of the writer's timestamp, so the caller that owns the
  clock supplies it — and `multiplier_read_at`, which is a *measurement*, keeps coming off the
  reads instead. A score computed from an eleven-o'clock read and written at noon says both, and
  the pair is what makes a stale score detectable an hour later.
- **The distinct-day count is derived from rows on every call** (§32 case 174's shape).
  `distinct_days_from_store` reads `store.submission_days(...)` and re-counts; there is no counter
  to drift. `st_submission_day` advances `submissions_used` and never lowers it, so the rows are
  the record and a cached total would be a second, worse one.
- **The refusal still applies through the store.** `distinct_days_from_store` requires an explicit
  `DayRule` exactly as the pure counter does. Reading days out of a table does not settle U-6 —
  the rows were *written* under some rule, and a count that ignored which one would launder the
  assumption through storage.

`record_score` is idempotent by construction rather than by check: `score_id` is derived from
`BucketScore.inputs_hash`, so a recompute from identical inputs collides on the primary key and
`st_pyramid_score`'s immutability triggers are never provoked. A recompute from *different*
inputs — a fresh multiplier read — gets a new `score_id` and a new row, which is what the
append-only table is for.

Deliberately **not** re-exported from `core/strategy/__init__.py`, following `council_ledger`,
`decision_journal` and `sweep_ledger`. `from core.strategy import record_score` raises
`ImportError`, and a test asserts it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from .contracts import QUARTERLY_DISTINCT_DAYS, BucketScore, DateWindow, DayRule, DistinctDays, SubmissionDay
from .submission_day_planner import days_from_dates, ledger_dates, require_rule

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "DayReceipt",
    "ScoreReceipt",
    "day_row",
    "distinct_days_from_store",
    "record_day",
    "record_days",
    "record_score",
    "record_scores",
    "scores_for",
]


@dataclass(frozen=True)
class ScoreReceipt:
    """What recording one score did.

    ``written`` is `False` on a replay: the same inputs hash to the same `score_id`, the insert
    collapses, and nothing about the stored row changes. Reporting that as a write would make an
    idempotent recompute look like new evidence.
    """

    score_id: str
    written: bool
    candidate_id: str
    score: float | None

    @property
    def replayed(self) -> bool:
        return not self.written


@dataclass(frozen=True)
class DayReceipt:
    """What recording one day did.

    ``created`` is `False` when the row already existed and the count was advanced onto it. Both
    outcomes are successes, which is why neither is an error: the day's first submission and its
    third are the same act against a table whose count only ever rises.

    A count that would go *down* never reaches this type. The store's `UPDATE` carries
    `WHERE submissions_used <= ?` and raises `LostCompareAndSwap` when it matches nothing, so a
    partial re-scan cannot report submissions back into the budget — and a changed `day_rule`
    raises `ImmutableRow`, because a caller that has changed its mind about the boundary is
    refused rather than quietly recorded under the first rule.
    """

    submission_date: str
    day_rule: str
    created: bool
    submissions_used: int

    @property
    def advanced(self) -> bool:
        """True when an existing day's count moved rather than a new day being opened."""
        return not self.created



def record_score(store: "B8Store", score: BucketScore, *, computed_at: str) -> ScoreReceipt:
    """Write one `BucketScore` to `st_pyramid_score`.

    ``computed_at`` is keyword-only and required: it is the writer's clock, the pure layer has
    none, and defaulting it here would put a timestamp on the row that this module invented.
    """
    row = score.as_row()
    written = bool(store.record_pyramid_score(computed_at=str(computed_at), **row))
    return ScoreReceipt(
        score_id=str(row["score_id"]),
        written=written,
        candidate_id=str(row["candidate_id"]),
        score=row["score"],
    )


def record_scores(
    store: "B8Store", scores: Sequence[BucketScore], *, computed_at: str
) -> tuple[ScoreReceipt, ...]:
    """Every score, in the order given. No transaction spans them, and that is correct.

    A pyramid score is evidence about one bucket at one read time; two of them are not a unit,
    and a crash after the third leaves three true rows rather than a half-written ranking. This
    is the opposite of `sweep_ledger.record_round`, where an authorisation without its variants
    would be the unbounded sweep §5.8 prohibits.
    """
    return tuple(record_score(store, score, computed_at=computed_at) for score in scores)


def record_day(store: "B8Store", day: SubmissionDay, *, recorded_at: str) -> DayReceipt:
    """Write or advance one day's row in `st_submission_day`.

    The rule name goes in even when it is the literal `UNDEFINED`. That is the reconciliation
    U-6 forces: recording what was applied is bookkeeping, and only *counting toward the twenty*
    under an unsettled boundary is the claim `count_distinct_submission_days` refuses.
    """
    row = day.as_row()
    created = bool(store.record_submission_day(recorded_at=str(recorded_at), **row))
    return DayReceipt(
        submission_date=str(row["submission_date"]),
        day_rule=str(row["day_rule"]),
        created=created,
        submissions_used=int(row["submissions_used"]),
    )


def record_days(
    store: "B8Store", days: Sequence[SubmissionDay], *, recorded_at: str
) -> tuple[DayReceipt, ...]:
    """Every day, in the order given."""
    return tuple(record_day(store, day, recorded_at=recorded_at) for day in days)


def day_row(store: "B8Store", submission_date: str) -> Mapping[str, Any] | None:
    """One stored day, or `None`. The rule it was counted under is in the row."""
    return store.submission_day(str(submission_date))


def distinct_days_from_store(
    store: "B8Store",
    *,
    rule: DayRule,
    window: DateWindow | None = None,
    required: int = QUARTERLY_DISTINCT_DAYS,
) -> DistinctDays:
    """§7.3's count, derived from `st_submission_day` rows every time it is asked.

    ``rule`` is still required. The rows carry the rule each was written under, and this
    argument is the caller stating which rule the *count* is being made under — the two are
    compared, and a row written under a different boundary is left out with the mismatch visible
    in `DistinctDays.submissions` versus the row count rather than silently folded in.

    ``submissions`` on the result is the sum of `submissions_used` across the counted days, not
    the number of days, because E-33's report is "30 submissions on 5 days" and the store is
    where the thirty actually lives.
    """
    settled = require_rule(rule)
    since = None if window is None else str(window.start)
    rows = [
        row
        for row in store.submission_days(since=since)
        if str(row.get("day_rule", "")) == settled.name
        and (window is None or window.contains(str(row.get("submission_date", ""))))
    ]
    counted = days_from_dates(
        ledger_dates(rows), rule=settled, window=window, required=int(required)
    )
    return DistinctDays(
        days=counted.days,
        submissions=sum(int(row.get("submissions_used", 0) or 0) for row in rows),
        rule=settled,
        window=window,
        required=int(required),
    )


def scores_for(store: "B8Store", candidate_id: str) -> list[dict[str, Any]]:
    """One candidate's pyramid scores, oldest first. Every recompute is still there (§22)."""
    return store.pyramid_scores(str(candidate_id))

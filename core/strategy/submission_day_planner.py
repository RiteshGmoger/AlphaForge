"""§7.3: distinct submission days, counted under a boundary somebody named out loud.

Quarterly payment requires **20+ distinct submission days**, and `B8.md` puts the trap in one
sentence: *30 alphas on 5 days earns nothing quarterly.* The work can be done, the alphas can be
good, and the quarter can still pay nothing — because the quantity being counted is days, and
nothing else in the system counts days.

The reason this is a module rather than a `SELECT count(DISTINCT ...)` is U-6. Both halves of
the requirement are unconfirmed: the threshold of twenty, and *what a distinct day is*. A
submission at 23:59 and one at 00:01 are one day or two depending on a timezone rule nobody has
established (E-32), and the difference decides whether a quarter has nineteen days or twenty.

So the rule is a required argument, not a default:

- `count_distinct_submission_days` raises `DayRuleUndefined` unless the rule carries an actual
  offset. §9.5: "requires an explicit timezone rule and raises if it is unset (U-6). It does not
  guess."
- `st_submission_day.day_rule` still accepts the literal `UNDEFINED`, and the two rules are
  consistent rather than in tension. **Recording** that a submission happened on a date whose
  boundary nobody settled is honest bookkeeping. **Counting it toward the twenty** is a claim
  about a threshold that has not been confirmed, and that is the one this module refuses.
- A timestamp with no UTC offset raises too (`SubmissionTimestampAmbiguous`). Applying the
  rule's own offset to a naive stamp would make every timestamp agree with whichever rule was
  chosen, which is a counter that confirms its own assumption.

B3's `qm_submission_ledger` stores `submitted_on_date` as an already-truncated date string —
`str(when)[:10]` — so the boundary was applied upstream, by code that took the local calendar
date without recording which one. `days_from_dates` therefore takes dates rather than
timestamps and *still* requires a named rule: the caller has to state whose boundary produced
those strings, which is what makes an inherited assumption visible instead of invisible.

`QUARTERLY_DISTINCT_DAYS` and `ALPHAS_PER_DAY` are read from B1's `quota_model`, not retyped
(U-16).

Pure: no clock, no store, no provider, no randomness. `datetime` is imported for arithmetic and
parsing only — there is no call to `now`, `utcnow` or `today` anywhere in this package, and a
test asserts it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence

from .contracts import (
    ALPHAS_PER_DAY,
    QUARTERLY_DISTINCT_DAYS,
    DateWindow,
    DayPlan,
    DayRule,
    DistinctDays,
    SubmissionDay,
)
from .errors import DayRuleUndefined, SubmissionTimestampAmbiguous

__all__ = [
    "LEDGER_DATE_KEYS",
    "calendar_days",
    "count_distinct_submission_days",
    "day_of",
    "days_from_dates",
    "ledger_dates",
    "plan_days",
    "require_rule",
]

#: The column B3's `qm_submission_ledger` stores the day under, plus the two spellings a row
#: arrives as when it has been through a DTO. Several accepted because a reader that only knew
#: one would silently count zero days against a ledger that had rows.
LEDGER_DATE_KEYS: tuple[str, ...] = ("submitted_on_date", "submission_date", "date")


def require_rule(rule: DayRule | None) -> DayRule:
    """The rule, or E-32's refusal. Nothing here picks one.

    Carries the rule's name in the refusal when there is one, because `UNDEFINED` and "no rule
    was passed at all" are different mistakes: the first is a caller who knows the boundary is
    open, and the second is a caller who has not thought about it.
    """
    if rule is not None and rule.is_explicit:
        return rule
    raise DayRuleUndefined(
        "counting distinct submission days requires an explicit day boundary; U-6 records both "
        "the 20-day threshold and the definition of a distinct day as unconfirmed, so no rule "
        "is assumed",
        reason_code="DAY_RULE_UNDEFINED",
        rule="(none supplied)" if rule is None else rule.name,
        source="(none supplied)" if rule is None else rule.source,
    )


def day_of(timestamp: str, rule: DayRule) -> str:
    """``timestamp`` as a calendar day under ``rule``, as `YYYY-MM-DD`.

    E-32's pair is the test: `2026-08-30T23:59:00+00:00` and `2026-08-31T00:01:00+00:00` are two
    days under `UTC_MIDNIGHT` and one under `EST_MIDNIGHT`. Both answers are correct for their
    rule, which is precisely why the rule cannot be implicit.
    """
    settled = require_rule(rule)
    text = str(timestamp).strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as failure:
        raise SubmissionTimestampAmbiguous(
            f"{text!r} is not an ISO 8601 timestamp, so no day rule can be applied to it",
            reason_code="SUBMISSION_TIMESTAMP_AMBIGUOUS",
            timestamp=text,
            rule=settled.name,
        ) from failure
    if moment.tzinfo is None:
        raise SubmissionTimestampAmbiguous(
            f"{text!r} carries no UTC offset; applying {settled.name}'s own offset would make "
            "the timestamp agree with whichever rule was chosen",
            reason_code="SUBMISSION_TIMESTAMP_AMBIGUOUS",
            timestamp=text,
            rule=settled.name,
        )
    offset = timezone(timedelta(minutes=int(settled.utc_offset_minutes or 0)))
    return moment.astimezone(offset).date().isoformat()


def ledger_dates(
    rows: Iterable[Mapping[str, Any] | Any], *, date_keys: Sequence[str] = LEDGER_DATE_KEYS
) -> tuple[str, ...]:
    """The day strings out of B3 submission rows, in the order the rows arrived.

    Mappings and objects both, because `qm_submission_ledger` rows come back as dicts from the
    store and as DTOs from `Quartermaster`. Rows carrying no recognised key are skipped rather
    than counted as a day — a blank is not a date, and `""` would sort into the set as one.
    """
    collected: list[str] = []
    for row in rows:
        value: Any = None
        for key in date_keys:
            if isinstance(row, Mapping):
                if key in row:
                    value = row[key]
                    break
            else:
                value = getattr(row, key, None)
                if value is not None:
                    break
        if value is None or not str(value).strip():
            continue
        collected.append(str(value).strip())
    return tuple(collected)


def calendar_days(window: DateWindow | None) -> tuple[str, ...]:
    """Every calendar date in ``window``, inclusive — or `()` when it cannot be enumerated.

    `()` rather than a raise, because "how many days does this window hold" has an honest
    unknown answer that `plan_days` turns into `available=None` and `feasible=None`. A raise
    would make a missing window end look like a broken caller instead of a missing fact.
    """
    if window is None:
        return ()
    try:
        first = datetime.fromisoformat(str(window.start).strip()).date()
        last = datetime.fromisoformat(str(window.end).strip()).date()
    except ValueError:
        return ()
    if last < first:
        return ()
    days: list[str] = []
    cursor = first
    while cursor <= last:
        days.append(cursor.isoformat())
        cursor = cursor + timedelta(days=1)
    return tuple(days)


def count_distinct_submission_days(
    window: DateWindow | None = None,
    *,
    submissions: Sequence[str],
    rule: DayRule,
    required: int = QUARTERLY_DISTINCT_DAYS,
) -> DistinctDays:
    """§9.5's counter: timestamps in, distinct days out, under an **explicit** rule.

    ``window`` is the published positional. ``submissions`` and ``rule`` are keyword-only and
    have no defaults: a count with no rule is E-32's refusal, and a count over an empty default
    would report zero days for a quarter nobody looked at.

    E-33 is why `DistinctDays` carries `submissions` as well as `days` — thirty submissions on
    five days is the case, and a lone `5` reads like a quiet quarter instead of a lost quarter.
    """
    settled = require_rule(rule)
    days = {day_of(stamp, settled) for stamp in submissions}
    if window is not None:
        days = {day for day in days if window.contains(day)}
    return DistinctDays(
        days=tuple(sorted(days)),
        submissions=len(tuple(submissions)),
        rule=settled,
        window=window,
        required=int(required),
    )


def days_from_dates(
    dates: Sequence[str],
    *,
    rule: DayRule,
    window: DateWindow | None = None,
    required: int = QUARTERLY_DISTINCT_DAYS,
) -> DistinctDays:
    """The same count over dates somebody already truncated — B3's `submitted_on_date`.

    Still requires an explicit rule, and that is the point: the boundary was applied upstream by
    `str(when)[:10]`, which recorded the date and not whose midnight produced it. Asking the
    caller to name the rule turns an inherited assumption into a stated one.

    A value carrying a time is refused rather than sliced. Slicing here would be the same naive
    truncation one layer further down, and `count_distinct_submission_days` is the function that
    knows what to do with a timestamp.
    """
    settled = require_rule(rule)
    days: set[str] = set()
    for value in dates:
        text = str(value).strip()
        if len(text) != 10 or text[4] != "-" or text[7] != "-":
            raise SubmissionTimestampAmbiguous(
                f"{text!r} is not a bare YYYY-MM-DD date; pass timestamps to "
                "count_distinct_submission_days rather than truncating them here",
                reason_code="SUBMISSION_TIMESTAMP_AMBIGUOUS",
                timestamp=text,
                rule=settled.name,
            )
        try:
            datetime.fromisoformat(text)
        except ValueError as failure:
            raise SubmissionTimestampAmbiguous(
                f"{text!r} is not a calendar date",
                reason_code="SUBMISSION_TIMESTAMP_AMBIGUOUS",
                timestamp=text,
                rule=settled.name,
            ) from failure
        if window is None or window.contains(text):
            days.add(text)
    return DistinctDays(
        days=tuple(sorted(days)),
        submissions=len(tuple(dates)),
        rule=settled,
        window=window,
        required=int(required),
    )


def plan_days(
    *,
    rule: DayRule,
    counted: DistinctDays | None = None,
    used_days: Sequence[str] = (),
    window: DateWindow | None = None,
    required: int = QUARTERLY_DISTINCT_DAYS,
    per_day: int = 1,
    allowed_per_day: int = ALPHAS_PER_DAY,
) -> DayPlan:
    """Which days still have to be submitted on, and whether the window holds enough of them.

    The allocation is **one submission per day by default**, not `ALPHAS_PER_DAY`. What §7.3
    counts is days; a day with four alphas on it is one day, so filling every day to the cap
    would spend the quarter's alphas without buying a single extra distinct day. The cap is
    still recorded on each row as `submissions_allowed`, because it is the platform's number and
    a caller raising `per_day` needs to see the ceiling it is pressing against.

    Every returned `SubmissionDay` has `planned` set. That is what separates a forecast from a
    record: `submissions_used` on a planned row is an allocation nobody has made yet, and the
    ledger only ever writes an observation with `planned` absent.
    """
    settled = require_rule(rule)
    if counted is not None:
        used_days = tuple(used_days) + tuple(counted.days)
        required = int(counted.required)
        if window is None:
            window = counted.window
    already = {str(day).strip() for day in used_days if str(day).strip()}
    needed = max(0, int(required) - len(already))

    reasons: list[str] = []
    enumerated = calendar_days(window)
    candidates = tuple(day for day in enumerated if day not in already)
    if window is None:
        available: int | None = None
        reasons.append(
            "no window was supplied, so the remaining days cannot be counted; feasibility is "
            "unknown rather than False"
        )
    elif not enumerated:
        available = None
        reasons.append(
            f"window {window.start!r}..{window.end!r} could not be enumerated, so feasibility "
            "is unknown rather than False"
        )
    else:
        available = len(candidates)

    each = max(1, min(int(per_day), int(allowed_per_day)))
    if int(per_day) > int(allowed_per_day):
        reasons.append(
            f"per_day={per_day} exceeds the daily cap of {allowed_per_day} "
            "(B1 quota_model alphas_per_day); the plan allocates the cap"
        )
    days = tuple(
        SubmissionDay(
            submission_date=day,
            rule=settled,
            submissions_used=each,
            submissions_allowed=int(allowed_per_day),
            planned={
                "allocated": each,
                "reason": "reaches the distinct-day requirement; one day counts once",
                "requirement": int(required),
            },
        )
        for day in candidates[:needed]
    )
    if needed and len(days) < needed:
        reasons.append(
            f"{needed} more distinct days are needed and the window offers {len(days)}; "
            "quarterly payment cannot be reached inside it"
        )
    if not needed:
        reasons.append(
            f"{len(already)} distinct days already meet the {required} required; no further "
            "days are planned"
        )
    return DayPlan(
        days=days,
        needed=needed,
        available=available,
        rule=settled,
        window=window,
        reasons=tuple(reasons),
    )




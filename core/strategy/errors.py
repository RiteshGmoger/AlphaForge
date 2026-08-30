"""What the strategy layer refuses, spelled as types.

Every error here guards one of the two fabrications §7.2–§7.4 are written to prevent:

- **A number nobody measured.** A multiplier of `1.0` standing in for "unknown" ranks an
  unread field as exactly average (F-20, U-8). A day boundary assumed to be UTC turns an
  open question into a confirmed platform fact (U-6, E-32). Neither is an error the caller
  would ever see, which is why both are refusals rather than defaults.
- **A model authoring an alpha.** §7.4's factory takes a *human* brief and names
  *dimensions*; `2.md:3499` and invariant I4 put the authorship with the person. A model
  supplying a finished expression, or signing a brief, is refused at the boundary.

Two of these do **not** exist, and the omissions are deliberate:

- There is no `MultiplierUnavailable`. `score_bucket` **returns `None`** when a live
  multiplier is missing, because "we could not score this bucket" is an answer a ranking
  has to carry alongside the buckets it did score (E-30). An exception there would force
  every caller into a `try` around each bucket, and the first caller in a hurry would put
  the `except` around the whole loop and lose which bucket was unscored.
- There is no `PyramidCreditForfeited`. More than two dataset categories earns **zero**
  credit (U-7), and zero is a platform *answer*, not a failure — it is scored, recorded and
  compared like any other number. Raising would hide the one candidate shape §7.4 exists to
  steer away from.

`B8Error` is the base, so every one of these scrubs its details the same way (I7).
"""

from __future__ import annotations

from ..b8_errors import B8Error

__all__ = [
    "DatasetCategoriesExceeded",
    "DayRuleUndefined",
    "FamilyBriefNotHuman",
    "FamilyExpressionRefused",
    "LookbackNotCanonical",
    "MultiplierReadUnrecorded",
    "PowerPoolIneligible",
    "ScoreNotComparable",
    "StrategyError",
    "SubmissionTimestampAmbiguous",
]


class StrategyError(B8Error):
    """Base for everything the strategy layer refuses.

    Separate from `SweepError`, `GateError` and `JudgeError` even though all four are
    `B8Error`s: a strategist declining to rank is a different event for an operator than a
    gate declining to pass, and one `except` that caught both would file them together.
    """

    code = "STRATEGY_ERROR"


class MultiplierReadUnrecorded(StrategyError):
    """Multipliers were supplied without the timestamp of the read they came from.

    §7.1 requires `st_pyramid_score` to record "the multipliers **as read**, with the read
    timestamp", and `multiplier_read_at` is `NOT NULL` for that reason. The refusal is here
    as well as in the database because a score computed now and recorded an hour later is
    already wrong by then — B1 marks `PYRAMID.multiplier_dynamic` true — and the only moment
    the read time is knowable is the moment the read happens.
    """

    code = "MULTIPLIER_READ_UNRECORDED"


class ScoreNotComparable(StrategyError):
    """Two bucket scores were computed from different sets of terms.

    D-7 leaves `inverse_difficulty` out of the score until enough history exists, and the
    term is **absent** rather than defaulted to `1.0`. Absent is honest and comparable —
    against other scores missing the same term. Ranking a four-term score against a
    five-term one would order them by which inputs happened to be available, and the winner
    would be whichever bucket knew least.
    """

    code = "SCORE_NOT_COMPARABLE"


class DayRuleUndefined(StrategyError):
    """A distinct-day count was asked for without an explicit day boundary (U-6, E-32).

    A submission at 23:59 and one at 00:01 are one day or two depending on the rule, and the
    rule decides whether a quarter has 19 distinct days or 20. `B8.md` records both the
    threshold and the definition of "distinct day" as unconfirmed, so the counter refuses
    rather than picking one.

    `st_submission_day.day_rule` still accepts the literal `UNDEFINED`, and the two are
    consistent: **recording** what happened under a boundary nobody has settled is honest
    bookkeeping, while **counting toward the twenty** under it would be the confirmation U-6
    says does not exist.
    """

    code = "DAY_RULE_UNDEFINED"


class SubmissionTimestampAmbiguous(StrategyError):
    """A submission timestamp carries no offset, so no day rule can be applied to it.

    `2026-08-30T23:59:00` is a different day under `+00:00` than under `-05:00`, and nothing
    in the string says which was meant. Assuming the rule's own offset would make the rule
    describe the *reading* rather than the boundary, and every such timestamp would then
    agree with whatever rule was chosen.
    """

    code = "SUBMISSION_TIMESTAMP_AMBIGUOUS"


class FamilyBriefNotHuman(StrategyError):
    """A template family was briefed by something that names a machine (I4, `2.md:3499`).

    §9.5: "`design_family` takes a **human** brief. There is no signature that lets a model
    originate the idea." The names are B7's `SYSTEM_ACTORS`, read rather than restated, so
    the check here and the database's `CHECK` on human columns refuse the same list.
    """

    code = "FAMILY_BRIEF_NOT_HUMAN"


class FamilyExpressionRefused(StrategyError):
    """A proposed expression did not survive validation, so it is not emitted.

    §3.1's must-not for the factory is "let the model emit final expressions unchecked", and
    unchecked is the operative word: a model may *propose* text, and this is what a proposal
    that fails B6's VECTOR rules, the operator count, or the field count becomes. §16.3's
    second rule applies to the retry — the same schema again, or fail. Never a looser one.
    """

    code = "FAMILY_EXPRESSION_REFUSED"


class DatasetCategoriesExceeded(StrategyError):
    """A family spans more than two dataset categories (U-7, B1 `zero_credit_above`).

    §7.4 says the factory must "constrain dataset-category count to ≤2". The strategist
    *scores* a third category as zero credit because that is what the platform pays; the
    factory *refuses* to design one, because designing an alpha whose pyramid credit is
    known in advance to be zero spends a simulation to learn nothing.
    """

    code = "DATASET_CATEGORIES_EXCEEDED"


class PowerPoolIneligible(StrategyError):
    """A family briefed as Power Pool breaks one of Power Pool's own caps (U-9).

    ≤8 operators **including repeats** and ≤3 data fields, with `ts_backfill` and
    `group_backfill` excluded outright. "Including repeats" is the part U-9 says gets
    mis-implemented, so the counter counts occurrences and the error carries the count.
    """

    code = "POWER_POOL_INELIGIBLE"


class LookbackNotCanonical(StrategyError):
    """A declared lookback is not one of `2.md:3481`'s six.

    §7.4's "use canonical lookbacks" bullet. `2.md:3481` recommends rather than requires, and
    U-11 records that whether other values are penalised or merely unusual is unconfirmed —
    so this refuses a *family design*, which is ours to constrain, and never a simulation
    result, which is the platform's to judge.
    """

    code = "LOOKBACK_NOT_CANONICAL"

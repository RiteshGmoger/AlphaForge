"""§7.2–§7.4's strategy data models: a pyramid bucket, a scored ranking, a day rule, a family.

Six frozen dataclasses and two enums, and as everywhere else in B8 the type choices are the
design:

- **`ScoreTerms` carries an `absent` tuple, and an absent term is not a `1.0`.** D-7 leaves
  `inverse_difficulty` out until enough history exists. A default of `1.0` would be a
  measurement — "this bucket is exactly as hard as average" — and every ranking built on it
  would inherit the claim invisibly. Absent is recorded, and `Ranking` refuses to order two
  scores whose absent sets differ.
- **`BucketScore.score` is `float | None`, and `credit` is a separate field.** `None` is "we
  could not compute this" (F-20: a live multiplier was unavailable, **never `1.0`**). Zero
  credit is a platform *answer* — more than two dataset categories earns nothing (U-7) — and
  the two must not collapse into one number, because one of them is a reason to look again
  and the other is a reason to stop.
- **`DayRule` has no default.** `utc_offset_minutes=None` means the boundary is unknown, and
  a count under it raises (E-32). `DAY_RULE_UNDEFINED` exists so the *ledger* can record what
  was applied when nobody had settled it, which `st_submission_day.day_rule` explicitly
  allows and which is a different act from counting toward the twenty.
- **`HumanBrief` names dimensions; `FamilySpec` carries `Dimension` members.** The enum is
  B8's own `core.sweep.contracts.Dimension`, so a family the factory designs is a family the
  sweep enumerator can already enumerate — and a dimension name that survives here is one
  the deny-list has seen (§32 case 173).

Every platform number below is **read** from the module that owns it — B1's
`capability_profile.PYRAMID`, `quota_model`'s buckets — rather than retyped. U-16's warning
is that these are the numbers that drift while being retyped, and the pyramid rules are
several of them.

Pure: no clock, no store, no provider, no randomness. Timestamps arrive as arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from ..b8_hash import digest
from ..sweep.contracts import Dimension
from ..worldquant.capability_profile import ATOM, CITATIONS, POWER_POOL, PYRAMID
from ..worldquant.quota_model import BUCKETS, HYBRID_EXEMPT, QUARTERLY_DISTINCT_DAYS_REQUIRED
from .errors import ScoreNotComparable

__all__ = [
    "ALPHAS_PER_DAY",
    "ALPHAS_TO_COMPLETE",
    "ATOM_MAX_DATASETS",
    "CATEGORY_ZERO_CREDIT_ABOVE",
    "DAY_RULE_UNDEFINED",
    "EST_MIDNIGHT",
    "MULTIPLIER_COMBINATION_RULE",
    "POWER_POOL_MAX_FIELDS",
    "POWER_POOL_MAX_OPERATORS",
    "POWER_POOL_OPERATORS_EXCLUDED",
    "PYRAMIDS_CREDITED",
    "PYRAMID_CITATION",
    "PYRAMID_DIMENSIONS",
    "QUARTERLY_DISTINCT_DAYS",
    "SUBMITTED_PENALTY_RULE",
    "TIEBREAK_RULE",
    "URGENCY_RULE",
    "UTC_MIDNIGHT",
    "BucketScore",
    "Credit",
    "DateWindow",
    "DayPlan",
    "DayRule",
    "DistinctDays",
    "FamilySpec",
    "HumanBrief",
    "MultiplierRead",
    "PowerPoolReport",
    "PyramidBucket",
    "Ranking",
    "ScoreTerms",
    "SubmissionDay",
]

#: B1 §3.8's pyramid facts, read from `capability_profile.PYRAMID` rather than restated. The
#: names below are B8's spelling of them; the values are B1's, so a correction there arrives
#: here without a second edit.
PYRAMID_DIMENSIONS: tuple[str, ...] = tuple(PYRAMID["dimensions"])
ALPHAS_TO_COMPLETE: int = int(PYRAMID["alphas_to_complete"])
PYRAMIDS_CREDITED: int = int(PYRAMID["max_credited_per_alpha"])
CATEGORY_ZERO_CREDIT_ABOVE: int = int(PYRAMID["zero_credit_above"])
PYRAMID_CITATION: str = str(CITATIONS["PYRAMID"])

#: How two multipliers combine, **as B1 states it** — `"sum(multipliers) - count + 1"`.
#:
#: Stored as the string as well as implemented, because `st_pyramid_score.combination_rule` is
#: `NOT NULL` and the reason it is mandatory is that this arithmetic is one line of B1 and not
#: an equation anybody has re-derived from the platform. A score recorded without naming the
#: rule it used cannot be re-checked if B1's line turns out to be wrong; a score recorded with
#: it can be recomputed from the multipliers beside it.
MULTIPLIER_COMBINATION_RULE: str = str(PYRAMID["multiplier_combination"])

#: Power Pool's caps (U-9) and ATOM's, read from B1. "Including repeats" is the part U-9 says
#: gets mis-implemented, so :func:`template_factory.count_operators` counts occurrences.
POWER_POOL_MAX_OPERATORS: int = int(POWER_POOL["max_operators"])
POWER_POOL_MAX_FIELDS: int = int(POWER_POOL["max_data_fields"])
POWER_POOL_OPERATORS_EXCLUDED: tuple[str, ...] = tuple(POWER_POOL["operators_exclude"])
ATOM_MAX_DATASETS: int = int(ATOM["max_datasets"])

#: §7.3's threshold and the daily submission bucket, read from B1's `quota_model`. Both are
#: already transcribed there with their citations; a second copy here is a second thing to
#: correct when the account's caps change.
QUARTERLY_DISTINCT_DAYS: int = int(QUARTERLY_DISTINCT_DAYS_REQUIRED)
ALPHAS_PER_DAY: int = int(BUCKETS["alphas_per_day"])

#: The three policy rules in the score, written out so a reader can see they are **policy**.
#: None of them is a platform fact: B1 gives the multiplier arithmetic and the completion
#: count, and how urgency and crowding-penalty are shaped from those is ours. Recorded on
#: every `BucketScore` so a ranking can be re-derived after the policy changes.
URGENCY_RULE = "(already_submitted + 1) / alphas_to_complete, zero once the bucket is complete"
SUBMITTED_PENALTY_RULE = "max(0, already_submitted - alphas_to_complete)"
TIEBREAK_RULE = "score desc, then region, delay, dataset_category, classification, ascending"


class Credit(str, Enum):
    """Whether a bucket earns pyramid credit at all, as a third thing beside the score.

    `FORFEITED` is U-7's "more than two dataset categories → **zero** credit". It is a
    platform answer, so it is scored and recorded — not raised, and not `None`. `UNKNOWN` is
    the case where a field's dataset category was never reported: we cannot tell whether the
    candidate is over the limit, and guessing either way decides the objective function on a
    missing string.
    """

    EARNED = "EARNED"
    FORFEITED = "FORFEITED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class MultiplierRead:
    """One field's `pyramidMultiplier` **as read**, with when it was read.

    ``read_at`` is not optional and is not defaulted. B1 marks `PYRAMID.multiplier_dynamic`
    true and U-8 records that the multipliers change daily, so a multiplier without its read
    time is a number that will be silently reinterpreted against whatever the multiplier
    became — which is the exact failure `st_pyramid_score.multiplier_read_at` is `NOT NULL`
    to prevent.

    ``multiplier`` is `float | None`, and `None` is the honest reading when the platform
    reported none (F-20). B6's `crowding_reader.multiplier` already returns `None` rather than
    `1.0`; this type carries that decision forward instead of re-deciding it.
    """

    field_id: str
    multiplier: float | None
    read_at: str
    category: str | None = None
    dataset: str | None = None
    scope: str = ""


@dataclass(frozen=True)
class PyramidBucket:
    """§7.2's pyramid: region × delay × dataset category, plus what the alpha is classified as.

    The classification is here and not somewhere upstream because of U-10: a **hybrid**
    classification escapes the pure-Power-Pool bucket (`2.md:2790`), so two candidates with
    the same region, delay and category do not necessarily land in the same bucket. A bucket
    keyed on three of the four would merge them, and the merge would then be reported as
    progress toward one pyramid when it was progress toward two.
    """

    region: str
    delay: int
    dataset_category: str | None
    classification: str = "REGULAR"

    @property
    def key(self) -> str:
        """The bucket as one comparable string, for a stable tie-break and a log line."""
        return "/".join(
            (
                str(self.region),
                str(int(self.delay)),
                str(self.dataset_category or "UNKNOWN"),
                str(self.classification),
            )
        )

    @property
    def hybrid(self) -> bool:
        """True for B1's `HYBRID_EXEMPT` classifications, read from `quota_model`.

        Membership rather than a `"+" in name` test: the list is a platform fact with a
        citation, and a substring rule would silently admit a future classification nobody
        confirmed belonged.
        """
        return str(self.classification).upper() in {str(item).upper() for item in HYBRID_EXEMPT}

    @property
    def pure_power_pool(self) -> bool:
        return str(self.classification).upper() == "PURE_POWER_POOL"

    @property
    def escapes_pure_power_pool(self) -> bool:
        """U-10, stated as the property a ranking has to record.

        A hybrid is Power Pool *and* something else, and the something else is what takes it
        out of the pure bucket. The escape is recorded on the score rather than inferred
        later, because "why is this bucket not counted against the pure-Power-Pool caps" is a
        question about a decision, and the answer has to be in the row.
        """
        return self.hybrid


@dataclass(frozen=True)
class ScoreTerms:
    """The five terms of §7.2's score, with the absent ones named.

    ``absent`` is the field that makes this type worth having. D-7: "the term is absent, not
    defaulted to 1.0". A dataclass with five floats would have forced every missing input to
    become a number, and the number that reads as "no effect" for a multiplied term is `1.0`
    — which for a *multiplier* is also a perfectly plausible measurement. The two would then
    be indistinguishable in the row.
    """

    pyramid_multiplier: float | None
    completion_urgency: float
    already_submitted_in_bucket: float
    inverse_difficulty: float | None = None
    dataset_concentration_risk: float | None = None
    absent: tuple[str, ...] = ()

    @property
    def as_mapping(self) -> dict[str, Any]:
        return {
            "pyramid_multiplier": self.pyramid_multiplier,
            "completion_urgency": self.completion_urgency,
            "inverse_difficulty": self.inverse_difficulty,
            "already_submitted_in_bucket": self.already_submitted_in_bucket,
            "dataset_concentration_risk": self.dataset_concentration_risk,
            "absent": list(self.absent),
        }


@dataclass(frozen=True)
class BucketScore:
    """One bucket's score, the multipliers it was computed from, and when they were read.

    ``score_id`` is **derived from the inputs**, not supplied. Two recomputes from the same
    multipliers read at the same moment produce the same id, which is what makes recording a
    score idempotent (§22) — `st_pyramid_score` is immutable and append-only, so a retried
    write that invented a fresh id would leave two rows claiming to be the same computation
    and no way to tell which the ranking used.

    ``multiplier_read_at`` is the **earliest** read among the inputs. A score is only as fresh
    as its stalest multiplier, and reporting the latest would make a score built from one
    hour-old read look as current as its newest input.
    """

    bucket: PyramidBucket
    candidate_id: str
    field_ids: tuple[str, ...]
    reads: tuple[MultiplierRead, ...]
    terms: ScoreTerms
    score: float | None
    credit: Credit
    combination_rule: str = MULTIPLIER_COMBINATION_RULE
    urgency_rule: str = URGENCY_RULE
    penalty_rule: str = SUBMITTED_PENALTY_RULE
    reasons: tuple[str, ...] = ()

    @property
    def multiplier_read_at(self) -> str:
        return min((read.read_at for read in self.reads), default="")

    @property
    def combined_multiplier(self) -> float | None:
        return self.terms.pyramid_multiplier

    @property
    def absent_terms(self) -> tuple[str, ...]:
        return tuple(self.terms.absent)

    @property
    def inputs_hash(self) -> str:
        return digest(
            {
                "bucket": self.bucket.key,
                "candidate_id": str(self.candidate_id),
                "field_ids": [str(item) for item in self.field_ids],
                "reads": [
                    {
                        "field_id": read.field_id,
                        "multiplier": read.multiplier,
                        "read_at": read.read_at,
                        "category": read.category,
                    }
                    for read in self.reads
                ],
                "terms": self.terms.as_mapping,
                "combination_rule": self.combination_rule,
                "urgency_rule": self.urgency_rule,
                "penalty_rule": self.penalty_rule,
            }
        )

    @property
    def score_id(self) -> str:
        return "pyr-" + self.inputs_hash.split(":")[-1]

    def comparable_with(self, other: "BucketScore") -> bool:
        """Two scores are comparable when they were built from the same set of terms.

        Not "when both are not None": a four-term score and a five-term score are both
        numbers, and ordering them puts the bucket that knew less wherever the missing term
        would have pushed it.
        """
        return set(self.absent_terms) == set(other.absent_terms)

    def require_comparable(self, other: "BucketScore") -> None:
        if self.comparable_with(other):
            return
        raise ScoreNotComparable(
            "two bucket scores were computed from different terms and cannot be ranked "
            "against each other",
            reason_code="SCORE_NOT_COMPARABLE",
            first=self.bucket.key,
            second=other.bucket.key,
            first_absent=", ".join(self.absent_terms) or "(none)",
            second_absent=", ".join(other.absent_terms) or "(none)",
        )

    def as_row(self) -> dict[str, Any]:
        """The keyword arguments `B8Store.record_pyramid_score` takes, minus `computed_at`.

        `computed_at` is the writer's clock and is passed at the call site, exactly as
        `RoundAuthorisation.as_row()` leaves out `authorised_at`. A pure dataclass that
        carried a timestamp it did not obtain would be a clock in a module that has none.
        """
        return {
            "score_id": self.score_id,
            "candidate_id": str(self.candidate_id),
            "region": self.bucket.region,
            "delay": int(self.bucket.delay),
            "dataset_category": self.bucket.dataset_category,
            "multipliers": {
                "reads": [
                    {
                        "field_id": read.field_id,
                        "multiplier": read.multiplier,
                        "read_at": read.read_at,
                        "category": read.category,
                        "dataset": read.dataset,
                        "scope": read.scope,
                    }
                    for read in self.reads
                ],
                "terms": self.terms.as_mapping,
                "credit": self.credit.value,
                "classification": self.bucket.classification,
                "escapes_pure_power_pool": self.bucket.escapes_pure_power_pool,
                "reasons": list(self.reasons),
                "urgency_rule": self.urgency_rule,
                "penalty_rule": self.penalty_rule,
                "citation": PYRAMID_CITATION,
            },
            "multiplier_read_at": self.multiplier_read_at,
            "combination_rule": self.combination_rule,
            "combined_multiplier": self.combined_multiplier,
            "score": self.score,
        }


@dataclass(frozen=True)
class Ranking:
    """An ordered ranking, the buckets that could not be scored, and the rule that ordered it.

    ``unscored`` is a separate tuple rather than a tail of ``ordered``. E-30: when every
    multiplier is unavailable "the Strategist returns no ranking rather than an arbitrary
    one", and placing an unscored bucket last would be exactly the arbitrary ranking — last
    means worst, and nobody measured that.

    ``tiebreak_rule`` is recorded because E-31 asks for "a stable tie-break by a recorded
    rule, not by dict order". A ranking whose ties were broken by whatever order the input
    mapping happened to iterate in is a ranking that changes when an unrelated bucket is
    added upstream.
    """

    ordered: tuple[BucketScore, ...] = ()
    unscored: tuple[BucketScore, ...] = ()
    tiebreak_rule: str = TIEBREAK_RULE
    reasons: tuple[str, ...] = ()

    @property
    def ranked(self) -> bool:
        return bool(self.ordered)

    @property
    def best(self) -> BucketScore | None:
        return self.ordered[0] if self.ordered else None

    @property
    def absent_terms(self) -> tuple[str, ...]:
        return self.ordered[0].absent_terms if self.ordered else ()


@dataclass(frozen=True)
class DayRule:
    """How a submission timestamp becomes a submission *day* — named, sourced, never assumed.

    ``utc_offset_minutes`` of `None` is the whole point of the type: U-6 records that the
    definition of a distinct day (timezone? platform date? UTC?) is **unconfirmed**, so the
    absence has to be representable. `count_distinct_submission_days` raises on it (E-32),
    while `st_submission_day` accepts the name `UNDEFINED` in a row — recording what was
    applied and counting toward the twenty are different acts, and only the second is a claim.

    ``confirmed`` is `False` on every rule this module ships, because none of them has been
    checked against the platform. A rule that flipped it to `True` would be asserting the
    thing U-6 says nobody has established.
    """

    name: str
    source: str
    utc_offset_minutes: int | None = None
    confirmed: bool = False

    @property
    def is_explicit(self) -> bool:
        """True when this rule can actually turn a timestamp into a day."""
        return self.utc_offset_minutes is not None

    @property
    def as_row(self) -> dict[str, Any]:
        return {"day_rule": self.name, "rule_source": self.source}


#: The literal `st_submission_day.day_rule` accepts when nobody has settled the boundary. Not
#: a default anywhere — a caller selects it by name, which is what makes the gap visible.
DAY_RULE_UNDEFINED = DayRule(
    name="UNDEFINED",
    source="U-6: the submission day boundary is unconfirmed",
    utc_offset_minutes=None,
)

#: Two candidate boundaries, offered by name and never as a default. `EST` is here because
#: B1's `QUOTA_RESET` records the platform's daily quota reset at "EST midnight" — which is
#: evidence about *quota*, not about how submissions are dated, and is why `confirmed` stays
#: `False` on both.
UTC_MIDNIGHT = DayRule(
    name="UTC_MIDNIGHT",
    source="assumption; U-6 records the boundary as unconfirmed",
    utc_offset_minutes=0,
)
EST_MIDNIGHT = DayRule(
    name="EST_MIDNIGHT",
    source="B1 QUOTA_RESET 'EST midnight' (operations/quota.md:29) — quota reset, not dating",
    utc_offset_minutes=-300,
)


@dataclass(frozen=True)
class DateWindow:
    """An inclusive window of calendar dates, as `YYYY-MM-DD` strings.

    Strings rather than `date` objects because a window is compared against days that were
    *derived under a rule*, and a `date` would invite a caller to build one from
    `datetime.now()` — which is a clock this package does not have and a boundary this package
    refuses to assume.
    """

    start: str
    end: str
    label: str = ""

    def contains(self, day: str) -> bool:
        return str(self.start) <= str(day) <= str(self.end)

    @property
    def as_mapping(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "label": self.label}


@dataclass(frozen=True)
class DistinctDays:
    """§7.3's answer, stated plainly: how many days, out of how many needed, under which rule.

    ``submissions`` sits beside ``count`` because E-33's case is "30 alphas on 5 days" and the
    honest report names both numbers. A count of 5 on its own reads as a quiet quarter; 30
    submissions on 5 days reads as the mistake it is — the work was done and the quarterly
    payment is still out of reach.
    """

    days: tuple[str, ...]
    submissions: int
    rule: DayRule
    window: DateWindow | None = None
    required: int = QUARTERLY_DISTINCT_DAYS

    @property
    def count(self) -> int:
        return len(self.days)

    @property
    def shortfall(self) -> int:
        return max(0, int(self.required) - self.count)

    @property
    def meets_requirement(self) -> bool:
        return self.count >= int(self.required)

    @property
    def summary(self) -> str:
        """One sentence, because §7.3's failure is one somebody has to read and believe."""
        return (
            f"{self.submissions} submissions on {self.count} distinct days against the "
            f"{self.required} needed for quarterly payment"
            + (f"; {self.shortfall} short" if self.shortfall else "; met")
            + f" (day rule {self.rule.name})"
        )


@dataclass(frozen=True)
class SubmissionDay:
    """One day's row: the rule it was counted under, what was used, what was allowed.

    ``submissions_allowed`` of `None` is "we do not know how many we may submit", which
    `st_submission_day` distinguishes from zero in a `CHECK` for the same reason it is
    distinguished here: zero is a platform answer and `None` is the absence of one, and a
    planner that read `None` as zero would refuse to plan a day nobody had said was full.
    """

    submission_date: str
    rule: DayRule
    submissions_used: int = 0
    submissions_allowed: int | None = None
    planned: Mapping[str, Any] | None = None

    @property
    def headroom(self) -> int | None:
        """How many more may go out today, or `None` when the allowance is unknown."""
        if self.submissions_allowed is None:
            return None
        return max(0, int(self.submissions_allowed) - int(self.submissions_used))

    def as_row(self) -> dict[str, Any]:
        """`B8Store.record_submission_day`'s keywords, minus `recorded_at` (the writer's clock)."""
        return {
            "submission_date": str(self.submission_date),
            "day_rule": self.rule.name,
            "rule_source": self.rule.source,
            "submissions_used": int(self.submissions_used),
            "submissions_allowed": self.submissions_allowed,
            "planned": None if self.planned is None else dict(self.planned),
        }


@dataclass(frozen=True)
class DayPlan:
    """Which days to submit on to reach §7.3's twenty, and whether the window allows it.

    ``feasible`` is `bool | None`. `None` is a window whose remaining days cannot be counted —
    an open-ended window, or one whose end nobody supplied. Returning `False` there would
    report an impossible quarter on the strength of a missing string.
    """

    days: tuple[SubmissionDay, ...]
    needed: int
    available: int | None
    rule: DayRule
    window: DateWindow | None = None
    reasons: tuple[str, ...] = ()

    @property
    def feasible(self) -> bool | None:
        if self.available is None:
            return None
        return int(self.available) >= int(self.needed)

    @property
    def planned_submissions(self) -> int:
        return sum(int(day.submissions_used) for day in self.days)


@dataclass(frozen=True)
class HumanBrief:
    """§9.5's brief: what a **person** wants searched, in the shape the factory can design from.

    Three fields carry the invariants:

    - ``author`` is checked against B7's `SYSTEM_ACTORS`, so `"assistant"` cannot brief a
      family (I4, `2.md:3499`). The signature is not the whole defence — a string field cannot
      refuse — which is why `design_family` checks it rather than trusting the type.
    - ``dimensions`` are **names**. A dimension the human wants searched becomes a
      `Dimension` member and the sweep enumerator produces the values; there is no field on
      this type through which values can arrive, which is §6's rule stated as a shape rather
      than as a docstring.
    - ``seed`` makes the design reproducible (I6). Two `design_family` calls on the same brief
      choose the same few-shot examples and produce the same `family_hash`; that is what lets
      "why did the factory propose this family in March" be answerable.
    """

    author: str
    hypothesis: str
    dimensions: tuple[str, ...]
    field_ids: tuple[str, ...] = ()
    dataset_categories: tuple[str, ...] = ()
    classification: str = "REGULAR"
    seed: int = 0
    lookbacks: tuple[int, ...] = ()
    region: str = ""
    delay: int | None = None
    notes: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def brief_hash(self) -> str:
        return digest(
            {
                "author": str(self.author).strip(),
                "hypothesis": str(self.hypothesis).strip(),
                "dimensions": [str(item) for item in self.dimensions],
                "field_ids": [str(item) for item in self.field_ids],
                "dataset_categories": sorted(str(item) for item in self.dataset_categories),
                "classification": str(self.classification),
                "seed": int(self.seed),
                "lookbacks": [int(item) for item in self.lookbacks],
                "region": str(self.region),
                "delay": None if self.delay is None else int(self.delay),
            }
        )


@dataclass(frozen=True)
class PowerPoolReport:
    """U-9's two caps, counted rather than asserted.

    ``operators`` keeps every occurrence, including repeats. "Including repeats" is the part
    U-9 says gets mis-implemented, and a `set` of operator names here would be the
    mis-implementation — `ts_mean(ts_mean(x, 5), 20)` uses two of the eight.
    """

    operators: tuple[str, ...]
    field_ids: tuple[str, ...]
    excluded_used: tuple[str, ...] = ()
    max_operators: int = POWER_POOL_MAX_OPERATORS
    max_fields: int = POWER_POOL_MAX_FIELDS

    @property
    def operator_count(self) -> int:
        return len(self.operators)

    @property
    def field_count(self) -> int:
        return len(self.field_ids)

    @property
    def within_caps(self) -> bool:
        return (
            self.operator_count <= int(self.max_operators)
            and self.field_count <= int(self.max_fields)
            and not self.excluded_used
        )


@dataclass(frozen=True)
class FamilySpec:
    """A designed family: named dimensions, a validated expression, and nothing enumerated.

    ``dimensions`` are `Dimension` members, so a `FamilySpec` hands straight to
    `core.sweep.enumerator.enumerate_variants` — the factory says *what* varies and the
    enumerator says *which values*, which is §6's contract expressed as the seam between two
    packages rather than as a rule somebody has to remember.

    There is no ``variants`` field and no ``values`` field. A family that carried its own
    variant list would make the enumerator optional, and the first caller in a hurry would
    take the list.
    """

    family_id: str
    brief_hash: str
    dimensions: tuple[Dimension, ...]
    expression: str
    field_ids: tuple[str, ...]
    dataset_categories: tuple[str, ...]
    classification: str
    seed: int
    lookbacks: tuple[int, ...] = ()
    examples: tuple[str, ...] = ()
    power_pool: PowerPoolReport | None = None
    reasons: tuple[str, ...] = ()

    @property
    def dimension_names(self) -> tuple[str, ...]:
        return tuple(item.value for item in self.dimensions)

    @property
    def family_hash(self) -> str:
        """The design's identity. Same brief, same seed, same hash (I6)."""
        return digest(
            {
                "brief_hash": str(self.brief_hash),
                "dimensions": [item.value for item in self.dimensions],
                "expression": str(self.expression),
                "field_ids": [str(item) for item in self.field_ids],
                "dataset_categories": sorted(str(item) for item in self.dataset_categories),
                "classification": str(self.classification),
                "seed": int(self.seed),
                "lookbacks": [int(item) for item in self.lookbacks],
                "examples": [str(item) for item in self.examples],
            }
        )

    def sweep_plan(self) -> tuple[str, ...]:
        """The dimension names, in declared order, for a caller about to enumerate.

        A tuple of names rather than a call into the enumerator: the enumerator needs a
        **frozen preregistration**, which a family design does not have and must not fake.
        """
        return self.dimension_names


def _sequence(values: Any) -> tuple[Any, ...]:
    """``values`` as a tuple, treating a string as one value rather than as its characters."""
    if values is None:
        return ()
    if isinstance(values, (str, bytes)):
        return (values,)
    if isinstance(values, Sequence):
        return tuple(values)
    return tuple(values)
